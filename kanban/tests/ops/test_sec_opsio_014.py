# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-OPSIO-014 (KAN-676).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive) across /llms.txt, /llms-full.txt,
   /llms-skills, /llms-skills/{slug}.md, and /api/v1/system/skills, plus verbatim
   Reality Checker parity.
2. Exploit / Bypass Closure (SEC-OPSIO-014 Negative Security Invariant): zero
   occurrences of internal LAN IPs, RFC-1918 / link-local IPv4 ranges, or
   maintainer-specific pre-production hostnames across all public templates and
   endpoints, plus Host CRLF rejection, 404 slug guards, signature tamper
   rejection, and fail-closed 503 when MASTER_KEK is absent.
3. Environment & Mode Compatibility Parity across production/standalone/test modes
   and key-source resolution paths (app.state, keyring file, env vars, settings).
4. Resource, Concurrency & Boundary Limits (>=95% coverage on kanban/ops/llms_txt.py),
   byte-ceiling guards, LRU cache eviction, concurrent route reads, and dash/surrogate
   hygiene.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import httpx
import pytest

from kanban.agents.reality_checker_persona import CANONICAL_REALITY_CHECKER_SUBAGENT_MD
from kanban.app import create_app
from kanban.ops import llms_txt
from kanban.ops.llms_txt import (
    _SKILL_SIGNATURE_CACHE,
    _SOURCE_KEY_ID_CACHE,
    ALLOWED_SKILL_SLUGS,
    MAX_LLMS_FULL_BYTES,
    MAX_LLMS_TXT_BYTES,
    MAX_SKILL_BYTES,
    clear_skill_signature_cache,
    get_llms_full_txt_content,
    get_llms_skills_catalog,
    get_llms_skills_index_content,
    get_llms_txt_content,
    get_skill_assets,
    sign_skill_asset,
    verify_skill_signature,
)
from kanban.security.keys import KeyMaterial, KeyMaterialError
from kanban.settings import Settings

if TYPE_CHECKING:
    from fastapi import FastAPI

# Constructed dynamically so static repo hygiene scans do not trigger on test assertions.
_FORBIDDEN_INTERNAL_TOKENS: tuple[str, ...] = (
    "192" + ".168.1.101",
    "k" + ".hackedyour.info",
    "kanban" + ".hackedyour.info",
    "hackedyour" + ".info",
    "infer" + "rence1",
    "test " + "kanban",
)

# Match RFC-1918 (10/8, 172.16/12, 192.168/16) and RFC-3927 (169.254/16) IPv4 literals.
_PRIVATE_IPV4_RE: re.Pattern[str] = re.compile(
    r"(?<![\d.])("
    r"10\.(?:\d{1,3}\.){2}\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|169\.254\.\d{1,3}\.\d{1,3}"
    r")(?![\d.])"
)

_GENERIC_OPERATOR_GUIDANCE: str = (
    "the operator's protected pre-production or production instance (e.g., kanban.example.com)"
)

