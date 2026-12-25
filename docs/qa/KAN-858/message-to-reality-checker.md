# Forensic Verification Map: KAN-858 ([KB-LEMMA-SEC-05])

- **Ticket:** `KAN-858` (`[KB-LEMMA-SEC-05] Extend /mcp/admin manage_access_policies Lemma Actions, Gate Runner Attenuation Witness & kanban-agent validate-lemmas CLI`)
- **Scope:** 18 changed/added files (15 modified + 3 added; `0` `.tsx`/`.css` files modified; `0` Alembic migrations; `len(ADMIN_TOOL_NAMES) == 12`; `0` `database` imports in `mcp/`) + 9 artifacts in `docs/qa/KAN-858/`.
- **Visual Browser Screenshots:** `N/A - Non-UI MCP & Agent CLI Ticket` (browser UI surfaces `SecurityLemmaStudio`, `<LemmaProofReceiptChip />`, and annotated multi-viewport Playwright screenshots are scoped to sibling ticket `KAN-859` `[KB-LEMMA-SEC-06]`).

## Requirement-to-File Forensic Map

1. **Frozen 12-Tool `/mcp/admin` Catalog, `McpErrorCode` Additions & RFC 7807 Mapping:**
   - `mcp/surfaces/admin/__init__.py`: untouched (`len(ADMIN_TOOL_NAMES) == 12`, verified in `test_admin_12_tool_catalog_zero_db_imports_and_error_codes` and `test_admin_scope_requirements_all_12.py`).
   - `mcp/errors.py` (lines 75-76): adds `DELEGATION_ATTENUATION_VIOLATION` and `LEMMA_PROOF_FAILED` to `McpErrorCode`.
   - `mcp/protocol.py` (lines 102-108): registers `("manage_access_policies", "lemma_status"): "admin:read"`, `("manage_access_policies", "inspect_proof_receipts"): "admin:read"`, and `("manage_access_policies", "verify_lemmas"): "admin:write"` in deny-by-default `ADMIN_ACTION_REQUIRED_SCOPES`.
   - `mcp/internal_client.py` (lines 740-766, 833-890): maps upstream RFC 7807 problem codes (`DELEGATION_ATTENUATION_VIOLATION`, `DELEGATION_CHAIN_REVOKED`, `LEMMA_PROOF_FAILED`, `UNKNOWN_SECURITY_LEMMA`, `INVALID_PROOF_RECEIPT`, `PROBE_CONCURRENCY_LIMIT`, `AAL2_STALE`, `MFA_ENROLLMENT_REQUIRED`, `FORBIDDEN`) and enriches progressive-disclosure `fix_hint` and `cli_example` fields.
   - `mcp/help.py` (lines 89-103): updates `_TOOL_PARAM_DEFAULTS["manage_access_policies"]` for JIT `action="help"`.

2. **`/mcp/admin` `manage_access_policies` Lemma & Receipt Actions (`mcp/surfaces/admin/manage_access_policies.py`):**
   - Zero `database` or `sqlalchemy` imports (verified by `uv run lint-imports`: `2 kept, 0 broken` and AST test).
   - Forwards `subject_token=ctx.subject_token, mcp_session_id=ctx.session_id` on every `KanbanApiClient.request(...)` call.
   - `action="lemma_status"` (`admin:read`, `lod="summary" | "standard" | "full"`): calls `GET /api/v1/admin/security/lemmas` and projects `all_proven`, `spec_tree_sha256`, `counts`, `by_tier`, `drt`, `rls_equivalence_summary`, and `lemmas[]` filtered by LOD into compact `InlineSafeDumper` YAML.
   - `action="verify_lemmas"` (`admin:write` + MCP-boundary `ctx.surface == Surface.ADMIN` / `ctx.aal_level >= 2` / `ctx.token_kind in (None, "api_key")` / `kb_adm_*` prefix check + upstream `require_server_admin_aal2` + `CredentialBoundary.has_aal2_provenance`): validates `lemma_ids` (`1..64`), `drt_samples` (`16..2000` mapped to `drt_samples_per_lemma`), `complexity_permutations` (`1..16`), `include_rls`, and `include_smt2`, calls `POST /api/v1/admin/security/lemmas/verify`, and emits compact YAML proof report + top-level `receipt_sha256` and LOD-projected `receipt`.
   - `action="inspect_proof_receipts"` (`admin:read`, `limit` bounded `1..50`, default `20`): calls `GET /api/v1/admin/security/lemmas/receipts` and emits scrubbed YAML receipt summaries preserving `integrity_verified: false` warnings.
   - `action="inspect"` (`admin:read`): projects `AccessManifest.proof_receipt` as a single-line 4-key inline flow dict (`theorem_id`, `verdict`, `delegation_depth`, `spec_tree_sha256[:12]`) at `lod="summary"`, expanded verification fields at `lod="standard"`, and full `kb-lemma-receipt/v1` envelope at `lod="full"`.

