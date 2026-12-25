# UI & UX Specialist Gate Audit: KAN-858 ([KB-LEMMA-SEC-05])

- **Ticket:** `KAN-858` (`[KB-LEMMA-SEC-05] Extend /mcp/admin manage_access_policies Lemma Actions, Gate Runner Attenuation Witness & kanban-agent validate-lemmas CLI`)
- **Auditor:** `ux-architect` (Native Read-Only Subagent - Refreshed Post-Refinement Audit)
- **Visual Browser Screenshot Scope:** `N/A - Non-UI MCP & Agent CLI Ticket` (`0` `.tsx` or `.css` files modified; browser UI components `SecurityLemmaStudio` and `<LemmaProofReceiptChip />` plus multi-viewport Playwright screenshots are scoped to dependent ticket `KAN-859` `[KB-LEMMA-SEC-06]`).

---

## 1. Token-Lean `InlineSafeDumper` YAML Ergonomics (`/mcp/admin` `manage_access_policies`)

Audited `mcp/surfaces/admin/manage_access_policies.py` (lines 1-875), `mcp/surfaces/admin/__init__.py` (lines 107-120), `mcp/protocol.py` (lines 101-108), `mcp/help.py` (lines 89-103), and raw transcripts in `docs/qa/KAN-858/mcp-admin-yaml-samples.yaml`:

- **12-Tool `/mcp/admin` Catalog & Surface Isolation Preserved:** `len(ADMIN_TOOL_NAMES) == 12` remains frozen in `mcp/surfaces/admin/__init__.py` (lines 107-120) with `0` `database` or `sqlalchemy` imports in `mcp/` (`uv run lint-imports`: `2 kept, 0 broken`). Deny-by-default scopes are registered in `ADMIN_ACTION_REQUIRED_SCOPES` (`mcp/protocol.py` lines 101-108: `lemma_status` and `inspect_proof_receipts` -> `admin:read`, `verify_lemmas` -> `admin:write`), and JIT `action="help"` parameter summaries are wired in `mcp/help.py` (lines 89-103) and `manage_access_policies.py` (lines 861-867).
- **`action="lemma_status"` (`summary | standard | full`, lines 459-546, 672-681):**
  - `lod="summary"` formats `counts`, `by_tier`, `drt`, and `rls_equivalence_summary` as `<= 4`-key scalar mappings so `InlineSafeDumper` (`_MAX_FLOW_DICT_LEN = 4`) renders each block on a single flow line, and filters `lemmas` (`_project_lemma_nodes`, lines 431-456) to the 5 top-level `tier: theorem` rows (plus any non-`PROVEN` lower-tier failures) as 3-key inline flow dicts `{lemma_id, tier, verdict}` (14 lines total in `mcp-admin-yaml-samples.yaml`).
  - `lod="standard"` renders all 32 lemmas at 1 line per lemma via 4-key inline flow dicts `{lemma_id, tier, domain, verdict}` (`_project_standard_lemma_node`, lines 409-428), expanding into block fields (`stale_reasons`, `counterexample`, `counterexample_redacted`) exclusively when `verdict != "PROVEN"`, while adding `by_domain`, `reflected_constants_sha256`, `verified_at`, `total_duration_ms`, `caller_can_reverify`, and `rls_equivalence_summary.counts` (`_project_rls_summary`, lines 383-406).
  - `lod="full"` returns the complete `kb-lemma-report/v1` payload.
