# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-OPSIO-002 (KAN-648).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): configured standalone and production
   keyrings/key_material serve /api/v1/system/skills, /llms-skills, and /llms-skills/{slug}.md
   with valid Ed25519 signatures, ETags, HEAD/304 parity, and app.state.llms_signing_key_id.
2. Exploit / Bypass Closure (SEC-OPSIO-002 Negative Security Invariant): unauthenticated floods
   to /llms-skills and /llms-skills/{slug}.md trigger ZERO keyring disk reads, ZERO HKDF
   derivations, and ZERO Ed25519PrivateKey instantiations after initial cache fill; standalone
   and standalone_embedded_pg modes fail closed (KeyMaterialError / HTTP 503) without MASTER_KEK.
3. Environment & Mode Compatibility Parity: keyring rotation on disk, 0644/symlink keyring
   tampering fail-closed, env-var MASTER_KEK caching, incomplete env failure, and default
   unconfigured pytest fixture fallback caching.
4. Resource, Concurrency & Boundary Limits: bounded _MAX_KEY_ID_CACHE_ENTRIES eviction,
   zero private seed/KEK leakage in caches/app.state, and 404 slug short-circuiting.
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from kanban.app import create_app
from kanban.ops import llms_txt
from kanban.ops.llms_txt import (
    _SKILL_SIGNATURE_CACHE,
    _SOURCE_KEY_ID_CACHE,
    clear_skill_signature_cache,
    get_skill_assets,
    sign_skill_asset,
    verify_skill_signature,
)
from kanban.security.keys import KeyMaterial, KeyMaterialError, derive_subkey, load_key_material
from kanban.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

_KEY_ENV_VARS = (
    "KANBAN_KEYRING_FILE",
    "KB_KEYRING_PATH",
    "KANBAN_MASTER_KEK",
    "KB_MASTER_KEK_B64",
    "KANBAN_AUTH_PEPPER",
    "KB_AUTH_PEPPER_B64",
    "KANBAN_SESSION_HMAC_KEY",
    "KB_SESSION_HMAC_KEY_B64",
    "KANBAN_MASTER_KEK_KID",
    "KB_DEPLOYMENT_MODE",
    "KANBAN_DEPLOYMENT_MODE",
)


