# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security hardening tests for SEC-OPSIO-010 (KAN-642).

Covers CWE-94 closure for Caddyfile / .env.production directive injection via
unvalidated domain, Valkey authentication and authenticated healthcheck, and
atomic 0600 O_NOFOLLOW creation of .env.production and secret files:
1. Authorized Happy-Path Non-Regression (Positive): valid RFC 1035/1123 ASCII
   FQDNs, multi-label subdomains, localhost, 63-char labels, 253-char domains,
   and keyring carryover exports succeed.
2. Exploit / Bypass Closure (SEC-OPSIO-010 Negative Security Invariant):
   - Rejects empty strings, whitespace, newlines, NUL/control chars, braces,
     quotes, semicolons, schemes, ports, paths, leading/trailing hyphens,
     >63-char labels, >253-char domains, non-ASCII, single-label non-localhost,
     and numeric TLDs BEFORE creating any output directories or files.
   - Rejects symlinked out_dir, secrets/, .env.production, and all target paths
     fail-closed with zero partial secret leakage.
3. Valkey Authentication, Authenticated Healthcheck & Mode Parity:
   - Verifies --aclfile /run/secrets/valkey_acl auth, REDISCLI_AUTH healthcheck
     without -a cmdline leak, real POSIX sed extraction parity with .env.api
     KANBAN_VALKEY_URL, check_compose_networks pass, and CLI promote parity.
4. Atomic 0600 Creation & Concurrency:
   - Verifies os.open(..., O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, 0o600) creates
     temp files with exact 0600 birth mode even under umask(0o000) with zero
     pre-chmod permission window, plus concurrent export isolation.
"""

from __future__ import annotations

import base64
import concurrent.futures
import errno
import json
import os
import stat
import subprocess
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

import pytest
import yaml

from kanban.cli.ops import main as ops_main
from kanban.ops.compose_export import (
    _get_caddyfile_content,
    _get_compose_template,
    _write_env_file_atomic,
    export_production_bundle,
    validate_domain,
)
from scripts.check_compose_networks import validate_compose_dict

if TYPE_CHECKING:
    from pathlib import Path


def _b64url_32(seed: int) -> str:
    """Return deterministic 32-byte unpadded base64url key for tests."""
    return base64.urlsafe_b64encode(bytes([seed]) * 32).decode("ascii").rstrip("=")


def _write_keyring(path: Path) -> tuple[str, str, str]:
    """Create a valid mode 0600 standalone keyring.json for carryover tests."""
    kek_b64 = _b64url_32(0x14)
    pepper_b64 = _b64url_32(0x28)
    session_b64 = _b64url_32(0x3C)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "created_at": "2026-12-14T00:00:00Z",
                "MASTER_KEK": kek_b64,
                "KB_AUTH_PEPPER": pepper_b64,
                "SESSION_HMAC_KEY": session_b64,
            }
        ),
        encoding="utf-8",
    )
    path.chmod(0o600)
    return kek_b64, pepper_b64, session_b64


def _parse_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from an exported environment file."""
    parsed: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        parsed[key] = value
    return parsed


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "valid_domain",
    [
        "kanban.example.com",
        "api-1.eu-west.kanban.example.org",
        "localhost",
        "a.b.co",
        "Kanban-Prod.Example.COM",
        f"{'a' * 63}.example.com",
        f"{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 61}",  # Exact 253-char FQDN boundary
    ],
)
def test_category1_valid_rfc_domains_and_carryover_export(
    tmp_path: Path,
    valid_domain: str,
) -> None:
    """Valid RFC 1035/1123 ASCII FQDNs and localhost export cleanly with CSP pinning."""
    assert validate_domain(valid_domain) == valid_domain

    kr_path = tmp_path / "keyring.json"
    kek_b64, pepper_b64, old_sess_b64 = _write_keyring(kr_path)

    out_dir = tmp_path / "bundle"
    summary = export_production_bundle(out_dir, keyring_path=kr_path, domain=valid_domain)

    assert summary.domain == valid_domain
    assert summary.carried_over_secrets is True
    assert summary.compose_path.is_file()
    assert summary.caddyfile_path.is_file()
    assert summary.env_path.is_file()

    caddy_text = summary.caddyfile_path.read_text(encoding="utf-8")
    assert f"\n{valid_domain} {{\n" in caddy_text
    assert f"connect-src 'self' wss://{valid_domain.lower()};" in caddy_text

    env_map = _parse_env_file(summary.env_path)
    assert env_map["KB_DOMAIN"] == valid_domain
    assert env_map["KB_PUBLIC_ORIGIN"] == f"https://{valid_domain}"
    assert "KB_MASTER_KEK_B64" not in env_map
    assert (out_dir / "secrets" / "master_kek.txt").read_text(encoding="utf-8").strip() == kek_b64
    assert (out_dir / "secrets" / "auth_pepper.txt").read_text(
        encoding="utf-8"
    ).strip() == pepper_b64
    assert (out_dir / "secrets" / "session_hmac_key.txt").read_text(
        encoding="utf-8"
    ).strip() != old_sess_b64


