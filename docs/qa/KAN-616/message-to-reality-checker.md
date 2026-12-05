# Message to Reality Checker (KAN-616)

## Ticket & Branch
- Ticket: `KAN-616` (`[KB-STANDALONE-GATE-PROOF-DECOUPLING]`)
- Branch: `feat/KAN-616`

## Summary of Implementation
1. **Optional `VerificationProof.reality_checker` & Anti-Smuggling (`kanban/issues/proof.py`, `mcp/surfaces/agent/proof.py`, `mcp/surfaces/agent/complete_work.py`)**:
   - Made `VerificationProof.reality_checker: RealityCheckerProof | None = None`.
   - Removed `"reality_checker"` from `VERIFICATION_PROOF_SCHEMA["required"]`, keeping `required: ["qa_dir", "artifacts", "ci_run_url"]` and `additionalProperties: False`.
   - Added `@model_validator(mode="after")` `_reject_smuggled_reality_checker_report` on `VerificationProof` to reject any artifact ending with `/reality-checker-report.md` when `reality_checker is None`.
   - Guarded `validate_proof_ticket_key` and `mcp/surfaces/agent/complete_work.py` when `reality_checker is None`.

2. **Decoupled `verify_committed_verification_proof` & `complete_work` (`kanban/issues/proof.py`, `kanban/issues/workflow_service.py`, `agent/harnesses/in_app_sdk.py`)**:
   - Added `require_reality_checker_report: bool = False` to `verify_committed_verification_proof()` and passed `require_reality_checker_report=False` from `InAppSdkHarness._verify_repo_proof`.
   - Updated `workflow_service.complete_work` to check for active `agent_interceptor` hooks on `to_state_id`: when `True` and `parsed_proof.reality_checker is None`, accepts canonical `summary_markdown` (`1..65536` bytes, no lone surrogates, secret-scrubbed) and renders `Pending Gate` for Verdict/Grade/Report in `render_proof_table()`. When `False` or when `reality_checker` is populated, preserves 100% of `READY` / `A|A-|A+` and 6-section `validate_reality_checker_report` checks.
   - Added Clean-Room anti-anchoring guidance to `HARDENED_GATE_PREAMBLE` and `_REALITY_CHECKER_GUIDANCE` in `agent/harnesses/in_app_sdk.py`.

## Evidence Files in `docs/qa/KAN-616/`
- `api-specialist-review.md` (`backend-architect` Verdict: `APPROVED`)
- `ui-specialist-review.md` (`ui-designer` Verdict: `APPROVED`)
- `unit-test-results.txt` (48 + 1 = 49 passing tests)
- `build-check.txt` (`make check` exited 0)
- `contract-sample.json`
- `git-diff.patch`
- `changed-files-manifest.txt`
- `message-to-reality-checker.md`
- `reality-checker-report.md`

Note: `agent/AGENTS.md` (`5,689 <= 24,000` bytes), `README.md` (`417` schemas), and `in_app_sdk.py` reflect the combined `main` wave HEAD (`KAN-620` + `KAN-621` + `KAN-616` + `KAN-619`).