- **`action="verify_lemmas"` (`summary | standard | full`, lines 609-646, 683-719):**
  - Validates `lemma_ids` (`1..64`), `drt_samples` (`16..2000`), `complexity_permutations` (`1..16`), `include_rls`, and `include_smt2` (rejecting booleans passed to integer fields via `_validate_bounded_int`, lines 187-207).
  - Enforces strict MCP-boundary AAL2 admin key provenance at lines 684-709 (`ctx.surface == Surface.ADMIN`, `ctx.aal_level >= MIN_AAL2_LEVEL` (`2`), `ctx.token_kind in (None, "api_key")` via `_ADMIN_API_KEY_KIND` at line 30, and `raw_subject_token.startswith("kb_adm_")`) paired with upstream `require_server_admin_aal2` + `CredentialBoundary.has_aal2_provenance`.
  - Surfaces top-level `receipt_sha256` alongside a 4-key inline flow `receipt: {receipt_id, theorem_id, verdict, duration_us}` at `summary`, expanded `discharged_lemmas` / `delegation_depth` / `failed_lemma` at `standard`, and full `LemmaProofReceiptOut` + optional `smt2_bundle` at `full`.
- **`action="inspect_proof_receipts"` (`summary | standard | full`, lines 549-606, 721-741):**
  - Bounds `limit` to `1..50` (default `20`). At `lod="summary"`, verified receipts render on 1 line as `{event_type, verdict, target, receipt_sha12}`, while unverified/tampered entries substitute `integrity_verified: false` inside the 4-key budget (lines 575-583) so tamper signals are never hidden. `lod="standard"` exposes 12 forensic fields (`activity_id`, `created_at`, `actor`, `theorem_id`, `delegation_depth`, 12-hex `spec_tree_sha256`, full `receipt_sha256`), and `lod="full"` returns `kb-lemma-receipts/v1`.
- **`action="inspect"` (`proof_receipt` Projection Without Summary Bloat, lines 224-256, 324-380):**
  - Projects `AccessManifest.proof_receipt` at `lod="summary"` into the exact 4-key inline flow mapping `{theorem_id, verdict, delegation_depth, spec_tree_sha256}` (12-hex prefix on `spec_tree_sha256`), adding only 1 line to object ACL inspections. `lod="standard"` adds `receipt_id`, full `receipt_sha256` and `spec_tree_sha256`, inline flow `discharged_lemmas`, `complete_sharing_verified`, and `public_share_active`; `lod="full"` emits the full 23-field receipt.

---

## 2. Self-Correcting Progressive-Disclosure `KbMcpError` Hints

Audited `mcp/errors.py` (lines 75-76), `mcp/internal_client.py` (lines 730-752, 810-895), and `mcp/surfaces/admin/manage_access_policies.py` (lines 173-184, 684-710, 848-854):

- `McpErrorCode.DELEGATION_ATTENUATION_VIOLATION` and `McpErrorCode.LEMMA_PROOF_FAILED` are defined in `mcp/errors.py` (lines 75-76) and mapped across both `code_map` and `suffix_map` in `KanbanApiClient._resolve_error_code` (`mcp/internal_client.py` lines 810-895), alongside `AAL2_STALE` / `MFA_ENROLLMENT_REQUIRED` -> `AAL2_REQUIRED`, `FORBIDDEN` / `INSUFFICIENT_CAPABILITY` -> `INSUFFICIENT_PERMISSION`, `DELEGATION_CHAIN_REVOKED` -> `TOKEN_EXPIRED_OR_REVOKED`, and `PROBE_CONCURRENCY_LIMIT` -> `RATE_LIMITED`.
- `KanbanApiClient._enrich_progressive_disclosure` (`mcp/internal_client.py` lines 730-752) and `manage_access_policies.py` (lines 176-182, 691-709, 848-854) emit clear, plain-ASCII self-correcting `fix_hint`, `cli_example`, and `valid_options`:
  - `AAL2_REQUIRED` on `verify_lemmas` (triggered by non-`ADMIN` surface, `aal_level < 2`, non-`api_key` `token_kind`, missing `kb_adm_*` prefix, or upstream missing AAL2 provenance) provides `fix_hint` directing the caller to re-authenticate with AAL2 or read cached status, `cli_example="kanban-cli-admin manage_access_policies --action=lemma_status --lod=summary"`, and `valid_options=["lemma_status", "inspect_proof_receipts", "inspect"]`.
  - `LEMMA_PROOF_FAILED` provides `fix_hint` pointing to `action='lemma_status'` at `lod='standard'` or offline `kanban-agent validate-lemmas`, with `cli_example="kanban-cli-admin manage_access_policies --action=lemma_status --lod=standard"`.
  - `DELEGATION_ATTENUATION_VIOLATION` explains monotonic `AMEP I1..I6` narrowing bounds and provides `cli_example="kanban-cli-admin manage_access_policies --action=inspect --object=KAN-1 --lod=summary"`.