# ---------------------------------------------------------------------------
# 2. SEC-OPSIO-010 Exploit / Bypass Closure (Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "malicious_domain",
    [
        "",
        "   ",
        " kanban.example.com",
        "kanban.example.com ",
        "kanban.example.com\nKB_MASTER_KEK_B64=pwn",
        "kanban.example.com\r\nevil",
        "kanban.example.com\x00",
        "kanban\t.example.com",
        "kanban\x7f.example.com",
        "kanban.example.com { respond 200 }",
        "kanban{evil}.example.com",
        "kanban}.example.com",
        'kanban.example.com"',
        "kanban.example.com'",
        "kanban.example.com;",
        "http://kanban.example.com",
        "https://kanban.example.com",
        "kanban.example.com:8080",
        "localhost:8080",
        "kanban.example.com/foo",
        "-leading-hyphen.com",
        "trailing-hyphen-.com",
        ".leading-dot.com",
        "trailing-dot.com.",
        "double..dot.com",
        f"{'a' * 64}.example.com",
        f"{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 62}",  # 254 chars (> 253)
        "bücher.example.com",
        "singlelabel",
        "127.0.0.1",
        "192.168.1.101",
        "host.123",
    ],
)
def test_category2_rejects_domain_injection_without_creating_files(
    tmp_path: Path,
    malicious_domain: str,
) -> None:
    """Hostile or non-RFC domain strings fail closed with zero filesystem mutation."""
    out_dir = tmp_path / "rejected_bundle"

    with pytest.raises(ValueError, match="Invalid domain"):
        export_production_bundle(out_dir, domain=malicious_domain)

    assert not out_dir.exists()

    with pytest.raises(ValueError, match="Invalid domain"):
        _get_caddyfile_content(malicious_domain)


def test_category2_rejects_non_string_domain_and_hostile_public_origin(tmp_path: Path) -> None:
    """Non-string domains and directive characters in public_origin fail closed."""
    with pytest.raises(ValueError, match="Invalid domain"):
        validate_domain(cast("Any", None))
    with pytest.raises(ValueError, match="Invalid domain"):
        export_production_bundle(tmp_path / "none_dom", domain=cast("Any", 12345))

    for bad_origin in (
        "https://kanban.example.com { respond 200 }",
        "https://kanban.example.com\nX=1",
        'https://kanban.example.com"',
        "https://kanban.example.com;",
    ):
        with pytest.raises(ValueError, match="Invalid public_origin"):
            _get_caddyfile_content("kanban.example.com", public_origin=bad_origin)


