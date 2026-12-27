# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardening regression tests for proof report and hydration validation (KAN-906)."""

from __future__ import annotations

import pytest

from kanban.issues.proof import hydrate_verification_proof, validate_reality_checker_report


def _make_report(cert_body: str, ready_body: str) -> str:
    return (
        "# Integration Agent Reality-Based Report\n\n"
        "## Reality Check Validation\n- Checked.\n\n"
        "## Complete System Evidence\n- Evidence.\n\n"
        "## Integration Testing Results\n- Passed.\n\n"
        "## Comprehensive Issue Assessment\n- Reviewed.\n\n"
        f"## Realistic Quality Certification\n{cert_body}\n\n"
        f"## Deployment Readiness Assessment\n{ready_body}\n"
    )


def test_validate_reality_checker_report_rejects_cf_evasion_and_bad_verdicts() -> None:
    """Zero-width/Cf chars, NOT READY, REJECT, and grades B-F are rejected cleanly."""
    # 1. Unicode Cf characters (zero-width space / joiner / BOM / word joiner) cannot hide markers
    for cf_char in ("\u200b", "\u200c", "\u200d", "\ufeff", "\u2060"):
        obfuscated = _make_report(
            f"- Verdict: READY\n- Grade: A\n- Note: NEEDS{cf_char}WORK",
            "- Status: READY",
        )
        with pytest.raises(ValueError, match="Contradiction marker"):
            validate_reality_checker_report(obfuscated, require_ready=True)

    # 2. "A ... NOT READY", NOT READY, NOT_READY, REJECT, REJECTED rejected
    for bad_cert, bad_ready in (
        ("- Note: A fix was attempted, NOT READY", "- Status: NOT READY"),
        ("- Verdict: READY\n- Grade: A", "- Status: NOT_READY"),
        ("- Verdict: REJECT\n- Grade: A", "- Status: READY"),
        ("- Verdict: REJECTED\n- Grade: F", "- Status: READY"),
    ):
        report = _make_report(bad_cert, bad_ready)
        with pytest.raises(ValueError, match="Contradiction marker"):
            validate_reality_checker_report(report)

    # 3. Grades B through F rejected with READY or require_ready=True (even with "A" in prose)
    for bad_grade in ("B", "B+", "B-", "C", "D", "F"):
        rep = _make_report(
            f"- Verdict: READY\n- Grade: {bad_grade}\n- Note: A thorough pass",
            "- Status: READY",
        )
        with pytest.raises(ValueError, match=r"incompatible|Contradictory grade|grade A"):
            validate_reality_checker_report(rep)
        with pytest.raises(ValueError, match=r"incompatible|Contradictory grade|grade A"):
            validate_reality_checker_report(rep, require_ready=True)

    # 4. Non-structured "A" in prose without structured Grade: A fails require_ready=True
    prose_a_only = _make_report(
        "- Verdict: READY\n- Note: A great result",
        "- Status: READY",
    )
    with pytest.raises(ValueError, match="must certify READY with grade A"):
        validate_reality_checker_report(prose_a_only, require_ready=True)


def test_validate_reality_checker_report_fenced_code_before_html_comments() -> None:
    """Unclosed HTML comments inside fenced code blocks cannot swallow subsequent sections."""
    report = (
        "# Integration Agent Reality-Based Report\n\n"
        "## Reality Check Validation\n"
        "```html\n"
        "<!-- unclosed html comment inside code fence\n"
        "```\n"
        "- Validated.\n\n"
        "## Complete System Evidence\n- Evidence.\n\n"
        "## Integration Testing Results\n- Passed.\n\n"
        "## Comprehensive Issue Assessment\n- Reviewed.\n\n"
        "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A-\n\n"
        "## Deployment Readiness Assessment\n- Status: READY\n"
    )
    validate_reality_checker_report(report, require_ready=True)

    # HTML comment containing backticks must not open a fenced code block
    html_with_ticks = (
        "# Integration Agent Reality-Based Report\n\n"
        "<!-- ```\n"
        "ignored comment\n"
        "-->\n"
        "## Reality Check Validation\n- Validated.\n\n"
        "## Complete System Evidence\n- Evidence.\n\n"
        "## Integration Testing Results\n- Passed.\n\n"
        "## Comprehensive Issue Assessment\n- Reviewed.\n\n"
        "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A+\n\n"
        "## Deployment Readiness Assessment\n- READY for deploy.\n"
    )
    validate_reality_checker_report(html_with_ticks, require_ready=True)


