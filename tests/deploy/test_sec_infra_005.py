# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-744 (SEC-INFRA-005).

Covers CWE-269 closure for standalone OpsSocketServer:
1. Zero 0666 fallback; fail-closed 0660 + chown(0, 65532) + symlink rejection.
2. SO_PEERCRED UID enforcement (UID 65532 when root) + per-boot CSPRNG auth_token.
3. Server-side canonical path resolution (ignoring backup_dir/keyring_path/attachments_dir).
4. Stdin pipe handoff to run_as_postgres (zero MASTER_KEK/passphrase/token in sys.argv).
5. Bounded ThreadPoolExecutor + 30s conn timeout + bounded payload checks.
6. Non-superuser pg_dump_raw (-U kanban_app, never -U postgres).
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import socket
import stat
import struct
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from deploy.standalone.entrypoint import (
    MAX_OPS_PAYLOAD_SIZE,
    OPS_SOCKET_TIMEOUT_SEC,
    OpsSocketServer,
    build_child_env,
    execute_privileged_op,
    run_as_postgres,
)
from deploy.standalone.keyring import Keyring
from kanban.standalone.export_service import run_pg_dump

if TYPE_CHECKING:
    from pathlib import Path


def _make_keyring() -> Keyring:
    return Keyring(
        version=1,
        created_at="2026-12-01T00:00:00Z",
        master_kek=b"\x11" * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        kanban_app_password=b"\x44" * 32,
        kanban_migrator_password=b"\x55" * 32,
    )


def _rpc_call(sock_path: Path, payload: bytes) -> dict[str, Any]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5.0)
        client.connect(str(sock_path))
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            # Server may reject and close before reading payload (e.g., bad SO_PEERCRED
            # UID or oversized request) while still sending the JSON error response.
            client.sendall(payload)
        raw = b""
        while not raw.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            raw += chunk
    return dict(json.loads(raw.decode("utf-8")))


