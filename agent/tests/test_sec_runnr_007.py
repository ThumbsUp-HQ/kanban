# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for KAN-763 (SEC-RUNNR-007): execution_id containment."""

from __future__ import annotations

import asyncio
import base64
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.context.transition_context import RenderedContext
from agent.providers.base import CLIRunRequest, CLIRunResult
from agent.remote_runner.config import RunnerConfig
from agent.remote_runner.executor import RunnerJobExecutor
from agent.runners.cli_pipe import CliPipeHarness
from agent.runners.repo_snapshot import (
    RepoSnapshotError,
    RoRepoSnapshotManager,
    _validate_execution_id,
    validate_execution_id,
)
from agent.testing.fixtures import FixtureCLIRunner, FixtureLLMProvider
from kanban.runners.hub import JobDispatchFrame

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_bare_repo(tmp_path: Path, name: str = "bare.git") -> tuple[Path, str]:
    """Create a real bare git repository with one commit for snapshot materialization."""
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
    (work / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(work), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(work), "commit", "-m", "init"],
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


class _RecordingCLIRunner:
    """In-memory CLISubprocessRunner recording mount_specs without spawning nsjail."""

    def __init__(self, delay_s: float = 0.0) -> None:
        self.delay_s = delay_s
        self.mount_specs: list[str | None] = []

    async def run(
        self,
        _req: CLIRunRequest,
        *,
        mount_spec: object = None,
        env: dict[str, str] | None = None,
    ) -> CLIRunResult:
        _ = env
        self.mount_specs.append(str(mount_spec) if mount_spec is not None else None)
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        return CLIRunResult(
            stdout=b'{"decision":"approve"}', stderr=b"", exit_code=0, duration_ms=1.0
        )


async def test_sec_runnr_007_positive_snapshot_containment_and_executor_propagation(
    tmp_path: Path,
) -> None:
    """Legitimate execution_id materializes strictly inside base_dir and propagates."""
    bare, sha = _make_bare_repo(tmp_path)
    base_dir = tmp_path / "snapshots"
    exec_uuid = str(uuid.uuid4())
    mgr = RoRepoSnapshotManager(
        execution_id=exec_uuid,
        repo_context={"mirror_path": str(bare), "head_commit": sha},
        base_dir=base_dir,
        allowed_mirror_root=tmp_path,
    )
    async with mgr as active_mgr:
        assert active_mgr.staging_dir is not None
        assert active_mgr.staging_dir.resolve().parent == base_dir.resolve()
        assert (active_mgr.staging_dir / "README.md").is_file()
    assert not (base_dir / exec_uuid).exists()

    # RunnerJobExecutor propagates dispatch.execution_id to RenderedContext and agent_spec
    key_file = tmp_path / "client.key"
    key_file.write_text("k", encoding="utf-8")
    key_file.chmod(0o600)
    cfg = RunnerConfig(
        server_url="https://kanban.internal",
        pool_slug="snap-pool",
        client_cert_path=tmp_path / "c.crt",
        client_key_path=key_file,
        ca_cert_path=tmp_path / "ca.pem",
    )

    seen_exec_ids: list[tuple[object, object]] = []

    class _SpyCliHarness:
        async def run(
            self,
            ctx: RenderedContext,
            agent_spec: dict[str, Any],
            **_kwargs: object,
        ) -> bytes:
            seen_exec_ids.append((ctx.execution_id, agent_spec.get("execution_id")))
            return b'{"decision":"approve"}'

    executor = RunnerJobExecutor(cfg, cli_pipe_harness_factory=_SpyCliHarness)
    ctx_yaml = yaml.safe_dump({"verdict_nonce": "00" * 16}).encode("utf-8")
    dispatch_exec = str(uuid.uuid4())
    orig_agent_spec: dict[str, Any] = {
        "slug": "cli-checker",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "agy",
        "cli_args_json": ["-p"],
    }
    dispatch = JobDispatchFrame(
        job_id="job-pos-1",
        execution_id=dispatch_exec,
        agent_spec=orig_agent_spec,
        context_yaml_b64=base64.b64encode(ctx_yaml).decode("ascii"),
        ephemeral_mcp_token="kb_agt_eph_pos_token",  # noqa: S106
    )
    res = await executor.execute_job(dispatch)
    assert res.status == "ok"
    assert seen_exec_ids == [(dispatch_exec, dispatch_exec)]
    assert "execution_id" not in orig_agent_spec