---

## 3. Unified 23-Field `kb-lemma-receipt/v1` Frontend Contract for `KAN-859` `<LemmaProofReceiptChip />`

Audited `agent/gates/runner.py` (lines 77-510), `agent/gates/worker.py` (lines 466-496), `agent/context/transition_context.py` (lines 386-390), `kanban/workflows/transcript_collector.py` (lines 25-38), `kanban/workflows/transcripts.py` (lines 190-204), and `kanban/api/internal/gate_worker.py` (lines 483-535):

- **Single Unified Schema Across Both `KAN-859` Surfaces:** `attest_gate_dispatch_attenuation` (`agent/gates/runner.py` lines 206-510) builds both `PROVEN` (lines 486-506) and `COUNTEREXAMPLE` (lines 454-474) receipts exclusively through `build_lemma_proof_receipt(...).to_dict()`. Consequently, `GateTranscriptData.harness_metadata.proof_receipt` (`GateTranscriptModal`) and `AccessManifest.proof_receipt` (`AccessInspectorPopover`) share the exact same 23-field `kb-lemma-receipt/v1` (`LemmaProofReceiptOut`) JSON structure (`schema_version`, `receipt_id`, `receipt_sha256`, `request_id`, `theorem_id`, `discharged_lemmas`, `failed_lemma`, `spec_tree_sha256`, `principal_id`, `agent_principal_id`, `workspace_id`, `object_id`, `capability_mask`, `capabilities`, `fencing_token`, `delegation_depth`, `credential_fingerprint_12`, `verdict`, `duration_us`, `receipt_hmac_sha256`, `receipt_key_id`, `complete_sharing_verified`, `public_share_active`). `KAN-859`'s `<LemmaProofReceiptChip />` requires zero union adapters or per-surface schema branching.
- **Cascaded Transition `hop_depth` Validation & Consistent `delegation_depth: 2` (`runner.py` lines 94, 187-203, 363-413):**
  - `_assert_valid_transition_hop_depth(execution)` validates cascaded child workflow transitions (`0 <= hop_depth <= MAX_TRANSITION_HOP_DEPTH` where `MAX_TRANSITION_HOP_DEPTH = 3`), raising `DelegationAttenuationError("AMEP_I1", ...)` and aborting pre-launch with a `COUNTEREXAMPLE` `proof_receipt` on out-of-range or malformed `hop_depth` (`-1`, `4`, `"bad"`, `True`).
  - Valid cascaded transitions keep the per-dispatch 3-hop gate credential chain rooted at `step0.depth = 0` (`workflow_execution`, lines 365-380), `step1.depth = 1` (`connection_scope` with `allowed_tools=ALLOWED_EPHEMERAL_TOOLS` supporting `/mcp/docs` `"search"` alias alongside `"search_knowledge"`, lines 381-396), and `step2.depth = 2` (`ephemeral_token`, lines 397-412), emitting a deterministic `delegation_depth: 2` receipt for `GateTranscriptModal`.
