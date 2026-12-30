# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for bare git mirror root resolution and writable fallback (KB-P3-AUDIT-04)."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest

from database.models.repo_binding import ProjectRepoBinding
from kanban.repos.mirror import (
    ExecGitCommandRunner,
    FakeGitCommandRunner,
    GitExecutionError,
    GitResult,
    MirrorManager,
    MirrorPolicy,
    MirrorTimeoutError,
    is_dir_writable,
    resolve_mirror_base_dir,
)
from kanban.repos.url_policy import RepoUrlRejectedError


def test_is_dir_writable_success(tmp_path: Path) -> None:
    """Verifies writable directory returns True."""
    target = tmp_path / "writable_sub"
    assert is_dir_writable(target) is True


def test_is_dir_writable_failure() -> None:
    """Verifies unwritable path returns False cleanly."""
    unwritable = Path("/proc/kanban_unwritable_probe_dir")
    assert is_dir_writable(unwritable) is False


def test_resolve_mirror_base_dir_override(tmp_path: Path) -> None:
    """Explicit override parameter is honored immediately."""
    override = tmp_path / "custom-mirrors"
    assert resolve_mirror_base_dir(override) == override


def test_resolve_mirror_base_dir_kanban_repo_mirror_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Environment variable KANBAN_REPO_MIRROR_DIR takes priority."""
    custom_dir = tmp_path / "custom_repo_mirror"
    monkeypatch.setenv("KANBAN_REPO_MIRROR_DIR", str(custom_dir))
    assert resolve_mirror_base_dir() == custom_dir


def test_resolve_mirror_base_dir_kb_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Environment variable KB_DATA_DIR derives git-mirrors directory."""
    data_root = tmp_path / "kb_data_root"
    monkeypatch.delenv("KANBAN_REPO_MIRROR_DIR", raising=False)
    monkeypatch.delenv("KANBAN_GIT_MIRRORS_DIR", raising=False)
    monkeypatch.setenv("KB_DATA_DIR", str(data_root))
    resolved = resolve_mirror_base_dir()
    assert resolved == data_root / "git-mirrors"


def test_resolve_mirror_base_dir_unwritable_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """When standard paths are unwritable, falls back to tempdir."""
    monkeypatch.delenv("KANBAN_REPO_MIRROR_DIR", raising=False)
    monkeypatch.delenv("KANBAN_GIT_MIRRORS_DIR", raising=False)
    monkeypatch.delenv("KB_DATA_DIR", raising=False)

    def mock_is_writable(path: Path) -> bool:
        return "kanban-git-mirrors" in str(path) and "tmp" in str(path)

    with patch("kanban.repos.mirror.is_dir_writable", side_effect=mock_is_writable):
        resolved = resolve_mirror_base_dir()
        assert "kanban-git-mirrors" in str(resolved)
        expected_tmp = Path(tempfile.gettempdir())
        assert expected_tmp in resolved.parents or resolved == expected_tmp / "kanban-git-mirrors"


def test_mirror_manager_default_base_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """MirrorManager defaults to resolve_mirror_base_dir when unspecified."""
    mirror_dir = tmp_path / "manager_mirrors"
    monkeypatch.setenv("KANBAN_REPO_MIRROR_DIR", str(mirror_dir))
    mgr = MirrorManager()
    assert mgr.base_dir == mirror_dir


def _mirror_path(binding: ProjectRepoBinding) -> Path:
    return resolve_mirror_base_dir() / str(binding.workspace_id) / f"{binding.id}.git"


