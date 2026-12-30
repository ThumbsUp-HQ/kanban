# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for scripts.drain_cancelled_gate_queue."""

from __future__ import annotations

import ast
import email.message
import http.client
import http.server
import io
import json
import os
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Self

import pytest
import yaml

from kanban.issues.proof import validate_reality_checker_report
from kanban.workflows.async_gate import _gate_result_from_row
from mcp.protocol import InMemorySessionStore
from mcp.query_dsl import normalize_search_tickets_args, parse_search_query_dsl
from mcp.registry import Surface
from mcp.surfaces.agent.complete_work import _format_complete_response
from mcp.surfaces.agent.transition_ticket import _format_transition_response
from mcp.yaml_out import dump_yaml
from scripts import drain_cancelled_gate_queue as mod

_VALID_RC_REPORT = """# Integration Agent Reality-Based Report

## Reality Check Validation
All checks passed across unit, integration, and security gates.

## Complete System Evidence
Evidence verified with exact hashes and test outputs.

## Integration Testing Results
24 passed with 0 warnings.

## Comprehensive Issue Assessment
No blocking or medium issues remain.

## Realistic Quality Certification
Verdict: READY
Grade: A
Fail-closed and fail-safe invariants verified.

## Deployment Readiness Assessment
Production Readiness: READY
Ready for deployment.
"""


class _FakeHttpResponse:
    """Minimal HTTP response context manager compatible with urllib.request."""

    def __init__(
        self,
        body: bytes,
        *,
        content_type: str = "application/json",
        session_id: str | None = None,
    ) -> None:
        self._stream = io.BytesIO(body)
        self.headers = email.message.Message()
        self.headers["Content-Type"] = content_type
        if session_id is not None:
            self.headers["Mcp-Session-Id"] = session_id

    def read(self, amt: int = -1) -> bytes:
        return self._stream.read(amt)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class _FakeMcpClient(mod.McpHttpClient):
    """In-memory MCP client recording every tool call for queue tests."""

    def __init__(self, handler: Any) -> None:  # noqa: ANN401 - flexible test callback
        super().__init__(
            "http://127.0.0.1:8080/mcp/agent",
            "super-secret-token-value",
            sleep_fn=lambda _s: None,
        )
        self._handler = handler
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool_name, dict(arguments)))
        return dict(self._handler(tool_name, arguments, self.calls))


def _make_qa_ticket(
    qa_root: Path,
    key: str,
    *,
    with_rc_report: bool = True,
    canonical_rc: bool = True,
    with_ci_url: bool = True,
) -> None:
    ticket_dir = qa_root / key
    ticket_dir.mkdir(parents=True, exist_ok=True)
    if with_ci_url:
        (ticket_dir / "build-check.txt").write_text(
            "CI: https://dash.hackedyour.info/runs/12345\n",
            encoding="utf-8",
        )
    if with_rc_report:
        body = _VALID_RC_REPORT if canonical_rc else "verdict: READY\ngrade: A\n"
        (ticket_dir / "reality-checker-report.md").write_text(
            body,
            encoding="utf-8",
        )


def _make_config(
    tmp_path: Path,
    *,
    dry_run: bool = False,
    max_retries: int = 3,
    poll_seconds: int = 10,
    limit: int | None = None,
) -> mod.DrainConfig:
    return mod.DrainConfig(
        project="KAN",
        prefixes=("[DONE]", "[done]"),
        dry_run=dry_run,
        max_retries=max_retries,
        state_path=tmp_path / ".local" / "state.json",
        poll_seconds=poll_seconds,
        limit=limit,
        qa_root=tmp_path / "docs" / "qa",
        allow_missing_rc_report=False,
    )


