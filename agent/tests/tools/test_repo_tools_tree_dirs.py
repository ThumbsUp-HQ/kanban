"""KAN-553: repo_tree directory synthesis, truncation marker, directory read healing."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent.tools.repo_path_guard import RepoToolPolicyError
from agent.tools.repo_tools import MAX_TREE_ENTRIES, BareGitRepoToolkit

if TYPE_CHECKING:
    from pathlib import Path

SHA = "a" * 40


def _toolkit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files: list[str]
) -> BareGitRepoToolkit:
    tk = BareGitRepoToolkit(mirror_path=tmp_path, head_commit=SHA)
    body = "\n".join(f"100644 blob {SHA}\t{f}" for f in files).encode()

    async def fake(*args: str) -> tuple[int, bytes, bytes]:
        if "-r" in args:
            return 0, body, b""
        path = args[-1]
        if path == "docs/qa":
            return 0, f"040000 tree {SHA}\tdocs/qa".encode(), b""
        if path == "link":
            return 0, f"120000 blob {SHA}\tlink".encode(), b""
        if path == "sub":
            return 0, f"160000 commit {SHA}\tsub".encode(), b""
        return 0, b"", b""

    monkeypatch.setattr(tk, "_exec_git", fake)
    return tk


async def test_root_depth1_lists_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Depth-1 root listing synthesizes top-level dirs."""
    tk = _toolkit(monkeypatch, tmp_path, ["README.md", "agent/a.py", "agent/b.py", "docs/x.md"])
    out = await tk.repo_tree("", max_depth=1)
    assert "README.md" in out
    assert out.count("040000 tree -\tagent/") == 1
    assert "040000 tree -\tdocs/" in out


async def test_subpath_lists_subdirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Subpath depth-1 lists subdirectories."""
    tk = _toolkit(monkeypatch, tmp_path, ["docs/qa/KAN-1/a.txt", "docs/qa/KAN-2/b.txt"])
    out = await tk.repo_tree("docs/qa", max_depth=1)
    assert "docs/qa/KAN-1/" in out
    assert "docs/qa/KAN-2/" in out


async def test_truncation_marker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Truncation appends explicit marker."""
    tk = _toolkit(monkeypatch, tmp_path, [f"f{i}.txt" for i in range(MAX_TREE_ENTRIES + 5)])
    out = await tk.repo_tree("", max_depth=1)
    assert f"[TRUNCATED after {MAX_TREE_ENTRIES} entries - pass a narrower path]" in out


async def test_read_directory_self_heals(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Reading a directory returns a listing."""
    tk = _toolkit(monkeypatch, tmp_path, ["docs/qa/KAN-1/a.txt"])
    out = await tk.repo_read_file("docs/qa")
    assert out.startswith("Directory 'docs/qa'")
    assert "docs/qa/KAN-1/" in out


@pytest.mark.parametrize("p", ["link", "sub"])
async def test_read_symlink_submodule_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, p: str
) -> None:
    """Symlinks and submodules stay rejected."""
    tk = _toolkit(monkeypatch, tmp_path, [])
    with pytest.raises(RepoToolPolicyError) as ei:
        await tk.repo_read_file(p)
    assert ei.value.code == "REPO_PATH_INVALID"


@pytest.mark.parametrize("p", [".env", ".ssh/id_rsa"])
async def test_read_secret_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, p: str
) -> None:
    """Secret paths stay rejected."""
    tk = _toolkit(monkeypatch, tmp_path, [])
    with pytest.raises(RepoToolPolicyError):
        await tk.repo_read_file(p)


async def test_tree_filter_skips_junk_secret_and_foreign(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Blank, tab-less, secret and out-of-prefix lines are skipped."""
    tk = BareGitRepoToolkit(mirror_path=tmp_path, head_commit=SHA)
    body = (
        f"\nnotab\n100644 blob {SHA}\t.env\n100644 blob {SHA}\tother/x.py\n"
        f"100644 blob {SHA}\tsrc/ok.py\n"
    ).encode()

    async def fake(*_args: str) -> tuple[int, bytes, bytes]:
        return 0, body, b""

    monkeypatch.setattr(tk, "_exec_git", fake)
    out = await tk.repo_tree("src", max_depth=1)
    assert "src/ok.py" in out
    assert "other" not in out
    assert ".env" not in out


@pytest.mark.parametrize(("size_rc", "size_out"), [(0, b"notint"), (1, b"5"), (0, b"99999999999")])
async def test_read_blob_size_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, size_rc: int, size_out: bytes
) -> None:
    """Missing or oversized blobs raise policy errors."""
    tk = BareGitRepoToolkit(mirror_path=tmp_path, head_commit=SHA)

    async def fake(*args: str) -> tuple[int, bytes, bytes]:
        if args[0] == "ls-tree":
            return 0, f"100644 blob {SHA}\tf.py".encode(), b""
        if args[0] == "cat-file" and args[1] == "-s":
            return size_rc, size_out, b""
        return 0, b"", b""

    monkeypatch.setattr(tk, "_exec_git", fake)
    with pytest.raises(RepoToolPolicyError):
        await tk.repo_read_file("f.py")


async def test_read_cat_file_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """cat-file -p failure maps to a policy error."""
    tk = BareGitRepoToolkit(mirror_path=tmp_path, head_commit=SHA)

    async def fake(*args: str) -> tuple[int, bytes, bytes]:
        if args[0] == "ls-tree":
            return 0, f"100644 blob {SHA}\tf.py".encode(), b""
        if args[1] == "-s":
            return 0, b"5", b""
        return 1, b"", b"boom"

    monkeypatch.setattr(tk, "_exec_git", fake)
    with pytest.raises(RepoToolPolicyError):
        await tk.repo_read_file("f.py")
