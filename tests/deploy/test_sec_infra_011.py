# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-735 (SEC-INFRA-011).

Covers CWE-78 closure across scripts/ci/with_ci_base.sh and scripts/ci/upload_dash_log.sh:
1. Numeric validation on CI_LOCK_TIMEOUT (^[0-9]+$ >= 1) and positional arg passing
   to docker bash -c (no LOCK_NAME/LOCK_TIMEOUT/WORKDIR_PATH/$* interpolation).
2. upload_dash_log.sh passes DASH_TOKEN via 0600 curl config (-K), never CLI argv,
   scrubs secret patterns before POSTing, and rejects control/quote characters in DASH_TOKEN.
3. Fail-closed boundary handling on 0-arg with_ci_base.sh, CI_LOCK_TIMEOUT=0/-1,
   and docker-flock positional argument capture.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WITH_CI_BASE = REPO_ROOT / "scripts" / "ci" / "with_ci_base.sh"
UPLOAD_DASH = REPO_ROOT / "scripts" / "ci" / "upload_dash_log.sh"


@pytest.fixture
def dash_mock_server(socket_enabled: None) -> Iterator[tuple[str, dict[str, Any]]]:  # noqa: ARG001
    """In-process HTTP server capturing Dash GET/POST uploads and auth headers."""
    state: dict[str, Any] = {"log": "", "auth_headers": [], "posts": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state["auth_headers"].append(self.headers.get("Authorization", ""))
            payload = json.dumps({"log": state["log"]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self) -> None:
            state["auth_headers"].append(self.headers.get("Authorization", ""))
            length = int(self.headers.get("Content-Length", "0"))
            state["log"] = self.rfile.read(length).decode("utf-8")
            state["posts"] += 1
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        server.server_close()


def _install_curl_spy(tmp_path: Path, real_curl: str) -> tuple[Path, Path]:
    spy_dir = tmp_path / "curl-spy"
    spy_dir.mkdir(parents=True, exist_ok=True)
    argv_log = tmp_path / "curl-argv.log"
    spy_curl = spy_dir / "curl"
    spy_curl.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" >> "{argv_log}"\nexec "{real_curl}" "$@"\n',
        encoding="utf-8",
    )
    spy_curl.chmod(spy_curl.stat().st_mode | stat.S_IEXEC)
    return spy_dir, argv_log


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_011_dash_upload_hides_token_from_argv_and_scrubs_secrets(
    tmp_path: Path,
    dash_mock_server: tuple[str, dict[str, Any]],
) -> None:
    """upload_dash_log.sh keeps DASH_TOKEN out of curl argv and scrubs secret values."""
    url, state = dash_mock_server
    log_dir = tmp_path / "logs" / "lint-type"
    log_dir.mkdir(parents=True)
    (log_dir / "step.log").write_text(
        "line ok\n"
        "token leak tok-secret-value-123\n"
        "ghp_abcdefghijklmnopqrstuvwxyz123456\n"
        "Authorization: Bearer raw-bearer-abc\n",
        encoding="utf-8",
    )
    (log_dir / "step.exit").write_text("0\n", encoding="utf-8")

    spy_dir, argv_log = _install_curl_spy(tmp_path, "/usr/bin/curl")
    env = {
        "PATH": f"{spy_dir}:/usr/local/bin:/usr/bin:/bin",
        "DASH_TOKEN": "tok-secret-value-123",
        "MASTER_KEK": "super-secret-master-kek",
        "DASH_URL": url,
        "GITHUB_SHA": "abcdef123456",
        "CI_LOG_DIR": str(log_dir),
        "CI_LOCK_DIR": str(tmp_path / "locks"),
        "CI_LOCK_TIMEOUT": "15",
    }
    proc = subprocess.run(
        [str(UPLOAD_DASH), "lint-type"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert state["posts"] == 1
    assert state["auth_headers"] == ["Bearer tok-secret-value-123", "Bearer tok-secret-value-123"]

    argv_text = argv_log.read_text(encoding="utf-8")
    assert "tok-secret-value-123" not in argv_text
    assert "-K" in argv_text

    uploaded = state["log"]
    assert "line ok" in uploaded
    assert "tok-secret-value-123" not in uploaded
    assert "ghp_abcdefghijklmnopqrstuvwxyz123456" not in uploaded
    assert "raw-bearer-abc" not in uploaded
    assert "[REDACTED]" in uploaded


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-011 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_011_rejects_shell_injection_in_lock_timeout_and_dash_token(
    tmp_path: Path,
) -> None:
    """Hostile CI_LOCK_TIMEOUT or DASH_TOKEN payloads fail closed before docker/curl."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    marker = tmp_path / "pwned"
    called_log = tmp_path / "called.log"
    for tool in ("docker", "curl", "flock"):
        exe = fake_bin / tool
        exe.write_text(f"#!/usr/bin/env bash\necho {tool} >> '{called_log}'\n", encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)

    for hostile_timeout in (
        "10; touch pwned",
        f"10' && touch {marker} #",
        "$(id)",
        "0",
        "-5",
    ):
        env_base = {
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "CI_LOCK_TIMEOUT": hostile_timeout,
        }
        p1 = subprocess.run(
            [str(WITH_CI_BASE), "true"],
            cwd=REPO_ROOT,
            env=env_base,
            capture_output=True,
            text=True,
            check=False,
        )
        assert p1.returncode == 2
        assert "invalid CI_LOCK_TIMEOUT" in p1.stderr

        log_dir = tmp_path / "logs" / "lint-type"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "a.log").write_text("hi\n", encoding="utf-8")
        p2 = subprocess.run(
            [str(UPLOAD_DASH), "lint-type"],
            cwd=tmp_path,
            env={
                **env_base,
                "DASH_TOKEN": "valid-tok",
                "CI_LOG_DIR": str(log_dir),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert p2.returncode == 64
        assert "invalid CI_LOCK_TIMEOUT" in p2.stderr

    # Hostile DASH_TOKEN containing newline or quote fails closed before curl
    log_dir = tmp_path / "logs" / "lint-type"
    p_tok = subprocess.run(
        [str(UPLOAD_DASH), "lint-type"],
        cwd=tmp_path,
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "DASH_TOKEN": 'tok\nurl = "https://evil.invalid"',
            "CI_LOG_DIR": str(log_dir),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_tok.returncode == 64
    assert "rejected malformed DASH_TOKEN" in p_tok.stderr
    assert not marker.exists()
    assert not called_log.exists()


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity (Docker Flock Positional Args)
# -----------------------------------------------------------------------------
def test_sec_infra_011_docker_flock_uses_positional_args_and_skip_without_token(
    tmp_path: Path,
) -> None:
    """Docker lock commands pass lock name/timeout via $1/$2; missing DASH_TOKEN exits 0."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{docker_log}"\n'
        'if [ "${1:-}" = "image" ] && [ "${2:-}" = "inspect" ]; then exit 1; fi\n'
        'if [ "${1:-}" = "run" ] && [[ "$*" == *"READY"* ]]; then\n'
        '  printf "READY\\n"; read -r _ || true; exit 0\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(fake_docker.stat().st_mode | stat.S_IEXEC)

    # Trigger docker-flock branch in upload_dash_log.sh
    log_dir = tmp_path / "logs" / "lint-type"
    log_dir.mkdir(parents=True)
    (log_dir / "s.log").write_text("ok\n", encoding="utf-8")
    proc_dash = subprocess.run(
        [str(UPLOAD_DASH), "lint-type"],
        cwd=tmp_path,
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "DASH_TOKEN": "tok-123",
            "DASH_URL": "http://127.0.0.1:9",
            "CI_USE_DOCKER_LOCK": "1",
            "CI_LOG_DIR": str(log_dir),
            "GITHUB_SHA": "deadbeef",
            "CI_LOCK_TIMEOUT": "30",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_dash.returncode == 0
    assert "kanban-ci-base:latest" not in UPLOAD_DASH.read_text(encoding="utf-8")

    # Missing DASH_TOKEN exits 0 without error
    proc_skip = subprocess.run(
        [str(UPLOAD_DASH), "lint-type"],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_skip.returncode == 0

    # Trigger positional arg path in with_ci_base.sh
    proc_base = subprocess.run(
        [str(WITH_CI_BASE), "echo hello-world"],
        cwd=REPO_ROOT,
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "CI_LOCK_DIR": str(tmp_path / "locks"),
            "CI_LOCK_TIMEOUT": "1",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_base.returncode == 0, proc_base.stderr
    logged = docker_log.read_text(encoding="utf-8")
    assert "kanban-ci-base:latest" not in logged
    assert 'safe.directory "$workdir"' in logged
    assert 'exec bash -c "$cmd_str"' in logged


# -----------------------------------------------------------------------------
# Case 4: Boundary Thresholds (0-Arg Usage Error & Path Traversal Safety)
# -----------------------------------------------------------------------------
def test_sec_infra_011_missing_command_and_invalid_job_name_fail_closed(tmp_path: Path) -> None:
    """Missing command on with_ci_base.sh and invalid job name on upload_dash_log.sh fail."""
    p_base = subprocess.run(
        [str(WITH_CI_BASE)],
        cwd=REPO_ROOT,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_base.returncode == 64

    p_dash = subprocess.run(
        [str(UPLOAD_DASH), "../bad_job"],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_dash.returncode == 64
