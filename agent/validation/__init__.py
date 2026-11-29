# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Canary tool-call validation primitives and single-use probe orchestrators."""

from __future__ import annotations

from agent.validation.canary import (
    CANARY_TOOL_DEFINITION,
    CANARY_TOOL_PARAMETERS_SCHEMA,
    VALIDATION_CANARY_TOOL_NAME,
    CanaryPingArgs,
    CanaryProbeOutcome,
    CanaryValidationResult,
    build_canary_cli_context,
    build_canary_prompt,
    generate_challenge_nonce,
    run_cli_canary_probe,
    run_provider_canary_probe,
    run_remote_runner_canary_probe,
    scrub_canary_secrets,
    validate_canary_tool_calls,
)
from agent.validation.service import (
    MAX_VALIDATION_TIMEOUT_MS,
    VALIDATION_RESERVATION_TOKENS,
    AgentValidationOutcome,
    AgentValidationService,
)

__all__ = [
    "CANARY_TOOL_DEFINITION",
    "CANARY_TOOL_PARAMETERS_SCHEMA",
    "MAX_VALIDATION_TIMEOUT_MS",
    "VALIDATION_CANARY_TOOL_NAME",
    "VALIDATION_RESERVATION_TOKENS",
    "AgentValidationOutcome",
    "AgentValidationService",
    "CanaryPingArgs",
    "CanaryProbeOutcome",
    "CanaryValidationResult",
    "build_canary_cli_context",
    "build_canary_prompt",
    "generate_challenge_nonce",
    "run_cli_canary_probe",
    "run_provider_canary_probe",
    "run_remote_runner_canary_probe",
    "scrub_canary_secrets",
    "validate_canary_tool_calls",
]
