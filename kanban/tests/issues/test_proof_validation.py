# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for reality-checker report validation and verification proof invariants (KAN-45)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kanban.issues.proof import (
    VerificationProof,
    validate_proof_ticket_key,
    validate_reality_checker_report,
    verify_committed_verification_proof,
)


def _build_report(
    *,
    cert_verdict: str = "READY",
    cert_grade: str = "A",
    deployment_readiness: str = "READY",
    h2_order: list[str] | None = None,
) -> str:
    """Build canonical reality-checker report with configurable sections and verdicts."""
    sections = {
        "Reality Check Validation": "- Forensic check verified against real database.",
        "Complete System Evidence": "- Visual screenshots captured across viewports.",
        "Integration Testing Results": "- 100% automated test suites executed with 0 failures.",
        "Comprehensive Issue Assessment": "- Security invariants and policies validated.",
        "Realistic Quality Certification": f"- Verdict: {cert_verdict}\n- Grade: {cert_grade}",
        "Deployment Readiness Assessment": f"- Deployment Status: {deployment_readiness}",
    }

    order = h2_order or [
        "Reality Check Validation",
        "Complete System Evidence",
        "Integration Testing Results",
        "Comprehensive Issue Assessment",
        "Realistic Quality Certification",
        "Deployment Readiness Assessment",
    ]

    body_parts = ["# Integration Agent Reality-Based Report\n"]
    body_parts.extend(f"## {title}\n{sections[title]}\n" for title in order)
    return "\n".join(body_parts)


def test_validate_reality_checker_report_positive() -> None:
    """Canonical report with correct H2 ordering and READY / A succeeds."""
    report = _build_report()
    validate_reality_checker_report(report)
    validate_reality_checker_report(report, require_ready=True)


def test_validate_reality_checker_report_rejects_out_of_order_headings() -> None:
    """Report with out-of-order canonical H2 sections is rejected."""
    bad_order = [
        "Complete System Evidence",  # Swapped with Reality Check Validation
        "Reality Check Validation",
        "Integration Testing Results",
        "Comprehensive Issue Assessment",
        "Realistic Quality Certification",
        "Deployment Readiness Assessment",
    ]
    report = _build_report(h2_order=bad_order)
    with pytest.raises(ValueError, match="out of order"):
        validate_reality_checker_report(report)


def test_validate_reality_checker_report_rejects_needs_work_when_ready_omitted() -> None:
    """Report containing NEEDS WORK is rejected even when READY is omitted."""
    report = _build_report(
        cert_verdict="NEEDS WORK", cert_grade="C+", deployment_readiness="NEEDS WORK"
    )
    with pytest.raises(ValueError, match="Contradiction marker 'NEEDS WORK'"):
        validate_reality_checker_report(report)
    with pytest.raises(ValueError, match="Contradiction marker 'NEEDS WORK'"):
        validate_reality_checker_report(report, require_ready=True)


def test_validate_reality_checker_report_rejects_failed_marker() -> None:
    """Report containing FAILED is rejected immediately."""
    report = _build_report(cert_verdict="FAILED", cert_grade="F", deployment_readiness="FAILED")
    with pytest.raises(ValueError, match="Contradiction marker 'FAILED'"):
        validate_reality_checker_report(report)


def test_validate_reality_checker_report_require_ready_rejects_non_ready() -> None:
    """When require_ready=True, summary_markdown must explicitly certify READY with grade A."""
    report = _build_report(
        cert_verdict="IN PROGRESS", cert_grade="B", deployment_readiness="PENDING"
    )
    # require_ready=False allows if no contradiction markers
    validate_reality_checker_report(report, require_ready=False)
    # require_ready=True rejects because READY/A is missing
    with pytest.raises(ValueError, match="must certify READY with grade A"):
        validate_reality_checker_report(report, require_ready=True)


def test_validate_reality_checker_report_require_ready_rejects_grade_a_without_ready() -> None:
    """Grade: A with Status: PENDING (without READY keyword) is rejected when require_ready=True."""
    report = _build_report(cert_verdict="PENDING", cert_grade="A", deployment_readiness="PENDING")
    # require_ready=False allows if no contradiction markers
    validate_reality_checker_report(report, require_ready=False)
    # require_ready=True rejects because READY keyword is missing despite Grade: A
    with pytest.raises(ValueError, match="must certify READY with grade A"):
        validate_reality_checker_report(report, require_ready=True)