def _exec_mock_pg_dump(
    kr: Keyring,
    input_data: str | None,
) -> str:
    import sys  # noqa: PLC0415

    buf = io.StringIO()
    sys_stdout = sys.stdout
    try:
        sys.stdout = buf
        with patch(
            "deploy.standalone.entrypoint.subprocess.run",
            return_value=SimpleNamespace(stdout=b"PGDUMP_BYTES", returncode=0),
        ) as pg_sub:
            assert execute_privileged_op(input_data) == 0
            pg_cmd = pg_sub.call_args[0][0]
            pg_env = pg_sub.call_args[1]["env"]
            assert pg_cmd[pg_cmd.index("-U") + 1] == "kanban_app"
            assert "postgres" not in pg_cmd
            assert pg_env["PGPASSWORD"] == kr.kanban_app_password_str
    finally:
        sys.stdout = sys_stdout
    return buf.getvalue()


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sec_infra_005_authorized_ops_token_and_stdin_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Authorized caller with SO_PEERCRED + KB_OPS_TOKEN succeeds and passes secrets via stdin."""
    kr = _make_keyring()
    server = OpsSocketServer(run_dir=str(tmp_path), keyring=kr)
    assert len(server.auth_token) >= 32
    child_env = build_child_env(keyring=kr, run_dir=str(tmp_path), ops_token=server.auth_token)
    assert child_env["KB_OPS_TOKEN"] == server.auth_token

    server.start()
    try:
        assert stat.S_IMODE(server.sock_path.lstat().st_mode) == 0o660
        captured_calls: list[dict[str, Any]] = []

        def _mock_run_as_pg(
            cmd: list[str],
            *,
            timeout: float = 30.0,
            check: bool = True,
            env: dict[str, str] | None = None,
            input_data: str | None = None,
        ) -> subprocess.CompletedProcess[str]:
            _ = (timeout, check, env)
            captured_calls.append({"cmd": cmd, "input_data": input_data})
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_exec_mock_pg_dump(kr, input_data),
                stderr="",
            )

        peer_65532 = struct.pack("3i", 1234, 65532, 65532)
        monkeypatch.setattr("os.geteuid", lambda: 0)
        monkeypatch.setattr("socket.socket.getsockopt", lambda *_a, **_k: peer_65532)
        monkeypatch.setattr("deploy.standalone.entrypoint.run_as_postgres", _mock_run_as_pg)
        monkeypatch.setenv("KB_OPS_SOCK", str(server.sock_path))
        monkeypatch.setenv("KB_OPS_TOKEN", server.auth_token)

        assert await run_pg_dump(socket_dir=str(tmp_path)) == b"PGDUMP_BYTES"
        assert len(captured_calls) == 1
        argv_joined = " ".join(captured_calls[0]["cmd"])
        assert kr.master_kek_b64 not in argv_joined
        assert kr.kanban_app_password_str not in argv_joined
        assert server.auth_token not in argv_joined
        stdin_obj = json.loads(captured_calls[0]["input_data"])
        assert stdin_obj["raw_key_b64"] == base64.b64encode(kr.master_kek).decode("ascii")
        assert stdin_obj["db_password"] == kr.kanban_app_password_str
        assert "auth_token" not in stdin_obj
    finally:
        server.stop()


def _mock_root_ops_peer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub geteuid, chown, and SO_PEERCRED for non-root OpsSocketServer tests."""
    peer_65532 = struct.pack("3i", 1234, 65532, 65532)
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr("os.chown", lambda *_a, **_k: None)
    monkeypatch.setattr("socket.socket.getsockopt", lambda *_a, **_k: peer_65532)


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-005 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_005_rejects_unauth_peer_uid_paths_and_0666_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject missing/bad auth_token, wrong SO_PEERCRED UID, path overrides, and 0666 fallback."""
    # 1. Fail-closed start(): no 0666 fallback when chown fails as root
    srv_fail = OpsSocketServer(run_dir=str(tmp_path / "fail_chown"))
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr(
        "os.chown", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("deny"))
    )
    with pytest.raises(PermissionError, match="deny"):
        srv_fail.start()
    assert not srv_fail.sock_path.exists()

    # 2. Fail-closed start() when socket path is a symlink or mode != 0o660
    monkeypatch.undo()
    sym_dir = tmp_path / "sym_run"
    sym_dir.mkdir()
    (sym_dir / ".kb_ops.sock").symlink_to(tmp_path / "nonexistent_target")
    srv_sym = OpsSocketServer(run_dir=str(sym_dir))
    with pytest.raises(OSError, match="must not be a symlink"):
        srv_sym.start()

    bad_mode_dir = tmp_path / "bad_mode_run"
    srv_mode = OpsSocketServer(run_dir=str(bad_mode_dir))
    monkeypatch.setattr("os.chmod", lambda *_a, **_k: None)
    with pytest.raises(OSError, match="Ops socket permissions must be 0660"):
        srv_mode.start()
    monkeypatch.undo()

    # 3. Active server rejects unauthenticated, wrong token, wrong peer UID, and path overrides
    _mock_root_ops_peer(monkeypatch)
    kr = _make_keyring()
    server = OpsSocketServer(run_dir=str(tmp_path / "active"), keyring=kr)
    server.start()
    try:
        # Missing auth_token
        resp_no_tok = _rpc_call(
            server.sock_path, json.dumps({"op": "pg_dump_raw"}).encode() + b"\n"
        )
        assert resp_no_tok["status"] == "error"
        assert resp_no_tok["error_type"] == "PermissionError"

        # Forged auth_token
        resp_bad_tok = _rpc_call(
            server.sock_path,
            json.dumps({"op": "pg_dump_raw", "auth_token": "forged-token"}).encode() + b"\n",
        )
        assert resp_bad_tok["status"] == "error"
        assert resp_bad_tok["error_type"] == "PermissionError"

        # Wrong SO_PEERCRED UID (e.g., UID 1001 when os.geteuid() == 0 expects 65532)
        peer_1001 = struct.pack("3i", 9999, 1001, 1001)
        with (
            patch("os.geteuid", return_value=0),
            patch("socket.socket.getsockopt", return_value=peer_1001),
        ):
            resp_uid = _rpc_call(
                server.sock_path,
                json.dumps({"op": "pg_dump_raw", "auth_token": server.auth_token}).encode() + b"\n",
            )
        assert resp_uid["status"] == "error"
        assert "Unauthorized ops socket peer UID 1001" in resp_uid["message"]

        # Attacker-controlled backup_dir / keyring_path / attachments_dir rejected on socket
        for bad_key in ("backup_dir", "keyring_path", "attachments_dir"):
            resp_path = _rpc_call(
                server.sock_path,
                json.dumps(
                    {
                        "op": "scheduled_backup",
                        "auth_token": server.auth_token,
                        bad_key: "/var/lib/kanban/data/pgdata",
                    }
                ).encode()
                + b"\n",
            )
            assert resp_path["status"] == "error"
            assert "Untrusted path parameter not permitted" in resp_path["message"]

        # Direct _op_restore_backup rejects symlinked archive_path
        real_arc = tmp_path / "real.kbbak"
        real_arc.write_bytes(b"KBBAK1")
        sym_arc = tmp_path / "sym.kbbak"
        sym_arc.symlink_to(real_arc)
        rc_sym = execute_privileged_op(
            json.dumps({"op": "restore_backup", "archive_path": str(sym_arc)})
        )
        assert rc_sym == 1
    finally:
        server.stop()


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_005_run_as_postgres_stdin_and_canonical_server_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_as_postgres forwards stdin pipe and backup/restore always use canonical storage paths."""
    recorded: dict[str, Any] = {}

    def _fake_sub_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        recorded["cmd"] = cmd
        recorded["input"] = kwargs.get("input")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr("subprocess.run", _fake_sub_run)
    run_as_postgres(["python3", "-"], input_data='{"secret":"xyz"}')
    assert recorded["input"] == '{"secret":"xyz"}'
    assert "xyz" not in " ".join(recorded["cmd"])

    # Direct execute_privileged_op ignores injected backup_dir/keyring_path/attachments_dir
    canonical_root = tmp_path / "canonical_root"
    evil_root = tmp_path / "evil_pgdata"
    monkeypatch.setenv("KB_DATA_DIR", str(canonical_root))
    captured_kwargs: dict[str, Any] = {}

    def _spy_create(**kwargs: object) -> SimpleNamespace:
        captured_kwargs.update(kwargs)
        return SimpleNamespace(size_bytes=123, duration_seconds=0.1)

    with patch("deploy.standalone.entrypoint.create_backup", side_effect=_spy_create):
        rc = execute_privileged_op(
            json.dumps(
                {
                    "op": "scheduled_backup",
                    "backup_dir": str(evil_root),
                    "keyring_path": str(evil_root / "kr.json"),
                    "attachments_dir": str(evil_root / "att"),
                    "raw_key_b64": base64.b64encode(b"\x11" * 32).decode("ascii"),
                }
            )
        )
    assert rc == 0
    assert captured_kwargs["out_path"].parent == canonical_root / "backups"
    assert captured_kwargs["keyring_path"] == canonical_root / "secrets" / "keyring.json"
    assert captured_kwargs["attachments_dir"] == canonical_root / "attachments"