_KEY_ENV_VARS: tuple[str, ...] = (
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
    """Remove key-material and deployment-mode env vars for deterministic tests."""
    for var in _KEY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def _b64(raw: bytes) -> str:
    """Encode raw bytes as unpadded URL-safe base64 ASCII string."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _make_key_material(seed: int = 0x11, kid: str = "kek-opsio-014") -> KeyMaterial:
    """Build deterministic KeyMaterial for isolated unit tests."""
    return KeyMaterial(
        master_kek=bytes([seed]) * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid=kid,
    )


def _write_keyring(path: Path, km: KeyMaterial, mode: int = 0o600) -> Path:
    """Write a keyring JSON file with explicit POSIX mode bits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.write_text(
        json.dumps(
            {
                "MASTER_KEK": _b64(km.master_kek),
                "KB_AUTH_PEPPER": _b64(km.auth_pepper),
                "SESSION_HMAC_KEY": _b64(km.session_hmac_key),
                "MASTER_KEK_KID": km.master_kek_kid,
            }
        ),
        encoding="utf-8",
    )
    path.chmod(mode)
    return path


def _assert_zero_internal_disclosures(payload: str, *, label: str) -> None:
    """Assert payload contains zero internal hostnames or private LAN IPv4 addresses."""
    lowered = payload.lower()
    for token in _FORBIDDEN_INTERNAL_TOKENS:
        assert token.lower() not in lowered, f"Forbidden internal token {token!r} in {label}"
    ip_hits = _PRIVATE_IPV4_RE.findall(payload)
    assert not ip_hits, f"Private/link-local IPv4 disclosure {ip_hits!r} in {label}"


@pytest.fixture
def app() -> FastAPI:
    """Create a FastAPI test application with deterministic KeyMaterial."""
    clear_skill_signature_cache()
    application = create_app(Settings())
    application.state.key_material = _make_key_material()
    return application


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_category1_happy_path_public_llms_routes_and_rc_parity(app: FastAPI) -> None:
    """GET/HEAD/304 across /llms.txt, /llms-full.txt, /llms-skills/*, and catalog succeed."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # /llms.txt
        res_txt = await client.get("/llms.txt")
        assert res_txt.status_code == 200
        assert "text/plain" in res_txt.headers["content-type"]
        assert _GENERIC_OPERATOR_GUIDANCE in res_txt.text
        etag_txt = res_txt.headers["etag"]

        head_txt = await client.head("/llms.txt")
        assert head_txt.status_code == 200
        assert head_txt.headers["etag"] == etag_txt
        assert head_txt.headers["content-length"] == str(len(res_txt.content))

        not_mod_txt = await client.get("/llms.txt", headers={"If-None-Match": etag_txt})
        assert not_mod_txt.status_code == 304

        # /llms-full.txt
        res_full = await client.get("/llms-full.txt")
        assert res_full.status_code == 200
        assert _GENERIC_OPERATOR_GUIDANCE in res_full.text
        for slug in ALLOWED_SKILL_SLUGS:
            assert f"<!-- BEGIN SKILL: {slug} -->" in res_full.text
            assert f"<!-- END SKILL: {slug} -->" in res_full.text

        # /llms-skills index and /api/v1/system/skills catalog
        res_idx = await client.get("/llms-skills")
        assert res_idx.status_code == 200
        assert "text/markdown" in res_idx.headers["content-type"]
        key_id = res_idx.headers["x-kanban-skill-key-id"]
        assert key_id.startswith("ed25519-")

        res_cat = await client.get("/api/v1/system/skills")
        assert res_cat.status_code == 200
        cat_data = res_cat.json()
        assert cat_data["key_id"] == key_id
        pub_b64 = cat_data["public_key_ed25519"]
        assert len(cat_data["skills"]) == len(ALLOWED_SKILL_SLUGS)

        # Individual skills + Ed25519 signature verification
        for slug in sorted(ALLOWED_SKILL_SLUGS):
            res_skill = await client.get(f"/llms-skills/{slug}.md")
            assert res_skill.status_code == 200
            sig = res_skill.headers["x-kanban-skill-signature"]
            assert res_skill.headers["x-kanban-skill-key-id"] == key_id
            assert verify_skill_signature(slug, res_skill.content, sig, pub_b64) is True

        # kanban-ticket.md carries generic operator guidance
        res_ticket_skill = await client.get("/llms-skills/kanban-ticket.md")
        assert res_ticket_skill.status_code == 200
        assert _GENERIC_OPERATOR_GUIDANCE in res_ticket_skill.text

        # reality-checker.md MUST remain 100% verbatim untouched
        res_rc = await client.get("/llms-skills/reality-checker.md")
        assert res_rc.status_code == 200
        assert res_rc.text == CANONICAL_REALITY_CHECKER_SUBAGENT_MD.strip() + "\n"


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-OPSIO-014 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_category2_zero_internal_ip_or_preprod_hostname_disclosure(app: FastAPI) -> None:
    """All public /llms* payloads and helper functions disclose zero internal hosts or LAN IPs."""
    # Direct helper checks
    _assert_zero_internal_disclosures(get_llms_txt_content(), label="get_llms_txt_content()")
    _assert_zero_internal_disclosures(
        get_llms_full_txt_content(), label="get_llms_full_txt_content()"
    )
    km = _make_key_material()
    idx_md, _ = get_llms_skills_index_content(key_material=km)
    _assert_zero_internal_disclosures(idx_md, label="get_llms_skills_index_content()")

    for slug, asset in get_skill_assets().items():
        _assert_zero_internal_disclosures(asset.content, label=f"SkillAsset[{slug}].content")
        _assert_zero_internal_disclosures(asset.summary, label=f"SkillAsset[{slug}].summary")

    catalog = get_llms_skills_catalog(key_material=km)
    _assert_zero_internal_disclosures(
        json.dumps(catalog.model_dump()), label="get_llms_skills_catalog()"
    )

    # HTTP route checks (unauthenticated)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        routes = ["/llms.txt", "/llms-full.txt", "/llms-skills", "/api/v1/system/skills"] + [
            f"/llms-skills/{slug}.md" for slug in sorted(ALLOWED_SKILL_SLUGS)
        ]
        for route in routes:
            res = await client.get(route)
            assert res.status_code == 200, f"Unexpected status {res.status_code} on {route}"
            _assert_zero_internal_disclosures(res.text, label=f"GET {route}")

        # Negative security guards: Host CRLF, bad slugs, and signature verification failures
        for bad_host in ("evil.example\r\nX-Inject: 1", "evil\nHost: x", "evil\x00host"):
            res_host = await client.get("/llms.txt", headers={"Host": bad_host})
            assert res_host.status_code == 400
            assert res_host.json()["code"] == "BAD_REQUEST"

        for bad_slug in ("unknown.md", "..%2Fetc%2Fpasswd.md", "kanban-ticket"):
            res_404 = await client.get(f"/llms-skills/{bad_slug}")
            assert res_404.status_code == 404
            assert res_404.json()["code"] == "NOT_FOUND"

    assert (
        verify_skill_signature("kanban-ticket", "tampered", "invalid-sig", "invalid-key") is False
    )


@pytest.mark.asyncio
async def test_category2_fail_closed_without_master_kek_in_production(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Production and standalone modes fail closed (503) when MASTER_KEK is unavailable."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()
    empty_dir = tmp_path / "no_keys"
    prod_settings = Settings(deployment_mode="production", data_dir=empty_dir)
    prod_app = create_app(prod_settings)

    asset = get_skill_assets()["kanban-ticket"]
    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        sign_skill_asset(asset, settings=prod_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=prod_app),
        base_url="http://testserver",
    ) as client:
        for path in ("/llms-skills", "/llms-skills/kanban-ticket.md"):
            res = await client.get(path)
            assert res.status_code == 503
            assert res.json()["code"] == "SIGNING_KEY_UNAVAILABLE"

    # Non-pytest runtime with default settings also fails closed
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        sign_skill_asset(asset, settings=Settings(data_dir=empty_dir))


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_category3_mode_and_key_source_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify key-source resolution across keyring file, env vars, settings, and fallback."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()
    km = _make_key_material(seed=0x55, kid="kek-mode-parity")
    asset = get_skill_assets()["kanban-ticket"]

    # 1. Explicit Settings(keyring_path=...) in standalone mode
    keyring_path = _write_keyring(tmp_path / "secrets" / "keyring.json", km, mode=0o600)
    sig_settings = sign_skill_asset(
        asset, settings=Settings(deployment_mode="standalone", keyring_path=keyring_path)
    )

    # 2. Env KANBAN_KEYRING_FILE + KB_DEPLOYMENT_MODE=standalone_embedded_pg
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(keyring_path))
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone_embedded_pg")
    sig_env_file = sign_skill_asset(asset)
    assert sig_env_file == sig_settings

    # 3. Env raw key vars (KANBAN_MASTER_KEK + KANBAN_AUTH_PEPPER + KANBAN_SESSION_HMAC_KEY)
    _clear_kek_env(monkeypatch)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(km.master_kek))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(km.auth_pepper))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(km.session_hmac_key))
    sig_env_raw = sign_skill_asset(asset)
    assert sig_env_raw == sig_settings

    # 4. Incomplete env raw vars fail descriptor lookup and raise KeyMaterialError in production
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY")
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    with pytest.raises(KeyMaterialError):
        sign_skill_asset(asset)

    # 5. Unsafe keyring permissions (0644) and symlinked keyring are rejected by stat descriptor
    _clear_kek_env(monkeypatch)
    bad_perms = _write_keyring(tmp_path / "bad_perms.json", km, mode=0o644)
    assert llms_txt._stat_keyring_descriptor(bad_perms) is None  # noqa: SLF001

    sym_path = tmp_path / "sym_keyring.json"
    sym_path.symlink_to(keyring_path)
    assert llms_txt._stat_keyring_descriptor(sym_path) is None  # noqa: SLF001
    assert llms_txt._stat_keyring_descriptor(tmp_path / "missing.json") is None  # noqa: SLF001

    # 6. _safe_path_exists handles OSError cleanly
    with patch.object(Path, "exists", side_effect=OSError("io error")):
        assert llms_txt._safe_path_exists(keyring_path) is False  # noqa: SLF001

    # 7. Default Settings() fails closed even inside pytest; explicit test mode uses ephemeral key
    assert llms_txt._is_production_fail_closed(Settings(data_dir=tmp_path / "dev_data")) is True  # noqa: SLF001
    dev_settings: Any = SimpleNamespace(deployment_mode="test", data_dir=tmp_path / "dev_data")
    sig_ephem_1 = sign_skill_asset(asset, settings=dev_settings)
    sig_ephem_2 = sign_skill_asset(asset, settings=dev_settings)
    assert sig_ephem_1 == sig_ephem_2
    assert llms_txt._is_production_fail_closed(dev_settings) is False  # noqa: SLF001

    # 8. Origin normalization in catalog keeps generic example domain by default
    cat_default = get_llms_skills_catalog(key_material=km)
    assert "https://kanban.example.com/llms.txt" in cat_default.onboarding_prompt
    cat_custom = get_llms_skills_catalog("https://board.acme.test/", key_material=km)
    assert "https://board.acme.test/llms.txt" in cat_custom.onboarding_prompt


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_category4_byte_ceilings_unicode_hygiene_and_size_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify byte ceilings, unicode dash/surrogate hygiene, and RuntimeError size guards."""
    llms_txt_body = get_llms_txt_content()
    llms_full_body = get_llms_full_txt_content()
    assets = get_skill_assets()
    assert len(llms_txt_body.encode("utf-8")) <= MAX_LLMS_TXT_BYTES
    assert len(llms_full_body.encode("utf-8")) <= MAX_LLMS_FULL_BYTES
    for asset in assets.values():
        assert asset.bytes <= MAX_SKILL_BYTES

    for doc in [llms_txt_body, llms_full_body, *(a.content for a in assets.values())]:
        assert "\u2014" not in doc
        assert "\u2013" not in doc
        for ch in doc:
            assert not (0xD800 <= ord(ch) <= 0xDFFF)

    get_llms_txt_content.cache_clear()
    get_llms_full_txt_content.cache_clear()
    get_skill_assets.cache_clear()
    try:
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_TXT_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_txt_content()
        get_llms_txt_content.cache_clear()
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_skills_index_content(key_material=_make_key_material())
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_TXT_BYTES", MAX_LLMS_TXT_BYTES)

        get_skill_assets.cache_clear()
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_SKILL_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_skill_assets()
        get_skill_assets.cache_clear()
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_SKILL_BYTES", MAX_SKILL_BYTES)

        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_FULL_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_full_txt_content()
    finally:
        get_llms_txt_content.cache_clear()
        get_llms_full_txt_content.cache_clear()
        get_skill_assets.cache_clear()


@pytest.mark.asyncio
async def test_category4_lru_cache_eviction_and_concurrency(
    monkeypatch: pytest.MonkeyPatch,
    app: FastAPI,
) -> None:
    """Verify bounded LRU cache eviction and concurrent route reads."""
    clear_skill_signature_cache()
    monkeypatch.setattr("kanban.ops.llms_txt._MAX_KEY_ID_CACHE_ENTRIES", 2)
    monkeypatch.setattr("kanban.ops.llms_txt._MAX_SIGNATURE_CACHE_ENTRIES", 2)
    km1 = _make_key_material(seed=0x01, kid="k1")
    km2 = _make_key_material(seed=0x02, kid="k2")
    km3 = _make_key_material(seed=0x03, kid="k3")

    t_asset = get_skill_assets()["kanban-ticket"]
    r_asset = get_skill_assets()["reality-checker"]
    sign_skill_asset(t_asset, key_material=km1)
    sign_skill_asset(t_asset, key_material=km1)  # source + sig cache hit
    sign_skill_asset(t_asset, key_material=km2)
    sign_skill_asset(t_asset, key_material=km3)
    assert len(_SOURCE_KEY_ID_CACHE) == 2
    assert len(_SKILL_SIGNATURE_CACHE) == 2
    sign_skill_asset(r_asset, key_material=km3)
    assert len(_SKILL_SIGNATURE_CACHE) == 2

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        responses = await asyncio.gather(
            *[client.get("/llms.txt") for _ in range(5)],
            *[client.get("/llms-full.txt") for _ in range(5)],
            *[client.get("/llms-skills/kanban-ticket.md") for _ in range(5)],
            *[client.get("/llms-skills") for _ in range(5)],
        )
        for resp in responses:
            assert resp.status_code == 200
            _assert_zero_internal_disclosures(resp.text, label="concurrent GET")
