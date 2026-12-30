# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for RoRepoSnapshotManager and discover_whiteout_targets (KB-P5-21, S14.3)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from agent.runners.repo_snapshot import (
    RepoSnapshotError,
    RepoWhiteoutLimitExceededError,
    RoRepoSnapshotManager,
    discover_whiteout_targets,
    validate_mirror_containment,
)


async def test_case_4_ro_repo_snapshot_and_whiteouts(
    bare_git_fixture: tuple[Path, str], tmp_path: Path
) -> None:
    """Test Case 4: 4-layer :ro mount + whiteouts and escaping symlink rejection."""
    mirror_path, head_commit = bare_git_fixture
    staging_base = tmp_path / "staging_base"
    staging_base.mkdir()

    repo_context = {
        "mount_path": "/workspace/repo",
        "access": "read-only",
        "head_commit": head_commit,
        "mirror_path": str(mirror_path),
    }

    exec_id = str(uuid.uuid4())
    manager = RoRepoSnapshotManager(
        execution_id=exec_id,
        repo_context=repo_context,
        base_dir=staging_base,
        allowed_mirror_root=mirror_path.parent,
    )

    async with manager:
        assert manager.staging_dir is not None
        assert manager.staging_dir.exists()

        # Permissions check: snapshot root 0555
        st_mode = manager.staging_dir.stat().st_mode & 0o777
        assert st_mode == 0o555

        # Verify symlink was stripped/rejected by tarfile data filter
        assert not (manager.staging_dir / "escape").exists()

        # Verify regular files extracted and secret files physically unlinked (SEC-RUNNR-002)
        assert (manager.staging_dir / "src" / "app.py").exists()
        assert not (manager.staging_dir / ".env").exists()
        assert not (manager.staging_dir / "config" / ".env.local").exists()
        assert not (manager.staging_dir / "tls" / "private.key").exists()
        assert not (manager.staging_dir / "certs" / "ca.pem").exists()
        assert set(manager.purged_secret_targets) == {
            ".env",
            "config/.env.local",
            "tls/private.key",
            "certs/ca.pem",
        }

        # Verify stub .git metadata
        git_dir = manager.staging_dir / ".git"
        assert git_dir.exists()
        assert (git_dir / "HEAD").read_text(encoding="utf-8") == f"{head_commit}\n"
        assert (git_dir / "config").exists()
        assert (git_dir / "hooks").is_dir()

        # Verify remaining static whiteout targets (.git/config and .git/hooks)
        targets = manager.discover_whiteout_targets()
        assert set(targets) == {".git/config", ".git/hooks"}

        # Verify generated nsjail config
        config_text = manager.generate_nsjail_config()
        assert 'dst: "/workspace/repo"' in config_text
        assert "MS_RDONLY" in config_text
        assert "MS_NOEXEC" in config_text
        assert "MS_NOSUID" in config_text
        assert "MS_NODEV" in config_text

        # Verify 0000 whiteout entries for static git targets and absence of deleted secrets
        assert 'dst: "/workspace/repo/.git/config"' in config_text
        assert 'dst: "/workspace/repo/.git/hooks"' in config_text
        assert 'dst: "/workspace/repo/.env"' not in config_text
        assert 'dst: "/workspace/repo/config/.env.local"' not in config_text
        assert 'dst: "/workspace/repo/tls/private.key"' not in config_text
        assert 'dst: "/workspace/repo/certs/ca.pem"' not in config_text
        assert "mode=0000" in config_text

    # After context exit, staging directory is deleted
    assert not (staging_base / exec_id).exists()


def test_discover_whiteout_targets_boundary_limit_exceeded(tmp_path: Path) -> None:
    """Test Case 6: Repo with > 256 secret files raises REPO_WHITEOUT_LIMIT_EXCEEDED."""
    repo_dir = tmp_path / "oversize_secrets"
    repo_dir.mkdir()

    # Create 257 .env.* files
    for i in range(257):
        (repo_dir / f".env.{i:03d}").write_text("SECRET=1\n")

    with pytest.raises(RepoWhiteoutLimitExceededError) as exc_info:
        discover_whiteout_targets(repo_dir)

    assert exc_info.value.code == "REPO_WHITEOUT_LIMIT_EXCEEDED"
    assert exc_info.value.count == 257


def test_discover_whiteout_targets_empty_or_nonexistent(tmp_path: Path) -> None:
    """Test discover_whiteout_targets handles empty and nonexistent paths."""
    assert discover_whiteout_targets(tmp_path / "nonexistent") == []
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert discover_whiteout_targets(empty_dir) == []


