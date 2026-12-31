# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security hardening and branch-coverage tests for llms.txt, setup stages, and skills (KAN-980)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Final

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from starlette.requests import Request

from kanban.agents.reality_checker_persona import CANONICAL_REALITY_CHECKER_SUBAGENT_MD
from kanban.api.problems import ProblemException
from kanban.ops import llms_txt
from kanban.ops.llms_txt import (
    _LLMS_SETUP_STAGES,
    ALLOWED_ONBOARDING_LEVELS,
    ALLOWED_SETUP_STAGE_SLUGS,
    ALLOWED_SKILL_SLUGS,
    MAX_LEVEL_1_LLMS_TXT_BYTES,
    MAX_LLMS_FULL_BYTES,
    MAX_LLMS_SETUP_BYTES,
    MAX_LLMS_SETUP_STAGE_BYTES,
    MAX_LLMS_TXT_BYTES,
    MAX_SKILL_BYTES,
    OnboardingCastConfig,
    _b64url_decode,
    _has_control_or_surrogate,
    _is_valid_stat_uid,
    _resolve_env_kek_descriptor,
    _resolve_signing_root_kek,
    _resolve_source_descriptor,
    _safe_path_exists,
    _stat_keyring_descriptor,
    _stat_secret_file_descriptor,
    _validate_and_canonicalize_catalog_origin,
    build_cast_query_string,
    clear_skill_signature_cache,
    get_llms_full_txt_content,
    get_llms_setup_stage_content,
    get_llms_setup_txt_content,
    get_llms_skills_catalog,
    get_llms_skills_index_content,
    get_llms_txt_content,
    get_skill_assets,
    mount_llms_routes,
    parse_onboarding_cast_config,
    resolve_skill_signing_public_metadata,
    resolve_validated_llms_origin,
    sign_skill_asset,
    verify_skill_signature,
)
from kanban.security.keys import KeyMaterial, KeyMaterialError
from kanban.settings import Settings

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
SACRED_RC_SUBAGENT_SHA256: Final[str] = (
    "49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92"
)
SACRED_RC_PERSONA_PY_SHA256: Final[str] = (
    "372137e9669ba713aa66854b37d38fdb3993c9f1adc07e45cb60e15b7c19f82f"
)


def _make_request(
    *,
    path: str = "/llms.txt",
    query: str = "",
    headers: list[tuple[bytes, bytes]] | None = None,
    client_host: str = "127.0.0.1",
    method: str = "GET",
) -> Request:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query.encode("utf-8"),
        "headers": headers if headers is not None else [(b"host", b"localhost:8080")],
        "client": (client_host, 12345),
        "server": ("localhost", 8080),
    }
    return Request(scope)


def _clear_kek_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KANBAN_MASTER_KEK_FILE",
        "KANBAN_AUTH_PEPPER_FILE",
        "KANBAN_SESSION_HMAC_KEY_FILE",
        "KANBAN_MASTER_KEK_KID",
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
        "KB_PUBLIC_ORIGIN",
        "KANBAN_PUBLIC_ORIGIN",
    ):
        monkeypatch.delenv(key, raising=False)


def _make_km(seed: int = 0x5A) -> KeyMaterial:
    return KeyMaterial(
        master_kek=bytes([seed]) * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid="kek-kan980",
    )


def _make_app(*, with_km: bool = True, settings: Settings | None = None) -> FastAPI:
    app = FastAPI()
    if settings is not None:
        app.state.settings = settings
    if with_km:
        app.state.key_material = _make_km()
    mount_llms_routes(app)
    return app


