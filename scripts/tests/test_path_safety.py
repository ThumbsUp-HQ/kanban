# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for scripts._path_safety and compose allowlist checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from scripts._path_safety import resolve_cli_io_path, resolve_repo_relative_path
from scripts.check_compose_networks import _collect_config_dynamically

if TYPE_CHECKING:
    import subprocess
    from pathlib import Path


def test_resolve_repo_relative_path_containment_and_rejections(tmp_path: Path) -> None:
    """Accept valid repo-relative entries and reject traversal, symlinks, and base equal."""
    base = tmp_path / "repo"
    base.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    nested = base / "docs" / "page.md"
    nested.parent.mkdir()
    nested.write_text("# Doc\n", encoding="utf-8")

    symlink_entry = base / "link.md"
    symlink_entry.symlink_to(nested)

    escaping_symlink = base / "escape.md"
    escaping_symlink.symlink_to(outside)

    assert resolve_repo_relative_path(base, "docs/page.md") == nested.resolve()
    assert resolve_repo_relative_path(base, ".", allow_base=True) == base.resolve()

    with pytest.raises(ValueError, match="Empty path"):
        resolve_repo_relative_path(base, "   ")
    with pytest.raises(ValueError, match="Control character"):
        resolve_repo_relative_path(base, "docs/\npage.md")
    with pytest.raises(ValueError, match="must be a relative path"):
        resolve_repo_relative_path(base, "../outside.txt")
    with pytest.raises(ValueError, match="must be a relative path"):
        resolve_repo_relative_path(base, str(outside))
    with pytest.raises(ValueError, match="Symlink refused"):
        resolve_repo_relative_path(base, "link.md")
    assert resolve_repo_relative_path(base, "link.md", reject_symlinks=False) == nested.resolve()
    with pytest.raises(ValueError, match="escapes base directory"):
        resolve_repo_relative_path(base, "escape.md", reject_symlinks=False)
    with pytest.raises(ValueError, match="cannot equal base directory"):
        resolve_repo_relative_path(base, ".")


def test_resolve_cli_io_path_roots_and_symlinks(tmp_path: Path) -> None:
    """Enforce allowed_roots containment, traversal bans, and optional symlink refusal."""
    root = tmp_path / "allowed"
    root.mkdir()
    target = root / "out.json"
    target.write_text("{}", encoding="utf-8")
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link = root / "link.json"
    link.symlink_to(target)

    assert resolve_cli_io_path(str(target), allowed_roots=(root,)) == target.resolve()

    with pytest.raises(ValueError, match="outside allowed roots"):
        resolve_cli_io_path(str(outside), allowed_roots=(root,))
    with pytest.raises(ValueError, match="Relative traversal"):
        resolve_cli_io_path("../outside.json", allowed_roots=None)
    with pytest.raises(ValueError, match="Symlink refused"):
        resolve_cli_io_path(str(link), allowed_roots=(root,), reject_symlinks=True)


def test_collect_config_dynamically_rejects_unlisted_compose_file(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Reject arbitrary compose paths before invoking subprocess."""
    called = False

    def fail_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal called
        called = True
        msg = "subprocess.run must not be called for disallowed compose files"
        raise AssertionError(msg)

    monkeypatch.setattr("scripts.check_compose_networks.subprocess.run", fail_run)
    assert _collect_config_dynamically("../evil.yml") is None
    assert _collect_config_dynamically("/etc/passwd") is None
    assert not called
    err = capsys.readouterr().err
    assert "Unsupported --compose-file" in err
