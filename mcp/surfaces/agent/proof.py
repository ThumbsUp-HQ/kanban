# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Verification proof model and slim MCP schema for agent workflows (KB-P4-06, KAN-881)."""

from __future__ import annotations

from typing import Any, Final

from kanban.issues.proof import (
    ARTIFACT_PATH_REGEX,
    CI_RUN_URL_REGEX,
    QA_DIR_REGEX,
    REPORT_PATH_REGEX,
    RealityCheckerProof,
    VerificationProof,
    hydrate_verification_proof,
    validate_ci_run_url,
    validate_proof_ticket_key,
    validate_reality_checker_report,
)

__all__ = [
    "ARTIFACT_PATH_REGEX",
    "CI_RUN_URL_REGEX",
    "QA_DIR_REGEX",
    "REPORT_PATH_REGEX",
    "VERIFICATION_PROOF_SCHEMA",
    "RealityCheckerProof",
    "VerificationProof",
    "hydrate_verification_proof",
    "validate_ci_run_url",
    "validate_proof_ticket_key",
    "validate_reality_checker_report",
]

VERIFICATION_PROOF_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "ci_run_url": {
            "type": "string",
            "maxLength": 2048,
        },
        "artifacts": {
            "type": "array",
            "minItems": 1,
            "maxItems": 50,
            "items": {"type": "string"},
        },
        "reality_checker": {
            "type": ["object", "null"],
            "properties": {
                "verdict": {
                    "type": "string",
                    "enum": ["READY", "NEEDS_WORK"],
                },
                "grade": {
                    "type": "string",
                    "pattern": r"^[A-F][+-]?$",
                },
            },
            "required": ["verdict", "grade"],
            "additionalProperties": False,
        },
    },
    "required": ["ci_run_url", "artifacts"],
    "additionalProperties": False,
}
