# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D103, TC003
"""KAN-550: path prefix normalization, mirror root containment, fail-closed init."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agent.context.transition_context import RenderedContext, RepoContext
from agent.harnesses.in_app_sdk import InAppSdkHarness
from agent.tools.repo_path_guard import (
    CODE_REPO_PATH_INVALID,
    CODE_REPO_SECRET_PATH_DENIED,
    RepoToolPolicyError,
    normalize_repo_relpath,
)
from agent.tools.repo_tools import BareGitRepoToolkit, _filter_diff_blocks, _filter_tree_lines


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    """Bare mirror under tmp_path/mirrors with a small tree plus a secret file."""
    work = tmp_path / "work"
    (work / "docs" / "qa").mkdir(parents=True)
    (work / "agent").mkdir()

    def git(*a: str) -> str:
        return subprocess.run(
            ["git", *a], cwd=work, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    git("config", "commit.gpgsign", "false")
    (work / "agent" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (work / "docs" / "qa" / "r.md").write_text("report\n", encoding="utf-8")
    (work / ".env").write_text("A=1\n", encoding="utf-8")
    git("add", "-f", ".")
    git("commit", "-q", "-m", "c")
    head = git("rev-parse", "HEAD")
    root = tmp_path / "mirrors"
    root.mkdir()
    mirror = root / "m.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(mirror)], check=True)
    return mirror, head


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/", ""),
        (".", ""),
        ("./", ""),
        ("", ""),
        ("/workspace/repo", ""),
        ("/workspace/repo/", ""),
        ("/agent/gates/runner.py", "agent/gates/runner.py"),
        (
            "./docs/qa/KAN-545/reality-checker-report.md",
            "docs/qa/KAN-545/reality-checker-report.md",
        ),
        ("/workspace/repo/agent/tools/repo_tools.py", "agent/tools/repo_tools.py"),
        ("./a//./b", "a/b"),
        ("database/", "database"),
    ],
)
def test_benign_prefixes_normalize(raw: str, expected: str) -> None:
    assert normalize_repo_relpath(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "..",
        "a/../b",
        "/../etc/passwd",
        "/-rf",
        "./--help",
        "///-p",
        "-x",
        "a\\b",
        "a\x00b",
        "a\nb",
        "a\x01b",
        "a\x7fb",
        "a\ud800b",
        " a",
        "a" * 600,
    ],
)
def test_adversarial_paths_rejected(raw: str) -> None:
    with pytest.raises(RepoToolPolicyError) as ei:
        normalize_repo_relpath(raw)
    assert ei.value.code == CODE_REPO_PATH_INVALID


def test_non_string_rejected() -> None:
    with pytest.raises(RepoToolPolicyError):
        normalize_repo_relpath(5)  # type: ignore[arg-type]


async def test_tree_and_read_accept_prefixes(repo: tuple[Path, str]) -> None:
    mirror, head = repo
    tk = BareGitRepoToolkit(mirror, head)
    for p in ("/", ".", "./"):
        out = await tk.repo_tree(p)
        assert "agent/a.py" in out
        assert ".env" not in out
    assert "x = 1" in await tk.repo_read_file("/workspace/repo/agent/a.py")
    assert "report" in await tk.repo_read_file("./docs/qa/r.md")
    with pytest.raises(RepoToolPolicyError) as ei:
        await tk.repo_read_file("/")
    assert ei.value.code == CODE_REPO_PATH_INVALID


@pytest.mark.parametrize("p", ["/.env", "./.env", "/.git/config", "./.ssh/id_rsa"])
async def test_secret_paths_denied_after_normalization(repo: tuple[Path, str], p: str) -> None:
    mirror, head = repo
    tk = BareGitRepoToolkit(mirror, head)
    with pytest.raises(RepoToolPolicyError) as ei:
        await tk.repo_read_file(p)
    assert ei.value.code == CODE_REPO_SECRET_PATH_DENIED


def test_allowed_mirror_root_containment(repo: tuple[Path, str], tmp_path: Path) -> None:
    mirror, head = repo
    BareGitRepoToolkit(mirror, head, allowed_mirror_root=mirror.parent)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(RepoToolPolicyError) as ei:
        BareGitRepoToolkit(mirror, head, allowed_mirror_root=other)
    assert ei.value.code == CODE_REPO_PATH_INVALID
    # symlink inside root pointing outside root must be rejected
    link = mirror.parent / "link.git"
    link.symlink_to(mirror)
    root2 = tmp_path / "root2"
    root2.mkdir()
    (root2 / "l.git").symlink_to(mirror)
    with pytest.raises(RepoToolPolicyError):
        BareGitRepoToolkit(root2 / "l.git", head, allowed_mirror_root=root2)
    with pytest.raises(RepoToolPolicyError):
        BareGitRepoToolkit(mirror, head, allowed_mirror_root=tmp_path / "missing")
    with pytest.raises(RepoToolPolicyError):
        BareGitRepoToolkit(mirror / "HEAD", head)
    with pytest.raises(RepoToolPolicyError):
        BareGitRepoToolkit(tmp_path / "nope", head)


def test_from_repo_context_passes_root(repo: tuple[Path, str], tmp_path: Path) -> None:
    mirror, head = repo
    ctx = RepoContext(head_commit=head, mirror_path=mirror)
    BareGitRepoToolkit.from_repo_context(ctx, allowed_mirror_root=mirror.parent)
    with pytest.raises(RepoToolPolicyError):
        BareGitRepoToolkit.from_repo_context(ctx, allowed_mirror_root=tmp_path / "work")


def test_filter_helpers() -> None:
    line = b"100644 blob abc\tdocs\n"
    assert _filter_tree_lines(line, "docs", 3) == ["100644 blob abc\tdocs"]
    diff = "diff --git a/x/.env b/x/.env\n+S=1\ndiff --git a/ok.py b/ok.py\n+y=2\n"
    out = _filter_diff_blocks(diff)
    assert ".env" not in out
    assert "ok.py" in out


@pytest.mark.parametrize("mirror", [None, "/nonexistent/mirror.git"])
async def test_harness_fails_closed(repo: tuple[Path, str], mirror: str | None) -> None:
    _, head = repo
    ctx = RenderedContext(
        yaml_bytes=b"ticket: demo\n",
        sha256="0" * 64,
        delimiter="<<<UNTRUSTED_abc123>>>",
        verdict_nonce="n0nce" + "f" * 27,
        ephemeral_token=bytearray(b"secret-token"),
        allowed_mutable_fields=frozenset(),
        repo_context=RepoContext(head_commit=head, mirror_path=mirror)
        if mirror
        else RepoContext(head_commit=head),
        mcp_access=None,
    )
    harness = InAppSdkHarness(provider=object())  # type: ignore[arg-type]
    with pytest.raises((RepoToolPolicyError, ValueError, OSError)):
        await harness.run(ctx, {"repo_access_mode": "read-only"})


async def test_harness_rejects_mirror_outside_allowed_root(
    repo: tuple[Path, str], tmp_path: Path
) -> None:
    mirror, head = repo
    other = tmp_path / "other"
    other.mkdir()
    ctx = RenderedContext(
        yaml_bytes=b"ticket: demo\n",
        sha256="0" * 64,
        delimiter="<<<UNTRUSTED_abc123>>>",
        verdict_nonce="n0nce" + "f" * 27,
        ephemeral_token=bytearray(b"secret-token"),
        allowed_mutable_fields=frozenset(),
        repo_context=RepoContext(head_commit=head, mirror_path=mirror),
        mcp_access=None,
    )
    harness = InAppSdkHarness(provider=object())  # type: ignore[arg-type]
    with pytest.raises(RepoToolPolicyError):
        await harness.run(ctx, {"repo_access_mode": "read-only", "allowed_mirror_root": str(other)})
