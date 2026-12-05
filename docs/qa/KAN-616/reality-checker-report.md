# Integration Agent Reality-Based Report

## Reality Check Validation
- Verified `VerificationProof.reality_checker` is optional (`RealityCheckerProof | None = None`) in `kanban/issues/proof.py` and omitted from `VERIFICATION_PROOF_SCHEMA["required"]` in `mcp/surfaces/agent/proof.py`.
- Verified anti-smuggling model validator rejects `/reality-checker-report.md` in `artifacts[]` when `reality_checker is None`.
- Verified `verify_committed_verification_proof` accepts `require_reality_checker_report: bool = False` and `InAppSdkHarness._verify_repo_proof` passes `require_reality_checker_report=False`.
- Verified `HARDENED_GATE_PREAMBLE` and `_REALITY_CHECKER_GUIDANCE` in `agent/harnesses/in_app_sdk.py` include the Clean-Room anti-anchoring rule.

## Complete System Evidence
- `docs/qa/KAN-616/contract-sample.json` captures the updated `/mcp/agent` `complete_work` `verification_proof` schema alongside `Pending Gate` and `Dual-Gate` rendered proof tables.
- `docs/qa/KAN-616/build-check.txt` captures full `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes`, `check-migrations`) passing with exit code 0.
- `docs/qa/KAN-616/unit-test-results.txt` captures all unit and integration tests passing.

## Integration Testing Results
- Positive standalone agent-gated `complete_work` with `reality_checker=None` returns 202 `pending_agent_gate` and renders `Pending Gate` in the comment proof table.
- Negative un-gated static board test rejects `reality_checker=None` with 422 `QA_VERDICT_NOT_READY`.
- Negative smuggling test rejects `/reality-checker-report.md` in `artifacts[]` when `reality_checker=None` with 422 `VALIDATION_FAILED`.
- Backward-compatible Dual-Gate test with populated `reality_checker` passes across REST and `/mcp/agent`.

## Comprehensive Issue Assessment
- All security invariants (lone-surrogate rejection, secret scrubbing via `scrub_text`, anti-smuggling validator, and Clean-Room anti-anchoring) are enforced.
- Plain ASCII hyphens only verified via `uv run python -m scripts.check_no_dashes --all`.

## Realistic Quality Certification
- Verdict: READY
- Grade: A

## Deployment Readiness Assessment
- READY for specialist review (`backend-architect`, `ui-designer`) and merge to `main`.
