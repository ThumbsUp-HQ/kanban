# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-701 (SEC-INFRA-002).

Covers CWE-276 closure for /opt/kanban application code and .venv ownership
(--chown=0:0 and non-writable permissions 0755/0644), preventing UID 65532 or
OS user postgres from modifying entrypoint.py or .venv packages.
"""

from __future__ import annotations

import re
import stat
import subprocess
from pathlib import Path

from deploy.standalone.entrypoint import build_uvicorn_command, run_as_postgres
from tests.deploy.test_dockerfile import parse_dockerfile_stages

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE_PATH = REPO_ROOT / "Dockerfile"
COMPOSE_PATHS = (
    REPO_ROOT / "docker-compose.yml",
    REPO_ROOT / "deploy" / "compose" / "docker-compose.yml",
)


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_002_dockerfile_opt_kanban_owned_by_root_and_readable() -> None:
    """All /opt/kanban COPY instructions use --chown=0:0 and preserve runtime execution."""
    df_text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    stages = {str(s["name"]): s for s in parse_dockerfile_stages(df_text)}
    slim = stages["runtime-slim"]

    opt_copies = [
        body for inst, body in slim["instructions"] if inst == "COPY" and "/opt/kanban" in body
    ]
    expected_targets = (
        "/opt/kanban/.venv",
        "/opt/kanban/database/",
        "/opt/kanban/kanban/",
        "/opt/kanban/mcp/",
        "/opt/kanban/agent/",
        "/opt/kanban/deploy/__init__.py",
        "/opt/kanban/deploy/standalone/",
        "/opt/kanban/deploy/seccomp/",
        "/opt/kanban/alembic.ini",
        "/opt/kanban/",
        "/opt/kanban/web/dist",
    )
    assert len(opt_copies) == len(expected_targets)
    for body, target in zip(opt_copies, expected_targets, strict=True):
        assert target in body
        assert "--chown=0:0" in body, f"COPY to {target} must set --chown=0:0: {body}"

    # Verify chmod normalization and CLI wrapper permissions
    run_bodies = [body for inst, body in slim["instructions"] if inst == "RUN"]
    assert any("chmod -R u=rwX,go=rX /opt/kanban" in body for body in run_bodies)
    assert any("chmod 0755 /usr/local/bin/kanban-ctl" in body for body in run_bodies)
    assert any("chmod 0755 /usr/local/bin/kanban-agent" in body for body in run_bodies)

    # Preserve non-root runtime user and writable STOR-02..05 subdirectories
    assert "65532:65532" in [body for inst, body in slim["instructions"] if inst == "USER"]
    for stor_subdir in ("attachments", "git-mirrors", "backups", "imports"):
        assert re.search(
            rf"install\s+-d\s+-o\s+65532\s+-g\s+65532\s+-m\s+0750\s+/var/lib/kanban/data/{stor_subdir}",
            df_text,
        )


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-002 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_002_blocks_uid_65532_and_postgres_write_access_to_opt_kanban() -> None:
    """Zero COPY --chown=65532:65532 instructions target /opt/kanban across all stages."""
    df_text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    stages = parse_dockerfile_stages(df_text)

    for stage in stages:
        for inst, body in stage["instructions"]:
            if inst == "COPY" and "/opt/kanban" in body:
                assert "--chown=65532" not in body, (
                    f"Stage {stage['name']} assigns UID 65532 ownership on /opt/kanban: {body}"
                )
                assert "--chown=kanban" not in body, (
                    f"Stage {stage['name']} assigns kanban ownership on /opt/kanban: {body}"
                )
                assert "--chown=0:0" in body, (
                    f"Stage {stage['name']} must enforce --chown=0:0 on /opt/kanban: {body}"
                )

    # Verify standalone drops privileges for Uvicorn (65532) and postgres without write access
    uvicorn_cmd = build_uvicorn_command()
    assert "--reuid=65532" in uvicorn_cmd
    assert "--regid=65532" in uvicorn_cmd
    assert "--no-new-privs" in uvicorn_cmd

    recorded: list[list[str]] = []
    orig_run = subprocess.run
    try:
        subprocess.run = lambda cmd, **_kw: (  # type: ignore[assignment]
            recorded.append(list(cmd)),
            subprocess.CompletedProcess(cmd, 0, "", ""),
        )[1]
        run_as_postgres(["/opt/kanban/.venv/bin/python", "-c", "pass"])
    finally:
        subprocess.run = orig_run
    assert len(recorded) == 1
    assert "--reuid=postgres" in recorded[0]
    assert "--no-new-privs" in recorded[0]


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_002_stage_inheritance_and_compose_read_only_parity() -> None:
    """All derived stages (agent-runner, sandbox, standalone) inherit 0:0 /opt/kanban."""
    df_text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    stages = {str(s["name"]): s for s in parse_dockerfile_stages(df_text)}

    assert stages["agent-runner"]["image"] == "runtime-slim"
    assert stages["sandbox"]["image"] == "runtime-slim"
    assert stages["standalone"]["image"] == "runtime-slim"
    assert "65532:65532" in [
        body for inst, body in stages["agent-runner"]["instructions"] if inst == "USER"
    ]
    assert "10001:10001" in [
        body for inst, body in stages["sandbox"]["instructions"] if inst == "USER"
    ]
    assert "root" in [body for inst, body in stages["standalone"]["instructions"] if inst == "USER"]
    standalone_ep = [
        body for inst, body in stages["standalone"]["instructions"] if inst == "ENTRYPOINT"
    ]
    assert len(standalone_ep) == 1
    assert "/opt/kanban/.venv/bin/python" in standalone_ep[0]
    assert "/opt/kanban/deploy/standalone/entrypoint.py" in standalone_ep[0]

    for compose_path in COMPOSE_PATHS:
        compose_text = compose_path.read_text(encoding="utf-8")
        assert "read_only: true" in compose_text


# -----------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits
# -----------------------------------------------------------------------------
def test_sec_infra_002_bytecode_flags_and_chmod_mode_boundaries(tmp_path: Path) -> None:
    """Pre-compiled bytecode env flags and chmod u=rwX,go=rX strip all group/other write bits."""
    df_text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    assert "UV_COMPILE_BYTECODE=1" in df_text
    assert "PYTHONDONTWRITEBYTECODE=1" in df_text

    # Simulate permissive 0777/0666/0775 build artifacts and verify u=rwX,go=rX boundary result
    opt_root = tmp_path / "opt_kanban"
    bin_dir = opt_root / ".venv" / "bin"
    pkg_dir = opt_root / "deploy" / "standalone"
    bin_dir.mkdir(parents=True)
    pkg_dir.mkdir(parents=True)

    exe_file = bin_dir / "python"
    exe_file.write_text("#!/bin/sh\n", encoding="utf-8")
    exe_file.chmod(0o777)

    py_file = pkg_dir / "entrypoint.py"
    py_file.write_text("print('ok')\n", encoding="utf-8")
    py_file.chmod(0o666)

    opt_root.chmod(0o777)
    pkg_dir.chmod(0o775)

    subprocess.run(["chmod", "-R", "u=rwX,go=rX", str(opt_root)], check=True)

    assert stat.S_IMODE(opt_root.stat().st_mode) == 0o755
    assert stat.S_IMODE(pkg_dir.stat().st_mode) == 0o755
    assert stat.S_IMODE(exe_file.stat().st_mode) == 0o755
    assert stat.S_IMODE(py_file.stat().st_mode) == 0o644
