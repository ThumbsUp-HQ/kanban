# UI Specialist Review - KAN-773 (`SEC-SNDBX-003`)

- **Ticket:** KAN-773 (`[SEC-SNDBX-003][CRITICAL] slsa_provenance Deterministic Gate Skips All Cryptographic Signature Verification`)
- **Commit Reviewed:** `6b960ad2` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/workflows/attestation_gate.py`, `kanban/workflows/engine.py`, plus test suites (`kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py`, `kanban/tests/workflows/test_sec_sndbx_002.py`, `kanban/tests/workflows/test_sec_sndbx_003.py`).
- Zero visual, component, styling, responsive layout, or WCAG AA accessibility regressions.

## Workflow Studio & `GitRepoBindingsSection.tsx` Compatibility Verification
1. **Workflow Studio `slsa_provenance` Hook UX (`kanban/web/src/features/workflows/WorkflowStudioPage.tsx` & `AttachHookDialog.tsx`):**
   - Workflow hook creation, editing, enable/disable, ordering, and dry-run contracts are completely unchanged.
   - Standard hookless projects retain one-click transitions with zero behavioral impact.
2. **Trust Material Wiring (`GitRepoBindingsSection.tsx` -> `ProjectRepoBinding`):**
   - `TransitionEngine._evaluate_deterministic_gates` (`kanban/workflows/engine.py`) loads trust material exclusively from the project's `ProjectRepoBinding` rows (`ssh_allowed_signers` and `sigstore_trusted_identities_json`), matching the existing repository binding model managed alongside workflow rules in `WorkflowStudioPage.tsx` / `GitRepoBindingsSection.tsx`.
   - `verify_slsa_provenance` (`kanban/workflows/attestation_gate.py`) now rejects unsigned raw JSON statements, requires a signed DSSE envelope (including Sigstore bundle `dsseEnvelope` + `verificationMaterial` format), computes PAE via `_pre_authentication_encoding`, and cryptographically verifies at least one signature against configured public keys (Ed25519, ECDSA, RSA, OpenSSH) or Fulcio X.509 certificate chains and OIDC identity rules before validating the in-toto v1 statement and `head_sha` digest.
3. **Structured Error Feedback Compatibility:**
   - Missing trust material or invalid/forged signatures fail closed with deterministic error codes (`SLSA_UNTRUSTED_KEY`, `SLSA_SIGNATURE_INVALID`, `SLSA_STATEMENT_INVALID`) surfaced through the existing `PROVENANCE_ATTESTATION_FAILED` RFC 7807 `ProblemException` envelope, which `kanban/web/src/api/problem.ts` and transition UI error banners display clearly with zero unhandled 500s.

## Verdict
**APPROVED** - Commit `6b960ad2` introduces zero frontend regressions and maintains full compatibility with Workflow Studio `slsa_provenance` gates and `GitRepoBindingsSection.tsx` trust configuration.