def test_sacred_reality_checker_files_unchanged_sha256() -> None:
    """SACRED GUARDRAIL: Verify reality-checker files remain byte-identical."""
    rc_agent = REPO_ROOT / ".agents" / "agents" / "reality-checker.md"
    rc_ref = (
        REPO_ROOT
        / ".agents"
        / "skills"
        / "kanban-agent-manager"
        / "references"
        / "reality-checker.md"
    )
    rc_py = REPO_ROOT / "kanban" / "agents" / "reality_checker_persona.py"

    assert hashlib.sha256(rc_agent.read_bytes()).hexdigest() == SACRED_RC_SUBAGENT_SHA256
    assert hashlib.sha256(rc_ref.read_bytes()).hexdigest() == SACRED_RC_SUBAGENT_SHA256
    assert hashlib.sha256(rc_py.read_bytes()).hexdigest() == SACRED_RC_PERSONA_PY_SHA256
    assert get_skill_assets()["reality-checker"].content == CANONICAL_REALITY_CHECKER_SUBAGENT_MD


def test_kan980_upstream_trust_anchor_and_no_tofu_bypass() -> None:
    """Require pinned upstream Ed25519 or Cosign-verified manifest; forbid TOFU trust."""
    llms_txt_body = get_llms_txt_content()
    assert "pinned upstream key" in llms_txt_body
    assert "Cosign-verified" in llms_txt_body
    assert "TOFU" in llms_txt_body

    stage3 = get_llms_setup_stage_content("stage-3-skills")
    assert "X-Kanban-Skill-Signature" in stage3
    assert "pinned upstream Ed25519 key" in stage3
    assert "Cosign-verified `SHA256SUMS.txt`" in stage3
    assert "Never trust same-response `public_key_ed25519`" in stage3
    assert "[ ! -L AGENTS.md ]" in stage3
    assert "[ ! -L .agents ]" in stage3
    assert "[ ! -L .claude ]" in stage3
    assert "realpath -m AGENTS.md" in stage3
    assert "realpath -m .claude" in stage3
    assert "[ ! -e CLAUDE.md ] || [ -L CLAUDE.md ]" in stage3
    assert "[ ! -e .claude/skills ] || [ -L .claude/skills ]" in stage3

    # Also verify unused template entry stays hardened and synced
    s3_tmpl = _LLMS_SETUP_STAGES["stage-3-skills"]
    assert "Never trust same-response `public_key_ed25519`" in s3_tmpl
    assert "[ ! -L .agents ]" in s3_tmpl

    l1_stage3 = get_llms_setup_stage_content(
        "stage-3-skills", OnboardingCastConfig(level="level_1_manual")
    )
    assert "refuse symlinks and verify repo-root containment" in l1_stage3
    assert "Verify `AGENTS.md` is not a symlink" in l1_stage3

    index_md, _kid = get_llms_skills_index_content(key_material=_make_km())
    assert "NEVER blindly trust `public_key_ed25519`" in index_md
    assert "TOFU bypass" in index_md

    wf_md = get_skill_assets()["kanban-workflow-setup"].content
    assert "refuse unexpected symlinks and verify repo-root containment" in wf_md


def test_kan980_secrets_out_of_chat_safe_shell_and_hardened_image() -> None:
    """Enforce zero --json-out -, safe env/argv passing, Ollama confirmation, and pinned image."""
    llms_body = get_llms_txt_content()
    assert "--json-out -" not in llms_body
    assert "0600" in llms_body
    assert "never stdout/chat" in llms_body
    assert "user-confirmed Ollama" in llms_body

    setup_body = get_llms_setup_txt_content()
    assert "adamoutler/thumbs-up-kanban:latest" not in setup_body
    assert "ghcr.io/thumbsup-hq/thumbs-up-kanban@sha256:" in setup_body
    assert "cosign verify --key cosign.pub" in setup_body
    assert "--security-opt no-new-privileges:true" in setup_body
    assert "--cap-drop=ALL" in setup_body
    assert "--pids-limit 512" in setup_body
    assert "--memory 2g" in setup_body

    stage2 = get_llms_setup_stage_content("stage-2-admin")
    assert "--json-out -" not in stage2
    assert "0600" in stage2
    assert "/run/kanban/bootstrap.json" in stage2
    assert "umask 077" in stage2
    assert '--project-name "<NAME>"' not in stage2
    assert '--project-key "<KEY>"' not in stage2
    assert "docker exec -e KB_PROJECT_NAME -e KB_PROJECT_KEY -e KB_PRESET" in stage2
    assert "explicit user confirmation" in stage2
    assert "http://host.docker.internal:11434" in stage2
    assert "SSRF policy" in stage2
    assert "kanban-ctl auth revoke-bootstrap" in stage2

    stage4 = get_llms_setup_stage_content("stage-4-handoff")
    assert "project=<KEY>" not in stage4.split("```")[1]
    assert 'os.environ["KB_PROJECT_KEY"]' in stage4
    assert 're.fullmatch(r"[A-Z][A-Z0-9]{1,9}", key)' in stage4
    assert "urllib.parse.urlencode" in stage4
    assert "NEVER read or paste `temp_password` into chat" in stage4
    assert "/run/kanban/bootstrap.json" in stage4