async def test_repo_snapshot_manager_missing_context(tmp_path: Path) -> None:
    """Test RoRepoSnapshotManager returns None when context or commits are absent."""
    mgr1 = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()), repo_context=None, base_dir=tmp_path
    )
    assert await mgr1.materialize() is None

    mgr2 = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()), repo_context={"head_commit": "abc"}, base_dir=tmp_path
    )
    assert await mgr2.materialize() is None

    mgr3 = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()), repo_context={"mirror_path": "x"}, base_dir=tmp_path
    )
    assert await mgr3.materialize() is None


async def test_repo_snapshot_manager_git_archive_failure(tmp_path: Path) -> None:
    """Test RoRepoSnapshotManager raises RepoSnapshotError when git archive fails."""
    bogus_repo = tmp_path / "bogus.git"
    bogus_repo.mkdir()

    repo_context = {
        "head_commit": "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
        "mirror_path": str(bogus_repo),
    }

    mgr = RoRepoSnapshotManager(
        execution_id=str(uuid.uuid4()),
        repo_context=repo_context,
        base_dir=tmp_path,
        allowed_mirror_root=tmp_path,
    )
    with pytest.raises(RepoSnapshotError) as exc_info:
        await mgr.materialize()

    assert exc_info.value.code == "GIT_ARCHIVE_FAILED"
    mgr.cleanup()


def test_discover_whiteout_targets_dirs_and_git_variations(tmp_path: Path) -> None:
    """Test discovering .env directories and missing git subcomponents."""
    repo = tmp_path / "mixed_repo"
    repo.mkdir()
    git_dir = repo / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
    # Only config exists, no hooks
    (git_dir / "config").write_text("[core]\n")

    # .env directory
    env_dir = repo / ".env.local.d"
    env_dir.mkdir()
    (env_dir / "item").write_text("a=1\n")

    targets = discover_whiteout_targets(repo)
    assert ".git/config" in targets
    assert ".git/hooks" not in targets
    assert ".env.local.d" in targets or ".env.local.d/item" in targets


def test_repo_snapshot_manager_default_dir_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test RoRepoSnapshotManager falls back to a private 0o700 temp dir on OSError."""
    orig_mkdir = Path.mkdir

    def mock_mkdir(
        self: Path, mode: int = 0o777, *, parents: bool = False, exist_ok: bool = False
    ) -> None:
        if str(self) == "/run/kanban/repo-snapshots":
            msg = "EACCES"
            raise PermissionError(msg)
        orig_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "mkdir", mock_mkdir)
    mgr = RoRepoSnapshotManager(execution_id=str(uuid.uuid4()))
    created_dir = mgr.base_dir
    try:
        assert created_dir is not None
        assert created_dir.is_dir()
        assert created_dir != Path("/run/kanban/repo-snapshots")
        assert (created_dir.stat().st_mode & 0o777) == 0o700
    finally:
        mgr.cleanup()
    assert not created_dir.exists()


async def test_repo_snapshot_manager_existing_staging_and_cleanup_error(
    bare_git_fixture: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test RoRepoSnapshotManager cleans existing staging dir and handles cleanup OSError."""
    mirror_path, head_commit = bare_git_fixture
    staging_base = tmp_path / "staging_existing"
    staging_base.mkdir()

    # Pre-create staging dir with dummy file
    exec_pre = str(uuid.uuid4())
    pre_dir = staging_base / exec_pre
    pre_dir.mkdir()
    (pre_dir / "dummy.txt").write_text("old")

    repo_context = {
        "mount_path": "/workspace/repo",
        "access": "read-only",
        "head_commit": head_commit,
        "mirror_path": str(mirror_path),
    }

    mgr = RoRepoSnapshotManager(
        execution_id=exec_pre,
        repo_context=repo_context,
        base_dir=staging_base,
        allowed_mirror_root=mirror_path.parent,
    )
    await mgr.materialize()
    assert mgr.staging_dir is not None
    assert (mgr.staging_dir / "src" / "app.py").exists()
    assert not (mgr.staging_dir / "dummy.txt").exists()

    # Test discover_whiteout_targets when staging_dir is None
    cached_targets = mgr.discover_whiteout_targets()
    assert len(cached_targets) > 0

    # Test generate_nsjail_config with custom staging path and custom targets
    custom_cfg = mgr.generate_nsjail_config(
        staging_path=Path("/custom/repo"),
        whiteout_targets=[".env", ".git/hooks"],
    )
    assert 'src: "/custom/repo"' in custom_cfg
    assert 'dst: "/workspace/repo/.env"' in custom_cfg

    # Test cleanup handling OSError
    def mock_rmtree(*_args: object, **_kwargs: object) -> None:
        msg = "Failed to remove"
        raise OSError(msg)

    monkeypatch.setattr("shutil.rmtree", mock_rmtree)
    # Should not raise
    mgr.cleanup()


