# API & Backend Specialist Gate Audit - KAN-858

- **Ticket:** `KAN-858` (`[KB-LEMMA-SEC-05] Extend /mcp/admin manage_access_policies Lemma Actions, Gate Runner Attenuation Witness & kanban-agent validate-lemmas CLI`)
- **Specialist Reviewer:** `backend-architect` (Read-Only Native Custom Subagent)
- **Audit Scope:** `/mcp/admin` 12-tool catalog & zero-DB layering, RFC 7807 error mappings, `manage_access_policies` lemma actions & 4-factor `Surface.ADMIN` + `AAL2` + `api_key` + `kb_adm_*` provenance, Transition Gate Runner `AMEP I1..I6` pre-harness attenuation witness (including `0 <= hop_depth <= 3` cascaded workflow depth validation & `/mcp/docs` `"search"` alias confinement) & truncation-resilient scrubbed `proof_receipt`, offline `kanban-agent validate-lemmas` CLI security boundaries, CI shard routing, `>=95%` branch coverage, and TCB grounding boundary documentation.

---

## 1. Audited Source Files, Tests & Raw QA Proof Artifacts

### Primary Implementation Files
- [mcp/surfaces/admin/__init__.py](file:///home/adamoutler/kanban/mcp/surfaces/admin/__init__.py#L107-L168)
- [mcp/surfaces/admin/manage_access_policies.py](file:///home/adamoutler/kanban/mcp/surfaces/admin/manage_access_policies.py#L1-L875)
- [mcp/protocol.py](file:///home/adamoutler/kanban/mcp/protocol.py#L73-L115)
- [mcp/errors.py](file:///home/adamoutler/kanban/mcp/errors.py#L17-L85)
- [mcp/internal_client.py](file:///home/adamoutler/kanban/mcp/internal_client.py#L724-L900)
- [mcp/help.py](file:///home/adamoutler/kanban/mcp/help.py#L93-L108)
- [agent/gates/runner.py](file:///home/adamoutler/kanban/agent/gates/runner.py#L93-L501)
- [agent/gates/worker.py](file:///home/adamoutler/kanban/agent/gates/worker.py#L39-L51) and [agent/gates/worker.py](file:///home/adamoutler/kanban/agent/gates/worker.py#L480-L525)
- [agent/context/transition_context.py](file:///home/adamoutler/kanban/agent/context/transition_context.py#L386-L400)
- [kanban/workflows/transcript_collector.py](file:///home/adamoutler/kanban/kanban/workflows/transcript_collector.py#L22-L42)
- [kanban/workflows/transcripts.py](file:///home/adamoutler/kanban/kanban/workflows/transcripts.py#L189-L205)
- [kanban/api/internal/gate_worker.py](file:///home/adamoutler/kanban/kanban/api/internal/gate_worker.py#L463-L535)
- [agent/cli.py](file:///home/adamoutler/kanban/agent/cli.py#L298-L315)
- [agent/cli_commands/validate_lemmas.py](file:///home/adamoutler/kanban/agent/cli_commands/validate_lemmas.py#L1-L891)
- [mcp/AGENTS.md](file:///home/adamoutler/kanban/mcp/AGENTS.md#L1-L69)
- [agent/AGENTS.md](file:///home/adamoutler/kanban/agent/AGENTS.md#L1-L47)
- [.forgejo/workflows/ci.yml](file:///home/adamoutler/kanban/.forgejo/workflows/ci.yml#L94-L106) and [.forgejo/workflows/ci.yml](file:///home/adamoutler/kanban/.forgejo/workflows/ci.yml#L245-L258)

### Automated Tests & Forensic QA Proof Logs
- [mcp/tests/surfaces/test_manage_access_policies_lemmas.py](file:///home/adamoutler/kanban/mcp/tests/surfaces/test_manage_access_policies_lemmas.py#L1-L1030)
- [agent/tests/cli/test_validate_lemmas.py](file:///home/adamoutler/kanban/agent/tests/cli/test_validate_lemmas.py#L1-L924)
- [docs/qa/KAN-858/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-858/build-check.txt#L1-L44)
- [docs/qa/KAN-858/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-858/unit-test-results.txt#L1-L57)
- [docs/qa/KAN-858/mcp-admin-yaml-samples.yaml](file:///home/adamoutler/kanban/docs/qa/KAN-858/mcp-admin-yaml-samples.yaml#L1-L135)
- [docs/qa/KAN-858/agent-validate-lemmas-output.txt](file:///home/adamoutler/kanban/docs/qa/KAN-858/agent-validate-lemmas-output.txt#L1-L136)

---

## 2. Detailed Architectural & Security Findings

### 2.1 12-Tool `/mcp/admin` Catalog Invariant & Zero-Database Layering (`PASS`)
- **12-Tool Ceiling Preserved:** [mcp/surfaces/admin/__init__.py](file:///home/adamoutler/kanban/mcp/surfaces/admin/__init__.py#L107-L120) retains exact `len(ADMIN_TOOL_NAMES) == 12` (`0` new top-level admin tools added). All lemma status, live verification, receipt ledger inspection, and access manifest proof receipt projections are integrated cleanly as sub-actions under existing tool #4 (`manage_access_policies`).
- **Zero-DB Import Contract:** [mcp/surfaces/admin/manage_access_policies.py](file:///home/adamoutler/kanban/mcp/surfaces/admin/manage_access_policies.py#L7-L18) imports only `logging`, `typing`, `mcp.context`, `mcp.errors`, `mcp.help`, `mcp.internal_client`, and `mcp.registry` - zero imports from `database`, `sqlalchemy`, `kanban.services`, or `kanban.api`.
- **Static Gate Verification:** [docs/qa/KAN-858/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-858/build-check.txt#L11-L44) confirms `uv run lint-imports` passed with `Contracts: 2 kept, 0 broken` across `1648 files` and `7426 dependencies`, alongside clean `ruff check .`, `ruff format --check .`, `mypy` (`Success: no issues found in 1884 source files`), `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, and `scripts/ci/secret_scan_gate.py --full-history` (`STATIC_EXIT=0`).

### 2.2 `McpErrorCode` Taxonomy & Upstream RFC 7807 Error Mappings (`PASS`)
- **Canonical Error Codes:** [mcp/errors.py](file:///home/adamoutler/kanban/mcp/errors.py#L74-L75) adds `DELEGATION_ATTENUATION_VIOLATION` and `LEMMA_PROOF_FAILED` to `McpErrorCode` while preserving existing `AAL2_REQUIRED`, `SERVER_ADMIN_REQUIRED`, `INSUFFICIENT_PERMISSION`, `TOKEN_EXPIRED_OR_REVOKED`, `VALIDATION_FAILED`, and `RATE_LIMITED`.
- **RFC 7807 Problem Code & Type URN Resolution:** [mcp/internal_client.py](file:///home/adamoutler/kanban/mcp/internal_client.py#L818-L888) maps both `error_code` (`code_map`) and problem-type URN suffix (`suffix_map`) deterministically:
  - `AAL2_REQUIRED`, `AAL2_STALE`, `MFA_ENROLLMENT_REQUIRED` -> `McpErrorCode.AAL2_REQUIRED`
  - `SERVER_ADMIN_REQUIRED` -> `McpErrorCode.SERVER_ADMIN_REQUIRED`
  - `FORBIDDEN`, `INSUFFICIENT_PERMISSION`, `INSUFFICIENT_CAPABILITY` -> `McpErrorCode.INSUFFICIENT_PERMISSION`
  - `DELEGATION_ATTENUATION_VIOLATION` -> `McpErrorCode.DELEGATION_ATTENUATION_VIOLATION`
  - `DELEGATION_CHAIN_REVOKED` -> `McpErrorCode.TOKEN_EXPIRED_OR_REVOKED`
  - `LEMMA_PROOF_FAILED` -> `McpErrorCode.LEMMA_PROOF_FAILED`
  - `UNKNOWN_SECURITY_LEMMA`, `INVALID_PROOF_RECEIPT` -> `McpErrorCode.VALIDATION_FAILED`
  - `PROBE_CONCURRENCY_LIMIT` -> `McpErrorCode.RATE_LIMITED`
- **Progressive Disclosure Remediation Hints:** [mcp/internal_client.py](file:///home/adamoutler/kanban/mcp/internal_client.py#L724-L746) enriches `McpErrorCode.LEMMA_PROOF_FAILED`, `McpErrorCode.DELEGATION_ATTENUATION_VIOLATION`, and `McpErrorCode.AAL2_REQUIRED` with actionable `fix_hint` and `cli_example` guidance without leaking internal credentials or stack traces.

### 2.3 `/mcp/admin` `manage_access_policies` Actions, Scope Matrix & 4-Factor AAL2 Provenance (`PASS`)
- **Deny-by-Default Scope Matrix:** [mcp/protocol.py](file:///home/adamoutler/kanban/mcp/protocol.py#L97-L105) registers:
  - `("manage_access_policies", "lemma_status"): "admin:read"`
  - `("manage_access_policies", "inspect_proof_receipts"): "admin:read"`
  - `("manage_access_policies", "verify_lemmas"): "admin:write"`
- **Hardened 4-Factor MCP + Upstream `CredentialBoundary` AAL2 Enforcement:**
  - Every `client.request(...)` call in [manage_access_policies.py](file:///home/adamoutler/kanban/mcp/surfaces/admin/manage_access_policies.py#L666-L767) forwards `subject_token=ctx.subject_token` and `mcp_session_id=ctx.session_id` so the FastAPI backend resolves authentic caller provenance (`kb_adm_*` vs interactive session) rather than colliding on shared loopback state.
  - `verify_lemmas` ([manage_access_policies.py](file:///home/adamoutler/kanban/mcp/surfaces/admin/manage_access_policies.py#L678-L700)) enforces all four admin credential preconditions at the MCP boundary before making any upstream call:
    1. `ctx.surface == Surface.ADMIN`
    2. `ctx.aal_level >= MIN_AAL2_LEVEL` (`2`)
    3. `ctx.token_kind is None or ctx.token_kind == _ADMIN_API_KEY_KIND` (`"api_key"`, line `31`)
    4. `(ctx.subject_token or "").strip().startswith("kb_adm_")`
    Any violation raises structured `KbMcpError(code=McpErrorCode.AAL2_REQUIRED)` with `fix_hint`, `cli_example`, and `valid_options`, and `POST /api/v1/admin/security/lemmas/verify` doubly enforces `Depends(require_server_admin_aal2)` + `CredentialBoundary.has_aal2_provenance` via `kanban/auth/mfa/policy.py`.
- **Strict Upstream Schema Compatibility (`extra="forbid"`):** `_build_verify_lemmas_payload` ([manage_access_policies.py](file:///home/adamoutler/kanban/mcp/surfaces/admin/manage_access_policies.py#L588-L643)) validates bounds (`lemma_ids`: `1..MAX_LEMMA_IDS` (`64`) non-empty strings; `drt_samples`: `MIN_DRT_SAMPLES=16..MAX_DRT_SAMPLES=2000`; `complexity_permutations`: `MIN_PERMUTATIONS=1..MAX_PERMUTATIONS=16`; strict booleans `include_rls` and `include_smt2`) and translates MCP `drt_samples` to upstream `drt_samples_per_lemma`, matching `LemmaVerifyRequest(extra="forbid")` in `kanban/api/v1/admin/lemmas.py`.
- **LOD Token Discipline & Compact YAML Serialization:**
  - `lemma_status` (`lod="summary"`) projects compact `all_proven`, `spec_tree_sha256[:12]`, `counts` (`total`, `proven`, `canaries_killed`), `tiers`, `rls`, and `failures` (`226` chars in [docs/qa/KAN-858/mcp-admin-yaml-samples.yaml](file:///home/adamoutler/kanban/docs/qa/KAN-858/mcp-admin-yaml-samples.yaml#L7-L19)).
  - `verify_lemmas` surfaces full 64-hex `receipt_sha256` alongside the LOD-projected report so administrators can correlate `inspect_proof_receipts` (`limit`: `MIN_RECEIPT_LIMIT=1..MAX_RECEIPT_LIMIT=50`, default `20`) audit entries directly.
  - `inspect` (`GET /api/v1/admin/acl-entries/{encoded_object_ref}/manifest`) projects `proof_receipt` as a compact 4-key inline flow mapping (`{theorem_id, verdict, delegation_depth, spec_tree_sha256}` with 12-char SHA prefix) at `lod="summary"` and full 64-hex `spec_tree_sha256` + `discharged_lemmas` + sharing completeness flags at `lod="standard"` / `lod="full"`.
  - [mcp/help.py](file:///home/adamoutler/kanban/mcp/help.py#L93-L108) documents parameter defaults and bounds (`lod`, `lemma_ids`, `drt_samples` `16..2000`, `include_rls`, `limit` `1..50`) cleanly for `mcp://help/tools/manage_access_policies`.

### 2.4 Transition Gate Runner `AMEP I1..I6` Pre-Harness Attenuation Witness & Scrubbed Receipt (`PASS`)
- **Canonical Ephemeral Token Hygiene & Context Resilience:** [agent/context/transition_context.py](file:///home/adamoutler/kanban/agent/context/transition_context.py#L386-L398) mints default read-only gate tokens with the canonical `kb_agt_eph_<base64url>` prefix stored strictly inside mutable `bytearray` buffers and zeroized in `finally` via `ctx.destroy()`. `attest_gate_dispatch_attenuation` ([agent/gates/runner.py](file:///home/adamoutler/kanban/agent/gates/runner.py#L302-L305)) resolves `ephemeral_token`, `verdict_nonce`, and `transcript_collector` via defensive `getattr(ctx, ..., None)` lookups so lightweight/mock contexts cannot trigger unhandled `AttributeError`s.
- **Cascaded Transition `hop_depth` Validation (`0..3`) & 3-Hop Credential Chain:** `_assert_valid_transition_hop_depth` ([agent/gates/runner.py](file:///home/adamoutler/kanban/agent/gates/runner.py#L93-L95) and [runner.py](file:///home/adamoutler/kanban/agent/gates/runner.py#L189-L205)) enforces `0 <= hop_depth <= MAX_TRANSITION_HOP_DEPTH` (`3`), rejecting negative, `> 3`, non-int, or boolean values fail-closed with `DelegationAttenuationError("AMEP_I1", ...)` and a signed `COUNTEREXAMPLE` `proof_receipt`. Meanwhile, the 3-hop gate credential chain ([runner.py](file:///home/adamoutler/kanban/agent/gates/runner.py#L345-L393)) keeps `step0` (`workflow_execution`, `depth=0`), `step1` (`connection_scope`, `depth=1`, `allowed_tools=ALLOWED_EPHEMERAL_TOOLS` so `/mcp/docs` `"search"` alias in 4-tool leaf sets passes `AMEP_I4`), and `step2` (`ephemeral_token`, `depth=int(ephemeral_claims.get("depth", 2))`) rooted deterministically so legitimate cascaded child transitions (`hop_depth` `0..3`) succeed cleanly.
- **Fail-Closed Pre-Harness Ordering & Secret Scrubbing:** [agent/gates/worker.py](file:///home/adamoutler/kanban/agent/gates/worker.py#L480-L505) invokes `attest_gate_dispatch_attenuation(...)` **before** `await harness.run(ctx, effective_agent_def)` and preserves both `"DELEGATION_ATTENUATION_VIOLATION"` and `"DELEGATION_CHAIN_REVOKED"` in `_PRESERVED_FAILURE_CODES` ([worker.py](file:///home/adamoutler/kanban/agent/gates/worker.py#L39-L51)). Both `PROVEN` and `COUNTEREXAMPLE` receipts scrub `extra_secrets=(eph_str,)` and `verdict_nonce=verdict_nonce` ([runner.py](file:///home/adamoutler/kanban/agent/gates/runner.py#L438-L501)).
- **Internal HTTP Worker Parity:** [kanban/api/internal/gate_worker.py](file:///home/adamoutler/kanban/kanban/api/internal/gate_worker.py#L463-L535) (`claim_gate_invocations`) hydrates `workspace_id`, `project_id`, `hook_project_id`, `issue_id`, `invoking_principal_id`, `execution_status`, `hop_depth`, `hook_enabled`, `agent_principal_id`, `agent_workspace_id`, and `agent_project_id` on claimed invocation items, ensuring isolated HTTP gate workers validate identical 3-hop `AMEP` claims as in-process runners.
- **Truncation Survival Invariant (`MAX_HARNESS_METADATA_BYTES = 56_000`):** Both [kanban/workflows/transcript_collector.py](file:///home/adamoutler/kanban/kanban/workflows/transcript_collector.py#L22-L42) (`_truncate_harness_metadata`, `_MAX_PROOF_RECEIPT_BYTES = 4096`) and [kanban/workflows/transcripts.py](file:///home/adamoutler/kanban/kanban/workflows/transcripts.py#L189-L205) (`_bound_transcript_payloads`, `max_receipt_bytes = 4096`) explicitly preserve compact `proof_receipt` across metadata truncation so oversized tool/harness metadata cannot strip cryptographic proof provenance from persisted `workflow_gate_transcripts`.

### 2.5 Offline `kanban-agent validate-lemmas` CLI Hardening (`PASS`)
- **Subcommand & Parser Registration:** [agent/cli.py](file:///home/adamoutler/kanban/agent/cli.py#L298-L315) registers `validate-lemmas` in `_build_subcommand_registry()`, and `configure_validate_lemmas_parser` ([validate_lemmas.py](file:///home/adamoutler/kanban/agent/cli_commands/validate_lemmas.py#L184-L228)) exposes `--fixture`, `--lemma-id` (repeatable or comma-separated), `--drt-samples` (`MIN_DRT_SAMPLES=16..MAX_DRT_SAMPLES=2000`, default `64`), `--permutations` (`1..MAX_CLI_PERMUTATIONS=16`, default `2`), `--emit-smt2`, `--verbose-tools`, and `--report` (`text` | `json`), while supporting deterministic cassette `seed` overrides via `LemmaCassetteModel.seed` ([validate_lemmas.py](file:///home/adamoutler/kanban/agent/cli_commands/validate_lemmas.py#L173-L181)).
- **Hermetic Offline Socket Guard:** `_offline_socket_guard` ([validate_lemmas.py](file:///home/adamoutler/kanban/agent/cli_commands/validate_lemmas.py#L88-L102)) monkeypatches `socket.create_connection` for the command lifetime, raising `_OfflineSocketBlockedError` (`SOCKET_DISABLED_VIOLATION`) on any outbound connection attempt (`0` database or network calls; `36.8ms` - `39.3ms` execution latency in [docs/qa/KAN-858/agent-validate-lemmas-output.txt](file:///home/adamoutler/kanban/docs/qa/KAN-858/agent-validate-lemmas-output.txt#L18-L78)).
- **Hostile Argv & Fixture Input Defenses:**
  - `_check_cli_arg_hygiene` ([validate_lemmas.py](file:///home/adamoutler/kanban/agent/cli_commands/validate_lemmas.py#L239-L259)) rejects UTF-16 lone surrogates (`INVALID_UTF8_SURROGATE`), NUL/CR/LF control characters (`INVALID_CLI_ARGUMENT`), and raw bearer/API/PEM secrets in CLI arguments (`CLI_SECRET_IN_ARGV_FORBIDDEN`, `ExitCode.SCHEMA_OR_POLICY_VIOLATION` = `2`).
  - `_read_fixture_secure` ([validate_lemmas.py](file:///home/adamoutler/kanban/agent/cli_commands/validate_lemmas.py#L262-L298)) rejects symlinked paths/ancestors (`_has_symlink_ancestor_or_self`), opens fixtures with `os.O_RDONLY | O_CLOEXEC | O_NOFOLLOW`, verifies `stat.S_ISREG(st.st_mode)`, enforces `<= 262,144` byte cap (`MAX_LEMMA_FIXTURE_BYTES`), caps YAML anchors/aliases (`MAX_YAML_ANCHOR_TOKENS = 16`), scans for raw secrets (`_RAW_SECRET_ARG_RE` and `outbound_secret_scrubber`), and validates strict `LemmaCassetteModel(extra="forbid")` schema keys.
- **Hardened `0600` Atomic SMT-LIB2 Export:** `_atomic_write_smt2_file` and `_export_smt2_directory` ([validate_lemmas.py](file:///home/adamoutler/kanban/agent/cli_commands/validate_lemmas.py#L301-L356)) reject `..` traversal, `_FORBIDDEN_OUTPUT_PARTS` (`{".git", ".env", "secrets"}`), symlinked directories/ancestors, symlinked/non-regular target files, and unsafe lemma IDs (`_SAFE_LEMMA_ID_RE = ^[A-Z0-9_]{3,96}$`), writing `.smt2` transcripts via `tempfile.mkstemp` + `os.fchmod(fd, 0o600)` + `os.fsync` + `tmp_path.replace(target)`.

### 2.6 Automated Test Hygiene, CI Sharding, Branch Coverage & Module Manifests (`PASS`)
- **End-to-End MFA Policy, Cascaded Hop-Depth & CI Shard Verification:**
  - [test_manage_access_policies_lemmas.py](file:///home/adamoutler/kanban/mcp/tests/surfaces/test_manage_access_policies_lemmas.py#L202-L286), [L691-L715](file:///home/adamoutler/kanban/mcp/tests/surfaces/test_manage_access_policies_lemmas.py#L691-L715), and [L783-L818](file:///home/adamoutler/kanban/mcp/tests/surfaces/test_manage_access_policies_lemmas.py#L783-L818) exercise `is_mcp_credential=True` + `CredentialBoundary(surface="admin", ..., has_aal2_provenance=True/False)` end-to-end through `kanban/auth/mfa/policy.py`, plus negative rejections for non-`kb_adm_*` tokens, `token_kind="oauth"`, `subject_token=None`, and `surface=Surface.AGENT`.
  - [test_validate_lemmas.py](file:///home/adamoutler/kanban/agent/tests/cli/test_validate_lemmas.py#L318-L393) verifies cascaded child transitions (`hop_depth` in `0, 1, 2, 3`) with `mcp_allowed_tools=["search_tickets", "read_ticket", "search", "read_doc"]` (`PROVEN`) and invalid `hop_depth` values (`-1, 4, "bad", True`) aborting fail-closed pre-harness with signed `COUNTEREXAMPLE` `proof_receipt`s.
  - [.forgejo/workflows/ci.yml](file:///home/adamoutler/kanban/.forgejo/workflows/ci.yml#L102) excludes DB-backed `mcp/tests/surfaces/test_manage_access_policies_lemmas.py` from DB-less `py-unit-fast` (`KB_TEST_SKIP_PG_CHECK: "1"`) and [.forgejo/workflows/ci.yml](file:///home/adamoutler/kanban/.forgejo/workflows/ci.yml#L253) runs it inside Postgres-backed `py-kanban-api` with branch coverage.
- **Test Execution & Branch Coverage (`>=95%` Floor Met):** [docs/qa/KAN-858/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-858/unit-test-results.txt#L1-L57) records:
  - `16 passed` under `-W error` across `test_manage_access_policies_lemmas.py` (`4` test functions) and `test_validate_lemmas.py` (`12` parametrized/CLI test items).
  - `2 passed` (`100%` of CLI items) under `--disable-socket -W error` for `test_validate_lemmas.py`.
  - Branch coverage (`--cov-branch`): `manage_access_policies.py` = **99%** (`304` stmts, `160` branches), `validate_lemmas.py` = **99%** (`370` stmts, `106` branches), `mcp/errors.py` = **98%** (`91` stmts, `2` branches), aggregate = **99%** (`>= 95.0%` threshold satisfied).
- **Module `AGENTS.md` TCB Grounding Boundary Documentation:** Both [mcp/AGENTS.md](file:///home/adamoutler/kanban/mcp/AGENTS.md#L55-L69) and [agent/AGENTS.md](file:///home/adamoutler/kanban/agent/AGENTS.md#L33-L47) accurately document the new contracts and include the explicit **Formal Security Lemmas & Trusted Computing Base (TCB) Grounding Boundary** section stating what finite-domain decidable model checking proves vs what remains outside the algebraic model (CPython/OS/OpenSSL/libpq TCB, PostgreSQL engine internals, physical side channels, and upstream IdP assertion truthfulness) while staying well under the 24,000-byte `MAX_AGENTS_MD_BYTES` budget.

---

## 3. Issues Found

None. Zero blocking, security, layering, schema, CI sharding, or coverage defects identified.

VERDICT: APPROVED