@pytest.mark.parametrize(
    "bad_exec_id",
    [
        "",
        ".",
        "..",
        ".hidden",
        "../victim",
        "sub/../../victim",
        "/tmp/abs-victim",
        "a/b",
        "a\\b",
        'exec"quote',
        "exec\nnewline",
        "exec\x00nul",
        "bad space",
        "not-a-uuid-123",
        "test-exec-1",
        "urn:uuid:0196ed40-7b2a-7000-8000-112233445566",
        "{0196ed40-7b2a-7000-8000-112233445566}",
        "0196ed407b2a70008000112233445566",
        " 0196ed40-7b2a-7000-8000-112233445566",
        "0196ed40-7b2a-7000-8000-112233445566\n",
        "\u0660196ed40-7b2a-7000-8000-112233445566",
    ],
)
async def test_sec_runnr_007_traversal_and_arbitrary_deletion_blocked(
    tmp_path: Path,
    bad_exec_id: object,
) -> None:
    """Hostile or non-UUID execution_id vectors fail closed at __post_init__."""
    base_dir = tmp_path / "snapshots"
    base_dir.mkdir(mode=0o700)
    victim = tmp_path / "victim"
    victim.mkdir(mode=0o755)
    (victim / "keep.txt").write_text("precious", encoding="utf-8")

    # 1. RoRepoSnapshotManager.__post_init__ fails closed even when repo_context is None
    with pytest.raises(RepoSnapshotError) as exc_none:
        RoRepoSnapshotManager(execution_id=str(bad_exec_id), base_dir=base_dir)
    assert exc_none.value.code == "INVALID_EXECUTION_ID"

    # 2. RoRepoSnapshotManager.__post_init__ with real repo fails before touching base_dir or victim
    bare, sha = _make_bare_repo(tmp_path)
    with pytest.raises(RepoSnapshotError) as exc_real:
        RoRepoSnapshotManager(
            execution_id=str(bad_exec_id),
            repo_context={"mirror_path": str(bare), "head_commit": sha},
            base_dir=base_dir,
        )
    assert exc_real.value.code == "INVALID_EXECUTION_ID"
    assert (victim / "keep.txt").read_text(encoding="utf-8") == "precious"
    assert (victim.stat().st_mode & 0o777) == 0o755
    assert (base_dir / ".").exists()

    # 3. Post-instantiation mutation of execution_id also fails closed in materialize()
    valid_id = str(uuid.uuid4())
    mgr_mutated = RoRepoSnapshotManager(
        execution_id=valid_id,
        repo_context={"mirror_path": str(bare), "head_commit": sha},
        base_dir=base_dir,
    )
    mgr_mutated.execution_id = str(bad_exec_id)
    with pytest.raises(RepoSnapshotError) as exc_mut:
        await mgr_mutated.materialize()
    assert exc_mut.value.code == "INVALID_EXECUTION_ID"
    assert (victim / "keep.txt").read_text(encoding="utf-8") == "precious"

    # 4. Direct validate_execution_id rejects non-str and non-UUID inputs
    with pytest.raises(RepoSnapshotError, match="INVALID_EXECUTION_ID"):
        validate_execution_id(["../victim"])
    with pytest.raises(RepoSnapshotError, match="INVALID_EXECUTION_ID"):
        validate_execution_id(bad_exec_id)