def test_kan980_byte_budgets_and_root_file_sync() -> None:
    """Assert strict byte budgets across all levels/overrides and root file parity."""
    assert (REPO_ROOT / "llms.txt").read_text(encoding="utf-8") == get_llms_txt_content()
    assert (REPO_ROOT / "llms-setup.txt").read_text(
        encoding="utf-8"
    ) == get_llms_setup_txt_content()

    worst_all = OnboardingCastConfig(
        level="level_3_plan_exec",
        install_ticket_skill=True,
        install_manager_skill=True,
        planning_subagents="multi",
        enable_closing_gates=True,
        execution_topology="single_thread",
        persistence_scope="global_allowed",
    )
    worst_empty = OnboardingCastConfig(
        level="level_4_factory",
        install_ticket_skill=False,
        install_manager_skill=False,
        planning_subagents="none",
        enable_closing_gates=False,
        execution_topology="single_thread",
        persistence_scope="global_allowed",
    )
    for cfg in (
        *(OnboardingCastConfig(level=lvl) for lvl in ALLOWED_ONBOARDING_LEVELS),
        worst_all,
        worst_empty,
    ):
        txt = get_llms_txt_content(cfg)
        assert len(txt.encode("utf-8")) <= MAX_LLMS_TXT_BYTES
        if cfg.level == "level_1_manual":
            assert len(txt.encode("utf-8")) <= MAX_LEVEL_1_LLMS_TXT_BYTES
        setup = get_llms_setup_txt_content(cfg)
        assert len(setup.encode("utf-8")) <= MAX_LLMS_SETUP_BYTES
        for stage in ALLOWED_SETUP_STAGE_SLUGS:
            stage_txt = get_llms_setup_stage_content(stage, cfg)
            assert len(stage_txt.encode("utf-8")) <= MAX_LLMS_SETUP_STAGE_BYTES
        full = get_llms_full_txt_content(cfg)
        assert len(full.encode("utf-8")) <= MAX_LLMS_FULL_BYTES
        for asset in get_skill_assets(cfg).values():
            assert asset.bytes <= MAX_SKILL_BYTES
            assert asset.estimated_tokens >= 1