def test_hydrate_verification_proof_strict_key_percent_qa_dir_and_report_path() -> None:
    """hydrate_verification_proof validates ticket key, rejects %, and validates qa_dir/report."""
    base = {"ci_run_url": "https://dash.hackedyour.info/runs/1", "artifacts": ["a.txt"]}

    # Invalid canonical_ticket_key values fail closed
    for bad_key in ("", "  ", "../etc", "kan-1", "KAN-1/../../x", "KAN-1%2e", "A-1", "KAN-1\x00"):
        with pytest.raises(ValueError, match="canonical_ticket_key"):
            hydrate_verification_proof(base, bad_key)
    with pytest.raises(TypeError, match="canonical_ticket_key"):
        hydrate_verification_proof(base, 123)  # type: ignore[arg-type]

    # Any '%' character in artifacts, qa_dir, or report_path is rejected
    for pct_art in ("file%20name.txt", "100%done.txt", "dir/%00.txt", "x%252e.txt"):
        with pytest.raises(ValueError, match="%"):
            hydrate_verification_proof(
                {"ci_run_url": "https://x", "artifacts": [pct_art]}, "KAN-906"
            )

    # Invalid qa_dir values fail closed
    for bad_qa_dir in (
        "",
        "../../etc/",
        "docs/qa/KAN-906%2f/",
        "docs/qa/bad/",
        "docs/qa/KAN-906//",
        "/docs/qa/KAN-906/",
    ):
        with pytest.raises(ValueError, match="qa_dir"):
            hydrate_verification_proof({**base, "qa_dir": bad_qa_dir}, "KAN-906")
    with pytest.raises(TypeError, match="qa_dir"):
        hydrate_verification_proof({**base, "qa_dir": 42}, "KAN-906")

    # Invalid reality_checker / report_path values fail closed
    with pytest.raises(TypeError, match="reality_checker"):
        hydrate_verification_proof({**base, "reality_checker": "bad"}, "KAN-906")
    for bad_rep in (
        "",
        "docs/qa/KAN-906/other.md",
        "docs/qa/KAN-906/%2ereality-checker-report.md",
        "docs/qa/KAN-906/../reality-checker-report.md",
    ):
        with pytest.raises(ValueError, match="report_path"):
            hydrate_verification_proof(
                {
                    **base,
                    "reality_checker": {
                        "verdict": "READY",
                        "grade": "A",
                        "report_path": bad_rep,
                    },
                },
                "KAN-906",
            )

    # Valid hydration succeeds
    hydrated = hydrate_verification_proof(
        {
            "qa_dir": "docs/qa/KAN-906/",
            "artifacts": ["git-diff.patch"],
            "reality_checker": {
                "verdict": "READY",
                "grade": "A",
                "report_path": "docs/qa/KAN-906/reality-checker-report.md",
            },
            "ci_run_url": "https://dash.hackedyour.info/runs/906",
        },
        "KAN-906",
    )
    assert hydrated["qa_dir"] == "docs/qa/KAN-906/"
    assert hydrated["artifacts"] == ["docs/qa/KAN-906/git-diff.patch"]

    # Inline HTML comment followed by fenced code block on same line + trailing unclosed comment
    comment_then_fence = (
        "# Integration Agent Reality-Based Report\n\n"
        "<!-- lead --> ```python\n"
        "FAILED inside fence\n"
        "```\n"
        "## Reality Check Validation\n- Validated.\n"
        "<!-- multi\nline comment --> - Extra line.\n\n"
        "## Complete System Evidence\n- Evidence.\n\n"
        "## Integration Testing Results\n- Passed.\n\n"
        "## Comprehensive Issue Assessment\n- Reviewed.\n\n"
        "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A\n\n"
        "## Deployment Readiness Assessment\n- Status: READY\n"
    )
    validate_reality_checker_report(comment_then_fence, require_ready=True)


