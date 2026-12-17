# UX & Client/Operator Surface Specialist Gate Audit - KAN-854

- **Ticket:** `KAN-854` (`[KB-LEMMA-SEC-01] Implement 4-Tier QF_BV ROBDD Lemma DAG Prover, SMT-LIB2 Exporter, Seeded DRT & Zero-DB CredentialBoundary Unification`)
- **Specialist Auditor:** `ux-architect` (Technical UX & Admin Studio Architect)
- **Mandatory Gate Scope:** `AGENTS.md` Mandatory Gate #2 (UI/UX & Operator Surface review covering unified REST/MCP `CredentialBoundary` error contracts, client compatibility, S3.4 anti-enumeration, and operator legibility of serialized proof/DRT payloads for downstream `KAN-859` Admin Diagnostics Studio consumption)
- **Browser Visual Proof / Playwright Screenshots:** `N/A - Non-UI Backend Engine Ticket` (`KAN-854` modifies zero files under `kanban/web/`; multi-viewport Playwright screenshots are scoped to the downstream Admin Studio UI ticket `KAN-859`).

---

## 1. Zero UI Regressions & RFC 9457 / MCP Error Ergonomics Audit (S3.4)

### 1.1 Interactive Web UI Session Preservation
- **Zero Impact on Cookie-Authenticated Browser Sessions:** In `kanban/security/lemmas/primitives.py:273-298` (`compute_effective_capabilities`), callers without an attached `credential_boundary` (interactive browser sessions) take the fast identity path (`lines 286-290`), preserving existing RBAC capability sets and UI controls without behavioral drift.
- **Drop-In Import Compatibility:** `kanban/security/boundary.py:12-14` cleanly re-exports `CredentialBoundary` and `EmptyCapabilitySet` from `kanban.security.lemmas.primitives`, and `EmptyCapabilitySet` (`primitives.py:337-355`) preserves equality with `frozenset()`, `0`, and `Capability.NONE`.

### 1.2 RFC 9457 `ProblemException` Codes, Frontend Catalog Alignment, & Zero Existence Leaks
Audited `CredentialBoundary.validate_request` (`kanban/security/lemmas/primitives.py:597-646`) against `kanban/api/problems.py:27-120`, `kanban/web/src/api/problem.ts:27-126`, and `kanban/web/src/components/help/errorHelpCatalog.ts:16-333`:

1. **`CIDR_NOT_ALLOWED` (`primitives.py:601-611`, HTTP `403`):**
   - `allows_ip` (`primitives.py:563-580`) fails closed (`False`) on `None`, empty/whitespace strings, and malformed IP literals whenever `allowed_cidrs` is non-empty (`LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP`).
   - `detail` (`"Client IP '<client_ip>' is outside allowed CIDRs."`) echoes only the caller's resolved IP and intentionally omits the configured `allowed_cidrs` ranges so untrusted network callers cannot enumerate permitted CIDR blocks.
2. **`CREDENTIAL_SCOPE_VIOLATION` (`primitives.py:613-619`, HTTP `403`):**
   - Evaluated strictly in-memory against `self.workspace_allowlist` / `self.scope_tier` (`allows_workspace`, `primitives.py:526-535`) prior to any database lookup. Callers probing an out-of-scope UUID receive an identical `403` regardless of whether that workspace exists in PostgreSQL (strict S3.4 anti-enumeration).
   - Maps cleanly in the frontend `ErrorHelpHint` resolver via `PATTERN_RULES` (`/scope.*violation|insufficient.*scope|scope.*tier/i` -> `INSUFFICIENT_SCOPE` guidance in `kanban/web/src/components/help/errorHelpCatalog.ts:291`).
3. **`AAL2_REQUIRED` (`primitives.py:624-633`, HTTP `403`):**
   - Blocks non-`admin` surface credentials (`agent` or `docs`) from invoking `/api/v1/admin*` with `detail="Credential with surface '<surface>' cannot invoke administrative endpoints."`.
   - Matches `PROBLEM_HELP_CATALOG["AAL2_REQUIRED"]` (`kanban/api/problems.py:38-44`) and `ERROR_HELP_CATALOG["AAL2_REQUIRED"]` (`errorHelpCatalog.ts:27-36`) without leaking administrative endpoint internals or principal records.