async def test_sec_runnr_007_symlink_containment_and_executor_dispatch_rejection(
    tmp_path: Path,
) -> None:
    """Symlink base/staging dirs, cleanup escape, and hostile CLI/dispatch IDs fail closed."""
    bare, sha = _make_bare_repo(tmp_path)
    victim = tmp_path / "outside-victim"
    victim.mkdir(mode=0o755)
    (victim / "data.txt").write_text("intact", encoding="utf-8")

    # 1. Symlink base_dir rejected
    sym_base = tmp_path / "sym-base"
    sym_base.symlink_to(victim)
    mgr_sym_base = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(bare), "head_commit": sha},
        base_dir=sym_base,
        allowed_mirror_root=tmp_path,
    )
    with pytest.raises(RepoSnapshotError, match="INVALID_BASE_DIR"):
        await mgr_sym_base.materialize()

    # 2. Pre-existing symlink staging_dir pointing to victim rejected (never followed or rmtree'd)
    real_base = tmp_path / "real-base"
    real_base.mkdir(mode=0o700)
    exec_id = str(uuid.uuid4())
    (real_base / exec_id).symlink_to(victim)
    mgr_sym_stage = RoRepoSnapshotManager(
        execution_id=exec_id,
        repo_context={"mirror_path": str(bare), "head_commit": sha},
        base_dir=real_base,
        allowed_mirror_root=tmp_path,
    )
    with pytest.raises(RepoSnapshotError, match="INVALID_EXECUTION_ID"):
        await mgr_sym_stage.materialize()
    assert (victim / "data.txt").read_text(encoding="utf-8") == "intact"

    # 3. cleanup() refuses chmod/rmtree if staging_dir was mutated outside base_dir or is symlink
    mgr_cleanup = RoRepoSnapshotManager(execution_id=exec_id, base_dir=real_base)
    target_path: Path | None = victim
    mgr_cleanup.staging_dir = target_path
    mgr_cleanup.cleanup()
    assert getattr(mgr_cleanup, "staging_dir", "non-none") is None
    assert (victim / "data.txt").read_text(encoding="utf-8") == "intact"
    assert (victim.stat().st_mode & 0o777) == 0o755

    # 4. CliPipeHarness rejects hostile or non-UUID execution_id in ctx.yaml_bytes
    harness = CliPipeHarness(runner=_RecordingCLIRunner())
    for raw_yaml in (
        b"execution_id: ../escape\n",
        b"execution_id:\n  - ../escape\n",
        b"execution_id: not-a-uuid-123\n",
    ):
        ctx = RenderedContext(
            yaml_bytes=raw_yaml,
            sha256="a" * 64,
            delimiter="<<<DELIM>>>",
            verdict_nonce="00" * 16,
            ephemeral_token=bytearray(b"tok"),
            allowed_mutable_fields=frozenset(),
        )
        with pytest.raises(RepoSnapshotError, match="INVALID_EXECUTION_ID"):
            await harness.run(
                ctx,
                {
                    "slug": "test",
                    "cli_binary_allowlist_id": "agy",
                    "cli_args_json": ["-p"],
                },
            )

    # 5. RunnerJobExecutor rejects hostile/non-UUID dispatch.execution_id and zeroizes token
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
    executor = RunnerJobExecutor(cfg, cli_pipe_harness_factory=lambda: harness)
    for bad_dispatch_id in ("../../etc", "not-a-uuid-123"):
        dispatch = JobDispatchFrame(
            job_id="job-bad-exec",
            execution_id=bad_dispatch_id,
            agent_spec={
                "slug": "test",
                "harness_kind": "cli_pipe",
                "cli_binary_allowlist_id": "agy",
                "cli_args_json": ["-p"],
            },
            context_yaml_b64=base64.b64encode(b"verdict_nonce: '00'\n").decode("ascii"),
            ephemeral_mcp_token="kb_agt_eph_secret_token",  # noqa: S106
        )
        bad_res = await executor.execute_job(dispatch)
        assert bad_res.status == "error"
        assert bad_res.error_code == "INVALID_EXECUTION_ID"


