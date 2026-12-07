# UI Specialist Review - KAN-772 (`SEC-SNDBX-002`)

- **Ticket:** KAN-772 (`[SEC-SNDBX-002][CRITICAL] ci_check_run Gate DNS-Rebinding SSRF, Unbound Host Bypass, and Air-Gap Mode Bypass`)
- **Commit Reviewed:** `71fcea03` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/workflows/attestation_gate.py`, `kanban/workflows/engine.py`, `kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py`, and `kanban/tests/workflows/test_sec_sndbx_002.py`.
- Zero visual, CSS, typography, responsive layout, or WCAG AA accessibility regressions.

## Workflow Studio & Transition UX Compatibility Verification
1. **Workflow Studio Hook Configuration (`kanban/web/src/features/workflows/WorkflowStudioPage.tsx`, `AttachHookDialog.tsx`, `GitRepoBindingsSection.tsx`):**
   - `WorkflowStudioPage.tsx` renders both the workflow transition hook configuration (`TransitionRuleCard` / `AttachHookDialog`) and the project's `GitRepoBindingsSection` on the same studio surface, allowing Project Admins to bind a repository (`ProjectRepoBinding`) alongside `ci_check_run` gates without any UX or schema change.
   - Hook creation, editing, enable/disable, reordering, and dry-run payloads remain 100% unchanged.
2. **Issue Transition Gate Execution & Error Surfacing (`kanban/workflows/engine.py` & `attestation_gate.py`):**
   - `verify_live_ci_check_run` now validates `ci_run_url` against the project's `ProjectRepoBinding.remote_url` (host, port, owner/repo), connects via literal `pinned_ip` with `Host` header and `sni_hostname` extension (`follow_redirects=False`, `trust_env=False`), enforces non-empty `head_sha` matching across GitHub, GitLab, and Forgejo, and blocks outbound egress when `air_gap_mode` is active (via `resolve_air_gap_mode(get_settings())` or `WorkspaceSettings.air_gap_mode`).
   - All rejection paths emit canonical RFC 7807 `ProblemException` payloads (`PROVENANCE_ATTESTATION_FAILED` with `CI_REPO_BINDING_MISMATCH`, `AIR_GAP_EGRESS_BLOCKED` 403, `SSRF_TARGET_BLOCKED`, `CI_CHECK_RUN_FAILED`) and record structured `verdict_json` entries that the frontend `ApiProblem` (`kanban/web/src/api/problem.ts`) and transition gate feedback components display cleanly with zero unhandled 500s.
   - Standard projects without workflow hooks retain one-click transitions with zero behavioral regression.

## Verdict
**APPROVED** - Commit `71fcea03` introduces zero frontend regressions and preserves full Workflow Studio and issue transition UX compatibility.