# -----------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits
# -----------------------------------------------------------------------------
def test_sec_infra_005_timeout_bounded_pool_and_payload_limits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 30s conn timeout, ThreadPoolExecutor bounds, and MAX_OPS_PAYLOAD_SIZE enforcement."""
    # 1. execute_privileged_op(None) reads stdin and rejects oversized / non-dict payloads
    monkeypatch.setattr("sys.stdin", io.StringIO("x" * (MAX_OPS_PAYLOAD_SIZE + 1)))
    assert execute_privileged_op() == 1

    monkeypatch.setattr("sys.stdin", io.StringIO("[1, 2, 3]"))
    assert execute_privileged_op() == 1

    # 2. Socket rejects oversized request and non-dict JSON request, and sets 30.0s timeout
    _mock_root_ops_peer(monkeypatch)
    server = OpsSocketServer(run_dir=str(tmp_path / "limits"), max_workers=2)
    server.start()
    try:
        assert server._executor is not None  # noqa: SLF001

        seen_timeouts: list[float | None] = []
        orig_settimeout = socket.socket.settimeout

        def _spy_timeout(self: socket.socket, value: float | None) -> None:
            seen_timeouts.append(value)
            orig_settimeout(self, value)

        with patch.object(socket.socket, "settimeout", _spy_timeout):
            resp_list = _rpc_call(server.sock_path, b"[1,2,3]\n")
            assert resp_list["status"] == "error"
            assert "must be a JSON object" in resp_list["message"]

            resp_big = _rpc_call(server.sock_path, b"a" * MAX_OPS_PAYLOAD_SIZE)
            assert resp_big["status"] == "error"
            assert "exceeds maximum size" in resp_big["message"]

        assert OPS_SOCKET_TIMEOUT_SEC in seen_timeouts
    finally:
        server.stop()
        assert server._executor is None  # noqa: SLF001
