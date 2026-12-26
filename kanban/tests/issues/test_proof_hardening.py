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