def test_verification_proof_optional_reality_checker_and_anti_smuggling() -> None:
    """KAN-616: reality_checker is optional, but artifacts[] cannot smuggle the report."""
    # 1. Omitted reality_checker succeeds with valid artifacts
    proof = VerificationProof.model_validate(
        {
            "qa_dir": "docs/qa/KAN-616/",
            "artifacts": [
                "docs/qa/KAN-616/unit-test-results.txt",
                "docs/qa/KAN-616/build-check.txt",
            ],
            "ci_run_url": "https://dash.hackedyour.info/runs/616",
        }
    )
    assert proof.reality_checker is None
    validate_proof_ticket_key(proof, "KAN-616")

    # 2. Smuggling reality-checker-report.md (including case variants) when rc is None fails
    for smuggled in (
        "docs/qa/KAN-616/reality-checker-report.md",
        "docs/qa/KAN-616/Reality-Checker-Report.md",
    ):
        with pytest.raises(ValidationError, match="cannot be included in artifacts"):
            VerificationProof.model_validate(
                {
                    "qa_dir": "docs/qa/KAN-616/",
                    "artifacts": [
                        "docs/qa/KAN-616/unit-test-results.txt",
                        smuggled,
                    ],
                    "ci_run_url": "https://dash.hackedyour.info/runs/616",
                }
            )

    # 3. Dual-Gate mode with reality_checker populated still allows report in artifacts[]
    dual = VerificationProof.model_validate(
        {
            "qa_dir": "docs/qa/KAN-616/",
            "artifacts": [
                "docs/qa/KAN-616/unit-test-results.txt",
                "docs/qa/KAN-616/reality-checker-report.md",
            ],
            "reality_checker": {
                "verdict": "READY",
                "grade": "A",
                "report_path": "docs/qa/KAN-616/reality-checker-report.md",
            },
            "ci_run_url": "https://dash.hackedyour.info/runs/616",
        }
    )
    assert dual.reality_checker is not None
    validate_proof_ticket_key(dual, "KAN-616")


async def test_verify_committed_verification_proof_decoupled_and_strict() -> None:
    """KAN-616: verify_committed_verification_proof honors require_reality_checker_report."""
    blobs = {
        "docs/qa/KAN-616/unit-test-results.txt": "100% pass",
        "docs/qa/KAN-616/reality-checker-report.md": _build_report(),
    }

    async def _exists(path: str) -> bool:
        return path in blobs

    async def _read(path: str) -> str:
        return blobs[path]

    standalone_proof = {
        "qa_dir": "docs/qa/KAN-616/",
        "artifacts": ["docs/qa/KAN-616/unit-test-results.txt"],
        "ci_run_url": "https://dash.hackedyour.info/runs/616",
    }

    # Standalone mode (require_reality_checker_report=False): passes with artifacts only
    res_ok = await verify_committed_verification_proof(
        standalone_proof,
        expected_ticket_key="KAN-616",
        head_commit="abcdef1234567890",
        path_exists=_exists,
        read_text=_read,
        require_reality_checker_report=False,
    )
    assert res_ok.valid is True
    assert res_ok.checked_paths == ["docs/qa/KAN-616/unit-test-results.txt"]

    # Strict mode (require_reality_checker_report=True): rejects missing reality_checker
    res_strict = await verify_committed_verification_proof(
        standalone_proof,
        expected_ticket_key="KAN-616",
        head_commit="abcdef1234567890",
        path_exists=_exists,
        read_text=_read,
        require_reality_checker_report=True,
    )
    assert res_strict.valid is False
    assert any("require_reality_checker_report=True" in f for f in res_strict.invalid_findings)

    # Dual-Gate mode with reality_checker populated still validates report_path content
    dual_proof = {
        **standalone_proof,
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-616/reality-checker-report.md",
        },
    }
    res_dual = await verify_committed_verification_proof(
        dual_proof,
        expected_ticket_key="KAN-616",
        head_commit="abcdef1234567890",
        path_exists=_exists,
        read_text=_read,
        require_reality_checker_report=False,
    )
    assert res_dual.valid is True
    assert "docs/qa/KAN-616/reality-checker-report.md" in res_dual.checked_paths
