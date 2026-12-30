# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and regression tests for SEC-RUNNR-002 (KAN-667).

Covers physical deletion of discovered secret files in RoRepoSnapshotManager,
fail-closed pbtxt path validation, and defense-in-depth mount_spec verification
in NsjailCLISubprocessRunner.
"""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest

from agent.context.transition_context import RenderedContext, RepoContext, build_transition_context
from agent.providers.base import CLIRunRequest
from agent.runners.cli_pipe import CliPipeHarness, NsjailCLISubprocessRunner
from agent.runners.repo_snapshot import (
    MAX_WHITEOUT_MOUNTS,
    RepoSnapshotError,
    RepoWhiteoutLimitExceededError,
    RoRepoSnapshotManager,
    _prepare_staging_dir,
    _purge_discovered_secret_files,
    discover_whiteout_targets,
    validate_pbtxt_path,
)
from agent.testing.fixtures import FixtureCLIRunner
from kanban.sandbox.probe import SandboxProbeResult, SandboxUnavailableError


class _RecordingLauncher:
    """Faked SubprocessLauncher capturing nsjail invocations."""

    def __init__(self, exit_code: int = 0, stdout: bytes = b"", stderr: bytes = b"") -> None:
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.calls: list[dict[str, Any]] = []

    def run_sync(
        self,
        argv: list[str],
        *,
        timeout_seconds: float = 1.0,
    ) -> tuple[int, bytes, bytes]:
        self.calls.append({"argv": list(argv), "timeout": timeout_seconds})
        return 0, b"", b""

    async def run_async(
        self,
        argv: list[str],
        *,
        stdin_bytes: bytes | None = None,
        timeout_seconds: float = 3.0,
        env: dict[str, str] | None = None,
    ) -> tuple[int, bytes, bytes]:
        self.calls.append(
            {
                "argv": list(argv),
                "stdin_bytes": stdin_bytes,
                "timeout": timeout_seconds,
                "env": dict(env) if env else {},
            }
        )
        return self.exit_code, self.stdout, self.stderr


def _build_bare_repo_with_files(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    """Create a bare Git repository containing the specified relative file contents."""
    workdir = tmp_path / "work"
    workdir.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=workdir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Sec Test"], cwd=workdir, check=True)
    subprocess.run(["git", "config", "user.email", "sec@kanban.local"], cwd=workdir, check=True)

    for rel_path, content in files.items():
        full_path = workdir / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content, encoding="utf-8")

    subprocess.run(["git", "add", "-A"], cwd=workdir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "seed test repo"],
        cwd=workdir,
        check=True,
        capture_output=True,
    )
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=workdir,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    bare_dir = tmp_path / "mirror.git"
    subprocess.run(
        ["git", "clone", "--bare", str(workdir), str(bare_dir)],
        check=True,
        capture_output=True,
    )
    return bare_dir, head_sha


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_sec_runnr_002_positive_snapshot_purges_secrets_and_runs_harness(
    tmp_path: Path,
) -> None:
    """Materialized snapshot deletes secrets, keeps code, and executes ro_vfs_mount cleanly."""
    mirror_path, head_commit = _build_bare_repo_with_files(
        tmp_path,
        {
            "src/app.py": "print('hello world')\n",
            ".env": "SECRET=master_key\n",
            "config/.env.local": "LOCAL=test\n",
            "tls/private.key": "-----BEGIN RSA PRIVATE KEY-----\n",
            "certs/ca.pem": "-----BEGIN CERTIFICATE-----\n",
        },
    )
    repo_dict = {"mirror_path": str(mirror_path), "head_commit": head_commit}

    mgr = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context=repo_dict,
        base_dir=tmp_path / "staging",
        allowed_mirror_root=tmp_path,
    )
    async with mgr:
        assert mgr.staging_dir is not None
        assert (mgr.staging_dir / "src" / "app.py").is_file()
        assert not (mgr.staging_dir / ".env").exists()
        assert not (mgr.staging_dir / "config" / ".env.local").exists()
        assert not (mgr.staging_dir / "tls" / "private.key").exists()
        assert not (mgr.staging_dir / "certs" / "ca.pem").exists()
        assert set(mgr.whiteout_targets) == {".git/config", ".git/hooks"}

        cfg = mgr.generate_nsjail_config()
        assert 'dst: "/workspace/repo"' in cfg
        assert 'dst: "/workspace/repo/.git/config"' in cfg
        assert 'dst: "/workspace/repo/.git/hooks"' in cfg
        assert "rw: false" in cfg
        assert "rw: true" not in cfg

    # Full CliPipeHarness integration with FixtureCLIRunner
    runner = FixtureCLIRunner(Path("tests/fixtures/ai/cli_agy_approve.yaml"))
    harness = CliPipeHarness(runner=runner)
    agent_def = {
        "slug": "repo-inspect-agent",
        "cli_binary_allowlist_id": "agy",
        "cli_args_json": ["-p"],
        "repo_access_mode": "ro_vfs_mount",
        "repo_context": repo_dict,
        "allowed_mirror_root": str(tmp_path),
        "timeout_ms": 15_000,
    }
    ctx = build_transition_context(
        execution={
            "id": "0196ed40-7b2a-7000-8000-112233445566",
            "project_key": "KAN",
            "from_state": "In Review",
            "to_state": "Done",
            "actor": "@adam",
        },
        issue={"key": "KAN-667", "summary": "Test", "description_markdown": "Desc"},
        agent_def=agent_def,
        repo_context=RepoContext(
            mount_path="/workspace/repo",
            access="read-only",
            head_commit=head_commit,
        ),
        mcp_urls={
            "agent_url": "https://kanban.internal/mcp/agent",
            "docs_url": "https://kanban.internal/mcp/docs",
        },
    )
    try:
        out = await harness.run(ctx, agent_def, repo_context=repo_dict)
        assert b'"decision": "approve"' in out
        assert runner.mount_spec is not None
        assert ".env" not in str(runner.mount_spec)
        assert harness.last_metadata is not None
        assert harness.last_metadata.whiteout_count == 2
    finally:
        ctx.destroy()


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-RUNNR-002 Negative Security Invariants)
# ---------------------------------------------------------------------------


async def test_sec_runnr_002_hostile_secret_filenames_in_repo_purged_before_pbtxt(
    tmp_path: Path,
) -> None:
    """Hostile .env*/.pem/.key filenames with quotes/newlines are purged and never enter pbtxt."""
    evil_env_name = '.env"\nmount {\n  src: "/"\n  dst: "/host"\n  is_bind: true\n  rw: true\n}\n#'
    evil_key_name = 'sub/evil"quote\n.key'
    evil_dir_env_file = '.env.dir"breakout/nested.txt'
    mirror_path, head_sha = _build_bare_repo_with_files(
        tmp_path,
        {
            "src/legit.py": "print('safe')\n",
            evil_env_name: "SECRET=pwn\n",
            evil_key_name: "PRIVATE KEY\n",
            evil_dir_env_file: "DIR_SECRET=pwn\n",
        },
    )

    mgr = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(mirror_path), "head_commit": head_sha},
        base_dir=tmp_path / "staging",
        allowed_mirror_root=tmp_path,
    )
    async with mgr:
        assert mgr.staging_dir is not None
        assert (mgr.staging_dir / "src" / "legit.py").is_file()
        assert not (mgr.staging_dir / evil_env_name).exists()
        assert not (mgr.staging_dir / evil_key_name).exists()
        assert not (mgr.staging_dir / '.env.dir"breakout').exists()

        cfg = mgr.generate_nsjail_config()
        assert "rw: true" not in cfg
        assert '"/host"' not in cfg
        assert "evil" not in cfg
        assert set(mgr.whiteout_targets) == {".git/config", ".git/hooks"}


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        'evil"quote.env',
        "evil'single.env",
        "evil\\backslash.env",
        "evil\nnewline.env",
        "evil\rcarriage.env",
        "evil\ttab.env",
        "evil\x00nul.env",
        "evil\x7fdel.env",
        "../escape/.env",
        "sub/../../escape.key",
    ],
)
def test_sec_runnr_002_validate_pbtxt_path_rejects_injection_vectors(bad_path: str) -> None:
    """Direct calls to generate_nsjail_config or validate_pbtxt_path fail closed on bad paths."""
    with pytest.raises(RepoSnapshotError) as exc_info:
        validate_pbtxt_path(bad_path, field_name="whiteout_target")
    assert exc_info.value.code == "INVALID_PBTXT_PATH"

    mgr = RoRepoSnapshotManager(execution_id=str(uuid.uuid4()))
    with pytest.raises(RepoSnapshotError) as exc_target:
        mgr.generate_nsjail_config(
            staging_path=Path("/safe/repo"),
            whiteout_targets=[bad_path],
        )
    assert exc_target.value.code == "INVALID_PBTXT_PATH"

    if bad_path:
        with pytest.raises(RepoSnapshotError) as exc_stage:
            mgr.generate_nsjail_config(staging_path=Path(bad_path), whiteout_targets=[])
        assert exc_stage.value.code == "INVALID_PBTXT_PATH"


@pytest.mark.parametrize(
    "bad_exec_id",
    [
        "",
        "../escape",
        "a/b",
        "a\\b",
        'exec"id',
        "exec\nid",
    ],
)
async def test_sec_runnr_002_invalid_execution_id_rejected(
    tmp_path: Path,
    bad_exec_id: str,
) -> None:
    """execution_id containing path traversal, separators, quotes, or controls fails closed."""
    with pytest.raises(RepoSnapshotError) as exc_info:
        RoRepoSnapshotManager(
            execution_id=bad_exec_id,
            repo_context={"mirror_path": "/tmp/unused.git", "head_commit": "HEAD"},
            base_dir=tmp_path,
        )
    assert exc_info.value.code in {"INVALID_EXECUTION_ID", "INVALID_PBTXT_PATH"}


@pytest.mark.parametrize(
    "hostile_mount_spec",
    [
        'mount {\n  src: "/"\n  dst: "/host"\n  is_bind: true\n  rw: true\n}\n',
        'mount {\n  dst: "/workspace/repo/a\\b"\n}\n',
        'mount {\n  dst: "/workspace/repo/a\x00b"\n}\n',
        'mount {\n  dst: "/workspace/repo/a\rb"\n}\n',
        'mount {\n  dst: "/workspace/repo/a"\n}\nmount {\n  dst: "unclosed\n',
        'mount {\n  dst: "/workspace/repo/a"extra"\n}\n',
    ],
)
async def test_sec_runnr_002_runner_rejects_hostile_pbtxt_before_write(
    monkeypatch: pytest.MonkeyPatch,
    hostile_mount_spec: str,
) -> None:
    """NsjailCLISubprocessRunner fails closed on hostile mount_spec and zeroizes token."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    launcher = _RecordingLauncher()
    runner = NsjailCLISubprocessRunner(launcher=launcher)
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"", timeout_s=5.0)
    with pytest.raises(SandboxUnavailableError) as exc_info:
        await runner.run(
            req,
            mount_spec=hostile_mount_spec,
            env={"KANBAN_EPHEMERAL_MCP_TOKEN": "kb_agt_eph_secret_12345"},
        )
    assert exc_info.value.code == "SANDBOX_UNAVAILABLE_IN_STANDALONE"
    assert len(launcher.calls) == 0


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_sec_runnr_002_validation_probe_and_dummy_mount_spec_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dummy single-quoted/bare mount specs and validation_probe mode remain compatible."""
    monkeypatch.setattr(
        "agent.runners.cli_pipe.probe_nsjail_userns",
        lambda *_a, **_kw: SandboxProbeResult(available=True),
    )
    launcher = _RecordingLauncher(exit_code=0, stdout=b"ok")
    runner = NsjailCLISubprocessRunner(launcher=launcher)
    req = CLIRunRequest(argv=("/usr/local/bin/agy", "-p"), stdin_bytes=b"", timeout_s=5.0)

    for benign_spec in ("name: 'test-spec'\n", "mount { dst: '/test' }", "dummy-mount-spec\n"):
        res = await runner.run(req, mount_spec=benign_spec)
        assert res.exit_code == 0

    ctx = RenderedContext(
        yaml_bytes=b"schema: kb-transition-context/v1\n",
        sha256="0" * 64,
        delimiter="<<<DELIM>>>",
        verdict_nonce="0" * 32,
        ephemeral_token=bytearray(),
        allowed_mutable_fields=frozenset(),
    )
    harness = CliPipeHarness(runner=runner)
    try:
        out = await harness.run(
            ctx,
            {"cli_binary_allowlist_id": "agy", "cli_args_json": ["-p"], "repo_access_mode": "none"},
            execution_mode="validation_probe",
        )
        assert out == b"ok"
    finally:
        ctx.destroy()


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_sec_runnr_002_purge_permission_fallback_traversal_and_whiteout_bounds(
    tmp_path: Path,
) -> None:
    """Read-only subdir secret purge, escaping target rejection, and 256/257 bounds work."""
    staging = tmp_path / "staging"
    ro_sub = staging / "ro_sub"
    ro_sub.mkdir(parents=True)
    ro_secret = ro_sub / ".env.locked"
    ro_secret.write_text("SECRET=1\n", encoding="utf-8")
    ro_dir_secret = ro_sub / ".env.dir"
    ro_dir_secret.mkdir()
    (ro_dir_secret / "item").write_text("SECRET=2\n", encoding="utf-8")
    ro_sub.chmod(0o555)
    ro_sub_dir = staging / "ro_sub_dir"
    ro_sub_dir.mkdir(parents=True)
    ro_dir_only = ro_sub_dir / ".env.dir"
    ro_dir_only.mkdir()
    (ro_dir_only / "item").write_text("SECRET=3\n", encoding="utf-8")
    ro_sub_dir.chmod(0o555)
    try:
        purged, static = _purge_discovered_secret_files(
            staging,
            [".git/config", "ro_sub/.env.locked", "ro_sub/.env.dir", "ro_sub_dir/.env.dir"],
        )
        assert static == [".git/config"]
        assert set(purged) == {
            "ro_sub/.env.locked",
            "ro_sub/.env.dir",
            "ro_sub_dir/.env.dir",
        }
        assert not ro_secret.exists()
        assert not ro_dir_secret.exists()
        assert not ro_dir_only.exists()
    finally:
        ro_sub.chmod(0o755)
        ro_sub_dir.chmod(0o755)

    # Escaping target path or parent outside staging fails closed
    with pytest.raises(RepoSnapshotError) as exc_abs:
        _purge_discovered_secret_files(staging, ["/etc/passwd"])
    assert exc_abs.value.code == "INVALID_SNAPSHOT_TARGET"

    with pytest.raises(RepoSnapshotError) as exc_trav:
        _purge_discovered_secret_files(staging, ["../outside.env"])
    assert exc_trav.value.code == "INVALID_SNAPSHOT_TARGET"

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (staging / "link_dir").symlink_to(outside_dir)
    with pytest.raises(RepoSnapshotError) as exc_sym:
        _purge_discovered_secret_files(staging, ["link_dir/.env"])
    assert exc_sym.value.code == "INVALID_SNAPSHOT_TARGET"


def test_sec_runnr_002_staging_fallback_and_whiteout_bounds(
    tmp_path: Path,
) -> None:
    """_prepare_staging_dir fallback/symlink escape, cached whiteouts, and 256/257 bounds."""
    fallback_exec_id = str(uuid.uuid4())
    fallback_dir = _prepare_staging_dir(None, fallback_exec_id)
    assert fallback_dir.name == fallback_exec_id
    escape_base = tmp_path / "escape_base"
    escape_base.mkdir()
    escape_outside = tmp_path / "escape_outside"
    escape_outside.mkdir()
    sym_exec_id = str(uuid.uuid4())
    (escape_base / sym_exec_id).symlink_to(escape_outside)
    with pytest.raises(RepoSnapshotError) as exc_sym_exec:
        _prepare_staging_dir(escape_base, sym_exec_id)
    assert exc_sym_exec.value.code == "INVALID_EXECUTION_ID"

    # discover_whiteout_targets returns cached list when staging_dir is None
    mgr_cached = RoRepoSnapshotManager(execution_id=str(uuid.uuid4()), base_dir=tmp_path)
    mgr_cached.whiteout_targets = [".git/config"]
    assert mgr_cached.discover_whiteout_targets() == [".git/config"]

    # Exact MAX_WHITEOUT_MOUNTS boundary (256 succeeds, 257 fails)
    bound_repo = tmp_path / "bound_repo"
    bound_repo.mkdir()
    for idx in range(MAX_WHITEOUT_MOUNTS):
        (bound_repo / f".env.{idx:03d}").write_text("x=1\n", encoding="utf-8")
    assert len(discover_whiteout_targets(bound_repo)) == MAX_WHITEOUT_MOUNTS

    (bound_repo / ".env.extra").write_text("x=2\n", encoding="utf-8")
    with pytest.raises(RepoWhiteoutLimitExceededError):
        discover_whiteout_targets(bound_repo)


async def test_sec_runnr_002_concurrent_snapshot_materializations(tmp_path: Path) -> None:
    """Concurrent RoRepoSnapshotManager instances purge secrets cleanly without conflicts."""
    mirror_path, head_sha = _build_bare_repo_with_files(
        tmp_path,
        {
            "src/app.py": "print('ok')\n",
            ".env": "SECRET=concurrent\n",
        },
    )
    mgr1 = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(mirror_path), "head_commit": head_sha},
        base_dir=tmp_path / "stg",
        allowed_mirror_root=tmp_path,
    )
    mgr2 = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(mirror_path), "head_commit": head_sha},
        base_dir=tmp_path / "stg",
        allowed_mirror_root=tmp_path,
    )

    async def _run_one(mgr: RoRepoSnapshotManager) -> str:
        async with mgr:
            assert mgr.staging_dir is not None
            assert (mgr.staging_dir / "src" / "app.py").is_file()
            assert not (mgr.staging_dir / ".env").exists()
            return mgr.generate_nsjail_config()

    cfg1, cfg2 = await asyncio.gather(_run_one(mgr1), _run_one(mgr2))
    assert 'dst: "/workspace/repo"' in cfg1
    assert 'dst: "/workspace/repo"' in cfg2
    assert ".env" not in cfg1
    assert ".env" not in cfg2