def test_script_imports_strictly_python_stdlib() -> None:
    """scripts/drain_cancelled_gate_queue.py must remain 100% pure Python stdlib."""
    source_path = Path(mod.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in sys.stdlib_module_names, f"Non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports forbidden in standalone stdlib script"
            assert node.module is not None
            top = node.module.split(".", 1)[0]
            assert top in sys.stdlib_module_names, f"Non-stdlib import: {node.module}"


def test_rc_report_validation_parity_with_kanban_proof() -> None:
    """RC report validation aligns with kanban.issues.proof.validate_reality_checker_report."""
    validate_reality_checker_report(_VALID_RC_REPORT, require_ready=True)
    assert mod.is_valid_rc_report_body(_VALID_RC_REPORT) is True
    assert mod.parse_ready_rc_report(_VALID_RC_REPORT) == {"verdict": "READY", "grade": "A"}

    # Broadened contradiction tokens rejected across H2 sections 1-4 (not just 5-6)
    for early_bad in (
        "FAILURES",
        "FAILING",
        "ERROR",
        "BROKEN",
        "VETO",
        "DENIED",
        "NOT APPROVED",
        "UNVERIFIED",
        "INCOMPLETE",
        "REJECTING",
        "BLOCKING",
    ):
        poisoned_early = _VALID_RC_REPORT.replace(
            "All checks passed across unit, integration, and security gates.",
            f"Note: {early_bad} detected during review.",
        )
        assert mod.is_valid_rc_report_body(poisoned_early) is False, (
            f"Failed to reject section-1 contradiction {early_bad!r}"
        )

    # Conditional or negated READY lines must NOT satisfy _STRUCTURED_READY_RE
    for bad_ready in (
        "Verdict: READY if CI passes",
        "Verdict: READY (conditional)",
        "Status: READY pending review",
        "READY, after fixes",
        "READY?",
    ):
        bad_ready_doc = _VALID_RC_REPORT.replace("Verdict: READY", bad_ready).replace(
            "Production Readiness: READY", "Deployment notes only."
        )
        assert mod.is_valid_rc_report_body(bad_ready_doc) is False, (
            f"Failed to reject conditional READY line {bad_ready!r}"
        )

    # Benign negated counts ("No blocking...", "0 failures", "zero errors") remain valid
    assert (
        mod.is_valid_rc_report_body(
            _VALID_RC_REPORT.replace(
                "24 passed with 0 warnings.", "24 passed with 0 warnings, 0 failures, zero errors."
            )
        )
        is True
    )
    # "not no blocking" must still be rejected
    assert (
        mod.is_valid_rc_report_body(
            _VALID_RC_REPORT.replace(
                "No blocking or medium issues remain.", "not no blocking issue."
            )
        )
        is False
    )

    # Emoji H2 headings, bolded fields, HTML comments, and 3-char fences (proof.py parity)
    rich_parity_valid = """# Integration Agent Reality-Based Report

## 🔍 Reality Check Validation
<!-- NEEDS_WORK Grade: F in comment -->
Checked.

## 📦 Complete System Evidence
```markdown
## Realistic Quality Certification
Verdict: NEEDS_WORK
Grade: F
```
Evidence attached.

## 🧪 Integration Testing Results
~~~text
Grade: F
NOT READY
~~~
All green.

## 📋 Comprehensive Issue Assessment
<!-- multi-line comment
NEEDS_WORK
Grade: D
-->
Zero regressions.

## ✅ Realistic Quality Certification
- **Verdict**: **READY**
- **Overall Quality Rating**: **A+**

## 🚀 Deployment Readiness Assessment
**Deployment Status**: **READY**
"""
    validate_reality_checker_report(rich_parity_valid, require_ready=True)
    assert mod.parse_ready_rc_report(rich_parity_valid) == {"verdict": "READY", "grade": "A+"}

    # 4-backtick outer fence containing nested 3-backtick inner fence does not close early
    four_backtick_valid = rich_parity_valid.replace(
        "```markdown\n## Realistic Quality Certification\nVerdict: NEEDS_WORK\nGrade: F\n```",
        "````markdown\n```\n## Realistic Quality Certification\n"
        "Verdict: NEEDS_WORK\nGrade: F\n```\n````",
    )
    validate_reality_checker_report(four_backtick_valid, require_ready=True)
    assert mod.parse_ready_rc_report(four_backtick_valid) == {"verdict": "READY", "grade": "A+"}

    # Inline HTML comment followed by fence on same line + table non-passing grade rejected
    post_comment_fence_valid = _VALID_RC_REPORT.replace(
        "Verdict: READY\nGrade: A",
        "<!-- note --> ```\nNEEDS_WORK\n```\nVerdict: READY\nGrade: A-",
    )
    validate_reality_checker_report(post_comment_fence_valid, require_ready=True)
    assert mod.parse_ready_rc_report(post_comment_fence_valid) == {
        "verdict": "READY",
        "grade": "A-",
    }
    table_contradict = _VALID_RC_REPORT + "\n| **Grade** | `C+` |\n"
    assert mod.is_valid_rc_report_body(table_contradict) is False

    # Inline single-line backtick code span does NOT swallow subsequent contradictions
    inline_code_fail = _VALID_RC_REPORT.replace(
        "Fail-closed and fail-safe invariants verified.",
        "```inline span```\nNEEDS_WORK",
    )
    assert mod.is_valid_rc_report_body(inline_code_fail) is False

    # READY/A in Reality Check Validation does NOT rescue missing/bad certification section
    early_section_smuggle = """# Integration Agent Reality-Based Report

## Reality Check Validation
Verdict: READY
Grade: A

## Complete System Evidence
Evidence.

## Integration Testing Results
Tests.

## Comprehensive Issue Assessment
Issues.

## Realistic Quality Certification
Assessment complete without structured verdict or grade.

## Deployment Readiness Assessment
Deployment notes only.
"""
    with pytest.raises(ValueError, match="READY"):
        validate_reality_checker_report(early_section_smuggle, require_ready=True)
    assert mod.is_valid_rc_report_body(early_section_smuggle) is False

    # Contradiction markers (multi-word \s+, hyphens, FAIL-GATE, NFKC/Cf zero-width evasion)
    for bad_marker in (
        "NOT  READY",
        "NOT\nREADY",
        "NOT-READY",
        "NOT_READY",
        "NEEDS\nWORK",
        "NEEDS-WORK",
        "NEEDS_WORK",
        "FAIL",
        "FAIL-GATE",
        "FAILED",
        "HOLD",
        "BLOCKED",
        "REJECT",
        "REJECTED",
        "NEEDS_W\u200bORK",
        "\uff2e\uff25\uff25\uff24\uff33_\uff37\uff2f\uff32\uff2b",
    ):
        poisoned = _VALID_RC_REPORT + f"\nNote: {bad_marker}\n"
        assert mod.is_valid_rc_report_body(poisoned) is False, f"Failed to reject {bad_marker!r}"

    # Non-passing grades (plain, bold, backtick, bracket, table, bullet) rejected even with READY
    for bad_grade_line in (
        "Grade: B+",
        "**Grade:** `F`",
        "| Grade | C+ |",
        "Overall Quality Rating: [D]",
        "- **Grade** C",
    ):
        bad_grade_doc = _VALID_RC_REPORT.replace("Grade: A", bad_grade_line)
        assert mod.is_valid_rc_report_body(bad_grade_doc) is False

    # Missing READY status when grade A is present
    no_ready_doc = _VALID_RC_REPORT.replace("Verdict: READY", "Observation: complete").replace(
        "Production Readiness: READY", "Notes: nominal"
    )
    with pytest.raises(ValueError, match="READY"):
        validate_reality_checker_report(no_ready_doc, require_ready=True)
    assert mod.is_valid_rc_report_body(no_ready_doc) is False

    # CWE-1333 ReDoS regression: linear time on repeated whitespace/delimiter non-matches
    for redos_payload in (
        "NEEDS" + " " * 60 + "X",
        "NOT" + " " * 60 + "X",
        "NEEDS" + "_-" * 30 + "X",
        "Grade:" + " " * 60 + "Z",
        "Grade" + " " * 60 + "Z",
    ):
        t0 = time.monotonic()
        assert mod.parse_ready_rc_report(_VALID_RC_REPORT + f"\n{redos_payload}\n") == {
            "verdict": "READY",
            "grade": "A",
        }
        assert time.monotonic() - t0 < 0.5, f"Regex stalled on {redos_payload!r}"


def test_nested_rc_ignored_and_ci_url_hardening(tmp_path: Path) -> None:
    """Nested reality-checker-report.md is ignored; CI URL enforces <=2048 & no bare fallback."""
    qa_root = tmp_path / "docs" / "qa"
    nested_dir = qa_root / "KAN-20" / "archive"
    nested_dir.mkdir(parents=True)
    (nested_dir / "reality-checker-report.md").write_text(_VALID_RC_REPORT, encoding="utf-8")
    # Also add case-variant smuggled artifact name and trailing-punctuation URL + CI run URL
    (qa_root / "KAN-20" / "Reality-Checker-Report.md").write_text("draft", encoding="utf-8")
    (qa_root / "KAN-20" / "message-to-reality-checker.md").write_text(
        "Repo homepage https://github.com/ThumbsUp-HQ/kanban and root https://dash.hackedyour.info/.\n",
        encoding="utf-8",
    )
    (qa_root / "KAN-20" / "unit-test-results.txt").write_text(
        "Verified in https://github.com/ThumbsUp-HQ/kanban/actions/runs/987654321.\n",
        encoding="utf-8",
    )

    assert mod.has_reality_checker_report(qa_root, "KAN-20") is False
    artifacts, ci_url, rc_info, rc_body = mod.discover_qa_artifacts(qa_root, "KAN-20")
    assert rc_info is None
    assert rc_body is None
    # Trailing '.' stripped and /actions/runs/ preferred
    assert ci_url == "https://github.com/ThumbsUp-HQ/kanban/actions/runs/987654321"
    assert any(a.endswith("archive/reality-checker-report.md") for a in artifacts)

    # _build_complete_work_args strips BOTH nested and case-variant reality-checker-report.md
    cw_args = mod._build_complete_work_args(ticket_key="KAN-20", qa_root=qa_root)  # noqa: SLF001
    proof = cw_args["verification_proof"]
    assert "reality_checker" not in proof
    assert all(
        not item.lower().endswith("/reality-checker-report.md") for item in proof["artifacts"]
    )
    assert proof["ci_run_url"] == "https://github.com/ThumbsUp-HQ/kanban/actions/runs/987654321"

    # Valid top-level RC report MUST NOT forward raw unstripped rc_body as summary
    (qa_root / "KAN-23").mkdir(parents=True)
    (qa_root / "KAN-23" / "reality-checker-report.md").write_text(
        _VALID_RC_REPORT, encoding="utf-8"
    )
    (qa_root / "KAN-23" / "unit-test-results.txt").write_text(
        "CI: https://github.com/ThumbsUp-HQ/kanban/actions/runs/123456\n", encoding="utf-8"
    )
    cw_valid_rc = mod._build_complete_work_args(ticket_key="KAN-23", qa_root=qa_root)  # noqa: SLF001
    assert "# Integration Agent Reality-Based Report" not in cw_valid_rc["summary"]
    assert "verdict=READY, grade=A" in cw_valid_rc["summary"]
    assert cw_valid_rc["verification_proof"]["reality_checker"] == {
        "verdict": "READY",
        "grade": "A",
    }

    # Overlong (>2048 chars), credentialed, and bare homepage URLs are rejected without fabrication
    (qa_root / "KAN-21").mkdir(parents=True)
    overlong = "https://dash.hackedyour.info/runs/" + ("1" * 2030)
    assert len(overlong) > 2048
    cred_url = "https://user" + ":secret@dash.hackedyour.info/runs/1"
    (qa_root / "KAN-21" / "build-check.txt").write_text(
        f"Bad1: {overlong}\nBad2: {cred_url}\nBare: https://dash.hackedyour.info/\n",
        encoding="utf-8",
    )
    _, ci_url_21, _, _ = mod.discover_qa_artifacts(qa_root, "KAN-21")
    assert ci_url_21 is None
    cw_no_ci = mod._build_complete_work_args(ticket_key="KAN-21", qa_root=qa_root)  # noqa: SLF001
    assert "verification_proof" not in cw_no_ci

    # M4: Non-CI status/docs URLs are rejected (no arbitrary HTTPS fallback)
    (qa_root / "KAN-22").mkdir(parents=True)
    (qa_root / "KAN-22" / "build-check.txt").write_text(
        "Status page: https://status.hackedyour.info/commit/abcdef12;\n"
        "Docs link: https://example.com/docs/reference\n",
        encoding="utf-8",
    )
    _, ci_url_22, _, _ = mod.discover_qa_artifacts(qa_root, "KAN-22")
    assert ci_url_22 is None
    # L3: Cross-workspace colliding key 'ws/KAN-20' fails closed cleanly
    assert mod.has_reality_checker_report(qa_root, "ws/KAN-20") is False
    assert mod.discover_qa_artifacts(qa_root, "ws/KAN-20") == ([], None, None, None)


def test_validate_base_url_tokens_c1_controls_and_regex_anchors() -> None:
    r"""HTTPS/loopback, bearer token CRLF/C1/surrogates, and \Z/{1,18}/no-.. checks."""
    assert (
        mod.validate_base_url("https://k.hackedyour.info/mcp/agent")
        == "https://k.hackedyour.info/mcp/agent"
    )
    assert mod.validate_base_url("http://127.0.0.1:8921/mcp/agent").startswith("http://127.0.0.1")
    assert mod.validate_base_url("http://localhost:8000/mcp/agent").startswith("http://localhost")
    assert mod.validate_base_url("http://[::1]:8000/mcp/agent").startswith("http://[::1]")

    for bad_url in (
        "http://k.hackedyour.info/mcp/agent",
        "http://example.com/mcp",
        "ftp://k.hackedyour.info/mcp",
        "https://user" + ":pass@k.hackedyour.info/mcp",
        "https://",
        "",
        "https://k.hackedyour.info/\x00bad",
        "https://k.hackedyour.info/\x85bad",
    ):
        with pytest.raises(mod.ConfigValidationError):
            mod.validate_base_url(bad_url)

    assert mod.validate_bearer_token("tok_valid_123-ABC.xyz") == "tok_valid_123-ABC.xyz"
    for bad_tok in (
        "",
        "   ",
        "tok_secret\r\nX-Injected: 1",
        "tok_secret\n",
        "tok_secret\r",
        "tok secret",
        "tok\x00secret",
        "tok\x85secret",
        "tok\x9fsecret",
        "tok\u2028secret",
        "tok\ud800secret",
    ):
        with pytest.raises(mod.ConfigValidationError) as exc_info:
            mod.validate_bearer_token(bad_tok)
        assert "tok_secret" not in str(exc_info.value)

    # \Z trailing-newline and {1,18} sequence length bounds + no-.. artifact relpath checks
    assert mod.extract_sequence_number("KAN-123\n") == mod._SEQ_NO_SORT_FALLBACK  # noqa: SLF001
    assert mod.extract_sequence_number("KAN-" + ("9" * 19)) == mod._SEQ_NO_SORT_FALLBACK  # noqa: SLF001
    assert mod.extract_sequence_number("KAN-" + ("9" * 18)) == int("9" * 18)
    assert mod._is_safe_artifact_relpath("unit-test-results.txt") is True  # noqa: SLF001
    for bad_rel in ("..", "a/../b.txt", "a//b.txt", "/lead.txt", "trail/", "./a.txt", "a/./b"):
        assert mod._is_safe_artifact_relpath(bad_rel) is False  # noqa: SLF001


def test_validate_cli_scalars_and_poll_bounds() -> None:
    """Scalar validators reject invalid projects, prefixes, env names, C1 controls, and bounds."""
    assert mod.validate_project("KAN") == "KAN"
    assert mod.validate_prefixes("[DONE], [done]") == ("[DONE]", "[done]")
    assert mod.validate_poll_seconds(5) == 5
    assert mod.validate_poll_seconds(300) == 300
    assert mod.validate_max_retries(0) == 0
    assert mod.validate_limit(5) == 5
    assert mod.validate_limit(None) is None
    assert mod.validate_token_env("KANBAN_MCP_TOKEN") == "KANBAN_MCP_TOKEN"

    for bad_proj in ("bad-proj", "KAN\x85", "A"):
        with pytest.raises(mod.ConfigValidationError):
            mod.validate_project(bad_proj)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_prefixes(" , ")
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_poll_seconds(4)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_poll_seconds(301)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_max_retries(-1)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_limit(0)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_token_env("123-INVALID")


def test_state_file_and_qa_root_reject_traversal_symlinks_and_surrogates(
    tmp_path: Path,
) -> None:
    """--state-file and --qa-root reject .., symlinks, control/C1 chars, and surrogates."""
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path("../escape.json", cwd=tmp_path)
    # Double dots inside a directory name (not a '..' segment) are allowed when contained
    assert mod.validate_state_file_path("sub..dir/state.json", cwd=tmp_path) == (
        tmp_path / "sub..dir" / "state.json"
    )
    # Absolute paths escaping allowed root are rejected
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path("/etc/passwd", cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_qa_root("/etc", cwd=tmp_path)
    # Absolute path inside allowed root succeeds
    inside_state = tmp_path / "state.json"
    assert mod.validate_state_file_path(str(inside_state), cwd=tmp_path) == inside_state
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_qa_root("docs/../../etc", cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path("bad\x07.json", cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path("bad\x8f.json", cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_qa_root("docs/\ud800bad", cwd=tmp_path)

    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path(str(link_dir / "state.json"), cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_qa_root(str(link_dir), cwd=tmp_path)

    target_file = tmp_path / "target.json"
    target_file.write_text("{}", encoding="utf-8")
    link_file = tmp_path / "state_link.json"
    link_file.symlink_to(target_file)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path(str(link_file), cwd=tmp_path)


def test_state_file_project_mismatch_entry_schemas_and_nofollow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """State file enforces project match, non-bool retries, O_NOFOLLOW, and no post-chmod."""
    state_path = tmp_path / ".local" / "state.json"
    initial = mod.load_state_file(state_path, project="KAN")
    assert initial == {"version": 1, "project": "KAN", "tickets": {}}

    def forbid_path_chmod(_self: Path, _mode: int, **_kw: Any) -> None:  # noqa: ANN401
        msg = "Path.chmod must not be called; use os.fchmod(fd, 0o600)"
        raise AssertionError(msg)

    monkeypatch.setattr(Path, "chmod", forbid_path_chmod)
    mod.save_state_file_atomic(
        state_path,
        {
            "version": 1,
            "project": "KAN",
            "tickets": {
                "KAN-1": {
                    "status": "done",
                    "retries": 0,
                    "reason": "ok",
                    "last_error": "none",
                }
            },
        },
    )
    assert stat.S_IMODE(state_path.stat().st_mode) == 0o600
    loaded = mod.load_state_file(state_path, project="KAN")
    assert loaded["tickets"]["KAN-1"]["status"] == "done"

    # Cross-project mismatch fails closed
    with pytest.raises(mod.CorruptStateError, match="project mismatch"):
        mod.load_state_file(state_path, project="OTHER")

    # Symlink on state_path fails closed on both load (O_NOFOLLOW) and save
    sym_state = tmp_path / ".local" / "sym-state.json"
    sym_state.symlink_to(state_path)
    with pytest.raises(mod.CorruptStateError, match="Symlink refused"):
        mod.load_state_file(sym_state, project="KAN")
    with pytest.raises(mod.ConfigValidationError, match="Symlink refused"):
        mod.save_state_file_atomic(sym_state, loaded)

    # Directory in place of state_path fails closed
    dir_state = tmp_path / ".local" / "dir-state.json"
    dir_state.mkdir()
    with pytest.raises(mod.CorruptStateError):
        mod.load_state_file(dir_state, project="KAN")

    # Invalid JSON / version / tickets / ticket entry schemas (bool/str/negative retries, bad key)
    bad_ticket_entries: tuple[Any, ...] = (
        "not-a-dict",
        {"status": "unknown", "retries": 0},
        {"status": "done", "retries": True},
        {"status": "done", "retries": "0"},
        {"status": "done", "retries": -1},
        {"status": "done", "retries": 0, "reason": 123},
        {"status": "done", "retries": 0, "last_error": []},
    )
    invalid_payloads = [
        "{corrupt json",
        "[]",
        json.dumps({"version": True, "project": "KAN", "tickets": {}}),
        json.dumps({"version": 2, "project": "KAN", "tickets": {}}),
        json.dumps({"version": 1, "project": "KAN", "tickets": []}),
        json.dumps(
            {
                "version": 1,
                "project": "KAN",
                "tickets": {"BADKEY": {"status": "done", "retries": 0}},
            }
        ),
        *[
            json.dumps({"version": 1, "project": "KAN", "tickets": {"KAN-1": bad_entry}})
            for bad_entry in bad_ticket_entries
        ],
    ]
    for payload in invalid_payloads:
        state_path.write_text(payload, encoding="utf-8")
        with pytest.raises(mod.CorruptStateError):
            mod.load_state_file(state_path, project="KAN")

    # Symlink parent and oversized state file fail closed
    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(tmp_path / ".local", target_is_directory=True)
    with pytest.raises(mod.CorruptStateError, match="Symlink parent"):
        mod.load_state_file(sym_parent / "state.json", project="KAN")
    monkeypatch.setattr(mod, "MAX_STATE_FILE_BYTES", 16)
    state_path.write_text(
        json.dumps({"version": 1, "project": "KAN", "tickets": {}}),
        encoding="utf-8",
    )
    with pytest.raises(mod.CorruptStateError, match="exceeds 16 bytes"):
        mod.load_state_file(state_path, project="KAN")


def test_strip_leading_prefix_and_sequence_edge_cases() -> None:
    """Only a single leading matching prefix plus whitespace is stripped."""
    prefixes = ("[DONE]", "[done]")
    assert mod.strip_leading_prefix("[DONE] Fix bug", prefixes) == "Fix bug"
    assert mod.strip_leading_prefix("[done]   Fix [DONE] bug", prefixes) == "Fix [DONE] bug"
    assert mod.strip_leading_prefix("[DONE][DONE] Fix", prefixes) == "[DONE] Fix"
    assert mod.strip_leading_prefix("[DONE]", prefixes) == "[DONE]"
    assert mod.strip_leading_prefix("Regular title [DONE]", prefixes) == "Regular title [DONE]"
    assert mod.extract_sequence_number("KAN-910") == 910
    assert mod.extract_sequence_number("INVALID") > 10**12
    assert mod.redact_secrets("abc", None) == "abc"


def test_discover_qa_artifacts_and_rc_validation(tmp_path: Path) -> None:
    """Symlinks are ignored and RC report validation enforces canonical headers."""
    qa_root = tmp_path / "qa"
    _make_qa_ticket(qa_root, "KAN-15", with_rc_report=True, canonical_rc=True)
    secret = tmp_path / "outside.txt"
    secret.write_text("secret", encoding="utf-8")
    (qa_root / "KAN-15" / "evil-link.txt").symlink_to(secret)
    (qa_root / "KAN-15" / "notes.txt").write_text("notes", encoding="utf-8")
    artifacts, ci_url, rc_info, rc_body = mod.discover_qa_artifacts(qa_root, "KAN-15")
    assert ci_url == "https://dash.hackedyour.info/runs/12345"
    assert rc_info == {"verdict": "READY", "grade": "A"}
    assert rc_body is not None
    assert "# Integration Agent Reality-Based Report" in rc_body
    assert "docs/qa/KAN-15/evil-link.txt" not in artifacts
    assert "docs/qa/KAN-15/reality-checker-report.md" in artifacts
    assert mod.discover_qa_artifacts(qa_root, "../etc") == ([], None, None, None)
    assert mod.has_reality_checker_report(qa_root, "../etc") is False
    assert mod.has_reality_checker_report(qa_root, "KAN-404") is False

    _make_qa_ticket(qa_root, "KAN-16", with_rc_report=True, canonical_rc=False)
    assert mod.is_valid_rc_report_body("verdict: READY\ngrade: A\n") is False
    assert mod.is_valid_rc_report_body("bad \ud800 surrogate") is False
    assert mod.is_valid_rc_report_body("x" * 70000) is False


def test_parse_inline_safe_yaml_subset_and_markdown_block_scalars() -> None:
    """YAML parser preserves raw Markdown (#, ---, blanks,  # ) inside | / > block scalars."""
    yaml_payload = (
        "total: 2\n"
        "next_cursor: null\n"
        "items:\n"
        "- key: KAN-1\n"
        "  summary: '[DONE] It''s working'  # inline comment\n"
        '  tags: [ops, "gate"]\n'
        "  meta: {priority: 1, active: true}\n"
        "  gate:\n"
        "    status: pending\n"
        "- key: KAN-2\n"
        '  summary: "[done] Second"\n'
        "  score: 9.5\n"
        "  active: false\n"
        "  nested_list:\n"
        "  - alpha\n"
        "  - beta\n"
        "  empty_val:\n"
    )
    parsed = mod.parse_inline_safe_yaml(yaml_payload)
    assert parsed["total"] == 2
    assert parsed["next_cursor"] is None
    assert parsed["items"][0]["key"] == "KAN-1"
    assert parsed["items"][0]["summary"] == "[DONE] It's working"
    assert parsed["items"][0]["tags"] == ["ops", "gate"]
    assert parsed["items"][0]["meta"] == {"priority": 1, "active": True}
    assert parsed["items"][0]["gate"] == {"status": "pending"}
    assert parsed["items"][1]["score"] == 9.5
    assert parsed["items"][1]["active"] is False
    assert parsed["items"][1]["nested_list"] == ["alpha", "beta"]
    assert parsed["items"][1]["empty_val"] is None
    assert mod.parse_inline_safe_yaml("---\n# comment only\n") == {}

    # Block scalar with leading blank, Markdown headings (#), ---, inline ' # ', and sub-indent
    md_block_yaml = (
        "key: KAN-55\n"
        "comment: |-  # header comment stripped\n"
        "\n"
        "  # Heading One\n"
        "\n"
        "  ---\n"
        "  ## Section Two\n"
        "  Value with  # spaced hash preserved\n"
        "    indented code line\n"
        "\n"
        "kept_trailing: |+\n"
        "  alpha\n"
        "empty_block: |-\n"
        "folded_paragraphs: >-\n"
        "  para one line a\n"
        "  para one line b\n"
        "\n"
        "  para two\n"
        "seq_blocks:\n"
        "- |-\n"
        "  # Seq item markdown\n"
        "- note: |-\n"
        "    # Nested seq map heading\n"
        "  code: E1\n"
        "trailing_empty: >-\n"
    )
    md_parsed = mod.parse_inline_safe_yaml(md_block_yaml)
    assert md_parsed["comment"] == (
        "\n# Heading One\n\n---\n## Section Two\n"
        "Value with  # spaced hash preserved\n  indented code line"
    )
    assert md_parsed["kept_trailing"] == "alpha\n"
    assert md_parsed["empty_block"] == ""
    assert md_parsed["trailing_empty"] == ""
    assert md_parsed["folded_paragraphs"] == "para one line a para one line b\n\npara two"
    assert md_parsed["seq_blocks"] == [
        "# Seq item markdown",
        {"note": "# Nested seq map heading", "code": "E1"},
    ]


def test_dry_run_pagination_and_seen_cursors_loop_guard(tmp_path: Path) -> None:
    """--dry-run issues only search_tickets, sorts, and fails closed on cursor loops."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-10", with_rc_report=True)
    _make_qa_ticket(qa_root, "KAN-2", with_rc_report=False)

    def handler(tool: str, args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        assert tool == "search_tickets"
        assert args["states"] == ["Cancelled"]
        if args.get("cursor") == "page-2":
            return {
                "total": 3,
                "items": [{"key": "KAN-2", "summary": "[DONE] Second"}],
            }
        return {
            "total": 3,
            "items": [
                {"key": "KAN-10", "summary": "[done] Tenth"},
                {"key": "KAN-99", "summary": "No prefix here"},
            ],
            "next_cursor": "page-2",
        }

    client = _FakeMcpClient(handler)
    summary = mod.drain_queue(client, _make_config(tmp_path, dry_run=True, limit=5))
    assert [name for name, _ in client.calls] == ["search_tickets", "search_tickets"]
    assert [item.key for item in summary.plan] == ["KAN-2", "KAN-10"]
    assert summary.plan[0].action == "skip"
    assert summary.plan[0].reason == "missing_reality_checker_report"
    assert summary.plan[1].action == "drain"
    assert summary.plan[1].stripped_summary == "Tenth"
    assert not (tmp_path / ".local" / "state.json").exists()

    # Repeating next_cursor triggers seen_cursors loop detection
    def loop_handler(_tool: str, _args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        return {
            "total": 2,
            "items": [{"key": "KAN-10", "summary": "[DONE] Loop"}],
            "next_cursor": "cursor-repeat",
        }

    with pytest.raises(mod.McpTransportError, match="Pagination cursor loop detected"):
        mod.drain_queue(_FakeMcpClient(loop_handler), _make_config(tmp_path, dry_run=True))

    # Non-list items fails closed
    with pytest.raises(mod.McpTransportError, match="'items' must be a list"):
        mod.drain_queue(
            _FakeMcpClient(lambda _t, _a, _c: {"total": 0, "items": "bad"}),
            _make_config(tmp_path, dry_run=True),
        )


def _make_live_poll_handler(state: dict[str, int]) -> Any:  # noqa: ANN401
    """Build deterministic fake MCP tool handler for concurrency=1 + NEEDS_WORK tests."""
    read_sequences: dict[str, tuple[dict[str, Any], ...]] = {
        "KAN-5": (
            {"key": "KAN-5", "summary": "[DONE] Implement feature"},
            {"key": "KAN-5", "state": "In Progress", "gate": "pending"},
            {"key": "KAN-5", "state": {"name": "Done"}, "gate": "approved"},
        ),
        "KAN-6": (
            {"key": "KAN-6", "summary": "[DONE] Needs work despite Done"},
            {"key": "KAN-6", "state": "Done", "verdict": "NEEDS_WORK"},
        ),
    }

    def _handle_search(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("gate_status") == "pending":
            assert args.get("include_closed") is True
            state["pending"] += 1
            if state["pending"] == 1:
                return {"total": 1, "items": [{"key": "KAN-1"}]}
            if state["pending"] == 3:
                return {"total": 1, "items": [{"key": "KAN-5"}]}
            return {"total": 0}
        return {
            "total": 2,
            "items": [
                {"key": "KAN-5", "summary": "[DONE] Implement feature"},
                {"key": "KAN-6", "summary": "[DONE] Needs work despite Done"},
            ],
        }

    def handler(tool: str, args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            return _handle_search(args)
        ident = str(args.get("identifier", ""))
        if tool == "read_ticket":
            key_counter = f"polls_{ident}"
            idx = state.get(key_counter, 0)
            state[key_counter] = idx + 1
            if idx >= 1:
                assert args.get("lod") == "full"
            return dict(read_sequences[ident][idx])
        if tool == "complete_work":
            proof = args["verification_proof"]
            assert proof["ci_run_url"] == "https://dash.hackedyour.info/runs/12345"
            assert f"docs/qa/{ident}/reality-checker-report.md" in proof["artifacts"]
            assert proof["reality_checker"] == {"verdict": "READY", "grade": "A"}
            return {"key": ident, "status": "pending_gate", "execution_id": "e1"}
        return {"key": ident, "state": "In Progress"}

    return handler


def test_live_concurrency_one_string_gate_pending_and_needs_work_rejection(
    tmp_path: Path,
) -> None:
    """Live drain handles string gate='pending' and rejects verdict='NEEDS_WORK' even on Done."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-5", with_rc_report=True, canonical_rc=True)
    _make_qa_ticket(qa_root, "KAN-6", with_rc_report=True, canonical_rc=True)
    config = _make_config(tmp_path, poll_seconds=10)
    state = {"pending": 0}
    sleeps: list[float] = []

    client = _FakeMcpClient(_make_live_poll_handler(state))
    summary = mod.drain_queue(client, config, sleep_fn=sleeps.append)
    assert summary.done == 1
    assert summary.bounced == 1
    persisted = mod.load_state_file(config.state_path, project="KAN")
    assert persisted["tickets"]["KAN-5"]["status"] == "done"
    assert persisted["tickets"]["KAN-6"] == {"status": "bounced", "retries": 1}


def test_wait_for_no_pending_gates_fails_closed_on_invalid_schemas() -> None:
    """_wait_for_no_pending_gates fails closed on invalid schemas and accepts stripped total: 0."""
    bad_payloads: tuple[dict[str, Any], ...] = (
        {},
        {"items": []},
        {"total": 1},
        {"total": True, "items": []},
        {"total": "0", "items": []},
        {"total": -1, "items": []},
        {"total": 0, "items": "not-a-list"},
    )
    for bad_payload in bad_payloads:
        client = _FakeMcpClient(lambda _t, _a, _c, p=bad_payload: p)
        with pytest.raises(mod.McpTransportError, match="Malformed search_tickets"):
            mod._wait_for_no_pending_gates(  # noqa: SLF001
                client, project="KAN", poll_seconds=5, sleep_fn=lambda _s: None
            )

    # C1: stripped YAML {"total": 0} (missing 'items' when total == 0) succeeds cleanly
    ok_client = _FakeMcpClient(lambda _t, _a, _c: {"total": 0})
    mod._wait_for_no_pending_gates(  # noqa: SLF001
        ok_client, project="KAN", poll_seconds=5, sleep_fn=lambda _s: None
    )
    assert ok_client.calls[0][1]["include_closed"] is True


def test_live_noncanonical_rc_omits_smuggled_report_and_redacts_error(tmp_path: Path) -> None:
    """Non-canonical RC report is omitted from proof; error secrets are redacted."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-8", with_rc_report=True, canonical_rc=False)
    _make_qa_ticket(qa_root, "KAN-9", with_rc_report=True, canonical_rc=True)
    _make_qa_ticket(qa_root, "KAN-10", with_rc_report=False)
    config = _make_config(tmp_path, max_retries=2, poll_seconds=5)
    mod.save_state_file_atomic(
        config.state_path,
        {
            "version": 1,
            "project": "KAN",
            "tickets": {
                "KAN-9": {"status": "bounced", "retries": 2},
                "KAN-7": {"status": "done", "retries": 0},
            },
        },
    )

    def handler(tool: str, args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            return {"total": 0, "items": []}
        if tool == "search_tickets":
            return {
                "total": 4,
                "items": [
                    {"key": "KAN-7", "summary": "[done] Seven"},
                    {"key": "KAN-8", "summary": "[done] Eight"},
                    {"key": "KAN-9", "summary": "[done] Nine"},
                    {"key": "KAN-10", "summary": "[done] Ten"},
                ],
            }
        if tool == "read_ticket":
            return {"key": "KAN-8", "summary": "[done] Eight"}
        if tool == "complete_work":
            proof = args["verification_proof"]
            assert "reality_checker" not in proof
            assert "docs/qa/KAN-8/reality-checker-report.md" not in proof["artifacts"]
            err_msg = "GATE_TIMEOUT super-secret-token-value"
            raise mod.McpToolError(err_msg)
        return {"key": "KAN-8"}

    client = _FakeMcpClient(handler)
    summary = mod.drain_queue(client, config, sleep_fn=lambda _s: None)
    assert summary.bounced == 1
    assert summary.skipped == 3
    persisted = mod.load_state_file(config.state_path, project="KAN")
    assert persisted["tickets"]["KAN-8"] == {
        "status": "bounced",
        "retries": 1,
        "last_error": "GATE_TIMEOUT [REDACTED]",
    }
    assert persisted["tickets"]["KAN-9"]["reason"] == "max_retries_exceeded"
    assert persisted["tickets"]["KAN-10"]["reason"] == "missing_reality_checker_report"


def _make_retry_error(url: str, code: int, retry_after: str) -> tuple[io.BytesIO, Exception]:
    """Construct an HTTPError with Retry-After header and trackable BytesIO body."""
    hdrs = email.message.Message()
    hdrs["Retry-After"] = retry_after
    stream = io.BytesIO(b"transient error")
    return stream, urllib.error.HTTPError(url, code, "Transient", hdrs, stream)


def test_http_transport_initialize_404_reinit_yaml_sse_and_429_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transport performs MCP initialize, 429 & 503 retries (closing fp), 404 re-init, and SSE."""
    secret = "tok_live_very_secret_123"
    sleeps: list[float] = []
    client = mod.McpHttpClient(
        "https://k.hackedyour.info/mcp/agent",
        secret,
        sleep_fn=sleeps.append,
    )
    methods_seen: list[str] = []
    error_streams: list[io.BytesIO] = []
    tool_attempts = 0

    def fake_open(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        nonlocal tool_attempts
        del timeout
        assert req.get_header("Authorization") == f"Bearer {secret}"
        assert req.get_header("Mcp-protocol-version") == mod.MCP_PROTOCOL_VERSION
        payload = json.loads((req.data if isinstance(req.data, bytes) else b"{}").decode("utf-8"))
        method = str(payload.get("method", ""))
        methods_seen.append(method)

        if method == "initialize":
            body = json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {}}).encode()
            return _FakeHttpResponse(body, session_id="sid-init")
        if method == "notifications/initialized":
            return _FakeHttpResponse(b"")

        tool_attempts += 1
        if tool_attempts in {1, 2}:
            code, ra = (429, "2") if tool_attempts == 1 else (503, "1.5")
            fp, err = _make_retry_error(req.full_url, code, ra)
            error_streams.append(fp)
            raise err
        if tool_attempts == 3:
            fp_404 = io.BytesIO(b"session expired")
            error_streams.append(fp_404)
            raise urllib.error.HTTPError(
                req.full_url, 404, "Session Not Found", email.message.Message(), fp_404
            )
        sse_json = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"content": [{"type": "text", "text": "total: 0\nitems: []\n"}]},
            }
        )
        return _FakeHttpResponse(
            f"event: message\ndata: {sse_json}\n\n".encode(), content_type="text/event-stream"
        )

    monkeypatch.setattr(client.opener, "open", fake_open)
    assert client.call_tool("search_tickets", {"project": "KAN"}) == {"total": 0, "items": []}
    assert methods_seen == [
        "initialize",
        "notifications/initialized",
        "tools/call",
        "tools/call",
        "tools/call",
        "initialize",
        "notifications/initialized",
        "tools/call",
    ]
    assert sleeps == [2.0, 1.5]
    assert len(error_streams) == 3
    assert all(stream.closed for stream in error_streams)
    assert client.session_id == "sid-init"

    req = urllib.request.Request("https://k.hackedyour.info/mcp/agent", method="POST")
    with pytest.raises(mod.McpTransportError, match="refused for security"):
        mod.NoRedirectHandler().redirect_request(
            req, None, 302, "Found", http.client.HTTPMessage(), "https://evil.test"
        )


def test_http_transport_fail_closed_on_unparsed_raw_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_wait_for_no_pending_gates fails closed if response is unparsed raw_text."""
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_123",
        sleep_fn=lambda _s: None,
    )
    client.session_id = "sid-pre"
    raw_resp = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"content": [{"type": "text", "text": "plain text"}]},
        }
    ).encode()
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(raw_resp),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="Unparseable non-structured response"):
        mod._wait_for_no_pending_gates(  # noqa: SLF001
            client, project="KAN", poll_seconds=5, sleep_fn=lambda _s: None
        )


def test_http_transport_401_timeout_incompleteread_oserror_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP 401, TimeoutError, IncompleteRead, OSError, ValueError, oversized, and redaction."""
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_123",
        max_response_bytes=32,
        sleep_fn=lambda _s: None,
    )
    client.session_id = "sid-pre"
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(b"x" * 64),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="exceeded 32 bytes"):
        client.call_tool("search_tickets", {})

    client_normal = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_123",
        sleep_fn=lambda _s: None,
    )
    client_normal.session_id = "sid-pre"

    # Real HTTP 401 Unauthorized (non-retryable, stream closed, bearer token redacted)
    fp_401 = io.BytesIO(b"unauthorized")

    def http_401_open(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        raise urllib.error.HTTPError(
            req.full_url,
            401,
            "Unauthorized token tok_123 rejected",
            email.message.Message(),
            fp_401,
        )

    monkeypatch.setattr(client_normal.opener, "open", http_401_open)
    with pytest.raises(mod.McpTransportError) as exc_401:
        client_normal.call_tool("search_tickets", {})
    assert "HTTP 401" in str(exc_401.value)
    assert "[REDACTED]" in str(exc_401.value)
    assert "tok_123" not in str(exc_401.value)
    assert fp_401.closed is True

    # TimeoutError, IncompleteRead, ConnectionResetError (OSError), and ValueError in _send_rpc
    for exc_to_raise in (
        TimeoutError("read timed out with tok_123"),
        http.client.IncompleteRead(b"partial", 100),
        ConnectionResetError("peer reset tok_123"),
        ValueError("invalid header tok_123"),
    ):
        monkeypatch.setattr(
            client_normal.opener,
            "open",
            lambda _req, *, timeout=0.0, e=exc_to_raise: (_ for _ in ()).throw(e),  # noqa: ARG005
        )
        with pytest.raises(mod.McpTransportError) as exc_tr:
            client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})
        assert "tok_123" not in str(exc_tr.value)

    err_payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "boom tok_123"}}
    ).encode()
    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(err_payload),  # noqa: ARG005
    )
    with pytest.raises(mod.McpToolError, match=r"\[REDACTED\]"):
        client_normal.call_tool("search_tickets", {})

    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(b"not-json"),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="Invalid JSON"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})

    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(b"[1, 2]"),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="must be a JSON object"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})

    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            b"data: {bad-sse-json\n\n", content_type="text/event-stream"
        ),
    )
    with pytest.raises(mod.McpTransportError, match="Invalid JSON inside SSE"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})

    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            b"event: keepalive\n\ndata: [DONE]\n\n", content_type="text/event-stream"
        ),
    )
    with pytest.raises(mod.McpTransportError, match="Empty SSE"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})

    def url_err_open(_req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        err_msg = "connection refused tok_123"
        raise urllib.error.URLError(err_msg)

    monkeypatch.setattr(client_normal.opener, "open", url_err_open)
    with pytest.raises(mod.McpTransportError, match=r"Network error.*\[REDACTED\]"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})


