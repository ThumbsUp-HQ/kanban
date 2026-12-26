# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and CLI tests for kanban-ctl verify-install (KAN-840 / TRUST-VERIFY-09)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import runpy
import sys
from pathlib import Path
from typing import IO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kanban.cli.ctl import load_ctl_keyring
from kanban.cli.ctl import main as ctl_main
from kanban.ops.verify_install import (
    PgAuditSnapshot,
    VerifyInstallReport,
    _fetch_pg_audit_snapshot,
    _load_pg_snapshot_sync,
    _read_keyring_app_password,
    _resolve_db_url,
    resolve_install_mode,
    run_install_verification,
)
from kanban.security.keys import KeyMaterialError


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _sri_sha384(raw: bytes) -> str:
    return "sha384-" + base64.b64encode(hashlib.sha384(raw).digest()).decode("ascii")


def _create_keyring_fixture(base_dir: Path, *, mode: int = 0o600, dir_mode: int = 0o700) -> Path:
    secrets_dir = base_dir / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    secrets_dir.chmod(0o700)
    keyring_path = secrets_dir / "keyring.json"
    payload = {
        "version": 1,
        "created_at": "2026-12-15T00:00:00Z",
        "MASTER_KEK": _b64url(b"m" * 32),
        "KB_AUTH_PEPPER": _b64url(b"p" * 32),
        "SESSION_HMAC_KEY": _b64url(b"s" * 32),
        "MASTER_KEK_KID": "kek-v1",
        "db_roles": {
            "kanban_app": _b64url(b"a" * 32),
            "kanban_migrator": _b64url(b"g" * 32),
        },
    }
    keyring_path.write_text(json.dumps(payload), encoding="utf-8")
    keyring_path.chmod(mode)
    secrets_dir.chmod(dir_mode)
    return keyring_path


