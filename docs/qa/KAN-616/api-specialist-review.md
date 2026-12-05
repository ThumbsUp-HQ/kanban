# API Specialist Gate Review - `KAN-616` (`[KB-STANDALONE-GATE-PROOF-DECOUPLING]`)

- **Reviewer:** `backend-architect` (Native Custom Subagent, read-only `commandExecutionPolicy: "off"`)
- **Ticket:** `KAN-616`
- **Branch / Commit Reviewed:** `feat/KAN-616` (`45b5f29fd580add675a32b59651b2d7db7d8e6c6`, remediating initial review of `973b94864f2025541c5845e30b2cbbafc182dfc7`)
- **Verdict:** `APPROVED`

---

## 1. Executive Summary

Commit `45b5f29fd580add675a32b59651b2d7db7d8e6c6` cleanly decouples builder raw evidence submission from pre-authored Reality-Checker self-certification across `kanban/issues/proof.py`, `kanban/issues/workflow_service.py`, `mcp/surfaces/agent/proof.py`, `mcp/surfaces/agent/complete_work.py`, and `agent/harnesses/in_app_sdk.py`, and resolves all three findings raised during the initial review of `973b9486`:

1. `/mcp/agent` `_validate_complete_work_arguments` now parses `VerificationProof` first and only invokes `validate_reality_checker_report(summary, require_ready=True)` when `summary` carries explicit Reality-Checker report headers or when `proof.reality_checker is not None`, allowing normal technical builder summaries containing `VALIDATION_FAILED`, `NEEDS_WORK`, or `FAILED` in standalone gate mode.
2. `VERIFICATION_PROOF_SCHEMA["properties"]["reality_checker"]` declares `"type": ["object", "null"]`, aligning strict JSON Schema MCP tool validation (`jsonschema.validate` + `McpProtocolHandler._validate_tool_arguments_schema`) with Pydantic's `RealityCheckerProof | None = None` for both omitted and explicit `null` payloads.
3. `VerificationProof._reject_smuggled_reality_checker_report` enforces case-insensitive `item.lower().endswith("/reality-checker-report.md")` anti-smuggling rejection whenever `reality_checker is None`.

---

## 2. Detailed Contract & Invariant Verification

### 2.1 Pydantic `VerificationProof` & `/mcp/agent` Schema Parity (`PASS`)

- **Optional `reality_checker` with Strict Path & URL Invariants:**
  - `kanban/issues/proof.py` (`VerificationProof`, lines 162-219) sets `reality_checker: RealityCheckerProof | None = None` while retaining `ConfigDict(extra="forbid")`, `QA_DIR_REGEX`, `ARTIFACT_PATH_REGEX` (`1..50` items), `_check_no_traversal` (`..` and `//` rejection), `validate_ci_run_url` (`https://` scheme, zero userinfo/credentials, no Markdown/control delimiters), and `validate_proof_ticket_key` across `qa_dir`, `artifacts[]`, and (when present) `reality_checker.report_path`.
  - `mcp/surfaces/agent/proof.py` (`VERIFICATION_PROOF_SCHEMA`, lines 34-78) sets `"required": ["qa_dir", "artifacts", "ci_run_url"]`, `"additionalProperties": False`, and `"reality_checker": {"type": ["object", "null"], ...}`, shared identically by both `COMPLETE_WORK_SCHEMA` and `TRANSITION_TICKET_SCHEMA` (and verified in `docs/qa/KAN-616/contract-sample.json`).
- **REST Endpoint Compatibility:**
  - `POST /api/v1/issues/{issue_key}/complete-work`, `POST /api/v1/issues/{issue_key}/transition`, and `POST /api/v1/issues/{issue_key}/transitions` accept `verification_proof: dict[str, Any] | None = None` and delegate validation to `VerificationProof.model_validate` in `workflow_service.py`, requiring zero breaking REST DTO changes.

### 2.2 Anti-Smuggling Guard (`PASS`)