@pytest.mark.asyncio
async def test_verify_committed_proof_failure_branches() -> None:
    """Exercise schema, key-mismatch, verdict/grade, missing path, and report errors."""
    from kanban.issues.proof import verify_committed_verification_proof  # noqa: PLC0415

    async def _never_exists(_p: str) -> bool:
        return False

    async def _boom_read(_p: str) -> str:
        msg = "io error"
        raise OSError(msg)

    res_bad_schema = await verify_committed_verification_proof(
        {"artifacts": []},
        path_exists=_never_exists,
        read_text=_boom_read,
    )
    assert res_bad_schema.valid is False
    assert "Invalid verification_proof schema" in res_bad_schema.summary_markdown

    async def _exists_boom(_p: str) -> bool:
        msg = "stat fail"
        raise RuntimeError(msg)

    bad_rc_packet = {
        "qa_dir": "docs/qa/KAN-10/",
        "artifacts": ["docs/qa/KAN-10/diff.patch"],
        "reality_checker": {
            "verdict": "NEEDS_WORK",
            "grade": "C",
            "report_path": "docs/qa/KAN-10/reality-checker-report.md",
        },
        "ci_run_url": "https://dash.hackedyour.info/runs/10",
    }
    res_fail = await verify_committed_verification_proof(
        bad_rc_packet,
        expected_ticket_key="KAN-99",
        head_commit="abcdef1234567890",
        path_exists=_exists_boom,
        read_text=_boom_read,
    )
    assert res_fail.valid is False
    assert any("does not match" in f for f in res_fail.invalid_findings)
    assert any("verdict/grade" in f for f in res_fail.invalid_findings)
    assert any("Error checking committed path" in f for f in res_fail.invalid_findings)

    async def _exists_ok(_p: str) -> bool:
        return True

    async def _bad_report(_p: str) -> str:
        return "# Wrong H1"

    good_rc_packet = {
        **bad_rc_packet,
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-10/reality-checker-report.md",
        },
    }
    res_rep_fail = await verify_committed_verification_proof(
        good_rc_packet,
        expected_ticket_key="KAN-10",
        path_exists=_exists_ok,
        read_text=_bad_report,
    )
    assert res_rep_fail.valid is False
    assert res_rep_fail.report_error is not None


def test_validate_reality_checker_report_strict_h2_grades_and_markers() -> None:
    """Reject NOT-prefixed H2s, Grade B-/A-OK, FAIL/HOLD/BLOCKED; allow fail-closed/emojis."""
    # Grade B- and A-OK cannot pass require_ready=True
    for bad_grade_line in ("- Grade: B-", "- Grade: A-OK"):
        rep = _make_report(f"- Verdict: READY\n{bad_grade_line}", "- Status: READY")
        with pytest.raises(ValueError, match=r"Grade A|READY"):
            validate_reality_checker_report(rep, require_ready=True)

    # "## NOT Complete System Evidence" must not match "Complete System Evidence"
    spoofed_h2 = _make_report("- Verdict: READY\n- Grade: A", "- Status: READY").replace(
        "## Complete System Evidence", "## NOT Complete System Evidence"
    )
    with pytest.raises(ValueError, match="Missing required canonical section"):
        validate_reality_checker_report(spoofed_h2, require_ready=True)

    # FAIL, HOLD, BLOCKED contradiction markers rejected in certification/readiness sections
    for bad_marker in ("- Verdict: FAIL", "- Status: HOLD", "- Status: BLOCKED"):
        rep_fail = _make_report(f"- Verdict: READY\n- Grade: A\n{bad_marker}", "- Status: READY")
        with pytest.raises(ValueError, match="Contradiction marker"):
            validate_reality_checker_report(rep_fail, require_ready=True)

    # Decorative emojis on H2s + benign "fail-closed" / "0 failures" prose remain valid
    good_emoji_rep = (
        "# Integration Agent Reality-Based Report\n\n"
        "## 🔍 Reality Check Validation\n- Checked.\n\n"
        "## Complete System Evidence\n- Evidence.\n\n"
        "## Integration Testing Results\n- 0 failures.\n\n"
        "## Comprehensive Issue Assessment\n- Reviewed.\n\n"
        "## 🎯 Realistic Quality Certification\n"
        "- Verdict: READY\n- Grade: A\n- fail-closed checks active; 0 failures.\n\n"
        "## 🔄 Deployment Readiness Assessment\n- Status: READY\n"
    )
    validate_reality_checker_report(good_emoji_rep, require_ready=True)

    # Empty report and symbol-only H2 fail closed
    with pytest.raises(ValueError, match="empty"):
        validate_reality_checker_report("   ")
    symbol_only_h2 = good_emoji_rep.replace("## 🎯 Realistic Quality Certification", "## 🎯")
    with pytest.raises(ValueError, match="Missing required canonical section"):
        validate_reality_checker_report(symbol_only_h2, require_ready=True)