def test_kan980_project_skills_hardening() -> None:
    """Verify kanban-admin STOR-03/approval/allowlist/downgrade and kanban-agent-manager codex."""
    admin_md = (REPO_ROOT / ".agents" / "skills" / "kanban-admin" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "bare-git mirror path under `STOR-03`" in admin_md
    assert "bare-git mirror path under `STOR-02`" not in admin_md
    assert "explicit per-mutation user approval" in admin_md
    assert "strict host allowlist" in admin_md
    assert "HTTPS-to-HTTP downgrade" in admin_md
    assert "ai_provider_configs.base_url" in admin_md

    mgr_md = (REPO_ROOT / ".agents" / "skills" / "kanban-agent-manager" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "codex exec -s read-only -" in mgr_md


def test_casting_query_parsing_and_all_level_builders() -> None:
    """Exercise parse_onboarding_cast_config, build_cast_query_string, and all builder branches."""
    assert build_cast_query_string(None) == ""
    assert build_cast_query_string(OnboardingCastConfig()) == ""
    assert (
        build_cast_query_string(
            OnboardingCastConfig(level="level_1_manual", install_ticket_skill=True)
        )
        == "?level=level_1_manual&install_ticket_skill=true"
    )

    assert parse_onboarding_cast_config(_make_request()).level == "level_4_factory"
    cfg = parse_onboarding_cast_config(
        _make_request(
            query="level=level_2_exec&install_ticket_skill=true&enable_closing_gates=false"
            "&planning_subagents=single&execution_topology=teamwork&persistence_scope=global_allowed"
        )
    )
    assert cfg.level == "level_2_exec"
    assert cfg.install_ticket_skill is True

    # Invalid cases
    for bad_q in (
        "bad%00key=1",
        "unknown=1",
        "level=level_1_manual&level=level_2_exec",
        "install_ticket_skill=%20true",
        "install_ticket_skill=yes",
        "level=nope",
    ):
        with pytest.raises(ProblemException) as exc:
            parse_onboarding_cast_config(_make_request(query=bad_q))
        assert exc.value.status == 400

    assert _has_control_or_surrogate("\ud800") is True
    assert _has_control_or_surrogate("ok") is False

    # Model validator handles non-mapping and unknown level gracefully
    assert OnboardingCastConfig._apply_level_defaults("not-a-dict") == "not-a-dict"  # type: ignore[operator]  # noqa: SLF001
    assert OnboardingCastConfig._apply_level_defaults({"level": "bogus"}) == {"level": "bogus"}  # type: ignore[operator]  # noqa: SLF001

    # Force Pydantic ValidationError path inside parse_onboarding_cast_config
    with (
        pytest.MonkeyPatch.context() as mp,
    ):
        mp.setattr(llms_txt, "_validate_enum_query_value", lambda _k, _v: "invalid_level")
        with pytest.raises(ProblemException) as exc:
            parse_onboarding_cast_config(_make_request(query="level=level_1_manual"))
        assert exc.value.status == 400

    # Cover remaining conditional branches in level 1/2/3/4 builders
    configs = [
        OnboardingCastConfig(level="level_1_manual", install_ticket_skill=True),
        OnboardingCastConfig(
            level="level_2_exec", planning_subagents="multi", enable_closing_gates=True
        ),
        OnboardingCastConfig(
            level="level_3_plan_exec", planning_subagents="none", enable_closing_gates=False
        ),
        OnboardingCastConfig(
            level="level_3_plan_exec", planning_subagents="single", enable_closing_gates=True
        ),
        OnboardingCastConfig(
            level="level_3_plan_exec", planning_subagents="multi", enable_closing_gates=True
        ),
        OnboardingCastConfig(
            level="level_4_factory", planning_subagents="none", enable_closing_gates=False
        ),
        OnboardingCastConfig(
            level="level_4_factory", planning_subagents="single", enable_closing_gates=True
        ),
        OnboardingCastConfig(
            level="level_4_factory",
            planning_subagents="multi",
            execution_topology="teamwork",
            persistence_scope="global_allowed",
            enable_closing_gates=False,
        ),
        OnboardingCastConfig(
            level="level_4_factory",
            install_ticket_skill=False,
            install_manager_skill=False,
            enable_closing_gates=False,
        ),
    ]
    for c in configs:
        get_llms_txt_content(c)
        get_skill_assets(c)
        get_llms_setup_stage_content("stage-3-skills", c)
        get_llms_skills_index_content(key_material=_make_km(), cast_config=c)
        get_llms_skills_catalog(key_material=_make_km(), cast_config=c)

    with pytest.raises(KeyError, match="Unknown setup stage slug"):
        get_llms_setup_stage_content("bad-stage")


def test_signing_base64_keyring_secret_files_and_cache(  # noqa: PLR0915
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cover Ed25519 signing, base64url rejection, secret *_FILE descriptors, and LRU caches."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()

    for bad_b64 in ("", "ab cd", "a\nb", "ab===", "a=b", "a"):
        with pytest.raises(ValueError, match="Invalid base64url"):
            _b64url_decode(bad_b64)

    km = _make_km()
    asset = get_skill_assets()["kanban-ticket"]
    sig = sign_skill_asset(asset, key_material=km)
    assert verify_skill_signature(
        "kanban-ticket", asset.content, sig.signature_ed25519, sig.public_key_ed25519
    )
    assert not verify_skill_signature(
        "kanban-ticket", "tampered", sig.signature_ed25519, sig.public_key_ed25519
    )
    assert not verify_skill_signature("kanban-ticket", asset.content, "!!!", sig.public_key_ed25519)
    # Wrong key length check
    other_pub = (
        base64.urlsafe_b64encode(
            Ed25519PrivateKey.generate()
            .public_key()
            .public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
        )
        .decode("ascii")
        .rstrip("=")
    )
    assert not verify_skill_signature(
        "kanban-ticket", asset.content, sig.signature_ed25519, other_pub
    )

    # Public metadata warm hit + LRU eviction
    kid, pub = resolve_skill_signing_public_metadata(key_material=km)
    assert resolve_skill_signing_public_metadata(key_material=km) == (kid, pub)
    assert sign_skill_asset(asset, key_material=km) == sig
    monkeypatch.setattr(llms_txt, "_MAX_KEY_ID_CACHE_ENTRIES", 1)
    monkeypatch.setattr(llms_txt, "_MAX_SIGNATURE_CACHE_ENTRIES", 1)
    resolve_skill_signing_public_metadata(key_material=_make_km(0x5B))
    sign_skill_asset(get_skill_assets()["reality-checker"], key_material=_make_km(0x5B))

    # _safe_path_exists OSError branch
    class _BrokenPath(Path):
        def exists(self, *, follow_symlinks: bool = True) -> bool:
            _ = follow_symlinks
            msg = "boom"
            raise OSError(msg)

    assert _safe_path_exists(_BrokenPath("/tmp/x")) is False

    # _is_valid_stat_uid branches
    st_self = SimpleNamespace(st_uid=os.geteuid())
    assert _is_valid_stat_uid(st_self) is True  # type: ignore[arg-type]
    with monkeypatch.context() as mp:
        mp.setattr(os, "geteuid", lambda: 0)
        assert _is_valid_stat_uid(SimpleNamespace(st_uid=0)) is True  # type: ignore[arg-type]
        assert _is_valid_stat_uid(SimpleNamespace(st_uid=999)) is False  # type: ignore[arg-type]

    # Keyring and secret-file descriptor guards
    assert _stat_keyring_descriptor(tmp_path / "missing") is None
    assert _stat_keyring_descriptor(tmp_path) is None
    kr = tmp_path / "kr.json"
    kr.write_text(
        json.dumps(
            {
                "MASTER_KEK": base64.urlsafe_b64encode(b"\x11" * 32).decode().rstrip("="),
                "KB_AUTH_PEPPER": base64.urlsafe_b64encode(b"\x22" * 32).decode().rstrip("="),
                "SESSION_HMAC_KEY": base64.urlsafe_b64encode(b"\x33" * 32).decode().rstrip("="),
            }
        ),
        encoding="utf-8",
    )
    kr.chmod(0o644)
    assert _stat_keyring_descriptor(kr) is None
    kr.chmod(0o600)
    assert _stat_keyring_descriptor(kr) is not None
    kr_link = tmp_path / "kr-link.json"
    kr_link.symlink_to(kr)
    assert _stat_keyring_descriptor(kr_link) is None

    assert _stat_secret_file_descriptor(tmp_path / "missing") is None
    assert _stat_secret_file_descriptor(tmp_path) is None
    sf = tmp_path / "master_kek"
    sf.write_bytes(b"a" * 32)
    sf.chmod(0o666)
    assert _stat_secret_file_descriptor(sf) is None
    sf.chmod(0o600)
    assert _stat_secret_file_descriptor(sf) is not None
    assert stat.S_ISREG(sf.stat().st_mode)

    # Cover sign_skill_asset internal cache hit when _resolve_source_descriptor returns None
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(llms_txt, "_resolve_source_descriptor", lambda **_kw: None)
        assert sign_skill_asset(asset, key_material=km) == sign_skill_asset(asset, key_material=km)
        # Also cover _cache_public_key_meta_locked with source_desc=None
        llms_txt._cache_public_key_meta_locked(None, kid, pub)  # noqa: SLF001
        # Cover win32 early return in _is_valid_stat_uid
        mp.setattr(sys, "platform", "win32")
        assert _is_valid_stat_uid(SimpleNamespace(st_uid=12345)) is True  # type: ignore[arg-type]

    # Env keyring / env KEK / *_FILE descriptor + ephemeral dev fallback
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(kr))
    assert _resolve_env_kek_descriptor() is not None
    assert _resolve_signing_root_kek() == b"\x11" * 32
    monkeypatch.delenv("KANBAN_KEYRING_FILE")

    b64 = base64.urlsafe_b64encode(b"\x44" * 32).decode().rstrip("=")
    monkeypatch.setenv("KANBAN_MASTER_KEK", b64)
    assert _resolve_env_kek_descriptor() is None  # missing pepper/session
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", b64)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", b64)
    assert _resolve_env_kek_descriptor() is not None
    monkeypatch.delenv("KANBAN_MASTER_KEK")
    monkeypatch.delenv("KANBAN_AUTH_PEPPER")
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY")

    # *_FILE pointers
    p2 = tmp_path / "auth_pepper"
    p3 = tmp_path / "session_hmac_key"
    p2.write_bytes(b"b" * 32)
    p3.write_bytes(b"c" * 32)
    p2.chmod(0o600)
    p3.chmod(0o600)
    monkeypatch.setenv("KANBAN_MASTER_KEK_FILE", str(sf))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER_FILE", str(p2))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY_FILE", str(tmp_path / "bad_missing"))
    assert _resolve_env_kek_descriptor() is None
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY_FILE", str(p3))
    assert _resolve_env_kek_descriptor() is not None
    assert _resolve_source_descriptor() is not None
    monkeypatch.delenv("KANBAN_MASTER_KEK_FILE")
    monkeypatch.delenv("KANBAN_AUTH_PEPPER_FILE")
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY_FILE")

    # Non-production ephemeral fallback vs production fail-closed
    prod_settings = Settings(deployment_mode="production", data_dir=tmp_path / "empty")
    assert _resolve_source_descriptor(settings=prod_settings) is None
    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        _resolve_signing_root_kek(settings=prod_settings)

    dev_settings = SimpleNamespace(deployment_mode="development", keyring_path=tmp_path / "nokey")
    assert _resolve_source_descriptor(settings=dev_settings) is not None  # type: ignore[arg-type]
    assert len(_resolve_signing_root_kek(settings=dev_settings)) == 32  # type: ignore[arg-type]
    explicit_kr = Settings(deployment_mode="production", keyring_path=kr)
    assert _resolve_signing_root_kek(settings=explicit_kr) == b"\x11" * 32
    monkeypatch.setattr(llms_txt, "_is_production_fail_closed", lambda _s: False)
    assert _resolve_source_descriptor(settings=Settings(data_dir=tmp_path / "no_kr")) is not None
    assert len(_resolve_signing_root_kek(settings=Settings(data_dir=tmp_path / "no_kr"))) == 32