def test_project_repo_binding_mirror_path_with_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mirror path layout reflects KANBAN_REPO_MIRROR_DIR and KB_DATA_DIR."""
    ws_id = uuid.uuid4()
    binding_id = uuid.uuid4()
    binding = ProjectRepoBinding(
        id=binding_id,
        workspace_id=ws_id,
        project_id=uuid.uuid4(),
        remote_url="https://github.com/example/repo.git",
        default_ref="main",
        access_mode="ro",
    )

    monkeypatch.setenv("KANBAN_REPO_MIRROR_DIR", str(tmp_path / "custom-git"))
    assert _mirror_path(binding) == tmp_path / "custom-git" / str(ws_id) / f"{binding_id}.git"

    monkeypatch.delenv("KANBAN_REPO_MIRROR_DIR")
    monkeypatch.setenv("KB_DATA_DIR", str(tmp_path / "kbdata"))
    assert _mirror_path(binding) == (
        tmp_path / "kbdata" / "git-mirrors" / str(ws_id) / f"{binding_id}.git"
    )

    monkeypatch.delenv("KB_DATA_DIR")
    assert _mirror_path(binding) == (resolve_mirror_base_dir() / str(ws_id) / f"{binding_id}.git")


@pytest.mark.asyncio
async def test_clone_or_fetch_permission_fallback() -> None:
    """clone_or_fetch recovers cleanly when initial target_path directory is unwritable."""
    fake_runner = FakeGitCommandRunner(
        responses=[
            GitResult(0, "initialized\n", ""),
            GitResult(0, "fetched\n", ""),
            GitResult(0, "0123456789abcdef0123456789abcdef01234567\n", ""),
        ]
    )
    unwritable_base = Path("/proc/unwritable_mirrors")
    manager = MirrorManager(
        base_dir=unwritable_base,
        runner=fake_runner,
        policy=MirrorPolicy(allow_file_protocol=False),
    )

    binding = ProjectRepoBinding(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        remote_url="https://github.com/example/repo.git",
        default_ref="main",
        access_mode="ro",
    )

    await manager.clone_or_fetch(binding, pinned_ip="140.82.121.3")
    assert manager.base_dir != unwritable_base
    assert "kanban-git-mirrors" in str(manager.base_dir)
    assert len(fake_runner.calls) == 3
    init_argv, init_env = fake_runner.calls[0]
    fetch_argv, fetch_env = fake_runner.calls[1]
    rev_argv, rev_env = fake_runner.calls[2]
    assert init_argv[:2] == ["git", "--no-replace-objects"]
    assert "init" in init_argv
    assert "--bare" in init_argv
    assert "clone" not in init_argv
    assert "--mirror" not in init_argv
    assert fetch_argv[:2] == ["git", "--no-replace-objects"]
    assert "fetch" in fetch_argv
    assert "+refs/heads/*:refs/heads/*" in fetch_argv
    assert "+refs/tags/*:refs/tags/*" in fetch_argv
    assert "+refs/*:refs/*" not in fetch_argv
    assert rev_argv[:2] == ["git", "--no-replace-objects"]
    for env in (init_env, fetch_env, rev_env):
        assert env["GIT_NO_REPLACE_OBJECTS"] == "1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_ref",
    [
        "",
        "   ",
        "-c",
        "--upload-pack=/tmp/evil",
        "refs/replace",
        "refs/replace/",
        "refs/replace/deadbeef",
        "REFS/REPLACE/deadbeef",
        "main\n--evil",
        "main branch",
        "main\x7f",
    ],
)
async def test_clone_or_fetch_rejects_unsafe_default_ref(tmp_path: Path, bad_ref: str) -> None:
    """Unsafe default_ref values fail closed before creating mirror dirs or invoking git."""
    fake_runner = FakeGitCommandRunner()
    manager = MirrorManager(
        base_dir=tmp_path / "mirrors",
        runner=fake_runner,
        policy=MirrorPolicy(allow_file_protocol=False),
    )
    binding = ProjectRepoBinding(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        remote_url="https://github.com/example/repo.git",
        default_ref=bad_ref,
        access_mode="ro",
    )

    with pytest.raises(RepoUrlRejectedError) as exc_info:
        await manager.clone_or_fetch(binding, pinned_ip="140.82.121.3")

    assert exc_info.value.reason == "INVALID_DEFAULT_REF"
    assert fake_runner.calls == []
    assert not manager.mirror_path(binding).exists()


@pytest.mark.asyncio
async def test_cold_clone_init_and_fetch_failure_cleanup(tmp_path: Path) -> None:
    """Failed or timed-out cold clone init/fetch cleans up partial mirror dir and records error."""
    base = tmp_path / "mirrors"
    binding = ProjectRepoBinding(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        remote_url="https://github.com/example/repo.git",
        default_ref="main",
        access_mode="ro",
    )

    # 1. init returns non-zero
    runner_init_fail = FakeGitCommandRunner(
        responses=[GitResult(128, "", "fatal: cannot init bare repo\n")]
    )
    mgr_init_fail = MirrorManager(base_dir=base, runner=runner_init_fail)
    with pytest.raises(GitExecutionError, match="cannot init bare repo"):
        await mgr_init_fail.clone_or_fetch(binding, pinned_ip="140.82.121.3")
    assert binding.last_fetch_error is not None
    assert "GIT_EXIT_128" in binding.last_fetch_error
    assert not mgr_init_fail.mirror_path(binding).exists()

    # 2. init times out
    runner_init_timeout = FakeGitCommandRunner()
    runner_init_timeout.raise_timeout = True
    mgr_init_timeout = MirrorManager(base_dir=base, runner=runner_init_timeout)
    with pytest.raises(MirrorTimeoutError):
        await mgr_init_timeout.clone_or_fetch(binding, pinned_ip="140.82.121.3")
    assert binding.last_fetch_error == "MIRROR_TIMEOUT"
    assert not mgr_init_timeout.mirror_path(binding).exists()

    # 3. init succeeds, fetch fails -> partial mirror directory removed
    class _CreateDirThenFailFetchRunner(FakeGitCommandRunner):
        async def run(
            self,
            argv: object,
            env: object,
            timeout_seconds: float = 120.0,
        ) -> GitResult:
            del env, timeout_seconds
            cmd = list(argv)  # type: ignore[call-overload]
            if "init" in cmd:
                target = Path(cmd[-1])
                target.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
                (target / "HEAD").write_text("ref: refs/heads/main\n")
                return GitResult(0, "initialized\n", "")
            return GitResult(128, "", "fatal: fetch failed\n")

    mgr_fetch_fail = MirrorManager(base_dir=base, runner=_CreateDirThenFailFetchRunner())
    with pytest.raises(GitExecutionError, match="fetch failed"):
        await mgr_fetch_fail.clone_or_fetch(binding, pinned_ip="140.82.121.3")
    assert not mgr_fetch_fail.mirror_path(binding).exists()

    # 4. init succeeds, fetch times out -> partial mirror directory removed
    class _CreateDirThenTimeoutFetchRunner(FakeGitCommandRunner):
        async def run(
            self,
            argv: object,
            env: object,
            timeout_seconds: float = 120.0,
        ) -> GitResult:
            del env, timeout_seconds
            cmd = list(argv)  # type: ignore[call-overload]
            if "init" in cmd:
                target = Path(cmd[-1])
                target.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
                (target / "HEAD").write_text("ref: refs/heads/main\n")
                return GitResult(0, "initialized\n", "")
            msg = "fetch timed out"
            raise TimeoutError(msg)

    mgr_fetch_to = MirrorManager(base_dir=base, runner=_CreateDirThenTimeoutFetchRunner())
    with pytest.raises(MirrorTimeoutError):
        await mgr_fetch_to.clone_or_fetch(binding, pinned_ip="140.82.121.3")
    assert binding.last_fetch_error == "MIRROR_TIMEOUT"
    assert not mgr_fetch_to.mirror_path(binding).exists()


@pytest.mark.asyncio
async def test_real_git_excludes_refs_replace_on_cold_clone_and_fetch(  # noqa: PLR0915
    tmp_path: Path,
) -> None:
    """Real git mirror excludes refs/replace/* on both initial cold clone and subsequent fetch."""
    import subprocess  # noqa: PLC0415

    upstream = tmp_path / "upstream"
    upstream.mkdir()

    def git_up(*args: str) -> str:
        res = subprocess.run(
            ["git", "-C", str(upstream), *args],
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    git_up("init", "-b", "main")
    git_up("config", "user.name", "Mirror Test")
    git_up("config", "user.email", "mirror@example.com")
    (upstream / "README.md").write_text("commit one\n", encoding="utf-8")
    git_up("add", "README.md")
    git_up("commit", "-m", "commit one")
    first_sha = git_up("rev-parse", "HEAD")
    git_up("tag", "v1.0.0")

    (upstream / "README.md").write_text("commit two\n", encoding="utf-8")
    git_up("add", "README.md")
    git_up("commit", "-m", "commit two")
    second_sha = git_up("rev-parse", "HEAD")

    # Plant a malicious refs/replace ref on upstream before cold clone
    git_up("replace", first_sha, second_sha)
    assert f"refs/replace/{first_sha}" in git_up("show-ref")

    manager = MirrorManager(
        base_dir=tmp_path / "mirrors",
        policy=MirrorPolicy(allow_file_protocol=True),
        runner=ExecGitCommandRunner(),
    )
    binding = ProjectRepoBinding(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        remote_url=f"file://{upstream}",
        default_ref="main",
        access_mode="ro",
    )

    # Cold clone (init --bare + safe fetch refspecs)
    await manager.clone_or_fetch(binding)
    mirror_dir = manager.mirror_path(binding)
    assert binding.last_fetched_commit == second_sha
    cold_refs = subprocess.run(  # noqa: ASYNC221
        ["git", "--no-replace-objects", f"--git-dir={mirror_dir}", "show-ref"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "refs/heads/main" in cold_refs
    assert "refs/tags/v1.0.0" in cold_refs
    assert "refs/replace/" not in cold_refs

    # Add another commit and another replace ref upstream, then fetch
    (upstream / "README.md").write_text("commit three\n", encoding="utf-8")
    git_up("add", "README.md")
    git_up("commit", "-m", "commit three")
    third_sha = git_up("rev-parse", "HEAD")
    git_up("replace", second_sha, third_sha)

    await manager.clone_or_fetch(binding)
    assert binding.last_fetched_commit == third_sha
    fetch_refs = subprocess.run(  # noqa: ASYNC221
        ["git", "--no-replace-objects", f"--git-dir={mirror_dir}", "show-ref"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "refs/heads/main" in fetch_refs
    assert "refs/tags/v1.0.0" in fetch_refs
    assert "refs/replace/" not in fetch_refs

    # Pre-existing warm mirror with planted refs/replace directory is purged on fetch
    replace_dir = mirror_dir / "refs" / "replace"
    replace_dir.mkdir(parents=True, exist_ok=True)
    (replace_dir / second_sha).write_text(f"{third_sha}\n", encoding="utf-8")
    await manager.clone_or_fetch(binding)
    assert not replace_dir.exists()

    # Pre-existing warm mirror with planted refs/replace symlink is unlinked on fetch
    dummy_target = tmp_path / "dummy_replace"
    dummy_target.mkdir()
    replace_dir.symlink_to(dummy_target)
    await manager.clone_or_fetch(binding)
    assert not replace_dir.exists()
    assert not replace_dir.is_symlink()
    assert dummy_target.exists()