def test_hydrate_verification_proof_edge_type_and_path_errors() -> None:
    """Cover non-string keys, surrogates, leading slashes, and non-dict reality_checker."""
    with pytest.raises(TypeError, match="canonical_ticket_key"):
        hydrate_verification_proof({"artifacts": ["a.txt"]}, 123)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Artifact path must be a string"):
        hydrate_verification_proof({"artifacts": [42]}, "KAN-1")
    with pytest.raises(TypeError, match="reality_checker must be a dictionary"):
        hydrate_verification_proof({"artifacts": ["a.txt"], "reality_checker": "bad"}, "KAN-1")
    with pytest.raises(ValueError, match="surrogate"):
        hydrate_verification_proof({"artifacts": ["bad\ud800.txt"]}, "KAN-1")
    with pytest.raises(ValueError, match="start or end with '/'"):
        hydrate_verification_proof({"artifacts": ["/etc/passwd"]}, "KAN-1")


def test_round2_proof_markers_grades_fences_and_mn() -> None:
    """KAN-906 R2: multi-word whitespace, FAIL-*, structured grades, >=4 fences, and Mn."""
    # 1. Multi-word markers across multiple spaces / newlines + hyphenated NOT-READY / NEEDS-WORK
    for bad_marker_text in (
        "NOT  READY",
        "NOT\nREADY",
        "NOT\tREADY",
        "NEEDS  WORK",
        "NEEDS\nWORK",
        "NOT-READY",
        "NEEDS-WORK",
    ):
        rep = _make_report(f"- Verdict: READY\n- Grade: A\n- Note: {bad_marker_text}", "- READY")
        with pytest.raises(ValueError, match="Contradiction marker"):
            validate_reality_checker_report(rep, require_ready=True)

    # 2. FAIL-* markers rejected while fail-closed, fail-safe, 0 failures, failover remain valid
    for bad_fail in (
        "FAIL",
        "FAIL-GATE",
        "FAIL-SECURITY",
        "FAIL-BUILD",
        "FAIL-OPEN",
        "FAIL-CLOSED-BYPASS",
    ):
        rep_fail = _make_report(f"- Verdict: READY\n- Grade: A\n- Gate: {bad_fail}", "- READY")
        with pytest.raises(ValueError, match="Contradiction marker 'FAIL'"):
            validate_reality_checker_report(rep_fail, require_ready=True)

    benign_fail_rep = _make_report(
        "- Verdict: READY\n- Grade: A\n- Posture: fail-closed and fail-safe failover; 0 failures.",
        "- Status: READY",
    )
    validate_reality_checker_report(benign_fail_rep, require_ready=True)

    # 3. _STRUCTURED_GRADE_RE catches backticks, brackets, parens, bold-colon, and table cells
    for bad_grade_fmt in (
        "- **Grade:** `F`",
        "- `Grade`: `C+`",
        "- Grade: [D]",
        "- Grade: (B-)",
        "(Grade: F)",
        "[Rating]: `C`",
        "| Grade | F |",
        "| **Grade** | `C+` |",
        "| Overall Quality Rating | [B-] |",
        "- Grade `B`",
        "- **Grade** (F)",
    ):
        contradictory = _make_report(
            f"- Verdict: READY\n- Grade: A\n{bad_grade_fmt}",
            "- Status: READY",
        )
        with pytest.raises(ValueError, match="Contradictory grade"):
            validate_reality_checker_report(contradictory, require_ready=True)

    for good_grade_fmt in (
        "- **Grade:** `A`",
        "| Grade | A+ |",
        "- Grade: [A-]",
        "- `Overall Quality Rating`: (A)",
    ):
        ok_rep = _make_report(f"- Verdict: READY\n{good_grade_fmt}", "- Status: READY")
        validate_reality_checker_report(ok_rep, require_ready=True)

    # 4. Exact opening fence length >= 3: 4-backtick / 4-tilde fences do not close on 3-char fence
    four_tick_safe = _make_report(
        "````markdown\n```python\nNEEDS_WORK\nGrade: F\n```\n````\n- Verdict: READY\n- Grade: A",
        "~~~~text\n~~~\nFAIL-GATE\n~~~\n~~~~\n- Status: READY",
    )
    validate_reality_checker_report(four_tick_safe, require_ready=True)

    # Single-line inline triple-backtick code span does NOT open an unclosed fence
    inline_span_attack = _make_report(
        "```Grade: F```\n- Verdict: READY\n- Grade: A\n- Status: NOT-READY",
        "- Status: READY",
    )
    with pytest.raises(ValueError, match=r"Contradiction marker|Contradictory grade"):
        validate_reality_checker_report(inline_span_attack, require_ready=True)

    # 5. Invisible Mn combining marks (U+034F CGJ, U+FE0F VS16, U+0301) stripped in validation
    for mn_evasion in ("NEEDS\u034fWORK", "F\u034fAIL", "N\u0301OT READY", "FAIL-\u034fGATE"):
        rep_mn = _make_report(f"- Verdict: READY\n- Grade: A\n- {mn_evasion}", "- Status: READY")
        with pytest.raises(ValueError, match="Contradiction marker"):
            validate_reality_checker_report(rep_mn, require_ready=True)

    vs16_h2_rep = _make_report("- Verdict: READY\n- Grade: A", "- Status: READY").replace(
        "## Deployment Readiness Assessment",
        "## \u26a0\ufe0f Deployment Readiness Assessment",
    )
    validate_reality_checker_report(vs16_h2_rep, require_ready=True)


