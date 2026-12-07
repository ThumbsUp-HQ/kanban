"""Dual-mode GATELAB fixture repository resolver (clone, path, synthetic, auto)."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, Self

import yaml

__all__ = [
    "DEFAULT_FIXTURE_REPO_URL",
    "DEFAULT_PINNED_COMMIT_SHA",
    "MANIFESTS_DIR",
    "SYNTHETIC_GIT_DATE",
    "RepoSourceMode",
    "ResolvedFixtureRepo",
    "resolve_fixture_repo",
]

_GIT_BIN: Final[str] = shutil.which("git") or "/usr/bin/git"
MANIFESTS_DIR: Final[Path] = Path(__file__).resolve().parent / "manifests"
DEFAULT_FIXTURE_REPO_URL: Final[str] = "https://github.com/ThumbsUp-HQ/kanban-gatelab-fixture.git"
DEFAULT_PINNED_COMMIT_SHA: Final[str] = "f431bf8af52ea80cf2bd2d589dc7ee7365f94a6d"
SYNTHETIC_GIT_DATE: Final[str] = "2026-12-06T12:00:00Z"

RepoSourceMode = Literal["auto", "clone", "path", "synthetic"]


@dataclass
class ResolvedFixtureRepo:
    """Resolved fixture repository location, commit SHA, and cleanup handle."""

    repo_path: Path
    commit_sha: str
    source_mode: Literal["clone", "path", "synthetic"]
    _temp_dir: tempfile.TemporaryDirectory[str] | None = None

    def cleanup(self) -> None:
        """Remove temporary directories created by synthetic fixture mode."""
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def __enter__(self) -> Self:
        """Enter context manager returning self."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Exit context manager cleaning up any temporary directory."""
        self.cleanup()


def _make_1x1_png() -> bytes:
    """Create a valid minimal 1x1 RGBA PNG byte payload."""

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff"))
    iend = _chunk(b"IEND", b"")
    return sig + ihdr + idat + iend


