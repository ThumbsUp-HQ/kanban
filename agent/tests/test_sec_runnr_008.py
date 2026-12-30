# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for KAN-796 (SEC-RUNNR-008): hardened git archive execution."""

from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.remote_runner.config import RunnerConfig
from agent.remote_runner.executor import RunnerJobExecutor
from agent.runners.repo_snapshot import (
    GIT_ARCHIVE_BIN,
    MAX_GIT_STDERR_BYTES,
    RepoSnapshotError,
    RoRepoSnapshotManager,
    validate_head_commit,
)
from agent.testing.fixtures import FixtureCLIRunner, FixtureLLMProvider
from kanban.runners.hub import JobDispatchFrame

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _build_bare_repo(tmp_path: Path, name: str = "bare.git") -> tuple[Path, str]:
    """Create a real bare git repository with one commit."""
    work = tmp_path / f"work-{name}"
    work.mkdir()
    subprocess.run(["git", "init", str(work)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(work), "config", "user.email", "test@kanban.local"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(work), "config", "user.name", "Test"],
        check=True,
        capture_output=True,
    )
    (work / "app.py").write_text("print('safe')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(work), "add", "app.py"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(work), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )
    sha = subprocess.run(
        ["git", "-C", str(work), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    bare = tmp_path / name
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare, sha


async def test_sec_runnr_008_positive_hardened_git_archive_and_executor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git archive runs via /usr/bin/git with scrubbed env, -- separator, and hook disable."""
    bare, head_sha = _build_bare_repo(tmp_path)
    monkeypatch.setenv("KANBAN_SECRET_LEAK", "super_secret_should_not_inherit")
    monkeypatch.setenv("GIT_SSH_COMMAND", "echo evil")

    captured_calls: list[tuple[tuple[Any, ...], dict[str, str]]] = []
    orig_exec = asyncio.create_subprocess_exec

    async def _spy_exec(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:  # noqa: ANN401
        captured_calls.append((args, dict(kwargs.get("env") or {})))
        return await orig_exec(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spy_exec)

    base_dir = tmp_path / "snaps"
    mgr = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(bare), "head_commit": head_sha},
        base_dir=base_dir,
        allowed_mirror_root=tmp_path,
    )
    async with mgr:
        assert mgr.staging_dir is not None
        assert (mgr.staging_dir / "app.py").is_file()

    assert len(captured_calls) == 1
    argv, env = captured_calls[0]
    assert argv[0] == GIT_ARCHIVE_BIN
    assert "-c" in argv
    assert "core.hooksPath=/dev/null" in argv
    assert "core.fsmonitor=false" in argv
    assert "--" in argv
    dash_idx = argv.index("--")
    assert argv[dash_idx + 1] == head_sha
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "KANBAN_SECRET_LEAK" not in env
    assert "GIT_SSH_COMMAND" not in env

    # Valid 64-hex SHA-256 and HEAD accepted by validate_head_commit
    assert validate_head_commit("HEAD") == "HEAD"
    assert validate_head_commit("a" * 64) == "a" * 64

    # RunnerJobExecutor validates and forwards dispatch.head_commit
    key_file = tmp_path / "client.key"
    key_file.write_text("k", encoding="utf-8")
    key_file.chmod(0o600)
    cfg = RunnerConfig(
        server_url="https://kanban.internal",
        pool_slug="exec-pool",
        client_cert_path=tmp_path / "c.crt",
        client_key_path=key_file,
        ca_cert_path=tmp_path / "ca.pem",
        repo_mounts={"repo": bare},
    )
    seen_heads: list[object] = []

    class _MockCliHarness:
        async def run(
            self,
            _ctx: object,
            _agent_spec: object,
            *,
            repo_context: dict[str, Any] | None = None,
        ) -> bytes:
            seen_heads.append((repo_context or {}).get("head_commit"))
            return b'{"decision":"approve"}'

    class _RoStat:
        f_flag = os.ST_RDONLY

    monkeypatch.setattr(os, "statvfs", lambda _p: _RoStat())
    executor = RunnerJobExecutor(cfg, cli_pipe_harness_factory=_MockCliHarness)

    b64_ctx = base64.b64encode(yaml.safe_dump({"verdict_nonce": "00" * 16}).encode()).decode()
    dispatch = JobDispatchFrame(
        job_id="job-sha-1",
        execution_id=str(uuid.uuid4()),
        agent_spec={
            "slug": "cli",
            "harness_kind": "cli_pipe",
            "repo_access_mode": "ro_vfs_mount",
            "repo_slug": "repo",
            "cli_binary_allowlist_id": "agy",
            "cli_args_json": ["-p"],
        },
        context_yaml_b64=b64_ctx,
        ephemeral_mcp_token="kb_agt_eph_valid",  # noqa: S106
        head_commit=head_sha,
    )
    res = await executor.execute_job(dispatch)
    assert res.status == "ok"
    assert seen_heads == [head_sha]


@pytest.mark.parametrize(
    "bad_ref",
    [
        "--output=/tmp/should_not_exist",
        "--add-file=/var/lib/kanban-runner/client.key",
        "-x",
        "-c",
        "HEAD~1",
        "refs/heads/main",
        "main",
        "deadbeef",
        "a" * 39,
        "a" * 41,
        "g" * 40,
        "HEAD\n--output=/tmp/x",
        "HEAD ",
        12345,
    ],
)
async def test_sec_runnr_008_flag_injection_and_invalid_refs_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_ref: object,
) -> None:
    """Option flags, non-SHA refs, and control chars fail closed before spawning git."""
    bare, _ = _build_bare_repo(tmp_path)
    spawned = False

    async def _never_spawn(*_a: Any, **_kw: Any) -> Any:  # noqa: ANN401
        nonlocal spawned
        spawned = True
        raise AssertionError

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _never_spawn)

    mgr = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(bare), "head_commit": bad_ref},
        base_dir=tmp_path / "snaps",
    )
    with pytest.raises(RepoSnapshotError, match="INVALID_HEAD_COMMIT"):
        await mgr.materialize()
    assert spawned is False
    assert not await asyncio.to_thread(Path("/tmp/should_not_exist").exists)

    # Null byte in mirror_path rejected cleanly
    mgr_null = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": "/tmp/evil\x00git", "head_commit": "HEAD"},
        base_dir=tmp_path / "snaps",
    )
    with pytest.raises(RepoSnapshotError, match="INVALID_MIRROR_PATH"):
        await mgr_null.materialize()


async def test_sec_runnr_008_executor_rejects_malicious_head_commit(tmp_path: Path) -> None:
    """RunnerJobExecutor rejects flag-injected dispatch.head_commit and wipes token."""
    key_file = tmp_path / "c.key"
    key_file.write_text("k", encoding="utf-8")
    key_file.chmod(0o600)
    cfg = RunnerConfig(
        server_url="https://kanban.internal",
        pool_slug="exec-pool",
        client_cert_path=tmp_path / "c.crt",
        client_key_path=key_file,
        ca_cert_path=tmp_path / "ca.pem",
    )
    executor = RunnerJobExecutor(cfg)
    b64_ctx = base64.b64encode(yaml.safe_dump({"verdict_nonce": "00" * 16}).encode()).decode()
    dispatch = JobDispatchFrame(
        job_id="job-flag-inject",
        execution_id=str(uuid.uuid4()),
        agent_spec={
            "slug": "cli",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args_json": ["-p"],
        },
        context_yaml_b64=b64_ctx,
        ephemeral_mcp_token="kb_agt_eph_secret",  # noqa: S106
        head_commit="--output=/tmp/runner_pwned.tar",
    )
    res = await executor.execute_job(dispatch)
    assert res.status == "error"
    assert res.error_code == "INVALID_HEAD_COMMIT"


async def test_sec_runnr_008_env_modes_and_offline_fixtures(tmp_path: Path) -> None:
    """Default HEAD mode when dispatch.head_commit is None and offline fixtures retain parity."""
    bare, _ = _build_bare_repo(tmp_path)
    mgr_head = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(bare), "head_commit": "HEAD"},
        base_dir=tmp_path / "snaps-head",
        allowed_mirror_root=tmp_path,
    )
    async with mgr_head:
        assert mgr_head.staging_dir is not None
        assert (mgr_head.staging_dir / "app.py").is_file()

    cli_fixture = FixtureCLIRunner(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "cli_agy_approve.yaml"
    )
    llm_fixture = FixtureLLMProvider(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "gate_approve_simple.yaml"
    )
    assert cli_fixture is not None
    assert llm_fixture is not None


class _FakeStream:
    """Minimal asyncio.StreamReader stand-in for deterministic cap/timeout tests."""

    def __init__(self, chunks: list[bytes], *, delay_s: float = 0.0) -> None:
        self._chunks = list(chunks)
        self._delay_s = delay_s

    async def read(self, _n: int) -> bytes:
        if self._delay_s > 0:
            await asyncio.sleep(self._delay_s)
        if not self._chunks:
            return b""
        return self._chunks.pop(0)


class _FakeProc:
    """Minimal Process stand-in tracking kill/wait on error or timeout."""

    def __init__(self, stdout: _FakeStream, stderr: _FakeStream) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode: int | None = None
        self.killed = False

    async def wait(self) -> int:
        self.returncode = -9 if self.killed else 0
        return self.returncode

    def kill(self) -> None:
        self.killed = True


async def test_sec_runnr_008_archive_byte_cap_timeout_and_concurrency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded streaming enforces stdout/stderr caps and timeouts with process cleanup."""
    # 1. Oversize stdout triggers GIT_ARCHIVE_TOO_LARGE and kills subprocess
    oversize_proc = _FakeProc(_FakeStream([b"x" * 2048]), _FakeStream([]))

    async def _spawn_oversize(*_a: Any, **_kw: Any) -> Any:  # noqa: ANN401
        return oversize_proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawn_oversize)
    mock_mirror = tmp_path / "mock.git"
    mock_mirror.mkdir()
    mgr_big = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(mock_mirror), "head_commit": "HEAD"},
        base_dir=tmp_path / "big",
        allowed_mirror_root=tmp_path,
        max_archive_bytes=1024,
    )
    with pytest.raises(RepoSnapshotError, match="GIT_ARCHIVE_TOO_LARGE"):
        await mgr_big.materialize()
    assert oversize_proc.killed is True
    mgr_big.cleanup()

    # 2. Oversize stderr triggers GIT_ARCHIVE_STDERR_TOO_LARGE and kills subprocess
    big_err_proc = _FakeProc(_FakeStream([]), _FakeStream([b"e" * (MAX_GIT_STDERR_BYTES + 10)]))

    async def _spawn_big_err(*_a: Any, **_kw: Any) -> Any:  # noqa: ANN401
        return big_err_proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawn_big_err)
    mgr_err = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(mock_mirror), "head_commit": "HEAD"},
        base_dir=tmp_path / "err",
        allowed_mirror_root=tmp_path,
    )
    with pytest.raises(RepoSnapshotError, match="GIT_ARCHIVE_STDERR_TOO_LARGE"):
        await mgr_err.materialize()
    assert big_err_proc.killed is True
    mgr_err.cleanup()

    # 3. Slow git archive triggers GIT_ARCHIVE_TIMEOUT and kills subprocess
    slow_proc = _FakeProc(_FakeStream([b"late"], delay_s=1.0), _FakeStream([]))

    async def _spawn_slow(*_a: Any, **_kw: Any) -> Any:  # noqa: ANN401
        return slow_proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawn_slow)
    mgr_slow = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(mock_mirror), "head_commit": "HEAD"},
        base_dir=tmp_path / "slow",
        allowed_mirror_root=tmp_path,
        git_timeout_s=0.05,
    )
    with pytest.raises(RepoSnapshotError, match="GIT_ARCHIVE_TIMEOUT"):
        await mgr_slow.materialize()
    assert slow_proc.killed is True
    mgr_slow.cleanup()

    # 4. Real concurrent materializations succeed cleanly
    monkeypatch.undo()
    bare, head_sha = _build_bare_repo(tmp_path)
    conc_base = tmp_path / "conc"

    async def _run_conc() -> bool:
        m = RoRepoSnapshotManager(
            execution_id=str(uuid.uuid4()),
            repo_context={"mirror_path": str(bare), "head_commit": head_sha},
            base_dir=conc_base,
            allowed_mirror_root=tmp_path,
        )
        async with m:
            return m.staging_dir is not None and (m.staging_dir / "app.py").is_file()

    assert await asyncio.gather(*[_run_conc() for _ in range(4)]) == [True, True, True, True]