def test_round2_proof_hydration_whitespace_and_nonlist_artifacts() -> None:
    """KAN-906 R2: non-list artifacts and leading/trailing spaces fail closed."""
    for bad_artifacts in (None, "a.txt", ("a.txt",), {"a": 1}, 42):
        with pytest.raises(TypeError, match="artifacts"):
            hydrate_verification_proof(
                {"ci_run_url": "https://x", "artifacts": bad_artifacts}, "KAN-906"
            )
    with pytest.raises(TypeError, match="artifacts"):
        hydrate_verification_proof({"ci_run_url": "https://x"}, "KAN-906")

    for bad_key_ws in (" KAN-906", "KAN-906 ", "\tKAN-906"):
        with pytest.raises(ValueError, match="canonical_ticket_key"):
            hydrate_verification_proof(
                {"ci_run_url": "https://x", "artifacts": ["a.txt"]},
                bad_key_ws,
            )

    for bad_art_ws in (" a.txt", "a.txt ", " docs/qa/KAN-906/a.txt", "docs/qa/KAN-906/a.txt "):
        with pytest.raises(ValueError, match="whitespace"):
            hydrate_verification_proof(
                {"ci_run_url": "https://x", "artifacts": [bad_art_ws]}, "KAN-906"
            )

    for bad_qadir_ws in (" docs/qa/KAN-906/", "docs/qa/KAN-906/ ", "   "):
        with pytest.raises(ValueError, match="qa_dir"):
            hydrate_verification_proof(
                {"ci_run_url": "https://x", "qa_dir": bad_qadir_ws, "artifacts": ["a.txt"]},
                "KAN-906",
            )

    for bad_rep_ws in (
        " docs/qa/KAN-906/reality-checker-report.md",
        "docs/qa/KAN-906/reality-checker-report.md ",
    ):
        with pytest.raises(ValueError, match="whitespace"):
            hydrate_verification_proof(
                {
                    "ci_run_url": "https://x",
                    "artifacts": ["a.txt"],
                    "reality_checker": {
                        "verdict": "READY",
                        "grade": "A",
                        "report_path": bad_rep_ws,
                    },
                },
                "KAN-906",
            )