def _create_dist_fixture(base_dir: Path) -> tuple[Path, Path]:
    dist_dir = base_dir / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    index_bytes = b"<!doctype html><html><body>kanban</body></html>\n"
    js_bytes = b"console.log('kanban-bundle-ok');\n"
    (dist_dir / "index.html").write_bytes(index_bytes)
    js_path = assets_dir / "index-abc123.js"
    js_path.write_bytes(js_bytes)
    manifest = {
        "assets/index-abc123.js": _sri_sha384(js_bytes),
        "index.html": _sri_sha384(index_bytes),
    }
    (dist_dir / "sri-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return dist_dir, js_path


def _create_proc_fixture(  # noqa: PLR0913
    base_dir: Path,
    *,
    uvicorn_uid: str = "65532",
    no_new_privs: str = "1",
    include_uvicorn: bool = True,
    tcp_listen_1538: bool = False,
    tcp6_listen_1538: bool = False,
) -> Path:
    proc_dir = base_dir / "proc"
    net_dir = proc_dir / "net"
    net_dir.mkdir(parents=True, exist_ok=True)

    tcp_lines = [
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid",
        "   0: 00000000:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000 65532",
        "   1: 0100007F:1538 0100007F:9999 01 00000000:00000000 00:00000000 00000000 1000",
    ]
    if tcp_listen_1538:
        tcp_lines.append(
            "   2: 00000000:1538 00000000:0000 0A 00000000:00000000 00:00000000 00000000 101"
        )
    (net_dir / "tcp").write_text("\n".join(tcp_lines) + "\n", encoding="utf-8")

    tcp6_lines = [
        "  sl  local_address                         remote_address                        st",
        "   0: 00000000000000000000000000000000:1F90 00000000000000000000000000000000:0000 0A",
    ]
    if tcp6_listen_1538:
        tcp6_lines.append(
            "   1: 00000000000000000000000000000000:1538 00000000000000000000000000000000:0000 0A"
        )
    (net_dir / "tcp6").write_text("\n".join(tcp6_lines) + "\n", encoding="utf-8")

    pid1 = proc_dir / "1"
    pid1.mkdir()
    (pid1 / "cmdline").write_bytes(b"/usr/bin/tini\x00--\x00python\x00entrypoint.py\x00")
    (pid1 / "status").write_text(
        "Name:\ttini\nUid:\t0\t0\t0\t0\nNoNewPrivs:\t0\n",
        encoding="utf-8",
    )

    if include_uvicorn:
        pid42 = proc_dir / "42"
        pid42.mkdir()
        (pid42 / "cmdline").write_bytes(
            b"/opt/kanban/.venv/bin/uvicorn\x00kanban.app:create_app\x00--factory\x00"
        )
        (pid42 / "status").write_text(
            f"Name:\tuvicorn\n"
            f"Uid:\t{uvicorn_uid}\t{uvicorn_uid}\t{uvicorn_uid}\t{uvicorn_uid}\n"
            f"NoNewPrivs:\t{no_new_privs}\n",
            encoding="utf-8",
        )
    return proc_dir


def _green_pg_snapshot(*, migrator_can_login: bool = False) -> PgAuditSnapshot:
    return PgAuditSnapshot(
        tables=(
            ("issues", True, True),
            ("projects", True, True),
            ("workspaces", True, True),
        ),
        roles={
            "kanban_app": (False, False, True),
            "kanban_migrator": (False, True, migrator_can_login),
        },
        listen_addresses="",
    )


def test_verify_install_positive_cli_json_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Case 1: Full green standalone runtime verification returns exit 0 and valid JSON."""
    proc_dir = _create_proc_fixture(tmp_path)
    keyring_path = _create_keyring_fixture(tmp_path)
    dist_dir, _ = _create_dist_fixture(tmp_path)

    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(keyring_path))
    monkeypatch.setenv("KB_WEB_DIST", str(dist_dir))
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://kanban_app@/kanban?host=/run/pg")
    monkeypatch.setattr("kanban.ops.verify_install._DEFAULT_PROC_ROOT", proc_dir)
    monkeypatch.setattr("kanban.ops.verify_install._effective_euid", lambda: 0)
    monkeypatch.setattr(
        "kanban.ops.verify_install._load_pg_snapshot_sync",
        lambda _dsn: _green_pg_snapshot(),
    )

    rc = ctl_main(["verify-install", "--json-out", "-"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "\u2014" not in captured.out
    assert "\u2013" not in captured.out

    payload = json.loads(captured.out)
    assert payload["mode"] == "standalone"
    assert payload["passed"] is True
    assert payload["exit_code"] == 0
    by_id = {chk["id"]: chk for chk in payload["checks"]}
    assert set(by_id) == {
        "PROC-UID-65532",
        "KEYRING-0600",
        "PG-FORCE-RLS",
        "NET-ZERO-TCP-PG",
        "BUNDLE-SRI-STOR",
        "LEMMA-DAG-PROVEN",
    }
    assert all(chk["status"] == "PASS" for chk in payload["checks"])


def test_verify_install_tampered_sri_and_exposed_tcp_5432(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Case 2: 1-byte tampered JS asset and :1538 TCP listener fail with exit code 1."""
    proc_dir = _create_proc_fixture(tmp_path, tcp_listen_1538=True)
    keyring_path = _create_keyring_fixture(tmp_path)
    dist_dir, js_path = _create_dist_fixture(tmp_path)

    # Modify 1 byte of the built .js asset
    original = js_path.read_bytes()
    js_path.write_bytes(original[:-1] + b"!")

    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(keyring_path))
    monkeypatch.setenv("KB_WEB_DIST", str(dist_dir))
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://kanban_app@/kanban?host=/run/pg")
    monkeypatch.setattr("kanban.ops.verify_install._DEFAULT_PROC_ROOT", proc_dir)
    monkeypatch.setattr("kanban.ops.verify_install._effective_euid", lambda: 0)
    monkeypatch.setattr(
        "kanban.ops.verify_install._load_pg_snapshot_sync",
        lambda _dsn: _green_pg_snapshot(),
    )

    rc = ctl_main(["verify-install", "--json-out", "-"])
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    by_id = {chk["id"]: chk for chk in payload["checks"]}
    assert by_id["BUNDLE-SRI-STOR"]["status"] == "FAIL"
    assert "assets/index-abc123.js" in by_id["BUNDLE-SRI-STOR"]["detail"]
    assert by_id["NET-ZERO-TCP-PG"]["status"] == "FAIL"
    assert ":1538" in by_id["NET-ZERO-TCP-PG"]["detail"]


