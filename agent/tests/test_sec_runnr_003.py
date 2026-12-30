# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and regression tests for SEC-RUNNR-003 (KAN-668).

Covers fail-closed regular-file (/dev/null) and directory (tmpfs) whiteouts
with mandatory: true, case-insensitive secret discovery, and intra-archive /
on-disk hardlink bypass neutralization in RoRepoSnapshotManager.
"""

from __future__ import annotations

import asyncio
import io
import os
import subprocess
import tarfile
import uuid
from pathlib import Path

import pytest

from agent.context.transition_context import RepoContext, build_transition_context
from agent.runners.cli_pipe import CliPipeHarness
from agent.runners.repo_snapshot import (
    MAX_WHITEOUT_MOUNTS,
    RepoWhiteoutLimitExceededError,
    RoRepoSnapshotManager,
    _extract_tar_snapshot,
    _purge_discovered_secret_files,
    _sweep_hardlink_aliases,
    discover_whiteout_targets,
)
from agent.testing.fixtures import FixtureCLIRunner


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
        ["git", "commit", "-m", "seed repo"],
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


async def test_sec_runnr_003_positive_mandatory_devnull_and_tmpfs_mounts(
    tmp_path: Path,
) -> None:
    """Regular-file whiteouts bind /dev/null and directory whiteouts mount tmpfs, all mandatory."""
    mirror_path, head_sha = _build_bare_repo_with_files(
        tmp_path,
        {
            "src/app.py": "print('ok')\n",
            ".env": "SECRET=1\n",
        },
    )
    mgr = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(mirror_path), "head_commit": head_sha},
        base_dir=tmp_path / "staging",
        allowed_mirror_root=tmp_path,
    )
    async with mgr:
        cfg = mgr.generate_nsjail_config()
        assert "mandatory: false" not in cfg
        assert "mandatory: true" in cfg
        assert 'src: "/dev/null"\n    dst: "/workspace/repo/.git/config"\n    is_bind: true' in cfg
        assert 'dst: "/workspace/repo/.git/hooks"\n    fstype: "tmpfs"' in cfg

    # Direct generate_nsjail_config on a real directory with regular files and dir targets
    live_dir = tmp_path / "live_repo"
    live_dir.mkdir()
    (live_dir / ".env").write_text("A=1\n", encoding="utf-8")
    (live_dir / "id_rsa.pem").write_text("KEY\n", encoding="utf-8")
    (live_dir / ".git").mkdir()
    (live_dir / ".git" / "config").write_text("", encoding="utf-8")
    (live_dir / ".git" / "hooks").mkdir()

    targets = discover_whiteout_targets(live_dir)
    live_cfg = mgr.generate_nsjail_config(staging_path=live_dir, whiteout_targets=targets)
    assert "mandatory: false" not in live_cfg
    assert 'src: "/dev/null"\n    dst: "/workspace/repo/.env"' in live_cfg
    assert 'src: "/dev/null"\n    dst: "/workspace/repo/id_rsa.pem"' in live_cfg
    assert 'src: "/dev/null"\n    dst: "/workspace/repo/.git/config"' in live_cfg
    assert 'dst: "/workspace/repo/.git/hooks"\n    fstype: "tmpfs"' in live_cfg


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-RUNNR-003 Negative Security Invariants)
# ---------------------------------------------------------------------------


async def test_sec_runnr_003_case_insensitive_secret_discovery_and_purge(
    tmp_path: Path,
) -> None:
    """Uppercase/mixed-case .ENV, *.PEM, *.KEY, and .ENV*/ dirs are discovered and purged."""
    mirror_path, head_sha = _build_bare_repo_with_files(
        tmp_path,
        {
            "src/legit.py": "print('safe')\n",
            ".ENV": "UPPER_ENV=secret\n",
            "config/.Env.Production": "MIXED_ENV=secret\n",
            "certs/CA.PEM": "UPPER PEM\n",
            "keys/Signing.Key": "MIXED KEY\n",
            ".ENV.DIR/nested_secret.txt": "DIR SECRET\n",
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
        assert not (mgr.staging_dir / ".ENV").exists()
        assert not (mgr.staging_dir / "config" / ".Env.Production").exists()
        assert not (mgr.staging_dir / "certs" / "CA.PEM").exists()
        assert not (mgr.staging_dir / "keys" / "Signing.Key").exists()
        assert not (mgr.staging_dir / ".ENV.DIR").exists()
        assert {
            ".ENV",
            ".ENV.DIR",
            "certs/CA.PEM",
            "config/.Env.Production",
            "keys/Signing.Key",
        }.issubset(set(mgr.purged_secret_targets))


async def test_sec_runnr_003_tar_intra_archive_hardlinks_and_symlinks_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Intra-archive tar hardlinks and symlinks aliasing secret files are blocked at extraction."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        legit_data = b"print('legit')\n"
        ti_legit = tarfile.TarInfo("src/legit.py")
        ti_legit.size = len(legit_data)
        ti_legit.mode = 0o644
        tf.addfile(ti_legit, io.BytesIO(legit_data))

        env_data = b"MASTER_SECRET=do_not_leak\n"
        ti_env = tarfile.TarInfo(".ENV")
        ti_env.size = len(env_data)
        ti_env.mode = 0o600
        tf.addfile(ti_env, io.BytesIO(env_data))

        # Intra-archive hardlink pointing to .ENV under an innocent filename
        ti_hardlink = tarfile.TarInfo("src/harmless_alias.txt")
        ti_hardlink.type = tarfile.LNKTYPE
        ti_hardlink.linkname = ".ENV"
        tf.addfile(ti_hardlink)

        # Symlink pointing to .ENV
        ti_symlink = tarfile.TarInfo("src/sym_alias.txt")
        ti_symlink.type = tarfile.SYMTYPE
        ti_symlink.linkname = "../.ENV"
        tf.addfile(ti_symlink)

    tar_bytes = buf.getvalue()

    # Direct _extract_tar_snapshot verification
    direct_staging = tmp_path / "direct_staging"
    direct_staging.mkdir()
    _extract_tar_snapshot(tar_bytes, direct_staging)
    assert (direct_staging / "src" / "legit.py").is_file()
    assert not (direct_staging / "src" / "harmless_alias.txt").exists()
    assert not (direct_staging / "src" / "sym_alias.txt").exists()

    # End-to-end RoRepoSnapshotManager.materialize() verification with tar stream
    class _FakeArchiveProc:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return tar_bytes, b""

    async def _fake_exec(*_args: object, **_kwargs: object) -> _FakeArchiveProc:
        return _FakeArchiveProc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _fake_exec)
    fake_mirror = tmp_path / "fake.git"
    fake_mirror.mkdir()
    mgr = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context={"mirror_path": str(fake_mirror), "head_commit": "HEAD"},
        base_dir=tmp_path / "mgr_staging",
        allowed_mirror_root=tmp_path,
    )
    async with mgr:
        assert mgr.staging_dir is not None
        assert (mgr.staging_dir / "src" / "legit.py").is_file()
        assert not (mgr.staging_dir / ".ENV").exists()
        assert not (mgr.staging_dir / "src" / "harmless_alias.txt").exists()
        assert not (mgr.staging_dir / "src" / "sym_alias.txt").exists()


def test_sec_runnr_003_on_disk_hardlink_inode_sweep_unlinks_all_aliases(tmp_path: Path) -> None:
    """Any non-secret file sharing an inode with a discovered secret file or dir is unlinked."""
    staging = tmp_path / "staging"
    (staging / "src").mkdir(parents=True)
    (staging / "src" / "legit.py").write_text("print('keep')\n", encoding="utf-8")

    # Secret file + hardlink alias under innocent path
    secret_file = staging / ".env"
    secret_file.write_text("SECRET=inode_1\n", encoding="utf-8")
    alias_file = staging / "src" / "innocent.txt"
    os.link(secret_file, alias_file)

    # Secret inside .env.dir + hardlink alias + symlink inside .env.dir (must not fail)
    secret_dir = staging / ".ENV.dir"
    secret_dir.mkdir()
    nested_secret = secret_dir / "nested.key"
    nested_secret.write_text("SECRET=inode_2\n", encoding="utf-8")
    nested_alias = staging / "src" / "innocent_from_dir.txt"
    os.link(nested_secret, nested_alias)
    (secret_dir / "dangling_sym").symlink_to("/nonexistent")
    (staging / "src" / "sym_skip").symlink_to("legit.py")

    targets = discover_whiteout_targets(staging)
    aliases: list[str] = []
    purged, _ = _purge_discovered_secret_files(staging, targets, purged_aliases=aliases)

    assert ".env" in purged
    assert ".ENV.dir" in purged
    assert not secret_file.exists()
    assert not alias_file.exists()
    assert not secret_dir.exists()
    assert not nested_alias.exists()
    assert (staging / "src" / "legit.py").is_file()
    assert set(aliases) == {"src/innocent.txt", "src/innocent_from_dir.txt"}
    assert _sweep_hardlink_aliases(staging, set()) == []


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_sec_runnr_003_placeholder_path_and_harness_compatibility(tmp_path: Path) -> None:
    """Placeholder paths classify regular files vs .git/hooks and harness runs cleanly."""
    mgr = RoRepoSnapshotManager(execution_id=str(uuid.uuid4()), base_dir=tmp_path)
    cfg = mgr.generate_nsjail_config(
        staging_path=Path("/nonexistent/custom/repo"),
        whiteout_targets=[".env", ".git/config", ".git/hooks"],
    )
    assert "mandatory: false" not in cfg
    assert 'src: "/dev/null"\n    dst: "/workspace/repo/.env"' in cfg
    assert 'src: "/dev/null"\n    dst: "/workspace/repo/.git/config"' in cfg
    assert 'dst: "/workspace/repo/.git/hooks"\n    fstype: "tmpfs"' in cfg

    # End-to-end CliPipeHarness with uppercase secret files
    mirror_path, head_sha = _build_bare_repo_with_files(
        tmp_path,
        {"src/app.py": "print('ok')\n", ".ENV": "TOKEN=abc\n", "KEY.PEM": "PEM\n"},
    )
    repo_dict = {"mirror_path": str(mirror_path), "head_commit": head_sha}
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
        issue={"key": "KAN-668", "summary": "Test", "description_markdown": "Desc"},
        agent_def=agent_def,
        repo_context=RepoContext(
            mount_path="/workspace/repo", access="read-only", head_commit=head_sha
        ),
        mcp_urls={
            "agent_url": "https://kanban.internal/mcp/agent",
            "docs_url": "https://kanban.internal/mcp/docs",
        },
    )
    try:
        out = await harness.run(ctx, agent_def, repo_context=repo_dict)
        assert b'"decision": "approve"' in out
        assert "mandatory: false" not in str(runner.mount_spec)
    finally:
        ctx.destroy()


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_sec_runnr_003_case_insensitive_bounds_and_concurrency(tmp_path: Path) -> None:
    """256 uppercase secret boundary passes, 257 fails closed, concurrent runs stay isolated."""
    bound_dir = tmp_path / "bound_upper"
    bound_dir.mkdir()
    for idx in range(MAX_WHITEOUT_MOUNTS):
        (bound_dir / f".ENV.{idx:03d}").write_text("x=1\n", encoding="utf-8")
    assert len(discover_whiteout_targets(bound_dir)) == MAX_WHITEOUT_MOUNTS

    (bound_dir / "EXTRA.PEM").write_text("x=2\n", encoding="utf-8")
    with pytest.raises(RepoWhiteoutLimitExceededError):
        discover_whiteout_targets(bound_dir)

    mirror_path, head_sha = _build_bare_repo_with_files(
        tmp_path,
        {"src/main.py": "print('ok')\n", ".ENV": "S=1\n", "CERT.PEM": "P\n"},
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

    async def _run(mgr: RoRepoSnapshotManager) -> str:
        async with mgr:
            assert mgr.staging_dir is not None
            assert not (mgr.staging_dir / ".ENV").exists()
            assert not (mgr.staging_dir / "CERT.PEM").exists()
            return mgr.generate_nsjail_config()

    cfg1, cfg2 = await asyncio.gather(_run(mgr1), _run(mgr2))
    assert "mandatory: false" not in cfg1
    assert "mandatory: false" not in cfg2