def test_round2_proof_url_model_and_linear_time_redos_guards() -> None:
    """Cover URL/model edge validators and verify O(N) non-backtracking regex speed."""
    import time  # noqa: PLC0415

    from pydantic import ValidationError  # noqa: PLC0415

    from kanban.issues.proof import VerificationProof, validate_ci_run_url  # noqa: PLC0415

    user_part = "usr:pwd"
    cred_url = f"https://{user_part}@example.com/run/1"
    for bad_url in (
        "",
        "https://example.com/[bad]",
        "http://example.com/run/1",
        "https://",
        cred_url,
    ):
        with pytest.raises(ValueError, match="ci_run_url"):
            validate_ci_run_url(bad_url)

    # Smuggled reality-checker-report.md in artifacts without reality_checker block rejected
    with pytest.raises(ValidationError):
        VerificationProof.model_validate(
            {
                "qa_dir": "docs/qa/KAN-906/",
                "artifacts": ["docs/qa/KAN-906/reality-checker-report.md"],
                "ci_run_url": "https://dash.hackedyour.info/runs/1",
            }
        )

    # Double-slash report_path rejected in RealityCheckerProof pre-validator
    with pytest.raises(ValidationError):
        VerificationProof.model_validate(
            {
                "qa_dir": "docs/qa/KAN-906/",
                "artifacts": ["docs/qa/KAN-906/git-diff.patch"],
                "reality_checker": {
                    "verdict": "READY",
                    "grade": "A",
                    "report_path": "docs/qa/KAN-906//reality-checker-report.md",
                },
                "ci_run_url": "https://dash.hackedyour.info/runs/1",
            }
        )

    # O(N) linear-time check on 60-space adversarial strings (CWE-1333 guard)
    adv = _make_report(
        f"- Verdict: READY\n- Grade: {' ' * 60}X\n- Grade: A\n- NEEDS{' ' * 60}X\n- NOT{' ' * 60}X",
        "- Status: READY",
    )
    t0 = time.monotonic()
    validate_reality_checker_report(adv, require_ready=True)
    assert time.monotonic() - t0 < 0.5


