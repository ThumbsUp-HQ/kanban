"""KAN-554: expanded budgets and clean-room guidance."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent.harnesses import in_app_sdk
from agent.harnesses.in_app_sdk import HARDENED_GATE_PREAMBLE, _cap_text
from agent.tools.repo_tools import MAX_TREE_ENTRIES, BareGitRepoToolkit

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

SHA = "a" * 40


def _tk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, n: int) -> BareGitRepoToolkit:
    tk = BareGitRepoToolkit(mirror_path=tmp_path, head_commit=SHA)
    body = "\n".join(f"100644 blob {SHA}\td{i}/f.txt" for i in range(n)).encode()

    async def fake(*_args: str) -> tuple[int, bytes, bytes]:
        return 0, body, b""

    monkeypatch.setattr(tk, "_exec_git", fake)
    return tk


async def test_600_dirs_not_truncated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """600 directories fit under the 1000 entry cap."""
    out = await _tk(monkeypatch, tmp_path, 600).repo_tree("", max_depth=1)
    assert "[TRUNCATED" not in out
    assert out.count("040000 tree -\td") == 600


async def test_1005_dirs_truncate_at_1000(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """1005 directories truncate at 1000."""
    out = await _tk(monkeypatch, tmp_path, 1005).repo_tree("", max_depth=1)
    assert MAX_TREE_ENTRIES == 1000
    assert "[TRUNCATED after 1000 entries - pass a narrower path]" in out


def test_budgets_and_cap() -> None:
    """Constants raised; 20 KiB output passes uncapped."""
    assert in_app_sdk.MAX_TOOL_OUTPUT_BYTES == 65_536
    assert in_app_sdk.MAX_TURN_TOOL_OUTPUT_BYTES == 262_144
    assert in_app_sdk.MAX_TURNS_LIMIT == 12
    assert in_app_sdk.MAX_TOOL_CALLS_LIMIT == 80
    assert in_app_sdk.MAX_IMAGES_PER_RUN == 16
    assert "[TRUNCATED" not in _cap_text("x" * 20_480)


def test_preamble_rules() -> None:
    """Clean-room rules present; placeholders preserved."""
    assert "<TICKET_ID>" in HARDENED_GATE_PREAMBLE
    assert "transition.issue" in HARDENED_GATE_PREAMBLE
    assert "Historical automated gate" in HARDENED_GATE_PREAMBLE
    assert "{delimiter}" in HARDENED_GATE_PREAMBLE
    assert "{nonce}" in HARDENED_GATE_PREAMBLE