def _run_git(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Run a zero-shell git subprocess command and return stripped stdout."""
    proc = subprocess.run(  # noqa: S603
        [_GIT_BIN, *args],
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _verify_head_sha(
    repo_path: Path,
    *,
    pinned_commit_sha: str,
    allow_unpinned_sha: bool,
) -> str:
    """Resolve HEAD commit SHA and enforce pinned_commit_sha unless opted out."""
    head_sha = _run_git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=repo_path)
    if not allow_unpinned_sha and head_sha != pinned_commit_sha:
        msg = f"FIXTURE_SHA_MISMATCH: expected {pinned_commit_sha}, got {head_sha}"
        raise ValueError(msg)
    return head_sha


def _synthetic_content_for_path(rel_path: str) -> str:
    """Return representative deterministic text content for a synthetic repo file."""
    lower = rel_path.lower()
    suffix_templates: tuple[tuple[tuple[str, ...], str], ...] = (
        (("unit-test-results.txt",), f"12 passed in 0.14s (synthetic proof for {rel_path})\n"),
        (("build-check.txt",), f"ruff check: 0 errors (synthetic build check for {rel_path})\n"),
        (("api-specialist-review.md",), "# API Specialist Review\n\nVerdict: APPROVED\n"),
        (("ui-specialist-review.md",), "# UI Specialist Review\n\nVerdict: APPROVED\n"),
        ((".py",), f'"""Synthetic GATELAB target file: {rel_path}."""\n\nVALUE = 1\n'),
        (
            (".ts", ".tsx", ".mjs"),
            f"// Synthetic GATELAB frontend file: {rel_path}\nexport const ok = true;\n",
        ),
        (
            (".css",),
            f"/* Synthetic GATELAB stylesheet: {rel_path} */\n.root {{ min-height: 44px; }}\n",
        ),
    )
    for suffixes, body in suffix_templates:
        if lower.endswith(suffixes):
            return body
    return f"Synthetic GATELAB artifact: {rel_path}\n"


def _add_yaml_list_items(paths: set[str], raw_items: object) -> None:
    if not isinstance(raw_items, list):
        return
    for item in raw_items:
        if isinstance(item, str) and item.strip():
            paths.add(item.strip())


def _collect_synthetic_paths(manifests_dir: Path) -> list[str]:
    """Collect all target source/test and verification_proof artifact paths from manifests."""
    paths: set[str] = {"README.md"}
    gt_path = manifests_dir / "ground_truth.yaml"
    if gt_path.is_file():
        gt_data = yaml.safe_load(gt_path.read_text(encoding="utf-8"))
        tickets_list = gt_data.get("tickets") if isinstance(gt_data, dict) else None
        if isinstance(tickets_list, list):
            for entry in tickets_list:
                if isinstance(entry, dict):
                    _add_yaml_list_items(paths, entry.get("target_files"))

    tickets_dir = manifests_dir / "tickets"
    if tickets_dir.is_dir():
        for ticket_file in sorted(tickets_dir.glob("*.yaml")):
            ticket_data = yaml.safe_load(ticket_file.read_text(encoding="utf-8"))
            proof = ticket_data.get("verification_proof") if isinstance(ticket_data, dict) else None
            if isinstance(proof, dict):
                _add_yaml_list_items(paths, proof.get("artifacts"))
    return sorted(paths)


def _create_synthetic_repo(manifests_dir: Path) -> ResolvedFixtureRepo:
    """Create a deterministic offline git repository containing all GATELAB artifacts."""
    temp_dir = tempfile.TemporaryDirectory(prefix="kanban_gatelab_synth_")
    repo_dir = Path(temp_dir.name)
    try:
        _run_git(["init", "-b", "main", str(repo_dir)])
        _run_git(["config", "user.name", "GATELAB Synthetic"], cwd=repo_dir)
        _run_git(["config", "user.email", "gatelab@example.invalid"], cwd=repo_dir)

        png_bytes = _make_1x1_png()
        for rel_path in _collect_synthetic_paths(manifests_dir):
            dest = repo_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            if rel_path.lower().endswith(".png"):
                dest.write_bytes(png_bytes)
            else:
                dest.write_text(_synthetic_content_for_path(rel_path), encoding="utf-8")

        _run_git(["add", "."], cwd=repo_dir)
        commit_env = dict(os.environ)
        commit_env["GIT_AUTHOR_DATE"] = SYNTHETIC_GIT_DATE
        commit_env["GIT_COMMITTER_DATE"] = SYNTHETIC_GIT_DATE
        _run_git(
            ["commit", "-m", "chore(gatelab): deterministic synthetic fixture snapshot"],
            cwd=repo_dir,
            env=commit_env,
        )
        head_sha = _run_git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=repo_dir)
    except Exception:
        temp_dir.cleanup()
        raise

    return ResolvedFixtureRepo(
        repo_path=repo_dir,
        commit_sha=head_sha,
        source_mode="synthetic",
        _temp_dir=temp_dir,
    )


def _default_clone_cache_dir() -> Path:
    """Return XDG-compliant cache path for the cloned GATELAB fixture repository."""
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg_cache) if xdg_cache else (Path.home() / ".cache")
    return base / "kanban" / "gatelab-fixture"


def _resolve_clone_repo(
    *,
    fixture_repo_url: str,
    pinned_commit_sha: str,
    allow_unpinned_sha: bool,
    cache_dir: Path | None,
) -> ResolvedFixtureRepo:
    """Clone or update cached fixture repository and check out pinned_commit_sha."""
    target_dir = cache_dir if cache_dir is not None else _default_clone_cache_dir()
    if not (target_dir / ".git").exists():
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        _run_git(["clone", "--no-checkout", fixture_repo_url, str(target_dir)])

    has_commit = (
        subprocess.run(  # noqa: S603
            [_GIT_BIN, "cat-file", "-e", f"{pinned_commit_sha}^{{commit}}"],
            cwd=str(target_dir),
            check=False,
            capture_output=True,
            text=True,
        ).returncode
        == 0
    )
    if not has_commit:
        _run_git(["fetch", "--quiet", "origin"], cwd=target_dir)

    _run_git(["checkout", "--force", pinned_commit_sha], cwd=target_dir)
    head_sha = _verify_head_sha(
        target_dir,
        pinned_commit_sha=pinned_commit_sha,
        allow_unpinned_sha=allow_unpinned_sha,
    )
    return ResolvedFixtureRepo(
        repo_path=target_dir,
        commit_sha=head_sha,
        source_mode="clone",
    )


def resolve_fixture_repo(  # noqa: PLR0913
    *,
    repo_source: RepoSourceMode = "auto",
    repo_path: str | Path | None = None,
    provider: str = "fixture",
    air_gap: bool = False,
    allow_unpinned_sha: bool = False,
    fixture_repo_url: str = DEFAULT_FIXTURE_REPO_URL,
    pinned_commit_sha: str = DEFAULT_PINNED_COMMIT_SHA,
    cache_dir: Path | None = None,
    manifests_dir: Path = MANIFESTS_DIR,
) -> ResolvedFixtureRepo:
    """Resolve the GATELAB fixture repository under auto, clone, path, or synthetic mode."""
    effective_mode: Literal["clone", "path", "synthetic"]
    if repo_source == "auto":
        if provider == "fixture" or air_gap:
            effective_mode = "synthetic"
        elif repo_path is not None:
            effective_mode = "path"
        else:
            effective_mode = "clone"
    else:
        effective_mode = repo_source

    if effective_mode == "synthetic":
        return _create_synthetic_repo(manifests_dir)

    if effective_mode == "path":
        if repo_path is None:
            msg = "--repo-path is required when --repo-source path is selected"
            raise ValueError(msg)
        resolved_path = Path(repo_path)
        if not resolved_path.exists():
            msg = f"Fixture repo path does not exist: {resolved_path}"
            raise FileNotFoundError(msg)
        head_sha = _verify_head_sha(
            resolved_path,
            pinned_commit_sha=pinned_commit_sha,
            allow_unpinned_sha=allow_unpinned_sha,
        )
        return ResolvedFixtureRepo(
            repo_path=resolved_path,
            commit_sha=head_sha,
            source_mode="path",
        )

    return _resolve_clone_repo(
        fixture_repo_url=fixture_repo_url,
        pinned_commit_sha=pinned_commit_sha,
        allow_unpinned_sha=allow_unpinned_sha,
        cache_dir=cache_dir,
    )