4. **`INSUFFICIENT_SCOPE` (`primitives.py:635-645`, HTTP `403`):**
   - Confines `surface == "docs"` mutations (`POST`, `PUT`, `PATCH`, `DELETE`) strictly to `("/api/v1/docs", "/api/v1/pages", "/api/v1/stickies")`.
   - Direct catalog match in `PROBLEM_HELP_CATALOG["INSUFFICIENT_SCOPE"]` (`problems.py:60-62`) and `ERROR_HELP_CATALOG["INSUFFICIENT_SCOPE"]` (`errorHelpCatalog.ts:64-72`), failing closed before resource resolution.

### 1.3 MCP Scoping `KbMcpError` Actionability & Anti-Enumeration (`mcp/scoping.py`)
Audited `mcp/scoping.py:87-733` and `mcp/errors.py:17-120`:

- **`KEY_SCOPE_VIOLATION` (`mcp/scoping.py:165-170`, `200-231`, `255-260`, `322-336`, `363-368`, `393-398`, `687-692`, `714-719`):**
  - All `extra={"allowed_workspaces": ...}` and `extra={"allowed_projects": ...}` disclosures are derived strictly from the caller's own credential boundary (`boundary.workspace_allowlist`, `boundary.project_allowlist`, `boundary.project_key_allowlist`), never from database queries against target slugs or keys. Foreign tenant existence cannot be inferred.
  - Multi-project keys connecting to global `/mcp/{surface}` are rejected fail-closed (`mcp/scoping.py:249-260`) with an explicit operator/agent remediation `hint`: `"Connect using /mcp/<surface>/w/<workspace>/p/<project> for an allowed project."`.
  - Direct catalog match in `ERROR_HELP_CATALOG["KEY_SCOPE_VIOLATION"]` (`errorHelpCatalog.ts:83-91`).
- **`INSUFFICIENT_SCOPE` vs `EPHEMERAL_TOOL_FORBIDDEN` (`mcp/scoping.py:591-656`):**
  - Ephemeral workflow/script tokens receive dedicated `EPHEMERAL_TOOL_FORBIDDEN` with explicit read-only tool guidance (`lines 605-626`).
  - Capability-masked credentials receive `INSUFFICIENT_SCOPE` with structured `extra` (`reason: "INSUFFICIENT_CAPABILITY"`, human-readable `required_capability` name such as `"TRANSITION"`, `required_bit`, `capability_mask`) and actionable `hint` (`lines 645-655`).
- **`CONNECTION_SCOPE_VIOLATION` (`mcp/scoping.py:465-485`):**
  - Reports `pinned_scope` and `attempted_target` with exact reconnection `hint` across scalar fields, batch `identifiers`, `links`, and nested `children` (`lines 510-589`).

---

## 2. Operator Ergonomics & Human-Legibility of Proof / DRT Payloads for `KAN-859`

Audited all JSON serialization boundaries in `kanban/security/lemmas/types.py`, `prover.py`, `dag.py`, `drt.py`, `catalog.py`, and `smt2.py` for direct consumption by the downstream Admin Diagnostics Studio (`KAN-859`):

1. **Human-Readable Counterexample & Non-Vacuity Decoding (`prover.py:539-570`, `types.py:100-116`, `214-237`):**
   - `_decode_assignment` translates raw ROBDD bit-level valuations back into domain-meaningful types before building `CounterexampleModel`:
     - `BoolVar` -> native `bool` (`true` / `false`).
     - `EnumVar` -> canonical string label from `var.choices` (e.g., `"docs"`, `"SERVER"`, `"PROJECT_ADMIN_SP"`), clamped by `domain_constraints_for_vars` so out-of-range bit patterns cannot occur.
     - `EntityVar` -> zero-secret canonical principal/tenant atoms (`"e0"`, `"e1"`, `"e2"`), making Separation-of-Duty (`requester='e0'`, `approver_1='e0'`) and cross-tenant (`key_ws='e0'`, `req_ws='e1'`) refutations immediately understandable without exposing live UUIDs.
     - `FinSetVar` -> ordered element index tuples converted to JSON arrays (`[0, 2]`) in `CounterexampleModel.to_dict()` (`types.py:110`) and `LemmaProofResult.to_dict()` (`types.py:219`) rather than opaque integer masks.
     - `BitVecVar` -> unsigned `int` values matching capability masks (`0..255`), AAL levels (`1`, `2`), and replay window seconds (`0..300`).
   - `assignments` keys are deterministically sorted, and `decoded_summary` (`prover.py:567-570`) provides a clean, single-line comma-separated `key=value` summary ready for Tier 2 `--surface-well` `<ExampleSnippet copyable />` rendering.