def test_round4_hydrate_mismatched_keys_and_report_evasions() -> None:
    """KAN-906 R4: hydrate key-mismatch rejection, FAIL_*, **Status:** READY, tables, <=3 fences."""
    # 1. hydrate_verification_proof directly rejects mismatched qa_dir, report_path, & artifacts
    with pytest.raises(ValueError, match=r"qa_dir.*does not match expected ticket key"):
        hydrate_verification_proof(
            {
                "qa_dir": "docs/qa/KAN-999/",
                "artifacts": ["a.txt"],
                "ci_run_url": "https://dash.hackedyour.info/runs/1",
            },
            "KAN-906",
        )
    with pytest.raises(ValueError, match=r"report_path.*does not match expected ticket key"):
        hydrate_verification_proof(
            {
                "qa_dir": "docs/qa/KAN-906/",
                "artifacts": ["a.txt"],
                "reality_checker": {
                    "verdict": "READY",
                    "grade": "A",
                    "report_path": "docs/qa/KAN-999/reality-checker-report.md",
                },
                "ci_run_url": "https://dash.hackedyour.info/runs/1",
            },
            "KAN-906",
        )
    with pytest.raises(ValueError, match=r"artifact.*does not match expected ticket key"):
        hydrate_verification_proof(
            {
                "artifacts": ["docs/qa/KAN-999/git-diff.patch"],
                "ci_run_url": "https://dash.hackedyour.info/runs/1",
            },
            "KAN-906",
        )
    ok_hydrated = hydrate_verification_proof(
        {
            "qa_dir": "docs/qa/KAN-906/",
            "artifacts": ["docs/qa/KAN-906/git-diff.patch", "build-check.txt"],
            "reality_checker": {
                "verdict": "READY",
                "grade": "A",
                "report_path": "docs/qa/KAN-906/reality-checker-report.md",
            },
            "ci_run_url": "https://dash.hackedyour.info/runs/1",
        },
        "KAN-906",
    )
    assert ok_hydrated["artifacts"] == [
        "docs/qa/KAN-906/git-diff.patch",
        "docs/qa/KAN-906/build-check.txt",
    ]

    # 2. _FAIL_CONTRA_RE catches underscore tokens FAIL_GATE, FAIL_BUILD, FAIL_SECURITY, GATE_FAIL
    for bad_fail_tok in (
        "FAIL_GATE",
        "FAIL_BUILD",
        "FAIL_SECURITY",
        "GATE_FAIL",
        "GATE-FAIL",
        "FAIL_CLOSED_BYPASS",
    ):
        rep_u = _make_report(f"- Verdict: READY\n- Grade: A\n- Result: {bad_fail_tok}", "- READY")
        with pytest.raises(ValueError, match="Contradiction marker 'FAIL'"):
            validate_reality_checker_report(rep_u)
    ok_underscore = _make_report(
        "- Verdict: READY\n- Grade: A\n- Mode: fail_closed and fail_safe.",
        "- Status: READY",
    )
    validate_reality_checker_report(ok_underscore, require_ready=True)

    # 3. _STRUCTURED_READY_RE matches **Status:** READY & `READY` even when require_ready=False
    for ready_f_cert, ready_f_dep in (
        ("- **Status:** READY\n- **Grade:** F", "- **Status:** READY"),
        ("- **Status:** `READY`\n- **Grade:** `F`", "- **Status:** `READY`"),
        ("| **Status:** | **READY** |\n| **Grade:** | F |", "- **Status:** READY"),
        ("- **Status:** READY\n- Final Grade B+", "- **Status:** READY"),
        ("- **Status:** READY\n- Overall Quality Rating B-", "- **Status:** READY"),
    ):
        rep_contra = _make_report(ready_f_cert, ready_f_dep)
        with pytest.raises(ValueError, match="Contradictory grade"):
            validate_reality_checker_report(rep_contra, require_ready=False)

    # Passing bold/backtick READY + A still succeeds with require_ready=True
    for good_cert, good_dep in (
        ("- **Status:** READY\n- **Grade:** A", "- **Status:** READY"),
        ("- **Status:** `READY`\n- **Grade:** `A+`", "- **Status:** `READY`"),
        ("| **Status:** | **READY** |\n| **Grade:** | A- |", "- **READY**"),
    ):
        validate_reality_checker_report(_make_report(good_cert, good_dep), require_ready=True)

    # 4. CommonMark <= 3 leading spaces for fences: 4-space or tab-indented fence cannot hide FAIL
    indented_4_attack = _make_report(
        "    ```python\n- Verdict: NEEDS_WORK\n- Grade: F\n    ```\n- Verdict: READY\n- Grade: A",
        "- Status: READY",
    )
    with pytest.raises(ValueError, match="Contradiction marker"):
        validate_reality_checker_report(indented_4_attack, require_ready=True)

    tab_indented_attack = _make_report(
        "\t```python\n- Verdict: NEEDS_WORK\n- Grade: F\n\t```\n- Verdict: READY\n- Grade: A",
        "- Status: READY",
    )
    with pytest.raises(ValueError, match="Contradiction marker"):
        validate_reality_checker_report(tab_indented_attack, require_ready=True)

    # 3-space indented fence IS valid CommonMark and properly skipped
    indented_3_valid = _make_report(
        "   ```python\nNEEDS_WORK\nGrade: F\n   ```\n- Verdict: READY\n- Grade: A",
        "- Status: READY",
    )
    validate_reality_checker_report(indented_3_valid, require_ready=True)