def test_discover_whiteout_targets_unified_secret_patterns(tmp_path: Path) -> None:
    """KAN-958: discover_whiteout_targets covers all SECRET_PATH_PATTERNS classes."""
    repo = tmp_path / "unified_secrets"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "main.py").write_text("ok = True\n", encoding="utf-8")
    (repo / ".git").mkdir()
    (repo / ".git" / "HEAD").write_text("deadbeef\n", encoding="utf-8")
    (repo / ".git" / "config").write_text("", encoding="utf-8")
    (repo / ".git" / "hooks").mkdir()

    secret_files = (
        ".envrc",
        ".env_local",
        ".env-prod",
        "config/app.tfvars",
        "infra/terraform.tfstate",
        "keys/client.p12",
        "keys/client.pfx",
        "keys/store.jks",
        "keys/app.keystore",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "secrets.yaml",
        "sub/credentials.json",
    )
    for rel in secret_files:
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("secret\n", encoding="utf-8")

    # Secret directories pruned cleanly (counted as 1 target each regardless of child count)
    direnv_dir = repo / ".direnv"
    direnv_dir.mkdir()
    for idx in range(5):
        (direnv_dir / f"cache_{idx}").write_text("x\n", encoding="utf-8")
    ssh_dir = repo / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "id_ed25519").write_text("key\n", encoding="utf-8")
    sub_git = repo / "vendor" / ".git"
    sub_git.mkdir(parents=True)
    (sub_git / "config").write_text("sub\n", encoding="utf-8")

    targets = set(discover_whiteout_targets(repo))
    assert ".git/config" in targets
    assert ".git/hooks" in targets
    assert ".git" not in targets
    assert ".git/HEAD" not in targets
    assert "src/main.py" not in targets
    for rel in secret_files:
        assert rel in targets, f"Missing secret whiteout target: {rel}"
    assert ".direnv" in targets
    assert ".direnv/cache_0" not in targets
    assert ".ssh" in targets
    assert ".ssh/id_ed25519" not in targets
    assert "vendor/.git" in targets


def test_validate_mirror_containment_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KAN-958: validate_mirror_containment enforces STOR-03 root without tempdir fallback."""
    root = tmp_path / "mirrors"
    root.mkdir()
    good_mirror = root / "ws" / "repo.git"
    good_mirror.mkdir(parents=True)
    assert validate_mirror_containment(good_mirror, root) == good_mirror.resolve()

    # Env var resolution via resolve_git_mirrors_dir()
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(root))
    assert validate_mirror_containment(good_mirror) == good_mirror.resolve()

    # Out-of-root mirror and escaping symlink fail closed
    outside = tmp_path / "outside.git"
    outside.mkdir()
    with pytest.raises(RepoSnapshotError) as exc_out:
        validate_mirror_containment(outside, root)
    assert exc_out.value.code == "MIRROR_PATH_OUTSIDE_ROOT"

    escape_link = root / "escape.git"
    escape_link.symlink_to(outside)
    with pytest.raises(RepoSnapshotError) as exc_sym:
        validate_mirror_containment(escape_link, root)
    assert exc_sym.value.code == "MIRROR_PATH_OUTSIDE_ROOT"

    # Empty, NUL, non-dir root, missing root, missing mirror, file-as-mirror
    for bad in ("", "   ", "/tmp/evil\x00.git", 123):
        with pytest.raises(RepoSnapshotError) as exc_bad:
            validate_mirror_containment(bad, root)
        assert exc_bad.value.code == "INVALID_MIRROR_PATH"

    with pytest.raises(RepoSnapshotError) as exc_no_root:
        validate_mirror_containment(good_mirror, tmp_path / "missing-root")
    assert exc_no_root.value.code == "INVALID_MIRROR_ROOT"

    root_file = tmp_path / "root-file"
    root_file.write_text("x", encoding="utf-8")
    with pytest.raises(RepoSnapshotError) as exc_file_root:
        validate_mirror_containment(good_mirror, root_file)
    assert exc_file_root.value.code == "INVALID_MIRROR_ROOT"

    with pytest.raises(RepoSnapshotError) as exc_no_mirror:
        validate_mirror_containment(root / "missing.git", root)
    assert exc_no_mirror.value.code == "INVALID_MIRROR_PATH"

    mirror_file = root / "not-a-dir.git"
    mirror_file.write_text("x", encoding="utf-8")
    with pytest.raises(RepoSnapshotError) as exc_file_mirror:
        validate_mirror_containment(mirror_file, root)
    assert exc_file_mirror.value.code == "INVALID_MIRROR_PATH"