2. **Pre-Rounded Complexity & Stability Telemetry (`types.py:76-98`, `dag.py:84-105`):**
   - `ComplexityMetrics.to_dict()` rounds `mean_bdd_nodes` (3 decimals), `node_count_cv` (4 decimals), and `solve_time_ms` (4 decimals), and exposes `stable: bool`, `max_bdd_nodes`, and `permutations_checked`.
   - `CatalogProofReport.to_dict()` (`dag.py:95-105`) emits versioned schema `"kb-lemma-report/v1"`, `"catalog_merkle_root"`, `"reflected_constants_sha256"`, `"all_proven"`, `"total_duration_ms"` (rounded to 3 decimals), and complete `"summary_counts"` initialized across every `ProofVerdict` key plus `"total"` (`dag.py:346-350`).
3. **Actionable `stale_reasons` Lineage Diagnostics (`dag.py:292-339`):**
   - Emits concise, plain-ASCII operator diagnostics with 12-char SHA-256 prefixes matching `GateTranscriptModal` conventions:
     - `"Spec hash drifted on <lid>: expected <12hex>, got <12hex>"`
     - `"Upstream <dep_id> spec_sha256 drifted from pinned <12hex> to <12hex>"`
     - `"Upstream <dep_id> not PROVEN (verdict=<verdict>)"`
4. **Delta-Shrunk DRT Counterexamples (`drt.py:66-135`, `137-171`, `550-568`):**
   - `shrink_drt_vector` minimizes failing PRNG coordinate tuples toward `0`, `val // 2`, cleared single bits, and `val - 1` before computing `shrunk_assignments`.
   - `DrtMismatch.to_dict()` (`drt.py:75-86`) serializes sorted, tuple-normalized `shrunk_assignments` alongside `original_vector` and `shrunk_vector`, ensuring operators inspect minimal single-bit/minimal-entity witnesses rather than noisy random bitmasks.
5. **Non-Blocking Handoff Note for `KAN-859` REST Endpoint Assembly:**
   - `LemmaProofResult.to_dict()` (`types.py:214-237`) carries proof execution telemetry, while static human copy (`title`, `description`, `depends_on`, `entrypoints`, `assets`) resides on `LemmaSpec` in `LemmaDAG` (`types.py:162-179`, `catalog.py:68-150`) and SMT-LIB2 scripts come from `export_lemma_smt2` (`smt2.py:107-135`). In `KAN-859`, the Admin Diagnostics API serializer should join `LemmaSpec` fields onto each `LemmaProofResult.to_dict()` entry so the frontend receives titles, descriptions, and DAG edges in one response.
6. **ASCII Punctuation Hygiene:**
   - Verified zero Unicode em-dashes or en-dashes across all error messages, hints, `stale_reasons`, `decoded_summary` formatters, and `LemmaSpec` titles/descriptions.

---

## VERDICT: APPROVED

- **UI Regression Risk:** None (`N/A - Non-UI Backend Engine Ticket`; interactive session capabilities and drop-in `kanban.security.boundary` exports are preserved).
- **Error Contract & S3.4 Anti-Enumeration:** Approved (`kanban/security/lemmas/primitives.py:526-646`, `mcp/scoping.py:147-232`, `mcp/scoping.py:591-733`).
- **Downstream `KAN-859` Operator Payload Ergonomics:** Approved (`kanban/security/lemmas/types.py:76-116`, `kanban/security/lemmas/types.py:198-237`, `kanban/security/lemmas/prover.py:539-570`, `kanban/security/lemmas/dag.py:84-105`, `kanban/security/lemmas/dag.py:292-339`, `kanban/security/lemmas/drt.py:66-135`).