def test_origin_resolution_and_host_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover Host, X-Forwarded-Host, Settings/env origins, and allowlist rejection."""
    _clear_kek_env(monkeypatch)
    # Invalid catalog origin
    with pytest.raises(ProblemException):
        _validate_and_canonicalize_catalog_origin("not a url")

    env_settings = SimpleNamespace(
        public_origin="",
        public_base_url="https://kanban.example.org",
        extra_public_origins=("https://extra.example.org", "bad://"),
        deployment_mode="standalone",
    )
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://app.example.org")
    assert (
        _validate_and_canonicalize_catalog_origin(
            "https://app.example.org",
            settings=env_settings,  # type: ignore[arg-type]
        )
        == "https://app.example.org"
    )
    with pytest.raises(ProblemException):
        _validate_and_canonicalize_catalog_origin(
            "https://evil.example.org",
            settings=env_settings,  # type: ignore[arg-type]
        )
    assert (
        resolve_validated_llms_origin(
            _make_request(headers=[(b"host", b"app.example.org")]),
            settings=env_settings,  # type: ignore[arg-type]
        )
        == "https://app.example.org"
    )
    assert (
        resolve_validated_llms_origin(
            _make_request(headers=[(b"host", b"testserver")]),
            settings=env_settings,  # type: ignore[arg-type]
        )
        == "https://app.example.org"
    )
    assert (
        resolve_validated_llms_origin(
            _make_request(headers=[]),
            settings=env_settings,  # type: ignore[arg-type]
        )
        == "https://app.example.org"
    )
    with pytest.raises(ProblemException):
        resolve_validated_llms_origin(
            _make_request(headers=[(b"host", b"evil.example.org")]),
            settings=env_settings,  # type: ignore[arg-type]
        )

    # Duplicate, blank, malformed Host headers
    for hdrs in (
        [(b"host", b"a.local"), (b"host", b"b.local")],
        [(b"host", b"   ")],
        [(b"host", b"bad host!")],
    ):
        with pytest.raises(ProblemException):
            resolve_validated_llms_origin(_make_request(headers=hdrs))

    # Trusted proxy X-Forwarded-Host path + untrusted Host without allowlist
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setattr(llms_txt, "is_trusted_proxy_peer", lambda _r: True)
    with pytest.raises(ProblemException):
        resolve_validated_llms_origin(
            _make_request(
                headers=[(b"host", b"localhost"), (b"x-forwarded-host", b"evil.example.org")]
            )
        )
    with pytest.raises(ProblemException):
        resolve_validated_llms_origin(
            _make_request(headers=[(b"host", b"localhost"), (b"x-forwarded-host", b"bad\x01host")])
        )
    with pytest.raises(ProblemException):
        resolve_validated_llms_origin(
            _make_request(headers=[(b"host", b"localhost"), (b"x-forwarded-host", b"bad host!")])
        )
    assert resolve_validated_llms_origin(_make_request(headers=[])) == "https://kanban.example.com"
    assert (
        resolve_validated_llms_origin(
            _make_request(headers=[(b"host", b"localhost:8080")]),
            settings=SimpleNamespace(deployment_mode="standalone"),  # type: ignore[arg-type]
        )
        == "http://localhost:8080"
    )
    # Concrete Settings branch in _collect_settings_origin_candidates + non-default catalog prompt
    concrete = Settings(public_origin="https://concrete.example.org")
    assert (
        _validate_and_canonicalize_catalog_origin(None, settings=concrete)
        == "https://concrete.example.org"
    )
    assert (
        resolve_validated_llms_origin(
            _make_request(headers=[(b"host", b"concrete.example.org")]), settings=concrete
        )
        == "https://concrete.example.org"
    )
    cat_l1 = get_llms_skills_catalog(
        key_material=_make_km(), cast_config=OnboardingCastConfig(level="level_1_manual")
    )
    assert cat_l1.skills == []
    assert "No-Skills" in get_llms_txt_content(
        OnboardingCastConfig(
            level="level_1_manual", install_ticket_skill=False, install_manager_skill=False
        )
    )
    # Default-level 100% no-skills branch in _render_skills_catalog_section
    assert "0` skills" in llms_txt._render_skills_catalog_section(  # noqa: SLF001
        OnboardingCastConfig(level="level_1_manual"),
        "",
    )


def test_byte_limit_guards_and_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover RuntimeError byte limits for /llms.txt, level 1, setup, stage, skills, and index."""
    caches = (
        get_llms_txt_content.cache_clear,
        get_llms_full_txt_content.cache_clear,
        get_llms_setup_txt_content.cache_clear,
        get_llms_setup_stage_content.cache_clear,
        get_skill_assets.cache_clear,
    )
    for c in caches:
        c()
    try:
        monkeypatch.setattr(llms_txt, "MAX_LLMS_TXT_BYTES", 10)
        with pytest.raises(RuntimeError, match=r"/llms\.txt exceeds"):
            get_llms_txt_content()
        with pytest.raises(RuntimeError, match=r"/llms-skills index exceeds"):
            get_llms_skills_index_content(key_material=_make_km())
        get_llms_txt_content.cache_clear()
        monkeypatch.setattr(llms_txt, "MAX_LLMS_TXT_BYTES", MAX_LLMS_TXT_BYTES)

        monkeypatch.setattr(llms_txt, "MAX_LEVEL_1_LLMS_TXT_BYTES", 10)
        with pytest.raises(RuntimeError, match="level_1_manual"):
            get_llms_txt_content(OnboardingCastConfig(level="level_1_manual"))
        get_llms_txt_content.cache_clear()

        monkeypatch.setattr(llms_txt, "MAX_LLMS_FULL_BYTES", 10)
        with pytest.raises(RuntimeError, match=r"/llms-full\.txt exceeds"):
            get_llms_full_txt_content()

        monkeypatch.setattr(llms_txt, "MAX_LLMS_SETUP_BYTES", 10)
        with pytest.raises(RuntimeError, match=r"/llms-setup\.txt exceeds"):
            get_llms_setup_txt_content()

        monkeypatch.setattr(llms_txt, "MAX_LLMS_SETUP_STAGE_BYTES", 10)
        with pytest.raises(RuntimeError, match=r"stage-2-admin\.txt exceeds"):
            get_llms_setup_stage_content("stage-2-admin")

        monkeypatch.setattr(llms_txt, "MAX_SKILL_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_skill_assets()
    finally:
        for c in caches:
            c()


@pytest.mark.asyncio
async def test_http_routes_get_head_304_404_and_503(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Exercise all mounted HTTP routes including 304, HEAD, 404, and fail-closed 503."""
    _clear_kek_env(monkeypatch)
    app = _make_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost:8080",
    ) as client:
        for path in (
            "/llms.txt",
            "/llms-full.txt",
            "/llms-setup.txt",
            "/llms-setup/stage-2-admin.txt",
            "/llms-setup/stage-3-skills.txt",
            "/llms-setup/stage-4-handoff.txt",
            "/llms-skills",
            *(f"/llms-skills/{slug}.md" for slug in sorted(ALLOWED_SKILL_SLUGS)),
        ):
            r = await client.get(path)
            assert r.status_code == 200
            etag = r.headers["etag"]
            assert (await client.head(path)).status_code == 200
            assert (await client.get(path, headers={"If-None-Match": etag})).status_code == 304

        for bad in (
            "/llms-setup/nope.txt",
            "/llms-setup/stage-2-admin",
            "/llms-skills/nope.md",
            "/llms-skills/kanban-ticket",
            "/llms-skills/kanban-ticket.md?level=level_1_manual",
        ):
            with pytest.raises(ProblemException) as exc:
                await client.get(bad)
            assert exc.value.status == 404

    # Also cover app.state missing _extract_app_signing_context branch
    no_state_req = SimpleNamespace(app=SimpleNamespace())
    assert llms_txt._extract_app_signing_context(no_state_req) == (None, None)  # type: ignore[arg-type]  # noqa: SLF001
    # Also cover /llms-skills when app.state is replaced with SimpleNamespace lacking attribute
    bare_cfg_app = FastAPI()
    mount_llms_routes(bare_cfg_app)
    bare_cfg_app.state = SimpleNamespace()  # type: ignore[assignment]
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "development")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=bare_cfg_app),
        base_url="http://localhost:8080",
    ) as bare_client:
        assert (await bare_client.get("/llms-skills")).status_code == 200
        assert (await bare_client.get("/llms-skills/kanban-ticket.md")).status_code == 200

    prod_app = _make_app(
        with_km=False,
        settings=Settings(deployment_mode="production", data_dir=tmp_path / "empty_prod"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=prod_app),
        base_url="http://localhost:8080",
    ) as client:
        for path in ("/llms-skills", "/llms-skills/kanban-ticket.md"):
            with pytest.raises(ProblemException) as exc:
                await client.get(path)
            assert exc.value.status == 503