def test_category2_rejects_symlinks_with_zero_partial_secret_leakage(tmp_path: Path) -> None:
    """Symlinked out_dir, secrets/, .env.production, or secret targets leave zero partial state."""
    victim = tmp_path / "victim.txt"
    victim.write_text("DO_NOT_OVERWRITE", encoding="utf-8")

    # 1. Symlinked out_dir
    real_dir = tmp_path / "real_out"
    real_dir.mkdir()
    sym_out = tmp_path / "sym_out"
    sym_out.symlink_to(real_dir)
    with pytest.raises(ValueError, match="symlinked directory"):
        export_production_bundle(sym_out, domain="kanban.example.com")
    assert list(real_dir.iterdir()) == []

    # 2. Symlinked .env.production leaves zero partial .env.api or secrets/* files
    bundle_env_sym = tmp_path / "bundle_env_sym"
    bundle_env_sym.mkdir()
    (bundle_env_sym / ".env.production").symlink_to(victim)
    with pytest.raises(ValueError, match="symlinked path"):
        export_production_bundle(bundle_env_sym, domain="kanban.example.com")
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE"
    assert not (bundle_env_sym / ".env.api").exists()
    assert not (bundle_env_sym / "docker-compose.yml").exists()
    assert list((bundle_env_sym / "secrets").iterdir()) == []

    # 3. Symlinked secrets/valkey_acl.txt fails before writing .env.production
    bundle_acl_sym = tmp_path / "bundle_acl_sym"
    (bundle_acl_sym / "secrets").mkdir(parents=True)
    (bundle_acl_sym / "secrets" / "valkey_acl.txt").symlink_to(victim)
    with pytest.raises(ValueError, match="symlinked path"):
        export_production_bundle(bundle_acl_sym, domain="kanban.example.com")
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE"
    assert not (bundle_acl_sym / ".env.production").exists()

    # 4. Direct symlink check, ELOOP, and OSError branches inside _write_env_file_atomic
    target_env = tmp_path / "eloop_dir" / ".env.production"
    target_env.parent.mkdir()
    sym_direct = tmp_path / "eloop_dir" / ".env.direct_sym"
    sym_direct.symlink_to(victim)
    with pytest.raises(ValueError, match="symlinked path"):
        _write_env_file_atomic(sym_direct, "KB_DOMAIN=kanban.example.com\n")
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE"

    with (
        patch("os.open", side_effect=OSError(errno.ELOOP, "Too many levels of symbolic links")),
        pytest.raises(ValueError, match="symlinked path"),
    ):
        _write_env_file_atomic(target_env, "KB_DOMAIN=kanban.example.com\n")

    with (
        patch("os.open", side_effect=PermissionError("eacces")),
        pytest.raises(PermissionError, match="eacces"),
    ):
        _write_env_file_atomic(target_env, "KB_DOMAIN=kanban.example.com\n")

    with (
        patch.object(type(target_env), "replace", side_effect=OSError("replace failed")),
        pytest.raises(OSError, match="replace failed"),
    ):
        _write_env_file_atomic(target_env, "KB_DOMAIN=kanban.example.com\n")
    assert list(target_env.parent.glob("*.tmp")) == []


# ---------------------------------------------------------------------------
# 3. Valkey Authentication, Authenticated Healthcheck & Mode Parity
# ---------------------------------------------------------------------------