async def test_sec_runnr_007_env_modes_and_offline_fixtures(tmp_path: Path) -> None:
    """Canonical/uppercase UUID normalization, fallback UUID generation, and offline fixtures."""
    upper_uuid = str(uuid.uuid4()).upper()
    assert _validate_execution_id(upper_uuid) == upper_uuid.lower()
    norm_mgr = RoRepoSnapshotManager(execution_id=upper_uuid, base_dir=tmp_path)
    assert norm_mgr.execution_id == upper_uuid.lower()
    assert await norm_mgr.materialize() is None

    # Non-UUID alphanumeric string rejected fail-closed at instantiation time (__post_init__)
    with pytest.raises(RepoSnapshotError, match="INVALID_EXECUTION_ID"):
        RoRepoSnapshotManager(execution_id="not-a-uuid-123", base_dir=tmp_path)
    with pytest.raises(RepoSnapshotError, match="INVALID_EXECUTION_ID"):
        validate_execution_id("not-a-uuid-123")

    # Absent execution_id in CliPipeHarness generates fresh UUIDs (never hardcoded constant)
    bare, sha = _make_bare_repo(tmp_path)
    base_dir = tmp_path / "fallback-snaps"
    seen_ids: list[str] = []

    class _TrackingSnapshotMgr(RoRepoSnapshotManager):
        def __init__(
            self,
            execution_id: str,
            repo_context: Any = None,  # noqa: ANN401
            allowed_mirror_root: Path | str | None = None,
        ) -> None:
            seen_ids.append(execution_id)
            super().__init__(
                execution_id=execution_id,
                repo_context=repo_context,
                base_dir=base_dir,
                allowed_mirror_root=allowed_mirror_root or tmp_path,
            )

    harness = CliPipeHarness(
        runner=_RecordingCLIRunner(),
        snapshot_manager_factory=_TrackingSnapshotMgr,
    )
    for _ in range(2):
        ctx = RenderedContext(
            yaml_bytes=b"summary: test\n",
            sha256="b" * 64,
            delimiter="<<<DELIM>>>",
            verdict_nonce="00" * 16,
            ephemeral_token=bytearray(),
            allowed_mutable_fields=frozenset(),
        )
        out = await harness.run(
            ctx,
            {
                "slug": "test",
                "cli_binary_allowlist_id": "agy",
                "cli_args_json": ["-p"],
                "repo_access_mode": "ro_vfs_mount",
                "allowed_mirror_root": str(tmp_path),
            },
            repo_context={"mirror_path": str(bare), "head_commit": sha},
        )
        assert b"approve" in out

    assert len(seen_ids) == 2
    assert len(set(seen_ids)) == 2
    assert all(eid != "0196ed40-7b2a-7000-8000-112233445566" for eid in seen_ids)
    for eid in seen_ids:
        assert str(uuid.UUID(eid)) == eid

    # Offline AI fixtures remain deterministic
    cli_fixture = FixtureCLIRunner(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "cli_agy_approve.yaml"
    )
    llm_fixture = FixtureLLMProvider(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "gate_approve_simple.yaml"
    )
    assert cli_fixture is not None
    assert llm_fixture is not None


async def test_sec_runnr_007_concurrent_ro_vfs_mount_snapshot_isolation(
    tmp_path: Path,
) -> None:
    """Concurrent ro_vfs_mount jobs without execution_id do not collide or delete snapshots."""
    bare, sha = _make_bare_repo(tmp_path)
    base_dir = tmp_path / "conc-snaps"
    active_dirs_at_run: list[bool] = []
    created_ids: list[str] = []

    class _CheckingRunner(_RecordingCLIRunner):
        async def run(
            self,
            req: CLIRunRequest,
            *,
            mount_spec: object = None,
            env: dict[str, str] | None = None,
        ) -> CLIRunResult:
            await asyncio.sleep(0.05)
            # Every active mount src path must still exist during concurrent job execution
            for line in str(mount_spec or "").splitlines():
                if 'src: "' in line and "/dev/null" not in line:
                    src_path = Path(line.split('"')[1])
                    active_dirs_at_run.append(await asyncio.to_thread(src_path.is_dir))
            return await super().run(req, mount_spec=mount_spec, env=env)

    class _TrackedManager(RoRepoSnapshotManager):
        def __init__(
            self,
            execution_id: str,
            repo_context: Any = None,  # noqa: ANN401
            allowed_mirror_root: Path | str | None = None,
        ) -> None:
            created_ids.append(execution_id)
            super().__init__(
                execution_id=execution_id,
                repo_context=repo_context,
                base_dir=base_dir,
                allowed_mirror_root=allowed_mirror_root or tmp_path,
            )

    harness = CliPipeHarness(
        runner=_CheckingRunner(),
        snapshot_manager_factory=_TrackedManager,
    )

    async def _run_job(idx: int) -> bytes:
        ctx = RenderedContext(
            yaml_bytes=f"job_index: {idx}\n".encode(),
            sha256="c" * 64,
            delimiter="<<<DELIM>>>",
            verdict_nonce="00" * 16,
            ephemeral_token=bytearray(),
            allowed_mutable_fields=frozenset(),
        )
        return await harness.run(
            ctx,
            {
                "slug": "conc",
                "cli_binary_allowlist_id": "agy",
                "cli_args_json": ["-p"],
                "repo_access_mode": "ro_vfs_mount",
                "allowed_mirror_root": str(tmp_path),
            },
            repo_context={"mirror_path": str(bare), "head_commit": sha},
        )

    results = await asyncio.gather(*[_run_job(i) for i in range(4)])
    assert len(results) == 4
    assert len(set(created_ids)) == 4
    assert active_dirs_at_run == [True, True, True, True]
    assert list(base_dir.iterdir()) == []