def test_verify_install_missing_force_rls_and_rolbypassrls(
    tmp_path: Path,
) -> None:
    """Case 3: Missing FORCE RLS or rolbypassrls fails PG-FORCE-RLS with offending name."""
    proc_dir = _create_proc_fixture(tmp_path)
    keyring_path = _create_keyring_fixture(tmp_path)
    dist_dir, _ = _create_dist_fixture(tmp_path)

    bad_table_snapshot = PgAuditSnapshot(
        tables=(
            ("issues", True, True),
            ("rogue_tenant_tbl", True, False),
        ),
        roles={
            "kanban_app": (False, False, True),
            "kanban_migrator": (False, True, False),
        },
        listen_addresses="",
    )
    report_tbl = run_install_verification(
        mode="standalone",
        proc_root=proc_dir,
        keyring_path=keyring_path,
        web_dist_dir=dist_dir,
        pg_snapshot=bad_table_snapshot,
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert report_tbl.exit_code == 1
    rls_chk = next(c for c in report_tbl.checks if c.id == "PG-FORCE-RLS")
    assert rls_chk.status == "FAIL"
    assert "rogue_tenant_tbl" in rls_chk.detail

    bad_role_snapshot = PgAuditSnapshot(
        tables=(("issues", True, True),),
        roles={
            "kanban_app": (False, True, True),
            "kanban_migrator": (False, True, False),
        },
        listen_addresses="",
    )
    report_role = run_install_verification(
        mode="standalone",
        proc_root=proc_dir,
        keyring_path=keyring_path,
        web_dist_dir=dist_dir,
        pg_snapshot=bad_role_snapshot,
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert report_role.exit_code == 1
    role_chk = next(c for c in report_role.checks if c.id == "PG-FORCE-RLS")
    assert role_chk.status == "FAIL"
    assert "kanban_app" in role_chk.detail
    assert "rolbypassrls=True" in role_chk.detail


def test_verify_install_boundary_uid_65532_keyring_and_strict_storage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4: Standalone UID 65532 KEYRING-0600 PermissionError isolation and --strict-storage."""
    proc_dir = _create_proc_fixture(tmp_path)
    keyring_path = _create_keyring_fixture(tmp_path)
    dist_dir, _ = _create_dist_fixture(tmp_path)

    env_keys = {
        "KB_MASTER_KEK_B64": _b64url(b"m" * 32),
        "KB_AUTH_PEPPER_B64": _b64url(b"p" * 32),
        "KB_SESSION_HMAC_KEY_B64": _b64url(b"s" * 32),
        "KB_DEPLOYMENT_MODE": "standalone",
    }
    for k, v in env_keys.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(keyring_path))

    # 4a. Non-root UID 65532 where direct open raises PermissionError and load_key_material passes
    real_open = type(keyring_path).open

    def _deny_keyring_open(
        self: Path,
        mode: str = "r",
        **kwargs: str | None,
    ) -> IO[bytes] | IO[str]:
        if self == keyring_path:
            raise PermissionError(13, "Permission denied", str(self))
        if "b" in mode:
            return real_open(self, mode)
        return real_open(
            self,
            mode,
            encoding=kwargs.get("encoding"),
            errors=kwargs.get("errors"),
            newline=kwargs.get("newline"),
        )

    with patch.object(type(keyring_path), "open", _deny_keyring_open):
        report_isolated = run_install_verification(
            mode="standalone",
            strict_storage=False,
            proc_root=proc_dir,
            keyring_path=keyring_path,
            web_dist_dir=dist_dir,
            pg_snapshot=_green_pg_snapshot(),
            euid=65532,
            mounts_text="/dev/sda1 / ext4 rw 0 0\n",
        )
    assert report_isolated.exit_code == 0
    kr_chk = next(c for c in report_isolated.checks if c.id == "KEYRING-0600")
    assert kr_chk.status == "PASS"
    assert "PermissionError" in kr_chk.detail

    # 4b. Non-root UID 65532 where direct open succeeds -> STOR-06 isolation broken -> FAIL
    report_broken = run_install_verification(
        mode="standalone",
        strict_storage=False,
        proc_root=proc_dir,
        keyring_path=keyring_path,
        web_dist_dir=dist_dir,
        pg_snapshot=_green_pg_snapshot(),
        euid=65532,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert report_broken.exit_code == 1
    broken_chk = next(c for c in report_broken.checks if c.id == "KEYRING-0600")
    assert broken_chk.status == "FAIL"
    assert "isolation broken" in broken_chk.detail

    # 4c. --strict-storage fails when ephemeral storage findings are detected
    monkeypatch.setenv("KB_DATA_DIR", str(tmp_path / "ephemeral_data"))
    monkeypatch.setenv("KANBAN_ATTACHMENT_DIR", str(tmp_path / "ephemeral_data" / "attachments"))
    report_strict = run_install_verification(
        mode="standalone",
        strict_storage=True,
        proc_root=proc_dir,
        keyring_path=keyring_path,
        web_dist_dir=dist_dir,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        mounts_text="tmpfs /tmp tmpfs rw 0 0\n",
    )
    assert report_strict.exit_code == 1
    stor_chk = next(c for c in report_strict.checks if c.id == "BUNDLE-SRI-STOR")
    assert stor_chk.status == "FAIL"
    assert "--strict-storage" in stor_chk.detail
    assert len(report_strict.storage_findings) >= 1


def test_verify_install_slim_mode_and_cli_table_and_file_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify runtime-slim mode behavior, CLI file output, and ASCII table formatting."""
    dist_dir, _ = _create_dist_fixture(tmp_path)
    out_json = tmp_path / "out" / "report.json"

    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.setenv("KB_MASTER_KEK_B64", _b64url(b"m" * 32))
    monkeypatch.setenv("KB_AUTH_PEPPER_B64", _b64url(b"p" * 32))
    monkeypatch.setenv("KB_SESSION_HMAC_KEY_B64", _b64url(b"s" * 32))
    monkeypatch.setenv("KB_WEB_DIST", str(dist_dir))
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://kanban_app@db:5432/kanban")
    monkeypatch.setattr("kanban.ops.verify_install._effective_euid", lambda: 65532)
    monkeypatch.setattr(
        "kanban.ops.verify_install._load_pg_snapshot_sync",
        lambda _dsn: _green_pg_snapshot(migrator_can_login=True),
    )

    rc = ctl_main(["verify-install", "--mode", "slim", "--json-out", str(out_json)])
    out_text = capsys.readouterr().out
    assert rc == 0
    assert out_json.is_file()
    assert "\u2014" not in out_text
    assert "\u2013" not in out_text
    assert "NET-ZERO-TCP-PG" in out_text
    assert "SKIP" in out_text

    written = json.loads(out_json.read_text(encoding="utf-8"))
    assert written["mode"] == "slim"
    assert written["passed"] is True

    # Also test plain table output without --json-out and --help
    rc_plain = ctl_main(["verify-install"])
    plain_text = capsys.readouterr().out
    assert rc_plain == 0
    assert "Kanban Install Verification (PASS)" in plain_text
    assert ctl_main(["verify-install", "--help"]) == 0


def test_verify_install_edge_cases_proc_keyring_pg_net_and_sri(
    tmp_path: Path,
) -> None:
    """Exercise negative and boundary branches across PROC, KEYRING, NET, and BUNDLE checks."""
    dist_dir, _ = _create_dist_fixture(tmp_path)

    # 1. PROC-UID-65532 failures: slim wrong UID, missing proc_root, missing uvicorn, bad NoNewPrivs
    report_slim_bad_uid = run_install_verification(
        mode="slim",
        web_dist_dir=dist_dir,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        keyring_path=_create_keyring_fixture(tmp_path),
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in report_slim_bad_uid.checks if c.id == "PROC-UID-65532").status == "FAIL"

    missing_proc = tmp_path / "missing_proc"
    report_missing_proc = run_install_verification(
        mode="standalone",
        proc_root=missing_proc,
        keyring_path=_create_keyring_fixture(tmp_path),
        web_dist_dir=dist_dir,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in report_missing_proc.checks if c.id == "PROC-UID-65532").status == "FAIL"
    assert next(c for c in report_missing_proc.checks if c.id == "NET-ZERO-TCP-PG").status == "FAIL"

    no_uvi_proc = _create_proc_fixture(tmp_path / "nouvi", include_uvicorn=False)
    report_no_uvi = run_install_verification(
        mode="standalone",
        proc_root=no_uvi_proc,
        keyring_path=_create_keyring_fixture(tmp_path),
        web_dist_dir=dist_dir,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in report_no_uvi.checks if c.id == "PROC-UID-65532").status == "FAIL"

    bad_priv_proc = _create_proc_fixture(
        tmp_path / "badpriv",
        uvicorn_uid="0",
        no_new_privs="0",
        tcp6_listen_1538=True,
    )
    bad_parent_keyring = _create_keyring_fixture(tmp_path / "badpar", dir_mode=0o755)
    report_multi_fail = run_install_verification(
        mode="standalone",
        proc_root=bad_priv_proc,
        keyring_path=bad_parent_keyring,
        web_dist_dir=tmp_path / "missing_dist",
        pg_snapshot=PgAuditSnapshot(
            tables=(("issues", True, True),),
            roles={"kanban_app": (False, False, True), "kanban_migrator": (False, True, True)},
            listen_addresses="*",
        ),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    by_id = {c.id: c for c in report_multi_fail.checks}
    assert by_id["PROC-UID-65532"].status == "FAIL"
    assert by_id["KEYRING-0600"].status == "FAIL"
    assert "0o755" in by_id["KEYRING-0600"].detail
    assert by_id["PG-FORCE-RLS"].status == "FAIL"
    assert "kanban_migrator" in by_id["PG-FORCE-RLS"].detail
    assert by_id["NET-ZERO-TCP-PG"].status == "FAIL"
    assert "tcp6:" in by_id["NET-ZERO-TCP-PG"].detail
    assert by_id["BUNDLE-SRI-STOR"].status == "FAIL"
    assert "Ephemeral" not in report_multi_fail.format_table()


def test_verify_install_keyring_pg_roles_and_ctl_entrypoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise keyring failure modes, missing PG roles/tables, and ctl entrypoint."""
    dist_dir, _ = _create_dist_fixture(tmp_path)

    # 1. Non-root standalone KEYRING-0600: FileNotFoundError and load_key_material failure
    missing_kr = tmp_path / "does_not_exist.json"
    rep_fnf = run_install_verification(
        mode="standalone",
        proc_root=_create_proc_fixture(tmp_path / "fnf"),
        keyring_path=missing_kr,
        web_dist_dir=dist_dir,
        pg_snapshot=_green_pg_snapshot(),
        euid=65532,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in rep_fnf.checks if c.id == "KEYRING-0600").status == "FAIL"

    monkeypatch.delenv("KB_MASTER_KEK_B64", raising=False)
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    real_open = type(dist_dir).open

    def _deny_open(
        self: Path,
        mode: str = "r",
        **kwargs: str | None,
    ) -> IO[bytes] | IO[str]:
        if self.name == "keyring.json":
            raise PermissionError(13, "Permission denied")
        if "b" in mode:
            return real_open(self, mode)
        return real_open(
            self,
            mode,
            encoding=kwargs.get("encoding"),
            errors=kwargs.get("errors"),
            newline=kwargs.get("newline"),
        )

    kr_file = _create_keyring_fixture(tmp_path / "kmfail")
    with patch.object(type(kr_file), "open", _deny_open):
        rep_km_fail = run_install_verification(
            mode="standalone",
            proc_root=_create_proc_fixture(tmp_path / "kmfail_p"),
            keyring_path=kr_file,
            web_dist_dir=dist_dir,
            pg_snapshot=_green_pg_snapshot(),
            euid=65532,
            mounts_text="/dev/sda1 / ext4 rw 0 0\n",
        )
    assert next(c for c in rep_km_fail.checks if c.id == "KEYRING-0600").status == "FAIL"

    # 2. Short key in keyring JSON & slim missing key material
    short_dir = tmp_path / "short_kr" / "secrets"
    short_dir.mkdir(parents=True)
    short_dir.chmod(0o700)
    short_kr = short_dir / "keyring.json"
    short_kr.write_text(
        json.dumps(
            {
                "MASTER_KEK": _b64url(b"short"),
                "KB_AUTH_PEPPER": _b64url(b"p" * 32),
                "SESSION_HMAC_KEY": _b64url(b"s" * 32),
            }
        ),
        encoding="utf-8",
    )
    short_kr.chmod(0o600)
    rep_short = run_install_verification(
        mode="standalone",
        proc_root=_create_proc_fixture(tmp_path / "short_p"),
        keyring_path=short_kr,
        web_dist_dir=dist_dir,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in rep_short.checks if c.id == "KEYRING-0600").status == "FAIL"

    with patch("kanban.ops.verify_install.load_key_material", side_effect=KeyMaterialError("none")):
        rep_missing_env = run_install_verification(
            mode="slim",
            web_dist_dir=dist_dir,
            pg_snapshot=_green_pg_snapshot(),
            euid=65532,
            mounts_text="/dev/sda1 / ext4 rw 0 0\n",
        )
        assert next(c for c in rep_missing_env.checks if c.id == "KEYRING-0600").status == "FAIL"

    # 3. PG-FORCE-RLS missing tables, missing roles, and unreadable /proc/pid/status
    proc_unreadable = _create_proc_fixture(tmp_path / "unreadable_st")
    (proc_unreadable / "42" / "status").unlink()
    rep_unreadable = run_install_verification(
        mode="standalone",
        proc_root=proc_unreadable,
        keyring_path=_create_keyring_fixture(tmp_path / "unreadable_kr"),
        web_dist_dir=dist_dir,
        pg_snapshot=PgAuditSnapshot(tables=(), roles={}, listen_addresses=""),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in rep_unreadable.checks if c.id == "PROC-UID-65532").status == "FAIL"
    assert next(c for c in rep_unreadable.checks if c.id == "PG-FORCE-RLS").status == "FAIL"

    rep_missing_app = run_install_verification(
        mode="standalone",
        proc_root=_create_proc_fixture(tmp_path / "miss_app"),
        keyring_path=_create_keyring_fixture(tmp_path / "miss_app_kr"),
        web_dist_dir=dist_dir,
        pg_snapshot=PgAuditSnapshot(
            tables=(("issues", True, True),),
            roles={},
            listen_addresses="",
        ),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert "kanban_app" in next(c for c in rep_missing_app.checks if c.id == "PG-FORCE-RLS").detail

    rep_missing_mig = run_install_verification(
        mode="standalone",
        proc_root=_create_proc_fixture(tmp_path / "miss_mig"),
        keyring_path=_create_keyring_fixture(tmp_path / "miss_mig_kr"),
        web_dist_dir=dist_dir,
        pg_snapshot=PgAuditSnapshot(
            tables=(("issues", True, True),),
            roles={"kanban_app": (False, False, True)},
            listen_addresses="",
        ),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert (
        "kanban_migrator"
        in next(c for c in rep_missing_mig.checks if c.id == "PG-FORCE-RLS").detail
    )

    # 4. ctl_main edge paths, __main__ entrypoint, and load_ctl_keyring
    assert ctl_main([]) == 2
    assert ctl_main(["backup", "create", "--passphrase", "forbidden"]) == 2
    loaded_km = load_ctl_keyring(_create_keyring_fixture(tmp_path / "ctl_kr"))
    assert len(loaded_km.master_kek) == 32
    ctl_path = Path(__file__).resolve().parents[2] / "cli" / "ctl.py"
    monkeypatch.setattr(sys, "argv", ["kanban-ctl", "--help"])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(str(ctl_path), run_name="__main__")
    assert exc_info.value.code == 0


def test_verify_install_sri_manifest_malformed_and_traversal(tmp_path: Path) -> None:
    """Verify SRI checker rejects traversal, unsupported algorithm, missing file, and bad JSON."""
    proc_dir = _create_proc_fixture(tmp_path)
    keyring_path = _create_keyring_fixture(tmp_path)

    bad_dist = tmp_path / "bad_dist"
    bad_dist.mkdir()
    (bad_dist / "sri-manifest.json").write_text("{not-json", encoding="utf-8")
    rep_bad_json = run_install_verification(
        mode="standalone",
        proc_root=proc_dir,
        keyring_path=keyring_path,
        web_dist_dir=bad_dist,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in rep_bad_json.checks if c.id == "BUNDLE-SRI-STOR").status == "FAIL"

    (bad_dist / "sri-manifest.json").write_text("{}", encoding="utf-8")
    rep_empty = run_install_verification(
        mode="standalone",
        proc_root=proc_dir,
        keyring_path=keyring_path,
        web_dist_dir=bad_dist,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert next(c for c in rep_empty.checks if c.id == "BUNDLE-SRI-STOR").status == "FAIL"

    (bad_dist / "sri-manifest.json").write_text(
        json.dumps(
            {
                "../escape.js": "sha384-abc",
                "algo.js": "sha256-abc",
                "missing.js": "sha384-abc",
            }
        ),
        encoding="utf-8",
    )
    rep_entries = run_install_verification(
        mode="standalone",
        proc_root=proc_dir,
        keyring_path=keyring_path,
        web_dist_dir=bad_dist,
        pg_snapshot=_green_pg_snapshot(),
        euid=0,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    detail = next(c for c in rep_entries.checks if c.id == "BUNDLE-SRI-STOR").detail
    assert "path traversal" in detail
    assert "unsupported SRI algorithm" in detail
    assert "asset missing" in detail


def test_resolve_mode_dsn_and_pg_snapshot_query(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify mode resolution, DSN builders, password redaction, and SQL snapshot query."""
    for k in (
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
        "KB_STANDALONE_STATUS_PATH",
        "KB_PGDATA_DIR",
        "KANBAN_DATABASE_URL",
        "KB_DATABASE_URL",
        "DATABASE_URL",
        "KANBAN_ADMIN_DATABASE_URL",
        "KANBAN_DB_HOST",
        "KB_RUN_DIR",
        "KANBAN_RUN_DIR",
    ):
        monkeypatch.delenv(k, raising=False)

    assert resolve_install_mode("standalone") == "standalone"
    assert resolve_install_mode("slim") == "slim"
    with pytest.raises(ValueError, match="Unsupported verify-install mode"):
        resolve_install_mode("invalid")  # type: ignore[arg-type]

    monkeypatch.setenv("KB_PGDATA_DIR", str(tmp_path / "nonexistent_pgdata"))
    assert resolve_install_mode("auto", euid=65532) == "slim"
    assert resolve_install_mode("auto", euid=0) == "standalone"

    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    monkeypatch.setenv("KB_PGDATA_DIR", str(pgdata))
    assert resolve_install_mode("auto", euid=65532) == "standalone"

    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production_multi_container")
    assert resolve_install_mode("auto", euid=0) == "slim"

    # DSN via KANBAN_DB_HOST + password file
    pw_file = tmp_path / "db_pw"
    pw_file.write_text("my_secret_pw\n", encoding="utf-8")
    pw_file.chmod(0o600)
    monkeypatch.setenv("KANBAN_DB_HOST", "pg-internal")
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(pw_file))
    dsn_host = _resolve_db_url(mode="slim", euid=65532, keyring_path=None)
    assert dsn_host == "postgresql+asyncpg://kanban_app:my_secret_pw@pg-internal:5432/kanban"

    monkeypatch.delenv("KANBAN_DB_HOST")
    assert _resolve_db_url(mode="slim", euid=65532, keyring_path=None) is None

    keyring_path = _create_keyring_fixture(tmp_path)
    assert _read_keyring_app_password(keyring_path) == _b64url(b"a" * 32)
    assert _read_keyring_app_password(tmp_path / "missing.json") is None

    monkeypatch.setenv("KB_RUN_DIR", "/run/postgresql")
    dsn_standalone = _resolve_db_url(mode="standalone", euid=0, keyring_path=keyring_path)
    assert dsn_standalone is not None
    assert "kanban_app:" in dsn_standalone
    assert "?host=%2Frun%2Fpostgresql" in dsn_standalone

    # Error path redacts password in DB URL
    with patch(
        "kanban.ops.verify_install._load_pg_snapshot_sync",
        side_effect=RuntimeError("connection refused"),
    ):
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://kanban_app:supersecret@db:5432/k")
        rep_err = run_install_verification(
            mode="slim",
            web_dist_dir=tmp_path / "no_dist",
            keyring_path=keyring_path,
            euid=65532,
            mounts_text="/dev/sda1 / ext4 rw 0 0\n",
        )
        rls_err = next(c for c in rep_err.checks if c.id == "PG-FORCE-RLS")
        assert rls_err.status == "FAIL"
        assert "supersecret" not in rls_err.detail


@pytest.mark.asyncio
async def test_fetch_pg_audit_snapshot_queries_catalog_and_roles() -> None:
    """Verify _fetch_pg_audit_snapshot issues expected SQL queries and closes engine."""
    tbl_res = MagicMock()
    tbl_res.fetchall.return_value = [("issues", True, True)]
    role_res = MagicMock()
    role_res.fetchall.return_value = [
        ("kanban_app", False, False, True),
        ("kanban_migrator", False, True, False),
    ]
    listen_res = MagicMock()
    listen_res.scalar.return_value = ""

    mock_conn = MagicMock()
    mock_conn.execute = AsyncMock(side_effect=[tbl_res, role_res, listen_res])

    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=mock_conn)
    ctx.__aexit__ = AsyncMock(return_value=None)

    mock_engine = MagicMock()
    mock_engine.connect.return_value = ctx
    mock_engine.dispose = AsyncMock()

    with patch("kanban.ops.verify_install.create_async_engine", return_value=mock_engine):
        snap = await _fetch_pg_audit_snapshot("postgresql+asyncpg://kanban_app@/kanban")

    assert snap.tables == (("issues", True, True),)
    assert snap.roles["kanban_app"] == (False, False, True)
    assert snap.roles["kanban_migrator"] == (False, True, False)
    assert snap.listen_addresses == ""
    mock_engine.dispose.assert_awaited_once()
    assert isinstance(os.getpid(), int)
    assert VerifyInstallReport is not None

    # Verify _load_pg_snapshot_sync executes safely from inside a running event loop
    with patch(
        "kanban.ops.verify_install._fetch_pg_audit_snapshot",
        new=AsyncMock(return_value=snap),
    ):
        sync_snap = _load_pg_snapshot_sync("postgresql+asyncpg://kanban_app@/kanban")
    assert sync_snap == snap


def test_verify_install_additional_branch_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover remaining defensive branches in verify_install helpers."""
    from kanban.ops.verify_install import _resolve_web_dist_dir  # noqa: PLC0415

    # 1. Symlink keyring parent rejected
    real_parent = tmp_path / "real_sec"
    real_parent.mkdir()
    real_parent.chmod(0o700)
    kr_real = real_parent / "keyring.json"
    kr_real.write_text(
        json.dumps(
            {
                "MASTER_KEK": _b64url(b"m" * 32),
                "KB_AUTH_PEPPER": _b64url(b"p" * 32),
                "SESSION_HMAC_KEY": _b64url(b"s" * 32),
            }
        ),
        encoding="utf-8",
    )
    kr_real.chmod(0o600)
    sym_parent = tmp_path / "sym_sec"
    sym_parent.symlink_to(real_parent)

    dist_dir, _ = _create_dist_fixture(tmp_path)
    proc_dir = _create_proc_fixture(tmp_path)
    # Add an empty cmdline PID and a short tcp line without tcp6
    empty_pid = proc_dir / "99"
    empty_pid.mkdir()
    (empty_pid / "cmdline").write_bytes(b"")
    (proc_dir / "net" / "tcp6").unlink()
    (proc_dir / "net" / "tcp").write_text(
        "  sl  local_address rem_address   st\nshort\n",
        encoding="utf-8",
    )

    # 2. strict_storage=False with ephemeral storage finding still passes and formats findings
    monkeypatch.setenv("KB_DATA_DIR", str(tmp_path / "eph_warn"))
    monkeypatch.setenv("KANBAN_ATTACHMENT_DIR", str(tmp_path / "eph_warn" / "attachments"))
    rep_sym = run_install_verification(
        mode="standalone",
        strict_storage=False,
        proc_root=proc_dir,
        keyring_path=sym_parent / "keyring.json",
        web_dist_dir=dist_dir,
        pg_snapshot=None,
        euid=0,
        mounts_text="tmpfs /tmp tmpfs rw 0 0\n",
    )
    assert next(c for c in rep_sym.checks if c.id == "KEYRING-0600").status == "FAIL"
    assert next(c for c in rep_sym.checks if c.id == "NET-ZERO-TCP-PG").status == "FAIL"
    assert next(c for c in rep_sym.checks if c.id == "BUNDLE-SRI-STOR").status == "PASS"
    assert "Ephemeral storage findings" in rep_sym.format_table()

    # 3. _resolve_web_dist_dir without KB_WEB_DIST & missing sri-manifest.json
    monkeypatch.delenv("KB_WEB_DIST", raising=False)
    default_dist = _resolve_web_dist_dir(None)
    assert default_dist.name == "dist"

    no_manifest_dist = tmp_path / "no_manifest"
    no_manifest_dist.mkdir()
    rep_no_man = run_install_verification(
        mode="slim",
        web_dist_dir=no_manifest_dist,
        pg_snapshot=_green_pg_snapshot(),
        euid=65532,
        keyring_path=kr_real,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert "missing" in next(c for c in rep_no_man.checks if c.id == "BUNDLE-SRI-STOR").detail

    # Non-string SRI manifest entry & OSError on read_bytes
    bad_val_dist = tmp_path / "bad_val_dist"
    bad_val_dist.mkdir()
    (bad_val_dist / "a.js").write_bytes(b"console.log(1);")
    (bad_val_dist / "sri-manifest.json").write_text(
        json.dumps({"bad": 123, "a.js": _sri_sha384(b"console.log(1);")}),
        encoding="utf-8",
    )
    rep_bad_val = run_install_verification(
        mode="slim",
        web_dist_dir=bad_val_dist,
        pg_snapshot=_green_pg_snapshot(),
        euid=65532,
        keyring_path=kr_real,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    assert (
        "Invalid manifest entry"
        in next(c for c in rep_bad_val.checks if c.id == "BUNDLE-SRI-STOR").detail
    )

    # 4. _read_keyring_app_password corrupt & non-dict & missing db_roles, plus unreadable pw file
    corrupt_kr = tmp_path / "corrupt.json"
    corrupt_kr.write_text("{bad", encoding="utf-8")
    assert _read_keyring_app_password(corrupt_kr) is None
    corrupt_kr.write_text("[]", encoding="utf-8")
    assert _read_keyring_app_password(corrupt_kr) is None
    corrupt_kr.write_text("{}", encoding="utf-8")
    assert _read_keyring_app_password(corrupt_kr) is None

    monkeypatch.setenv("KANBAN_DB_HOST", "pg-host")
    monkeypatch.delenv("KANBAN_DB_PASSWORD", raising=False)
    monkeypatch.setenv("KANBAN_DB_PASSWORD_FILE", str(tmp_path / "no_such_pw"))
    assert _resolve_db_url(mode="slim", euid=65532, keyring_path=None) == (
        "postgresql+asyncpg://kanban_app@pg-host:5432/kanban"
    )