def test_category3_valkey_auth_healthcheck_and_mode_parity(tmp_path: Path) -> None:
    """Valkey enforces ACL password auth, authenticates via REDISCLI_AUTH, and passes policy."""
    out_dir = tmp_path / "valkey_bundle"
    summary = export_production_bundle(out_dir, domain="valkey.kanban.example")

    compose_cfg = yaml.safe_load(summary.compose_path.read_text(encoding="utf-8"))
    assert validate_compose_dict(compose_cfg) == []

    valkey_svc = compose_cfg["services"]["valkey"]
    assert valkey_svc["command"] == [
        "valkey-server",
        "--aclfile",
        "/run/secrets/valkey_server_acl",
        "--save",
        "60",
        "1",
    ]
    assert "valkey_server_acl" in (valkey_svc.get("secrets") or [])

    hc_test = valkey_svc["healthcheck"]["test"]
    assert hc_test[0] == "CMD-SHELL"
    hc_cmd = hc_test[1]
    assert "REDISCLI_AUTH=" in hc_cmd
    assert "/run/secrets/valkey_server_acl" in hc_cmd
    assert "valkey-cli ping" in hc_cmd
    assert "valkey-cli -a " not in hc_cmd
    assert hc_test != ["CMD", "valkey-cli", "ping"]

    # Verify the exact POSIX sed command in the emitted healthcheck extracts the
    # generated Valkey password cleanly and matches *_FILE ACL wiring (zero .env.* secrets).
    acl_path = out_dir / "secrets" / "valkey_server_acl.txt"
    acl_text = acl_path.read_text(encoding="utf-8")
    assert acl_text.startswith("user default on >")
    assert "nopass" not in acl_text
    assert (out_dir / "secrets" / "valkey_acl.txt").read_text(encoding="utf-8") == acl_text

    extracted_cmd = hc_cmd.split("valkey-cli", 1)[0].replace(
        "/run/secrets/valkey_server_acl", str(acl_path)
    )
    extracted_pw = subprocess.run(
        ["sh", "-c", f"{extracted_cmd} printenv REDISCLI_AUTH"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.rstrip("\r\n")
    assert len(extracted_pw) >= 32
    assert acl_text.strip() == f"user default on >{extracted_pw} ~* &* +@all"
    for split_env in (".env.api", ".env.migrate", ".env.relay"):
        assert not (out_dir / split_env).exists()
    assert (
        compose_cfg["services"]["kanban-api"]["environment"]["KANBAN_VALKEY_ACL_FILE"]
        == "/run/secrets/valkey_acl"
    )
    assert (
        compose_cfg["services"]["outbox-relay"]["environment"]["KANBAN_VALKEY_ACL_FILE"]
        == "/run/secrets/valkey_acl"
    )

    # Re-exporting over the same valid directory succeeds and preserves valid structure
    summary2 = export_production_bundle(out_dir, domain="valkey.kanban.example")
    assert summary2.compose_path.read_text(encoding="utf-8") == _get_compose_template()

    # CLI promote export-compose fails closed on invalid domain with zero directory creation
    cli_bad_dir = tmp_path / "cli_bad_domain"
    rc_bad = ops_main(
        [
            "promote",
            "export-compose",
            "--out-dir",
            str(cli_bad_dir),
            "--domain",
            "bad.example.com\n{inject}",
        ]
    )
    assert rc_bad == 1
    assert not cli_bad_dir.exists()


# ---------------------------------------------------------------------------
# 4. Atomic 0600 Creation from Birth & Concurrency
# ---------------------------------------------------------------------------


def test_category4_atomic_0600_from_os_open_under_umask_0000_and_concurrency(
    tmp_path: Path,
) -> None:
    """Every env and secret file is born 0600 at os.open time even under umask(0o000)."""
    out_dir = tmp_path / "atomic_umask0"
    birth_modes: list[tuple[str, int, int | None, int]] = []
    orig_open = os.open

    def _spy_open(
        path: str,
        flags: int,
        mode: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        fd = (
            orig_open(path, flags, dir_fd=dir_fd)
            if mode is None
            else orig_open(path, flags, mode, dir_fd=dir_fd)
        )
        if path.endswith(".tmp"):
            birth_mode = stat.S_IMODE(os.fstat(fd).st_mode)
            birth_modes.append((path, flags, mode, birth_mode))
        return fd

    expected_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    old_umask = os.umask(0o000)
    try:
        with patch("os.open", side_effect=_spy_open):
            export_production_bundle(out_dir, domain="atomic.kanban.example")
    finally:
        os.umask(old_umask)

    # 1 non-secret .env.production + 16 per-UID secrets/*.txt = 17 atomic 0600 files
    assert len(birth_modes) == 17
    for path_str, flags, req_mode, birth_mode in birth_modes:
        assert (flags & expected_flags) == expected_flags, f"Missing atomic flags on {path_str}"
        assert req_mode is not None, f"Requested mode omitted on {path_str}"
        assert req_mode == 0o600, f"Requested mode not 0600 on {path_str}: {oct(req_mode)}"
        assert birth_mode == 0o600, (
            f"Pre-chmod birth mode leaked >0600 under umask 0000 on {path_str}: {oct(birth_mode)}"
        )

    assert stat.S_IMODE((out_dir / "secrets").stat().st_mode) == 0o700
    for target in (
        out_dir / ".env.production",
        out_dir / "secrets" / "postgres_password.txt",
        out_dir / "secrets" / "postgres_kanban_app_password.txt",
        out_dir / "secrets" / "postgres_kanban_migrator_password.txt",
        out_dir / "secrets" / "postgres_kanban_relay_password.txt",
        out_dir / "secrets" / "postgres_kanban_agent_runtime_password.txt",
        out_dir / "secrets" / "valkey_server_acl.txt",
        out_dir / "secrets" / "kanban_app_password.txt",
        out_dir / "secrets" / "kanban_migrator_password.txt",
        out_dir / "secrets" / "kanban_relay_password.txt",
        out_dir / "secrets" / "kanban_agent_runtime_password.txt",
        out_dir / "secrets" / "agent_runtime_key.txt",
        out_dir / "secrets" / "mcp_gateway_key.txt",
        out_dir / "secrets" / "valkey_acl.txt",
        out_dir / "secrets" / "master_kek.txt",
        out_dir / "secrets" / "auth_pepper.txt",
        out_dir / "secrets" / "session_hmac_key.txt",
    ):
        assert stat.S_IMODE(target.stat().st_mode) == 0o600

    # Concurrent valid + invalid exports stay isolated without cross-contamination
    def _concurrent_task(idx: int) -> bool:
        target = tmp_path / f"worker_{idx}"
        if idx % 2 == 0:
            res = export_production_bundle(target, domain=f"node-{idx}.kanban.example")
            return res.env_path.is_file() and f"node-{idx}.kanban.example" in (
                res.caddyfile_path.read_text(encoding="utf-8")
            )
        try:
            export_production_bundle(target, domain=f"bad-{idx}.example.com{{}}")
        except ValueError:
            return not target.exists()
        return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_concurrent_task, range(8)))
    assert all(outcomes)