- When `self.reality_checker is None`, `VerificationProof._reject_smuggled_reality_checker_report` (`kanban/issues/proof.py`, lines 180-190) rejects any entry in `artifacts[]` matching `item.lower().endswith("/reality-checker-report.md")` with `422 VALIDATION_FAILED` (REST) and `McpErrorCode.VALIDATION_FAILED` (MCP before upstream HTTP dispatch), preventing builders from smuggling unverified self-authored Reality-Checker reports into standalone gate evaluations.

### 2.3 Fail-Closed Static Board Preservation & 100% Dual-Gate Backward Compatibility (`PASS`)

- **Standalone Agent-Gated Boards (`has_agent_interceptor == True`):**
  - `kanban/issues/workflow_service.py` (`complete_work`, lines 875-966) inspects enabled `WorkflowTransitionHook` rows targeting `(issue.project_id, target_state.id)` from `(from_state.id, None)`. When an active `agent_interceptor` hook is attached and `parsed_proof.reality_checker is None`, `complete_work` validates UTF-16 lone-surrogate absence and `<= 65,536` UTF-8 byte bounds on `summary_markdown`, dispatches `TransitionEngine` returning HTTP `202 Accepted` (`status: "pending_agent_gate"`), and renders `` `Pending Gate` `` for `Verdict`, `Grade`, and `Report` via `render_proof_table` (`workflow_service.py`, lines 147-173).
- **Un-Gated / Static Boards (`has_agent_interceptor == False`):**
  - When no active `agent_interceptor` hook protects `target_state.id` and `parsed_proof.reality_checker is None`, `complete_work` (`workflow_service.py`, lines 929-938) fails closed with HTTP `422 QA_VERDICT_NOT_READY` (`test_complete_work_ungated_board_rejects_missing_reality_checker`).
- **Dual-Gate Mode (`parsed_proof.reality_checker is not None`):**
  - Preserves 100% backward compatibility (`workflow_service.py`, lines 904-928): enforces `verdict == "READY"`, `grade in {"A", "A-", "A+"}`, and 6-section `validate_reality_checker_report(summary_markdown, require_ready=True)` (`test_complete_work_dual_gate_populated_reality_checker_backward_compatible` and `test_mcp_complete_work_dual_gate_backward_compatible`).

### 2.4 Clean-Room Anti-Anchoring & Pre-Loop Git Blob Verification (`PASS`)

- `agent/harnesses/in_app_sdk.py` (`HARDENED_GATE_PREAMBLE` lines 132-133 and `_REALITY_CHECKER_GUIDANCE` lines 164-165) explicitly instructs the gate evaluator that any pre-committed `reality-checker-report.md` or `summary_markdown` inside `{delimiter}` represents unverified builder claims, never authoritative certification.
- `_verify_repo_proof` (`in_app_sdk.py`, lines 577-595) invokes `verify_committed_verification_proof(..., require_reality_checker_report=False)`, deterministically verifying every path in `artifacts[]` exists as a regular committed git blob at `head_commit` while validating `report_path` if and only if `proof.reality_checker is not None`.

### 2.5 Test Suite, Static Analysis, Layering & ASCII Hygiene (`PASS`)

- `docs/qa/KAN-616/unit-test-results.txt`: `48 passed` across `kanban/tests/issues/` and `mcp/tests/agent/` plus `test_kan616_verify_repo_proof_decoupled_and_anti_anchoring_preamble` (`1 passed`) in `agent/tests/harnesses/test_in_app_sdk.py`.
- `docs/qa/KAN-616/build-check.txt`: `ruff check .`, `ruff format --check .` (3,480 files), `mypy` (1,493 source files, 0 issues), `lint-imports` (both architectural layer contracts kept), `check_no_dashes --all`, and `check-migrations --static-only` (97 migrations, single head `p6_34_configurable_feature_toggles`) all pass cleanly with plain ASCII `-` punctuation throughout.

---

Verdict: APPROVED