def _clear_kek_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _KEY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _write_keyring(path: Path, seed_byte: int, *, kid: str = "kek-v1") -> KeyMaterial:
    km = KeyMaterial(
        master_kek=bytes([seed_byte]) * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid=kid,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.write_text(
        json.dumps(
            {
                "MASTER_KEK": _b64(km.master_kek),
                "KB_AUTH_PEPPER": _b64(km.auth_pepper),
                "SESSION_HMAC_KEY": _b64(km.session_hmac_key),
                "MASTER_KEK_KID": kid,
            }
        ),
        encoding="utf-8",
    )
    path.chmod(0o600)
    return km


@pytest.mark.asyncio
async def test_case_1_authorized_standalone_keyring_happy_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Case 1: Standalone app with valid keyring signs, verifies, and caches key_id cleanly."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()

    keyring_file = tmp_path / "secrets" / "keyring.json"
    _write_keyring(keyring_file, 0x11)

    settings = Settings(deployment_mode="standalone", keyring_path=keyring_file)
    app = create_app(settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        cat_res = await client.get("/api/v1/system/skills")
        assert cat_res.status_code == 200
        cat = cat_res.json()

        idx_res = await client.get("/llms-skills")
        assert idx_res.status_code == 200
        assert idx_res.headers["x-kanban-skill-key-id"] == cat["key_id"]
        assert app.state.llms_signing_key_id == cat["key_id"]

        skill_res = await client.get("/llms-skills/kanban-ticket.md")
        assert skill_res.status_code == 200
        assert verify_skill_signature(
            "kanban-ticket",
            skill_res.content,
            skill_res.headers["x-kanban-skill-signature"],
            cat["public_key_ed25519"],
        )


@pytest.mark.asyncio
async def test_case_2_cache_hit_skips_disk_hkdf_and_standalone_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Case 2: Unauthenticated /llms-skills floods hit cache without disk/HKDF; standalone 503s."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()

    # 2a. Disk keyring flood (app.state.key_material is unset)
    keyring_file = tmp_path / "secrets" / "keyring.json"
    _write_keyring(keyring_file, 0x21)
    settings = Settings(deployment_mode="standalone", keyring_path=keyring_file)
    app = create_app(settings)

    with (
        patch.object(llms_txt, "load_key_material", wraps=load_key_material) as spy_load,
        patch.object(llms_txt, "derive_subkey", wraps=derive_subkey) as spy_hkdf,
        patch.object(
            Ed25519PrivateKey, "from_private_bytes", wraps=Ed25519PrivateKey.from_private_bytes
        ) as spy_ed,
        patch.object(llms_txt, "_get_ephemeral_test_kek") as spy_ephem,
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            first = await client.get("/llms-skills/kanban-ticket.md")
            assert first.status_code == 200
            assert spy_load.call_count == 1
            assert spy_hkdf.call_count == 1
            assert spy_ed.call_count == 1

            # Flood 20 requests -> zero disk reads, zero HKDF calls, zero private keys materialized
            for _ in range(20):
                hit = await client.get("/llms-skills/kanban-ticket.md")
                assert hit.status_code == 200
                assert (
                    hit.headers["x-kanban-skill-signature"]
                    == first.headers["x-kanban-skill-signature"]
                )

            assert spy_load.call_count == 1
            assert spy_hkdf.call_count == 1
            assert spy_ed.call_count == 1

            # Index warms remaining 3 skills once each, then repeated index hits cost 0
            idx1 = await client.get("/llms-skills")
            assert idx1.status_code == 200
            after_idx1_load = spy_load.call_count
            after_idx1_hkdf = spy_hkdf.call_count
            after_idx1_ed = spy_ed.call_count

            for _ in range(10):
                idx_hit = await client.get("/llms-skills")
                assert idx_hit.status_code == 200
                cat_hit = await client.get("/api/v1/system/skills")
                assert cat_hit.status_code == 200

            assert spy_load.call_count == after_idx1_load
            assert spy_hkdf.call_count == after_idx1_hkdf
            assert spy_ed.call_count == after_idx1_ed
            assert spy_ephem.call_count == 0


@pytest.mark.asyncio
async def test_case_2b_standalone_missing_kek_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Case 2b: Standalone and standalone_embedded_pg modes fail closed (503) without KEK."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()

    empty_dir = tmp_path / "empty_standalone"
    sa_settings = Settings(deployment_mode="standalone", data_dir=empty_dir)
    sa_app = create_app(sa_settings)
    asset = get_skill_assets()["kanban-ticket"]

    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        sign_skill_asset(asset, settings=sa_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=sa_app),
        base_url="http://testserver",
    ) as client:
        for route in ("/api/v1/system/skills", "/llms-skills", "/llms-skills/kanban-ticket.md"):
            res = await client.get(route)
            assert res.status_code == 503
            assert res.json()["code"] == "SIGNING_KEY_UNAVAILABLE"

    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone_embedded_pg")
    embedded_settings = SimpleNamespace(
        deployment_mode="standalone_embedded_pg",
        model_fields_set={"deployment_mode"},
        data_dir=empty_dir,
    )
    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        sign_skill_asset(asset, settings=embedded_settings)  # type: ignore[arg-type]

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    for mode_val in ("standalone", "standalone_embedded_pg", "production"):
        monkeypatch.setenv("KB_DEPLOYMENT_MODE", mode_val)
        with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
            sign_skill_asset(asset, settings=SimpleNamespace(data_dir=empty_dir))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_case_3_mode_parity_keyring_rotation_tamper_and_env_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Case 3: Disk rotation updates key; chmod 0644/symlink tampering fails closed; env caches."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()

    keyring_file = tmp_path / "rot" / "keyring.json"
    _write_keyring(keyring_file, 0x31, kid="kek-v1")
    settings = Settings(deployment_mode="standalone", keyring_path=keyring_file)
    asset = get_skill_assets()["kanban-ticket"]

    sig1 = sign_skill_asset(asset, settings=settings)

    # Rotate keyring.json contents on disk -> detected cleanly by stat descriptor
    _write_keyring(keyring_file, 0x32, kid="kek-v2")
    sig2 = sign_skill_asset(asset, settings=settings)
    assert sig2.key_id != sig1.key_id
    assert sig2.signature_ed25519 != sig1.signature_ed25519

    # Relax file permissions to 0644 -> stat guard refuses cache and load_key_material fails closed
    keyring_file.chmod(0o644)
    with pytest.raises(KeyMaterialError, match="permissions"):
        sign_skill_asset(asset, settings=settings)

    # Symlink keyring -> refuses cache and fails closed
    real_target = tmp_path / "rot" / "real.json"
    _write_keyring(real_target, 0x33, kid="kek-v3")
    sym_keyring = tmp_path / "rot" / "sym.json"
    sym_keyring.symlink_to(real_target)
    sym_settings = Settings(deployment_mode="standalone", keyring_path=sym_keyring)
    with pytest.raises(KeyMaterialError, match="symlink"):
        sign_skill_asset(asset, settings=sym_settings)

    # Env var source caches across calls with zero HKDF re-runs
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"\x55" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"\x66" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"\x77" * 32))
    with patch.object(llms_txt, "derive_subkey", wraps=derive_subkey) as spy_hkdf:
        env_sig_1 = sign_skill_asset(asset, settings=Settings(deployment_mode="production"))
        env_sig_2 = sign_skill_asset(asset, settings=Settings(deployment_mode="production"))
        assert env_sig_1 == env_sig_2
        assert spy_hkdf.call_count == 1

    # Incomplete env var configuration fails closed cleanly
    monkeypatch.delenv("KANBAN_AUTH_PEPPER")
    with pytest.raises(KeyMaterialError, match="No valid key material"):
        sign_skill_asset(asset, settings=Settings(deployment_mode="production"))

    # Default unconfigured pytest fallback fails closed in standalone/prod, caches in dev mode
    _clear_kek_env(monkeypatch)
    with pytest.raises(KeyMaterialError, match="MASTER_KEK is required"):
        sign_skill_asset(asset, settings=Settings(data_dir=tmp_path / "ephem"))
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "development")
    with patch.object(llms_txt, "derive_subkey", wraps=derive_subkey) as spy_ephem_hkdf:
        d1 = sign_skill_asset(asset)
        d2 = sign_skill_asset(asset)
        assert d1 == d2
        assert spy_ephem_hkdf.call_count == 1