- **Pre-Launch Fail-Closed Gate Confinement & Zero Token Leakage:** `GateWorker.handle_dispatch` (`agent/gates/worker.py` lines 466-496) runs `attest_gate_dispatch_attenuation` strictly before `harness.run(...)`. Any `AMEP I1..I6` or `hop_depth` violation aborts before harness execution, records `DELEGATION_ATTENUATION_VIOLATION` or `DELEGATION_CHAIN_REVOKED`, and persists a valid `COUNTEREXAMPLE` receipt with `0` raw `kb_agt_eph_*` substrings (passing `extra_secrets=(eph_str,)` and `verdict_nonce=verdict_nonce` so only the 12-hex `credential_fingerprint_12` is recorded).
- **Cryptographic `receipt_sha256` Preservation Across Metadata Truncation:** Both `_truncate_harness_metadata` (`kanban/workflows/transcript_collector.py` lines 28-38) and `_bound_transcript_payloads` (`kanban/workflows/transcripts.py` lines 190-204) retain `proof_receipt` (`<= 4,096` bytes) intact when oversized sibling metadata triggers `MAX_HARNESS_METADATA_BYTES` (`56,000` B) truncation, preserving `verify_lemma_proof_receipt(...) == True` end-to-end.

---

## 4. Canonical 4-Section `ValidationReport` CLI UX (`kanban-agent validate-lemmas`)

Audited `agent/cli_commands/validate_lemmas.py` (lines 1-891), `agent/cli.py` (lines 306-318), and `docs/qa/KAN-858/agent-validate-lemmas-output.txt`:

- **4-Section Report Parity & Semantic Status Prefixes:** `uv run kanban-agent validate-lemmas` emits the canonical `ValidationReport` (`kb-cli-validation-report/v1`) across `=== 1. RENDERED CONTEXT ===`, `=== 2. TOOL TRACE ===` (`lemma_dag.prove_all`, `lemma_drt.run_suite`, `amep.verify_attenuation_chain`, `lemma_smt2.export`), `=== 3. LATENCY & TOKENS ===`, and `=== 4. SCHEMA & POLICY STATUS ===`.
  - Passing runs (`EXIT_CODE=0`) render `👍` prefixes with `Valid: true (valid: true) | Status: PROVEN`.
  - Policy, proof, DRT, and `AMEP_I1..I6` cassette violations (`EXIT_CODE=2`) use `status="VIOLATION"` with typed error codes (`DELEGATION_ATTENUATION_VIOLATION`, `DELEGATION_CHAIN_REVOKED`, `LEMMA_PROOF_FAILED`, `UNKNOWN_SECURITY_LEMMA`, `CLI_SECRET_IN_ARGV_FORBIDDEN`), rendering `⛔` policy-block prefixes rather than `❌` crash prefixes.
  - Runtime I/O failures (`EXIT_CODE=1`, missing/oversized fixture or symlinked SMT2 target) use `status="runtime_error"` so `resolve_report_status_symbol` emits `❌`.
- **`--report json` & Offline Hardening:** `--report json` emits clean unprefixed JSON for programmatic pipelines; `_offline_socket_guard()` (lines 79-92) and `pytest --disable-socket` confirm zero network sockets, paired with `O_NOFOLLOW` symlink rejection, `0600` atomic SMT-LIB2 writes, 256 KiB / 16-anchor YAML bounds, and pre-execution secret/surrogate argv hygiene.

---

## 5. Non-UI Scope, Coverage & Static Gate Verification

- **Non-UI Scope Confirmed:** `0` `.tsx` or `.css` files were modified in `KAN-858`; browser UI rendering and Playwright visual proof belong exclusively to `KAN-859`.
- **Tests, Branch Coverage & Hygiene:** Expanded suites in `mcp/tests/surfaces/test_manage_access_policies_lemmas.py` (lines 679-705, 769-798 verifying `CredentialBoundary.has_aal2_provenance`, `token_kind`, and `kb_adm_*` MCP-boundary enforcement) and `agent/tests/cli/test_validate_lemmas.py` (lines 323-391 verifying cascaded `hop_depth` `0..3` with `/mcp/docs` `"search"` alias plus invalid `hop_depth` pre-launch `COUNTEREXAMPLE` aborts) pass under `-W error` with `99%` branch coverage on `manage_access_policies.py` and `validate_lemmas.py` (`98%` on `mcp/errors.py`), and `docs/qa/KAN-858/build-check.txt` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `secret_scan_gate.py --full-history`) exits `0` with zero Unicode em/en-dashes.

VERDICT: APPROVED