3. **Transition Gate Runner `AMEP I1..I6` Witness & Transcript `proof_receipt` (`agent/gates/runner.py`, `agent/gates/worker.py`, `agent/context/transition_context.py`, `kanban/workflows/transcript_collector.py`, `kanban/workflows/transcripts.py`, `kanban/api/internal/gate_worker.py`):**
   - `agent/context/transition_context.py` (lines 406-411): mints structured ASCII `kb_agt_eph_<43-char-b64url>` default ephemeral tokens in mutable `bytearray` when none is supplied.
   - `agent/gates/runner.py` (lines 76-515): implements `_assert_valid_transition_hop_depth(execution)` (`0 <= hop_depth <= MAX_TRANSITION_HOP_DEPTH` where `MAX_TRANSITION_HOP_DEPTH = 3`, supporting cascaded child workflow transitions while failing closed with `AMEP_I1` on invalid `hop_depth`) and `attest_gate_dispatch_attenuation(...)` verifying the 3-hop `DelegationStep` chain (`workflow_execution` depth 0 -> project `connection_scope` depth 1 with `ALLOWED_EPHEMERAL_TOOLS` supporting `/mcp/docs` `"search"` alias -> read-only `<= 4`-tool `VIEW` `ephemeral_token` depth 2) via `verify_attenuation_chain(...)`, asserting `LemmaWitness[AttenuatedDelegationProven].assert_bound(...)`, and attaching a scrubbed unified `kb-lemma-receipt/v1` `proof_receipt` (`THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION`, `credential_fingerprint_12=fingerprint_token_12(...)`, `0` raw `kb_agt_eph_*` bytes) to `ctx.transcript_collector.harness_metadata["proof_receipt"]`.
   - `agent/gates/worker.py` (lines 38-49, 466-496): preserves `DELEGATION_ATTENUATION_VIOLATION` and `DELEGATION_CHAIN_REVOKED` failure codes and executes `attest_gate_dispatch_attenuation` strictly before `harness.run(...)`, failing closed prior to harness launch with a `COUNTEREXAMPLE` `proof_receipt` on any `AMEP I1..I6` violation.
   - `kanban/workflows/transcript_collector.py` (lines 25-39) & `kanban/workflows/transcripts.py` (lines 190-204): preserve `proof_receipt` (`<= 4,096` bytes) intact if `harness_metadata` exceeds `MAX_HARNESS_METADATA_BYTES` (`56,000` bytes).

4. **Offline `kanban-agent validate-lemmas` CLI & Module Manifests (`agent/cli_commands/validate_lemmas.py`, `agent/cli.py`, `mcp/AGENTS.md`, `agent/AGENTS.md`):**
   - `agent/cli_commands/validate_lemmas.py` & `agent/cli.py` (lines 306-318): registers `uv run kanban-agent validate-lemmas [--fixture <YAML_PATH>] [--lemma-id <ID>] [--drt-samples <N>] [--permutations <K>] [--emit-smt2 <DIR>] [--verbose-tools] [--report text|json]` operating 100% offline (`_offline_socket_guard` + `--disable-socket` verified), enforcing `O_NOFOLLOW` symlink-safe `0600` I/O, secret-in-argv and lone-surrogate rejection, YAML anchor-cap + `yaml.safe_load` + strict `kb-lemma-cassette/v1` Pydantic validation, canonical 4-section `ValidationReport`, and deterministic `ExitCode` (`0` `OK`, `1` `RUNTIME_ERROR`, `2` `SCHEMA_OR_POLICY_VIOLATION`).
   - `mcp/AGENTS.md` & `agent/AGENTS.md`: document the `KAN-858` contracts and include the explicit `Formal Security Lemmas & Trusted Computing Base (TCB) Grounding Boundary` section (`0` Unicode em/en-dashes).

## Verification Proof Bundle Summary (`docs/qa/KAN-858/`)

1. `docs/qa/KAN-858/git-diff.patch` - Full commit-scoped unified `git diff` across all 18 `KAN-858` implementation, CI-shard, manifest, and test files.
2. `docs/qa/KAN-858/unit-test-results.txt` - `TEST_EXIT=0` across `16 + 2 + 236 + 20 = 274` passing tests under `-W error` (`0` warnings), proving `99%` combined (`99.38%` pure branch) coverage on `mcp/surfaces/admin/manage_access_policies.py`, `99%` combined (`96.23%` pure branch) coverage on `agent/cli_commands/validate_lemmas.py`, `98%` on `mcp/errors.py`, `98%` on `agent/cli.py`, `95%` on `agent/gates/runner.py`, and `95%` on `mcp/help.py` (`97%` combined across all 6 target modules), plus `--disable-socket` offline verification.
3. `docs/qa/KAN-858/build-check.txt` - `STATIC_EXIT=0` across `ruff check .`, `ruff format --check .` (`4,601` files), `mypy` (`1,884` files), `lint-imports` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy` (`0` violations), and `secret_scan_gate.py --full-history`.
4. `docs/qa/KAN-858/mcp-admin-yaml-samples.yaml` - 7 live `/mcp/admin` YAML transcripts (`lemma_status`, `verify_lemmas`, `inspect_proof_receipts`, `inspect` across `summary` and `standard` LODs).
5. `docs/qa/KAN-858/agent-validate-lemmas-output.txt` - Verbatim `uv run kanban-agent validate-lemmas` outputs across passing (`EXIT_CODE=0`, text + JSON) and `AMEP_I3` / `AMEP_I6` violation (`EXIT_CODE=2`) cassettes.
6. `docs/qa/KAN-858/api-specialist-review.md` - Attached and `APPROVED` by natively invoked `backend-architect`.
7. `docs/qa/KAN-858/ui-specialist-review.md` - Attached and `APPROVED` by natively invoked `ux-architect`.
8. `docs/qa/KAN-858/changed-files-manifest.txt` - `sha256sum` manifest verified with `sha256sum -c --quiet`.
9. `docs/qa/KAN-858/message-to-reality-checker.md` - This forensic verification map.