def test_hermetic_loopback_http_server_cli_dry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    socket_enabled: None,
) -> None:
    """End-to-end CLI --dry-run over a real loopback HTTP server speaking MCP JSON-RPC + YAML."""
    del socket_enabled
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-12", with_rc_report=True)
    _make_qa_ticket(qa_root, "KAN-4", with_rc_report=False)

    expected_token = "loopback_test_bearer_998877"
    seen_requests: list[str] = []

    class _MockMcpHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            auth = self.headers.get("Authorization", "")
            if auth != f"Bearer {expected_token}":
                self.send_response(401)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            method = str(payload.get("method", ""))
            seen_requests.append(method)
            if method == "initialize":
                resp_bytes = json.dumps(
                    {"jsonrpc": "2.0", "id": payload["id"], "result": {"capabilities": {}}}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "sid-loopback-1")
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.end_headers()
                self.wfile.write(resp_bytes)
                return
            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            assert self.headers.get("Mcp-Session-Id") == "sid-loopback-1"
            yaml_body = (
                "total: 2\n"
                "items:\n"
                "- key: KAN-12\n"
                "  summary: '[DONE] Twelfth queued item'\n"
                "- key: KAN-4\n"
                "  summary: '[done] Fourth missing RC'\n"
            )
            rpc_bytes = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {"content": [{"type": "text", "text": yaml_body}]},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(rpc_bytes)))
            self.end_headers()
            self.wfile.write(rpc_bytes)

        def log_message(self, _format: str, *_args: object) -> None:
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockMcpHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("TEST_LOOPBACK_TOKEN", expected_token)
        rc = mod.main(
            [
                "--base-url",
                f"http://127.0.0.1:{port}/mcp/agent",
                "--token-env",
                "TEST_LOOPBACK_TOKEN",
                "--qa-root",
                str(qa_root),
                "--state-file",
                str(tmp_path / "state.json"),
                "--dry-run",
            ]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert rc == 0
    assert seen_requests == ["initialize", "notifications/initialized", "tools/call"]
    out_raw = capsys.readouterr().out
    assert expected_token not in out_raw
    out_json = json.loads(out_raw)
    assert out_json["mode"] == "dry-run"
    assert [p["key"] for p in out_json["plan"]] == ["KAN-4", "KAN-12"]
    assert out_json["plan"][0]["action"] == "skip"
    assert out_json["plan"][1]["action"] == "drain"


def test_main_cli_missing_or_crlf_token_invalid_config_and_error_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """main() rejects invalid URL, missing token, CRLF token, and redacts runtime errors."""
    assert mod.main(["--base-url", "http://example.com/mcp"]) == 2
    assert "Configuration error" in capsys.readouterr().err

    monkeypatch.delenv("TEST_GATE_TOKEN", raising=False)
    assert mod.main(["--token-env", "TEST_GATE_TOKEN", "--dry-run"]) == 2
    assert "TEST_GATE_TOKEN" in capsys.readouterr().err

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TEST_GATE_TOKEN", "bad_tok_val\r\nX-Evil: 1")
    assert (
        mod.main(
            [
                "--base-url",
                "http://127.0.0.1:8921/mcp/agent",
                "--token-env",
                "TEST_GATE_TOKEN",
                "--qa-root",
                str(tmp_path),
                "--state-file",
                str(tmp_path / "s.json"),
                "--dry-run",
            ]
        )
        == 2
    )
    crlf_err = capsys.readouterr().err
    assert "Configuration error" in crlf_err
    assert "bad_tok_val" not in crlf_err

    monkeypatch.setenv("TEST_GATE_TOKEN", "cli-secret-2")

    def boom_call(_self: mod.McpHttpClient, _t: str, _a: dict[str, Any]) -> dict[str, Any]:
        msg = "boom cli-secret-2"
        raise mod.McpTransportError(msg)

    monkeypatch.setattr(mod.McpHttpClient, "call_tool", boom_call)
    rc = mod.main(
        [
            "--base-url",
            "http://127.0.0.1:8921/mcp/agent",
            "--token-env",
            "TEST_GATE_TOKEN",
            "--qa-root",
            str(tmp_path),
            "--state-file",
            str(tmp_path / "s.json"),
            "--dry-run",
        ]
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "[REDACTED]" in err
    assert "cli-secret-2" not in err


def test_initialize_error_and_yaml_error_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover initialize error paths, fenced RC blocks, and YAML error guards."""
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_init_err",
        sleep_fn=lambda _s: None,
    )
    init_err_resp = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32001, "message": "tok_init_err"}}
    ).encode()
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(init_err_resp),  # noqa: ARG005
    )
    with pytest.raises(mod.McpToolError, match=r"\[REDACTED\]"):
        client.call_tool("search_tickets", {})

    def http_500_open(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        raise urllib.error.HTTPError(req.full_url, 500, "Internal", email.message.Message(), None)

    monkeypatch.setattr(client.opener, "open", http_500_open)
    with pytest.raises(mod.McpTransportError, match="HTTP 500 during MCP initialize"):
        client.call_tool("search_tickets", {})

    fenced_rc = _VALID_RC_REPORT + "\n```md\n## Ignored Heading\n```\n"
    assert mod.is_valid_rc_report_body(fenced_rc) is True
    assert mod.is_valid_rc_report_body("") is False

    with pytest.raises(mod.McpTransportError, match="Invalid flow mapping"):
        mod.parse_inline_safe_yaml("bad: {novalue}")
    with pytest.raises(mod.McpTransportError, match="Expected YAML mapping entry"):
        mod.parse_inline_safe_yaml("not_a_mapping")
    assert mod.parse_inline_safe_yaml('a: "escaped \\"quote\\""') == {"a": 'escaped "quote"'}
    assert mod.parse_inline_safe_yaml("- item1\n- item2\n") == ["item1", "item2"]
    assert mod.parse_inline_safe_yaml("k:\n- a\n- b\n") == {"k": ["a", "b"]}
    assert mod.parse_inline_safe_yaml("-\n  x: 1\n-\n") == [{"x": 1}, None]
    assert mod.parse_inline_safe_yaml("a: 'nested [1, 2]'\nb: \"bad\\q\"\n") == {
        "a": "nested [1, 2]",
        "b": "bad\\q",
    }
    with pytest.raises(mod.McpTransportError, match="maximum depth"):
        mod._parse_yaml_scalar("x", depth=mod._MAX_YAML_DEPTH + 1)  # noqa: SLF001
    with pytest.raises(mod.McpTransportError, match="maximum depth"):
        mod._parse_yaml_block([], 0, 0, depth=mod._MAX_YAML_DEPTH + 1)  # noqa: SLF001
    assert mod._parse_yaml_block([], 0, 0, depth=0) == ({}, 0)  # noqa: SLF001

    assert mod.is_valid_rc_report_body("x\n## Custom\nbody\n") is False
    monkeypatch.setattr(mod, "MAX_PROOF_READ_BYTES", 8)
    assert mod._read_bounded_text(Path(__file__), 8) is not None  # noqa: SLF001
    assert mod._read_bounded_text(Path("/nonexistent/file/xyz"), 8) is None  # noqa: SLF001

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": "raw_only"}]},
                }
            ).encode()
        ),
    )
    client.session_id = "sid-pre"
    with pytest.raises(mod.McpTransportError, match="Unparseable"):
        mod._fetch_cancelled_candidates(client, project="KAN", prefixes=("[DONE]",))  # noqa: SLF001
    with pytest.raises(mod.McpTransportError, match="Unparseable"):
        mod._poll_until_gate_settles(  # noqa: SLF001
            client, project="KAN", ticket_key="KAN-1", poll_seconds=5, sleep_fn=lambda _s: None
        )

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": "[1, 2, 3]"}]},
                }
            ).encode()
        ),
    )
    assert client.call_tool("search_tickets", {}) == {"data": [1, 2, 3]}

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": "- a\n- b\n"}]},
                }
            ).encode()
        ),
    )
    assert client.call_tool("search_tickets", {}) == {"raw_text": "- a\n- b"}

    nested_yaml = "- sub:\n    a: 1\n  b: 2\n- empty_key:\n"
    assert mod.parse_inline_safe_yaml(nested_yaml) == [
        {"sub": {"a": 1}, "b": 2},
        {"empty_key": None},
    ]
    assert mod.parse_inline_safe_yaml("k:\n  a: 1\n") == {"k": {"a": 1}}


def test_remaining_branches_for_high_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover remaining error, bounce, verdict rejection, and retry exhaustion branches."""
    qa_root = tmp_path / "qa"
    (qa_root / "KAN-30").mkdir(parents=True)
    (qa_root / "KAN-30" / "bad name!.txt").write_text("x", encoding="utf-8")
    arts, _, _, _ = mod.discover_qa_artifacts(qa_root, "KAN-30")
    assert arts == []

    polls = 0

    def poll_handler(tool: str, _a: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        nonlocal polls
        if tool == "search_tickets":
            return {"total": 0}
        polls += 1
        if polls == 1:
            return {"key": "KAN-30", "gate": {"status": "pending"}}
        return {"key": "KAN-30", "state": "In Progress", "gate_status": "rejected"}

    assert (
        mod._poll_until_gate_settles(  # noqa: SLF001
            _FakeMcpClient(poll_handler),
            project="KAN",
            ticket_key="KAN-30",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )
        == "bounced"
    )

    assert mod._has_rejected_gate_verdict({"gate": "failed"}) is True  # noqa: SLF001
    assert mod._has_rejected_gate_verdict({"gate": {"verdict": "NEEDS_WORK"}}) is True  # noqa: SLF001
    assert mod._has_rejected_gate_verdict({"gate": {"status": "timed_out"}}) is True  # noqa: SLF001
    assert mod._has_rejected_gate_verdict({"gate": {"passed": False}}) is True  # noqa: SLF001
    assert mod._has_rejected_gate_verdict({"gate": {"passed": True}}) is False  # noqa: SLF001

    for bad_rpc in (
        {"result": {"isError": True, "structuredContent": {"e": 1}}},
        {"result": {"isError": True, "content": [{"type": "text", "text": "err"}]}},
        {"result": {"isError": True}},
    ):
        with pytest.raises(mod.McpToolError):
            mod._extract_mcp_tool_result(bad_rpc, None)  # noqa: SLF001
    assert mod._extract_mcp_tool_result(  # noqa: SLF001
        {"result": {"structuredContent": {"ok": 1}}}, None
    ) == {"ok": 1}
    assert mod._extract_mcp_tool_result({"result": {"content": []}}, None) == {}  # noqa: SLF001
    assert mod._extract_mcp_tool_result({"result": {"ok": True}}, None) == {"ok": True}  # noqa: SLF001
    with pytest.raises(mod.McpTransportError, match="missing object 'result'"):
        mod._extract_mcp_tool_result({}, None)  # noqa: SLF001

    sleeps: list[float] = []
    client = mod.McpHttpClient("http://127.0.0.1:8921/mcp/agent", "tok", sleep_fn=sleeps.append)
    client.session_id = "sid-1"

    def always_429(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        hdrs = email.message.Message()
        hdrs["Retry-After"] = "bad"
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", hdrs, None)

    monkeypatch.setattr(client.opener, "open", always_429)
    with pytest.raises(mod.McpTransportError, match="HTTP 429"):
        client.call_tool("search_tickets", {})
    assert len(sleeps) == mod.MAX_HTTP_RETRIES
    assert client._compute_backoff(0, None) >= 1.0  # noqa: SLF001


def test_live_immediate_done_needs_work_bounce_and_block_yaml(tmp_path: Path) -> None:
    """Cover immediate done, Done+NEEDS_WORK bounce, non-Done bounce, and rejection YAML."""
    rejection_yaml = (
        "key: KAN-12\n"
        "state: In Progress\n"
        "verdict: NEEDS_WORK\n"
        "comment: |-\n"
        "  Line one of rejection\n"
        "  Line two of rejection\n"
        "findings:\n"
        "- code: MISSING_PROOF\n"
        "  detail: >\n"
        "    wrapped line 1\n"
        "    wrapped line 2\n"
    )
    parsed_rej = mod.parse_inline_safe_yaml(rejection_yaml)
    assert parsed_rej["comment"] == "Line one of rejection\nLine two of rejection"
    assert parsed_rej["findings"] == [
        {"code": "MISSING_PROOF", "detail": "wrapped line 1 wrapped line 2"}
    ]

    live_qa_root = tmp_path / "docs" / "qa"
    for key in ("KAN-31", "KAN-32", "KAN-33"):
        _make_qa_ticket(live_qa_root, key, with_rc_report=True, canonical_rc=True)
    live_cfg = _make_config(tmp_path, poll_seconds=5)
    complete_responses: dict[str, dict[str, Any]] = {
        "KAN-31": {"key": "KAN-31", "state": "Done"},
        "KAN-32": {"key": "KAN-32", "state": "Done", "verdict": "NEEDS_WORK"},
        "KAN-33": {"key": "KAN-33", "state": "In Progress"},
    }

    def live_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            return {"total": 0, "items": []}
        if tool == "search_tickets":
            return {
                "total": 3,
                "items": [
                    "not-a-dict",
                    {"key": "", "summary": "[DONE] Missing key"},
                    {"key": "KAN-31", "title": "[DONE] Immediate pass"},
                    {"key": "KAN-31", "title": "[DONE] Duplicate key ignored"},
                    {"key": "KAN-32", "name": "[DONE] Done but NEEDS_WORK"},
                    {"key": "KAN-33", "summary": "[DONE] Already stripped on read"},
                ],
            }
        ident = str(args.get("identifier", ""))
        if tool == "read_ticket":
            summary = "No prefix" if ident == "KAN-33" else f"[DONE] {ident}"
            return {"key": ident, "summary": summary}
        if tool == "complete_work":
            return complete_responses[ident]
        return {"key": ident}

    live_summary = mod.drain_queue(_FakeMcpClient(live_handler), live_cfg, sleep_fn=lambda _s: None)
    assert live_summary.done == 1
    assert live_summary.bounced == 2


def test_atomic_state_cleanup_and_sse_yaml_edge_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover atomic write failure cleanup, SSE fallback, and poll timeout edge branches."""
    err_state_path = tmp_path / "atomic_fail" / "state.json"

    def fail_replace(_self: Path, _target: Path) -> Path:
        err_msg = "disk full"
        raise OSError(err_msg)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        mod.save_state_file_atomic(err_state_path, {"version": 1, "project": "KAN", "tickets": {}})
    assert not list((tmp_path / "atomic_fail").glob(".gate-queue-state-*.tmp"))

    sse_fallback = 'data: {"jsonrpc": "2.0", "method": "ping"}\r\n\r\n'
    assert mod._parse_sse_jsonrpc(sse_fallback, 99) == {  # noqa: SLF001
        "jsonrpc": "2.0",
        "method": "ping",
    }
    assert mod.parse_inline_safe_yaml('k: "a \\" # b" # tail\nn: [1, [2, 3]]\n') == {
        "k": 'a " # b',
        "n": [1, [2, 3]],
    }
    assert mod._strip_yaml_comment("s: 'a # b' # tail") == "s: 'a # b'"  # noqa: SLF001
    assert mod._is_gate_pending_ticket({"gate": {"status": "approved"}}) is False  # noqa: SLF001
    assert mod._extract_summary({}) == ""  # noqa: SLF001

    monkeypatch.setattr(mod, "_MAX_PENDING_POLLS", 1)
    assert (
        mod._poll_until_gate_settles(  # noqa: SLF001
            _FakeMcpClient(lambda _t, _a, _c: {"total": 1, "items": [{"key": "KAN-1"}]}),
            project="KAN",
            ticket_key="KAN-1",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )
        == "bounced"
    )
    with pytest.raises(mod.McpTransportError, match="Timed out waiting for pending gates"):
        mod._wait_for_no_pending_gates(  # noqa: SLF001
            _FakeMcpClient(lambda _t, _a, _c: {"total": 1, "items": [{"key": "KAN-1"}]}),
            project="KAN",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )


def test_real_yaml_wire_empty_search_and_query_dsl_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    r"""Real mcp.yaml_out.dump_yaml empty search output ('total: 0\n') works end to end."""
    empty_yaml = dump_yaml({"total": 0, "items": []})
    assert empty_yaml == "total: 0\n"
    parsed_empty = mod.parse_inline_safe_yaml(empty_yaml)
    assert parsed_empty == {"total": 0}
    assert "items" not in parsed_empty

    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_wire_1",
        sleep_fn=lambda _s: None,
    )
    client.session_id = "sid-wire"
    recorded_args: list[dict[str, Any]] = []

    def serve_empty_yaml(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        req_obj = json.loads((req.data if isinstance(req.data, bytes) else b"{}").decode("utf-8"))
        recorded_args.append(req_obj["params"]["arguments"])
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": req_obj["id"],
                "result": {"content": [{"type": "text", "text": empty_yaml}]},
            }
        ).encode("utf-8")
        return _FakeHttpResponse(body)

    monkeypatch.setattr(client.opener, "open", serve_empty_yaml)
    mod._wait_for_no_pending_gates(  # noqa: SLF001
        client, project="KAN", poll_seconds=5, sleep_fn=lambda _s: None
    )
    assert mod._fetch_cancelled_candidates(client, project="KAN", prefixes=("[DONE]",)) == []  # noqa: SLF001

    # Verify real MCP Query DSL normalization accepts our exact search_tickets arguments
    norm_pending = normalize_search_tickets_args(recorded_args[0])
    ast_pending = parse_search_query_dsl(norm_pending["query"])
    assert ast_pending.project is None
    assert ast_pending.gate_status == "pending"
    assert ast_pending.include_closed is True

    norm_cancelled = normalize_search_tickets_args(recorded_args[1])
    ast_cancelled = parse_search_query_dsl(norm_cancelled["query"])
    assert ast_cancelled.project == "KAN"
    assert ast_cancelled.states == ("Cancelled",)
    assert ast_cancelled.include_closed is True

    # Non-zero total without 'items' MUST still fail closed in _fetch_cancelled_candidates
    with pytest.raises(mod.McpTransportError, match="missing 'items' for non-zero 'total'"):
        mod._fetch_cancelled_candidates(  # noqa: SLF001
            _FakeMcpClient(lambda _t, _a, _c: {"total": 2}),
            project="KAN",
            prefixes=("[DONE]",),
        )


def test_real_pending_gate_summary_and_latest_gate_verdict_wire_contracts() -> None:
    """Real PendingGateSummary and LatestGateVerdictSummary shapes serialized via dump_yaml."""
    pending_payload_yaml = dump_yaml(
        {
            "key": "KAN-50",
            "state": "In Progress",
            "gate": {
                "execution_id": "11111111-1111-1111-1111-111111111111",
                "hook_name": "agency-reality-checker-done-gate",
                "agent_slug": "reality-checker",
                "harness_label": "agy",
                "started_at": "2026-12-26T18:00:00Z",
                "deadline_at": "2026-12-26T19:00:00Z",
            },
        }
    )
    parsed_pending = mod.parse_inline_safe_yaml(pending_payload_yaml)
    assert mod._is_gate_pending_ticket(parsed_pending) is True  # noqa: SLF001
    assert mod._is_gate_pending_ticket({"pending_gate": parsed_pending["gate"]}) is True  # noqa: SLF001
    assert mod._is_gate_pending_ticket({"gate": {"execution_id": "only-id"}}) is False  # noqa: SLF001

    def _verdict_doc(exec_id: str | None, decision: str, state: str = "Done") -> dict[str, Any]:
        raw: dict[str, Any] = {
            "key": "KAN-50",
            "state": state,
            "latest_gate_verdict": {
                "execution_id": exec_id,
                "decision": decision,
                "hook_name": "agency-reality-checker-done-gate",
                "completed_at": "2026-12-26T18:10:00Z",
                "latency_ms": 1200,
                "verdict_sha256": "abc123",
            },
        }
        parsed = mod.parse_inline_safe_yaml(dump_yaml(raw))
        assert isinstance(parsed, dict)
        return parsed

    exec_new = "22222222-2222-2222-2222-222222222222"
    exec_old = "11111111-1111-1111-1111-111111111111"
    for rejected_decision in ("reject", "rejected", "timed_out", "error", "needs_work"):
        doc = _verdict_doc(exec_new, rejected_decision, state="Done")
        assert (
            mod._has_rejected_gate_verdict(doc, expected_execution_id=exec_new) is True  # noqa: SLF001
        )
    # Matching approve passes
    assert (
        mod._has_rejected_gate_verdict(  # noqa: SLF001
            _verdict_doc(exec_new, "approve", state="Done"),
            expected_execution_id=exec_new,
        )
        is False
    )
    # Stale execution_id mismatch is ignored (never misreads prior rejection!)
    assert (
        mod._has_rejected_gate_verdict(  # noqa: SLF001
            _verdict_doc(exec_old, "reject", state="Done"),
            expected_execution_id=exec_new,
        )
        is False
    )
    # Unattributed execution_id=None ignored when expected_execution_id is set
    assert (
        mod._has_rejected_gate_verdict(  # noqa: SLF001
            _verdict_doc(None, "reject", state="Done"),
            expected_execution_id=exec_new,
        )
        is False
    )
    # Without expected_execution_id, decision='reject' still bounces
    assert mod._has_rejected_gate_verdict(_verdict_doc(None, "reject")) is True  # noqa: SLF001
    # Poll stays pending across PendingGateSummary, then reads lod='full' & ignores stale exec_id
    step = {"search": 0, "read": 0}

    def poll_cb(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            assert args["include_closed"] is True
            step["search"] += 1
            if step["search"] == 1:
                return {"total": 1, "items": [{"key": "KAN-50"}]}
            return {"total": 0}
        assert args["lod"] == "full"
        step["read"] += 1
        if step["read"] == 1:
            assert isinstance(parsed_pending, dict)
            return parsed_pending
        return _verdict_doc(exec_old, "reject", state="Done")

    outcome = mod._poll_until_gate_settles(  # noqa: SLF001
        _FakeMcpClient(poll_cb),
        project="KAN",
        ticket_key="KAN-50",
        poll_seconds=5,
        sleep_fn=lambda _s: None,
        expected_execution_id=exec_new,
    )
    assert outcome == "done"

    # Pending-gate search pagination, non-dict skip, collision match, and cursor loop guard
    page_calls = {"n": 0}

    def page_cb(_t: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        page_calls["n"] += 1
        if args.get("cursor") == "p2":
            return {"total": 2, "items": ["skip-me", {"key": "ws/KAN-50"}]}
        return {"total": 2, "items": [{"key": "KAN-99"}], "next_cursor": "p2"}

    assert (
        mod._is_ticket_pending_in_search(  # noqa: SLF001
            _FakeMcpClient(page_cb), project="KAN", ticket_key="KAN-50"
        )
        is True
    )
    assert (
        mod._is_ticket_pending_in_search(  # noqa: SLF001
            _FakeMcpClient(lambda _t, _a, _c: {"total": 1, "items": [{"key": "KAN-99"}]}),
            project="KAN",
            ticket_key="KAN-50",
        )
        is False
    )
    with pytest.raises(mod.McpTransportError, match="Pagination cursor loop detected"):
        mod._is_ticket_pending_in_search(  # noqa: SLF001
            _FakeMcpClient(
                lambda _t, _a, _c: {
                    "total": 1,
                    "items": [{"key": "KAN-99"}],
                    "next_cursor": "loop-c",
                }
            ),
            project="KAN",
            ticket_key="KAN-50",
        )


def test_transition_gate_handling_and_limit_after_skip(tmp_path: Path) -> None:
    """Cover M1 transition gate hold/reject handling and M3 --limit after done/skipped."""
    qa_root = tmp_path / "docs" / "qa"
    for key in ("KAN-60", "KAN-61", "KAN-62", "KAN-63", "KAN-64"):
        _make_qa_ticket(qa_root, key, with_rc_report=True, canonical_rc=True)

    cfg = _make_config(tmp_path, poll_seconds=5, limit=1)
    mod.save_state_file_atomic(
        cfg.state_path,
        {
            "version": 1,
            "project": "KAN",
            "tickets": {
                "KAN-60": {"status": "done", "retries": 0},
                "KAN-61": {"status": "skipped", "retries": 0, "reason": "manual"},
            },
        },
    )
    trans_mode = {"poll": 0}

    def m1_m3_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            return {"total": 0}
        if tool == "search_tickets":
            return {
                "total": 4,
                "items": [
                    {"key": "KAN-60", "summary": "[DONE] Already done"},
                    {"key": "KAN-61", "summary": "[DONE] Already skipped"},
                    {"key": "KAN-62", "summary": "[DONE] Eligible target"},
                    {"key": "KAN-63", "summary": "[DONE] Beyond limit"},
                ],
            }
        ident = str(args.get("identifier", ""))
        if tool == "transition_ticket":
            assert ident == "KAN-62"
            return {"key": ident, "status": "pending_gate", "execution_id": "t-exec-1"}
        if tool == "read_ticket":
            trans_mode["poll"] += 1
            if trans_mode["poll"] == 1:
                return {"key": ident, "state": "Cancelled", "verdict": "NEEDS_WORK"}
            err = "read_ticket for update must not run after rejected transition"
            raise AssertionError(err)
        msg = f"Unexpected call after rejected transition: {tool}"
        raise AssertionError(msg)

    summary = mod.drain_queue(_FakeMcpClient(m1_m3_handler), cfg, sleep_fn=lambda _s: None)
    assert summary.skipped == 2
    assert summary.bounced == 1
    assert summary.done == 0
    st = mod.load_state_file(cfg.state_path, project="KAN")
    assert st["tickets"]["KAN-62"]["last_error"] == "transition_gate_rejected"
    assert "KAN-63" not in st["tickets"]


def test_immediate_transition_reject_and_dry_run_limit(tmp_path: Path) -> None:
    """Immediate transition rejection stops before read_ticket; dry-run --limit caps plan."""
    cfg_imm = _make_config(tmp_path / "imm", poll_seconds=5)
    _make_qa_ticket(cfg_imm.qa_root, "KAN-64", with_rc_report=True, canonical_rc=True)

    def imm_rej_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            return {"total": 0}
        if tool == "search_tickets":
            return {"total": 1, "items": [{"key": "KAN-64", "summary": "[DONE] Imm rej"}]}
        if tool == "transition_ticket":
            return {"key": "KAN-64", "state": "Cancelled", "verdict": "NEEDS_WORK"}
        msg = f"Unexpected call after immediate transition reject: {tool}"
        raise AssertionError(msg)

    imm_summary = mod.drain_queue(
        _FakeMcpClient(imm_rej_handler), cfg_imm, sleep_fn=lambda _s: None
    )
    assert imm_summary.bounced == 1

    dry_summary = mod.drain_queue(
        _FakeMcpClient(
            lambda _t, _a, _c: {
                "total": 2,
                "items": [
                    {"key": "KAN-62", "summary": "[DONE] One"},
                    {"key": "KAN-63", "summary": "[DONE] Two"},
                ],
            }
        ),
        _make_config(tmp_path, dry_run=True, limit=1),
    )
    assert [p.key for p in dry_summary.plan] == ["KAN-62"]


def test_fchmod_failure_closes_fd_and_cleans_tmp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """L1: If os.fchmod raises before os.fdopen takes ownership, fd is closed and tmp removed."""
    opened_fds: list[int] = []
    closed_fds: list[int] = []
    real_open = os.open
    real_close = os.close

    def track_open(path: Any, flags: int, mode: int = 0o777) -> int:  # noqa: ANN401
        fd: int = real_open(path, flags, mode)
        opened_fds.append(fd)
        return fd

    def track_close(fd: int) -> None:
        closed_fds.append(fd)
        real_close(fd)

    def fail_fchmod(_fd: int, _mode: int) -> None:
        err_msg = "fchmod denied"
        raise OSError(err_msg)

    fchmod_target = tmp_path / "fchmod_fail" / "state.json"
    monkeypatch.setattr(os, "open", track_open)
    monkeypatch.setattr(os, "close", track_close)
    monkeypatch.setattr(os, "fchmod", fail_fchmod)
    with pytest.raises(OSError, match="fchmod denied"):
        mod.save_state_file_atomic(fchmod_target, {"version": 1, "project": "KAN", "tickets": {}})
    assert len(opened_fds) == 1
    assert closed_fds == opened_fds
    assert not list((tmp_path / "fchmod_fail").glob(".gate-queue-state-*.tmp"))


_SYNC_REJECTION_CASES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    (
        "KAN-70",
        "rejected",
        {
            "decision": "reject",
            "grade": "D",
            "reason": "missing proof",
            "cited_files": ["a.py"],
        },
    ),
    (
        "KAN-71",
        "failed",
        {"decision": "error", "system_error": True, "code": "GATE_FAILED", "reason": "crash"},
    ),
    (
        "KAN-72",
        "failed",
        {"decision": "cancelled", "code": "STALE_SNAPSHOT", "reason": "head moved"},
    ),
    (
        "KAN-73",
        "failed",
        {"decision": "timed_out", "code": "GATE_FAILED", "reason": "deadline hit"},
    ),
)


def test_real_sync_complete_work_verdict_wire_contracts(tmp_path: Path) -> None:
    """C1/M1: Real complete_work sync reject/error/cancelled/timed_out receipts bounce."""
    exec_id = uuid.UUID("33333333-3333-3333-3333-333333333333")
    cw_qa = tmp_path / "cw" / "docs" / "qa"
    cw_receipts: dict[str, dict[str, Any]] = {}
    for key, row_status, row_verdict in _SYNC_REJECTION_CASES:
        _make_qa_ticket(cw_qa, key, with_rc_report=True, canonical_rc=True)
        gate = _gate_result_from_row(exec_id, row_status, row_verdict)
        hold_content = {"key": key, "to_state": "Done", "execution_id": str(exec_id)}
        cw_receipts[key] = _format_complete_response({**hold_content, **gate, "gate": gate}, key)
        assert cw_receipts[key]["state"] == "Done"

    items = [{"key": key, "summary": f"[DONE] {key}"} for key, _, _ in _SYNC_REJECTION_CASES]

    def cw_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            return (
                {"total": 0}
                if args.get("gate_status") == "pending"
                else {"total": len(items), "items": items}
            )
        ident = str(args.get("identifier", ""))
        if tool == "read_ticket":
            return {"key": ident, "summary": f"[DONE] {ident}"}
        if tool == "complete_work":
            return cw_receipts[ident]
        return {"key": ident}

    cw_cfg = _make_config(tmp_path / "cw", poll_seconds=5)
    cw_summary = mod.drain_queue(_FakeMcpClient(cw_handler), cw_cfg, sleep_fn=lambda _s: None)
    assert cw_summary.done == 0
    assert cw_summary.bounced == len(_SYNC_REJECTION_CASES)
    cw_state = mod.load_state_file(cw_cfg.state_path, project="KAN")
    for key, _, _ in _SYNC_REJECTION_CASES:
        assert cw_state["tickets"][key]["status"] == "bounced"
        assert cw_state["tickets"][key]["retries"] == 1


def test_real_sync_transition_verdict_wire_contracts(tmp_path: Path) -> None:
    """C1/M1: Real transition_ticket sync rejections bounce before read/update/complete_work."""
    exec_id = uuid.UUID("33333333-3333-3333-3333-333333333333")
    tr_qa = tmp_path / "tr" / "docs" / "qa"
    tr_receipts: dict[str, dict[str, Any]] = {}
    for key, row_status, row_verdict in _SYNC_REJECTION_CASES:
        _make_qa_ticket(tr_qa, key, with_rc_report=True, canonical_rc=True)
        gate = _gate_result_from_row(exec_id, row_status, row_verdict)
        hold_content = {"key": key, "to_state": "In Progress", "execution_id": str(exec_id)}
        tr_receipts[key] = _format_transition_response(
            {**hold_content, **gate, "gate": gate}, key, "In Progress"
        )
        assert tr_receipts[key]["state"] == "In Progress"

    items = [{"key": key, "summary": f"[DONE] {key}"} for key, _, _ in _SYNC_REJECTION_CASES]

    def tr_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            return (
                {"total": 0}
                if args.get("gate_status") == "pending"
                else {"total": len(items), "items": items}
            )
        if tool == "transition_ticket":
            return tr_receipts[str(args.get("identifier", ""))]
        msg = f"Unexpected tool call after rejected transition_ticket: {tool}"
        raise AssertionError(msg)

    tr_cfg = _make_config(tmp_path / "tr", poll_seconds=5)
    tr_summary = mod.drain_queue(_FakeMcpClient(tr_handler), tr_cfg, sleep_fn=lambda _s: None)
    assert tr_summary.done == 0
    assert tr_summary.bounced == len(_SYNC_REJECTION_CASES)
    tr_state = mod.load_state_file(tr_cfg.state_path, project="KAN")
    for key, _, _ in _SYNC_REJECTION_CASES:
        assert tr_state["tickets"][key]["status"] == "bounced"
        assert tr_state["tickets"][key]["last_error"] == "transition_gate_rejected"


def test_has_rejected_gate_verdict_edge_cases() -> None:
    """C1/M1: Cover normalized rejected states, passed=False, grade, and feedback rules."""
    check = mod._has_rejected_gate_verdict  # noqa: SLF001
    for payload in (
        {"verdict": "timeout"},
        {"verdict": "NEEDS WORK"},
        {"verdict": "cancelled"},
        {"passed": False},
        {"grade": "D"},
        {"grade": "B+"},
        {"comment": "", "findings": []},
        {"gate": {"grade": "C"}},
        {"latest_gate_verdict": {"verdict": "cancelled"}},
    ):
        assert check(payload) is True, payload
    assert check({"verdict": "approve", "grade": "A"}) is False
    assert check({"verdict": "approve", "grade": "A-", "comment": "ok"}) is False


def test_per_ticket_mcp_tool_error_isolation(tmp_path: Path) -> None:
    """M2: McpToolError on transition/update bounces one ticket and drains remaining."""
    qa_root = tmp_path / "docs" / "qa"
    for key in ("KAN-80", "KAN-81", "KAN-82"):
        _make_qa_ticket(qa_root, key, with_rc_report=True, canonical_rc=True)

    secret = "tok_secret_isolation_910"
    items = [
        {"key": "KAN-80", "summary": "[DONE] Fail transition"},
        {"key": "KAN-81", "summary": "[DONE] Fail update"},
        {"key": "KAN-82", "summary": "[DONE] Succeed"},
    ]
    errors = {
        ("transition_ticket", "KAN-80"): f"INVALID_TRANSITION leak={secret}",
        ("update_ticket", "KAN-81"): f"PAYLOAD_SECRET leak={secret}",
    }

    def handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            return (
                {"total": 0}
                if args.get("gate_status") == "pending"
                else {"total": 3, "items": items}
            )
        ident = str(args.get("identifier", ""))
        if (tool, ident) in errors:
            raise mod.McpToolError(errors[(tool, ident)])
        if tool == "read_ticket":
            return {"key": ident, "summary": f"[DONE] {ident}"}
        if tool == "complete_work":
            return {"key": ident, "state": "Done", "verdict": "approve", "grade": "A"}
        return {"key": ident}

    client = _FakeMcpClient(handler)
    client._token = secret  # noqa: SLF001
    cfg = _make_config(tmp_path, poll_seconds=5)
    summary = mod.drain_queue(client, cfg, sleep_fn=lambda _s: None)
    assert summary.bounced == 2
    assert summary.done == 1
    st = mod.load_state_file(cfg.state_path, project="KAN")
    for key in ("KAN-80", "KAN-81"):
        assert st["tickets"][key]["status"] == "bounced"
        assert st["tickets"][key]["retries"] == 1
        assert secret not in st["tickets"][key]["last_error"]
        assert "[REDACTED]" in st["tickets"][key]["last_error"]
    assert st["tickets"]["KAN-82"]["status"] == "done"


def test_update_ticket_structured_response_check(tmp_path: Path) -> None:
    """L2: Unparseable non-structured update_ticket response raises McpTransportError."""
    bad_qa = tmp_path / "bad_upd" / "docs" / "qa"
    _make_qa_ticket(bad_qa, "KAN-83", with_rc_report=True, canonical_rc=True)

    def bad_upd_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            if args.get("gate_status") == "pending":
                return {"total": 0}
            return {"total": 1, "items": [{"key": "KAN-83", "summary": "[DONE] Bad upd"}]}
        if tool == "read_ticket":
            return {"key": "KAN-83", "summary": "[DONE] Bad upd"}
        if tool == "update_ticket":
            return {"raw_text": "not-structured"}
        return {"key": "KAN-83"}

    with pytest.raises(mod.McpTransportError, match="update_ticket"):
        mod.drain_queue(
            _FakeMcpClient(bad_upd_handler),
            _make_config(tmp_path / "bad_upd", poll_seconds=5),
            sleep_fn=lambda _s: None,
        )


def test_default_base_url_loopback_and_session_id_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M3/L3: Default base URL is local loopback; invalid Mcp-Session-Id headers are rejected."""
    assert mod.DEFAULT_BASE_URL == "http://127.0.0.1:8080/mcp/agent"
    assert "k.hackedyour.info" not in mod.DEFAULT_BASE_URL
    parsed_args = mod.build_argument_parser().parse_args([])
    assert parsed_args.base_url == "http://127.0.0.1:8080/mcp/agent"

    client = mod.McpHttpClient(
        "http://127.0.0.1:8080/mcp/agent",
        "tok_sid_test",
        sleep_fn=lambda _s: None,
    )
    for bad_sid, expected_err in (
        ("a" * (mod.MAX_SESSION_ID_LEN + 1), "exceeds maximum length"),
        ("bad\x07sid", "control or surrogate"),
        ("bad\x85sid", "control or surrogate"),
        ("bad\ud800sid", "control or surrogate"),
    ):
        client.session_id = None

        def serve_bad_sid(
            req: urllib.request.Request,
            *,
            timeout: float = 0.0,
            _sid: str = bad_sid,
        ) -> _FakeHttpResponse:
            del timeout
            req_obj = json.loads(
                (req.data if isinstance(req.data, bytes) else b"{}").decode("utf-8")
            )
            body = json.dumps({"jsonrpc": "2.0", "id": req_obj["id"], "result": {}}).encode("utf-8")
            return _FakeHttpResponse(body, session_id=_sid)

        monkeypatch.setattr(client.opener, "open", serve_bad_sid)
        with pytest.raises(mod.McpTransportError, match=expected_err):
            client._send_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, "initialize")  # noqa: SLF001
        assert client.session_id is None


def test_real_inmemory_session_store_token_and_empty_session_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C1: Real 282-char InMemorySessionStore mcss1. token works; empty sid ignored."""
    store = InMemorySessionStore(hmac_key=b"\x42" * 32)
    session = store.create_session(
        Surface.AGENT,
        token_sha256=b"\xab" * 32,
        scope_fingerprint=b"\xcd" * 32,
        protocol_version=mod.MCP_PROTOCOL_VERSION,
    )
    real_sid = session.session_id
    assert real_sid.startswith("mcss1.")
    assert len(real_sid) == 282
    assert len(real_sid) <= mod.MAX_SESSION_ID_LEN

    seen_sids: list[str | None] = []
    client = mod.McpHttpClient(
        "http://127.0.0.1:8080/mcp/agent",
        "tok_real_sid",
        sleep_fn=lambda _s: None,
    )

    def serve(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        seen_sids.append(req.get_header("Mcp-session-id"))
        req_obj = json.loads((req.data if isinstance(req.data, bytes) else b"{}").decode("utf-8"))
        method = req_obj.get("method")
        if method == "initialize":
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": req_obj["id"],
                    "result": {"protocolVersion": mod.MCP_PROTOCOL_VERSION},
                }
            ).encode("utf-8")
            return _FakeHttpResponse(body, session_id=real_sid)
        if method == "notifications/initialized":
            return _FakeHttpResponse(b"", session_id="")
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": req_obj["id"],
                "result": {"content": [{"type": "text", "text": dump_yaml({"total": 0})}]},
            }
        ).encode("utf-8")
        return _FakeHttpResponse(body, session_id="")

    monkeypatch.setattr(client.opener, "open", serve)
    res = client.call_tool("search_tickets", {"gate_status": "pending", "include_closed": True})
    assert res == {"total": 0}
    assert client.session_id == real_sid
    assert seen_sids == [None, real_sid, real_sid]


def test_real_dump_yaml_flow_wrapped_search_and_full_ticket_round_trip() -> None:
    """C2: Real dump_yaml multi-item >1000-char flow lists & read_ticket(lod='full') round-trip."""
    long_summary = "Verify strict security boundary and YAML wire fidelity " * 5
    search_payload: dict[str, Any] = {
        "total": 4,
        "items": [
            {
                "key": f"KAN-{910 + idx}",
                "summary": f"[DONE] #{idx} {long_summary.strip()}",
                "state": "Cancelled",
                "priority": "high",
            }
            for idx in range(4)
        ],
    }
    search_yaml = dump_yaml(search_payload)
    assert len(search_yaml) > 1000
    assert "\n" in search_yaml.strip()
    assert mod.parse_inline_safe_yaml(search_yaml) == search_payload
    assert mod.parse_inline_safe_yaml(search_yaml) == yaml.safe_load(search_yaml)

    full_ticket: dict[str, Any] = {
        "key": "KAN-910",
        "summary": "Check 'single' and \"double\" quotes: with colon",
        "state": "Done",
        "description_markdown": (
            "  leading two spaces line\n"
            "  second indented line\n"
            "plain line\n"
            "    four space code line\n"
            "no trailing newline"
        ),
        "workpad": "  indented workpad\n# heading\n\ntrailing newline\n",
        "comments": [
            {
                "id": "c-1",
                "author": "rc",
                "body": "  tab\there\n  and 'quotes' plus \"double\"\n",
            }
        ],
        "quoted_tab_wrap": ("first part with\ttab and " + ("word " * 220) + "ending"),
        "latest_gate_verdict": {
            "execution_id": "22222222-2222-2222-2222-222222222222",
            "decision": "approve",
            "hook_name": "agency-reality-checker-done-gate",
            "completed_at": "2026-12-26T18:10:00Z",
        },
    }
    full_yaml = dump_yaml(full_ticket)
    assert "|2-" in full_yaml
    parsed_full = mod.parse_inline_safe_yaml(full_yaml)
    assert parsed_full == yaml.safe_load(full_yaml)
    assert parsed_full["description_markdown"] == full_ticket["description_markdown"]
    assert parsed_full["workpad"] == full_ticket["workpad"]
    assert parsed_full["comments"] == full_ticket["comments"]
    assert parsed_full["latest_gate_verdict"] == full_ticket["latest_gate_verdict"]

    # Explicit indentation/chomping variants + folded paragraphs + double-quoted backslash wrap
    edge_yaml = (
        "lit_keep: |+2\n"
        "    kept\n"
        "\n"
        "fold_ind: >2-\n"
        "    line a\n"
        "    line b\n"
        "fold_keep: >+\n"
        "  alpha\n"
        'dq_wrap: "hello\\\n'
        '  world"\n'
        "sq_para: 'para one\n"
        "\n"
        "  para two'\n"
        "seq_ind:\n"
        "- |2-\n"
        "    seq indent\n"
    )
    edge_parsed = mod.parse_inline_safe_yaml(edge_yaml)
    assert edge_parsed["lit_keep"] == "  kept\n\n"
    assert edge_parsed["fold_ind"] == "  line a   line b"
    assert edge_parsed["fold_keep"] == "alpha\n"
    assert edge_parsed["dq_wrap"] == "helloworld"
    assert edge_parsed["sq_para"] == "para one\npara two"
    assert edge_parsed["seq_ind"] == ["  seq indent"]
    assert mod.parse_inline_safe_yaml(r'dq_esc: "a\ b\x41\u0042\U00000043\z"') == {
        "dq_esc": "a bABC\\z"
    }
    for bad_dq_yaml in (
        r'a: "\xZZ"',
        r'a: "\UFFFFFFFF"',
        r'a: "\x41\uD800"',
        r'a: "\uD800"',
        r'a: "\x-1"',
        r'a: "\u-001"',
        r'a: "\U-0000001"',
        r'a: "\x+1"',
        r'a: "\x 1"',
        r'a: "\u1_23"',
    ):
        with pytest.raises(mod.McpTransportError):
            mod.parse_inline_safe_yaml(bad_dq_yaml)

    nfkd_md = f"# {mod.CANONICAL_RC_H1_TEXT}\n\n## R\u00e9\u0301ality Checker Decision\nbody\n"
    assert mod._extract_rc_sections(nfkd_md) is None  # noqa: SLF001
    nfkd_sections = mod._extract_rc_sections(  # noqa: SLF001
        f"# {mod.CANONICAL_RC_H1_TEXT}\n"
        + "\n".join(
            f"## {h.replace('e', 'e\u0301', 1)}\nbody" if i == 0 else f"## {h}\nbody"
            for i, h in enumerate(mod.CANONICAL_RC_H2_HEADERS)
        )
    )
    assert nfkd_sections is not None

    with pytest.raises(mod.McpTransportError, match="Unterminated"):
        mod.parse_inline_safe_yaml("items: [{key: KAN-1\n")
    with pytest.raises(mod.McpTransportError, match="Unterminated"):
        mod.parse_inline_safe_yaml("note: 'unterminated\n")


def test_r5_verdict_allowlist_and_post_transition_read_isolation(tmp_path: Path) -> None:
    """M1/M2: Unknown non-passing verdicts fail closed; read_ticket McpToolError isolates."""
    check = mod._has_rejected_gate_verdict  # noqa: SLF001
    for unknown in ("canceled", "needs-work", "aborted", "denied", "revoked", "mystery"):
        assert check({"verdict": unknown}) is True
        assert check({"decision": unknown}) is True
        assert check({"gate": {"verdict": unknown}}) is True
        assert check({"gate": {"decision": unknown}}) is True
        assert check({"latest_gate_verdict": {"decision": unknown}}) is True
        assert check({"latest_gate_verdict": {"verdict": unknown}}) is True
    assert check({"latest_gate_verdict": {"decision": "approve", "grade": "C"}}) is True
    assert check({"latest_gate_verdict": {"decision": "approve", "grade": "A"}}) is False

    qa_root = tmp_path / "docs" / "qa"
    for key in ("KAN-90", "KAN-91"):
        _make_qa_ticket(qa_root, key, with_rc_report=True, canonical_rc=True)
    secret = "tok_read_err_910"
    items = [
        {"key": "KAN-90", "summary": "[DONE] Fail read"},
        {"key": "KAN-91", "summary": "[DONE] Ok"},
    ]

    def handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            return (
                {"total": 0}
                if args.get("gate_status") == "pending"
                else {"total": 2, "items": items}
            )
        ident = str(args.get("identifier", ""))
        if tool == "read_ticket" and ident == "KAN-90":
            msg = f"READ_FAIL leak={secret}"
            raise mod.McpToolError(msg)
        if tool == "read_ticket":
            return {"key": ident, "summary": f"[DONE] {ident}"}
        if tool == "complete_work":
            return {"key": ident, "state": "Done", "verdict": "approve", "grade": "A"}
        return {"key": ident}

    client = _FakeMcpClient(handler)
    client._token = secret  # noqa: SLF001
    cfg = _make_config(tmp_path, poll_seconds=5)
    summary = mod.drain_queue(client, cfg, sleep_fn=lambda _s: None)
    assert summary.bounced == 1
    assert summary.done == 1
    st = mod.load_state_file(cfg.state_path, project="KAN")
    assert st["tickets"]["KAN-90"]["status"] == "bounced"
    assert secret not in st["tickets"]["KAN-90"]["last_error"]
    assert "[REDACTED]" in st["tickets"]["KAN-90"]["last_error"]
    assert st["tickets"]["KAN-91"]["status"] == "done"


def test_r5_m3_m4_parity_and_artifact_priority(tmp_path: Path) -> None:
    """M3/M4: FAIL-closed-mode parity and top-level proof file prioritization."""
    # M3: FAIL-closed-mode matches proof.py _FAIL_CONTRA_RE
    bad_fail_compound = _VALID_RC_REPORT + "\nNote: FAIL-closed-mode\n"
    with pytest.raises(ValueError, match="FAIL"):
        validate_reality_checker_report(bad_fail_compound, require_ready=True)
    assert mod.is_valid_rc_report_body(bad_fail_compound) is False

    # R5 parity: NFKD + Mn combining-mark obfuscations rejected by both proof.py and CLI
    for obfuscated in ("NEEDS\u0301_WORK", "F\u0300AIL", "N\u0308OT READY"):
        bad_nfkd_rc = f"{_VALID_RC_REPORT}\nNote: {obfuscated}\n"
        with pytest.raises(ValueError, match=r"FAIL|NEEDS_WORK|NOT READY|contradict|verdict"):
            validate_reality_checker_report(bad_nfkd_rc, require_ready=True)
        assert mod.is_valid_rc_report_body(bad_nfkd_rc) is False

    # M4: Top-level proof files prioritized ahead of 55 subdirectory files
    qa_root = tmp_path / "prio" / "docs" / "qa"
    ticket_dir = qa_root / "KAN-95"
    sub_dir = ticket_dir / "aaa-screens"
    sub_dir.mkdir(parents=True)
    for idx in range(55):
        (sub_dir / f"shot-{idx:02d}.png").write_bytes(b"png")
    (ticket_dir / "build-check.txt").write_text(
        "CI: https://dash.hackedyour.info/runs/999\n", encoding="utf-8"
    )
    (ticket_dir / "reality-checker-report.md").write_text(_VALID_RC_REPORT, encoding="utf-8")
    arts, ci_url, rc_info, _ = mod.discover_qa_artifacts(qa_root, "KAN-95")
    assert len(arts) == mod.MAX_ARTIFACTS
    assert "docs/qa/KAN-95/build-check.txt" in arts
    assert "docs/qa/KAN-95/reality-checker-report.md" in arts
    assert ci_url == "https://dash.hackedyour.info/runs/999"
    assert rc_info == {"verdict": "READY", "grade": "A"}


def test_r5_m4_global_pending_fallback_and_max_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M4: Global pending fallback and MAX_SEARCH_PAGES pagination cap."""
    seen_pending_args: list[dict[str, Any]] = []

    def fallback_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        assert tool == "search_tickets"
        seen_pending_args.append(dict(args))
        if "project" not in args:
            msg = "KEY_SCOPE_VIOLATION: project scope required"
            raise mod.McpToolError(msg)
        return {"total": 0}

    mod._wait_for_no_pending_gates(  # noqa: SLF001
        _FakeMcpClient(fallback_handler),
        project="KAN",
        poll_seconds=5,
        sleep_fn=lambda _s: None,
    )
    assert len(seen_pending_args) == 2
    assert "project" not in seen_pending_args[0]
    assert seen_pending_args[1]["project"] == "KAN"

    def double_err_handler(_t: str, _a: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        msg = "KEY_SCOPE_VIOLATION"
        raise mod.McpToolError(msg)

    with pytest.raises(mod.McpToolError, match="KEY_SCOPE_VIOLATION"):
        mod._wait_for_no_pending_gates(  # noqa: SLF001
            _FakeMcpClient(double_err_handler),
            project="KAN",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )

    monkeypatch.setattr(mod, "MAX_SEARCH_PAGES", 2)
    page_counter = {"n": 0}

    def many_pages(_t: str, _a: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        page_counter["n"] += 1
        return {
            "total": 100,
            "items": [{"key": f"KAN-{page_counter['n']}", "summary": "[DONE] P"}],
            "next_cursor": f"c-{page_counter['n']}",
        }

    with pytest.raises(mod.McpTransportError, match="exceeded 2 pages"):
        mod._fetch_cancelled_candidates(  # noqa: SLF001
            _FakeMcpClient(many_pages), project="KAN", prefixes=("[DONE]",)
        )
    with pytest.raises(mod.McpTransportError, match="exceeded 2 pages"):
        mod._is_ticket_pending_in_search(  # noqa: SLF001
            _FakeMcpClient(many_pages), project="KAN", ticket_key="KAN-999"
        )


def test_r5_m4_async_transition_success(tmp_path: Path) -> None:
    """M4: Async pending_gate transition_ticket returning In Progress succeeds."""
    tr_ok_qa = tmp_path / "tr_ok" / "docs" / "qa"
    _make_qa_ticket(tr_ok_qa, "KAN-96", with_rc_report=True, canonical_rc=True)
    tr_polls = {"n": 0}

    def tr_ok_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets":
            return (
                {"total": 0}
                if args.get("gate_status") == "pending"
                else {"total": 1, "items": [{"key": "KAN-96", "summary": "[DONE] Async ok"}]}
            )
        if tool == "transition_ticket":
            return {"key": "KAN-96", "status": "pending_gate", "execution_id": "tx-1"}
        if tool == "read_ticket":
            tr_polls["n"] += 1
            if tr_polls["n"] == 1:
                return {"key": "KAN-96", "state": "In Progress"}
            return {"key": "KAN-96", "summary": "[DONE] Async ok"}
        if tool == "complete_work":
            return {"key": "KAN-96", "state": "Done", "verdict": "approve", "grade": "A"}
        return {"key": "KAN-96"}

    tr_ok_cfg = _make_config(tmp_path / "tr_ok", poll_seconds=5)
    tr_ok_summary = mod.drain_queue(
        _FakeMcpClient(tr_ok_handler), tr_ok_cfg, sleep_fn=lambda _s: None
    )
    assert tr_ok_summary.done == 1
    assert tr_ok_summary.bounced == 0