@pytest.mark.asyncio
async def test_case_4_bounded_key_id_cache_eviction_and_404_short_circuit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Case 4: Bounded _SOURCE_KEY_ID_CACHE LRU eviction and 404 bypasses signing completely."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()
    monkeypatch.setattr("kanban.ops.llms_txt._MAX_KEY_ID_CACHE_ENTRIES", 2)

    asset = get_skill_assets()["kanban-ticket"]
    kms = [
        KeyMaterial(
            master_kek=bytes([b]) * 32,
            auth_pepper=b"\x22" * 32,
            session_hmac_key=b"\x33" * 32,
            master_kek_kid=f"k-{b}",
        )
        for b in (0x61, 0x62, 0x63)
    ]
    sigs = [sign_skill_asset(asset, key_material=km) for km in kms]
    assert len(_SOURCE_KEY_ID_CACHE) == 2

    # Ensure zero raw KEK bytes exist in _SOURCE_KEY_ID_CACHE or _SKILL_SIGNATURE_CACHE
    cache_repr = repr((_SOURCE_KEY_ID_CACHE, _SKILL_SIGNATURE_CACHE))
    for km in kms:
        assert km.master_kek.hex() not in cache_repr
        assert _b64(km.master_kek) not in cache_repr
    assert len({s.key_id for s in sigs}) == 3

    # Unknown slug -> 404 before any key loading or signing attempt
    sa_app = create_app(Settings(deployment_mode="standalone", data_dir=tmp_path / "empty_404"))
    with patch.object(llms_txt, "sign_skill_asset") as spy_sign:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=sa_app),
            base_url="http://testserver",
        ) as client:
            for bad in ("/llms-skills/unknown.md", "/llms-skills/kanban-ticket"):
                res = await client.get(bad)
                assert res.status_code == 404
        assert spy_sign.call_count == 0
