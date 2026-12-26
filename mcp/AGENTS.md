# MCP Module Manifest (`kanban-mcp`)

## Responsibility
Three-surface Model Context Protocol server exposing isolated mounts `/mcp/agent`, `/mcp/docs`, and `/mcp/admin` adhering to the Streamable HTTP JSON-RPC 2.0 specification (`MCP-Protocol-Version: 2025-06-18`). Exposes `24` total tools across 3 isolated surfaces: `9` on `/mcp/agent` (`search_tickets`, `read_ticket`, `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`; `update_workpad` is retired from `/mcp/agent` and retained only in `mcp/auth.py`, `kanban.security.lemmas.primitives`, and hidden `mcp/cli/schema_cli.py` shims), `3` on `/mcp/docs` (`search`, `create`, `update`), and `12` on `/mcp/admin` (`ADMIN_TOOL_NAMES`). Enforces a `<= 1,350`-token `tools/list` schema budget (`< 4,800` bytes on `/mcp/agent`). Provides surface registry isolation, streamable JSON-RPC handling, and an authenticated internal HTTP/2 client (`KanbanApiClient`) connecting `mcp-server` to `kanban-api` over mTLS, `internal_hmac`, or `standalone_inprocess` transport. Holds zero direct PostgreSQL credentials, forbids importing `database/`, and interacts exclusively with `kanban-api`.

## Topology & Submodules
- `mcp/app.py`: Starlette application factory `create_mcp_app` mounting the 3 isolated surfaces and wiring registry/protocol handlers.
- `mcp/protocol.py`: Streamable HTTP JSON-RPC 2.0 protocol engine, session lifecycle store (`InMemorySessionStore`), 1 MiB body limiting, DNS rebinding origin checks, and batch rejection.
- `mcp/registry.py`: Surface enum (`AGENT`, `DOCS`, `ADMIN`), `ToolSpec`, and immutable `ToolRegistry` enforcing cross-surface isolation and freeze semantics.
- `mcp/internal_client.py`: Internal authenticated HTTP/2 client (`KanbanApiClient`) supporting `mtls`, `internal_hmac` (`_build_internal_hmac_client`), and `standalone_inprocess` modes, RFC 7807 problem details mapping to typed MCP errors, and 8 MiB response limits.
- `mcp/jwks_cache.py`: `JwksKeyCache` zero-`MASTER_KEK` ES256 P-256 public key cache (`MAX_CACHED_KEYS=16`, `JWKS_TTL_S=300.0`, `REFRESH_COOLDOWN_S=10.0`) used in `internal_hmac` mode.
- `mcp/query_dsl.py`: Bounded O(N) 3-parameter `search_tickets` Query DSL parser (`query`, `limit <= 50`, `cursor`; `MAX_QUERY_LEN=500`, `MAX_TOKENS=32`, `MAX_ARRAY_ITEMS=20`, `MAX_STATE_GROUPS=5`, `MAX_LIMIT=50`, `MAX_CURSOR_LEN=200`).
- `mcp/scoping.py`: Project/workspace scoping enforcement across both `identifiers[]` batch arguments and Query DSL qualifiers (`project:`, `p:`, `parent:`).
- `mcp/errors.py`: Canonical `McpErrorCode` string enum (including `DELEGATION_ATTENUATION_VIOLATION` and `LEMMA_PROOF_FAILED`) and `KbMcpError` with inline YAML serialization.
- `mcp/surfaces/admin/manage_access_policies.py`: Consolidated object ACL (`inspect` with compact `proof_receipt` projection, `grant`, `revoke`) and formal security lemma management (`lemma_status`, `verify_lemmas` requiring `admin:write` + AAL2 `kb_adm_*` provenance, and `inspect_proof_receipts`) preserving the frozen 12-tool `/mcp/admin` catalog.
- `mcp/settings.py`: Pydantic settings loading `mode` (`"mtls"`, `"internal_hmac"`, `"standalone_inprocess"`), mTLS certificates, origin allowlists, and timeouts.

## Depends On
- `kanban` (`kanban-core` package for shared models and in-process ASGI wiring).

## Depended On By
- `agent` (`kanban-agent` package for AI agent tool execution against MCP endpoints).
- External MCP clients (IDE extensions, agent runners, administrative automation).

## Inbound Contracts
- Streamable HTTP JSON-RPC 2.0 requests over POST on `/mcp/agent`, `/mcp/docs`, and `/mcp/admin`.
- Supported JSON-RPC methods: `initialize`, `notifications/initialized`, `ping`, `tools/list`, and `tools/call`.
- DELETE request on `/mcp/{surface}` with `MCP-Session-Id` header terminates active session (HTTP 204).
- Optional `MCP-Protocol-Version: 2025-06-18` header validation.
- Enforced body size limit of 1 MiB per JSON-RPC request.
- Batch requests strictly rejected with HTTP 400.

## Outbound Contracts
- Internal HTTP/2 communication to `kanban-api` over mTLS (or in-process ASGI in `standalone_inprocess` mode).
- Identity forwarding headers: `X-KB-Subject-Token` (caller subject credential) and `X-KB-MCP-Session`.
- RFC 7807 problem details responses mapped to typed `KbMcpError` error codes.
- Response body limit of 8 MiB aborted with `UPSTREAM_ERROR`.

## Architectural Invariants & Security Boundaries
- **Zero Database Imports:** `mcp/` is strictly forbidden from importing `database/` directly, verified by Import Linter contract.
- **Surface Isolation:** Each surface mount has its own distinct `ToolRegistry`. Tools registered on `/mcp/admin` cannot be discovered or executed on `/mcp/agent` or `/mcp/docs`.
- **DNS Rebinding Protection:** Validates incoming `Origin` against `allowed_origins` when configured (HTTP 403 on mismatch).
- **Session Isolation:** MCP sessions are tied to a specific surface; session lookup rejects cross-surface usage.
- **Cascading Key-Derivation & Persisted URI Contracts (`CRYP-01`, `CRYP-03`, `URI-02`):** Internal MCP gateway introspection (`mcp-internal-v1` under `MASTER_KEK`, `CRYP-01`), pseudonymous tool-call rate-limit buckets (`ratelimit/key` under `SESSION_HMAC_KEY`, `CRYP-03`), and Markdown attachment links returned or written through `/mcp/agent` and `/mcp/docs` (`attachment://att_<uuid>`, legacy `attachment://<uuid>`, `/api/v1/attachments/<uuid>`, `URI-02`) must preserve exact compatibility with `kanban/storage_contracts.py`.
- **Protected Pre-Production Instance Boundary (`test kanban` / `inferrence1` / `192.168.1.101` / `k.hackedyour.info`):** The `👍kanban` instance at `k.hackedyour.info` / `192.168.1.101` / `inferrence1` (exposed via `thumbsUpKanban*` MCP mounts) is maintained by the user to track project progression via human interfaces and will become the production `👍kanban` server. Do not treat it as a test bed or modify existing workspaces, projects, tickets, or admin settings unprompted. You may use it for non-destructive validation (e.g., creating an isolated test workspace, project, ticket, list, view, cycle, module, doc, or sticky) or when the user explicitly requests troubleshooting (e.g., catastrophic database problems, login issues, or live issue examples). Day-to-day ticket tracking remains on `https://kanban.hackedyour.info/kanban/` (`kanban` / `thekanban` MCP) until cutover.

## Performance Budgets
- MCP JSON-RPC protocol overhead < 5ms excluding downstream API calls.
- Internal HTTP/2 client connect timeout: 2.0s, read/write timeout: 10.0s, pool timeout: 2.0s.
- In-memory session store LRU eviction cap: 10,000 active sessions; idle TTL: 3600 seconds.
- Zero PostgreSQL connection pool overhead (proxy architecture).

## Failure Modes
- `INVALID_REQUEST`: Malformed JSON or JSON-RPC batch request (HTTP 400).
- `METHOD_NOT_FOUND`: Unrecognized JSON-RPC method (JSON-RPC error -32601).
- `SESSION_EXPIRED`: Missing, unknown, or expired `MCP-Session-Id` header (HTTP 404).
- `NOT_FOUND`: Tool not found on target surface registry (YAML error in tool content).
- `RATE_LIMITED`: Upstream HTTP 429 received from `kanban-api`.
- `UPSTREAM_UNAVAILABLE`: Network failure, connection drop, or upstream 503 from `kanban-api`.
- `UPSTREAM_ERROR`: Non-parseable or unmapped HTTP error or response body exceeding 8 MiB.

## Low-Context Workflow Tools (KAN-537)

- `complete_work` accepts `identifier` as `string | string[]` (max 25, deduped, with `identifiers` normalized via `apply_alias`). `summary` (alias of `summary_markdown`) and `verification_proof` are optional: the server defaults the summary to "Completed via MCP" and always runs its workflow gate. A supplied proof is validated and accepts grades A, A- and A+. Batch calls return `{status: batch, completed, failed, results[]}`; each ticket is isolated so one failure never aborts the rest. Both `complete_work` and `transition_ticket` wait up to `45s` (`_GATE_WAIT_TIMEOUT_MS = 45000`, `_GATE_HTTP_TIMEOUT_S = 52.0`) for async workflow gates.
- `transition_ticket(KEY, "Done")`: when the target is in the completed group the server answers USE_COMPLETE_WORK and the tool re-routes through the same `complete_work` gate. There is no gate bypass.
- `begin_work` picks the started state via `_pick_started_state`: default state, then exact "In Progress", then the first non-idea state (Crazy_Ideas, Ideas are skipped), then lowest sort order.

## Formal Security Lemmas & Trusted Computing Base (TCB) Grounding Boundary

- **What Formal QF_BV Lemmas Prove:** The 32-lemma ROBDD catalog (`kanban/security/lemmas/`), seeded Differential Random Testing (DRT) oracles, PostgreSQL `pg_catalog` RLS equivalence checks, and runtime `LemmaWitness[L]` / `verify_attenuation_chain` guards mechanically prove finite-domain policy implications across bitmask RBAC explicit-deny precedence, quadruple OBO capability intersection, MCP surface/project scope narrowing, AMEP I1..I6 delegation attenuation and revocation liveness, lease fencing monotonicity, and catalog-to-oracle parity.
- **What Formal Lemmas Cannot Prove Alone (TCB Assumptions):** Symbolic QF_BV proofs verify the modeled policy state machine; they cannot by themselves prove the absence of unmodeled host, parser, or dataflow vulnerabilities in the surrounding Trusted Computing Base (such as SSRF/DNS rebinding in HTTP transports, filesystem symlink/path traversal, DOM/HTML/SVG XSS parser differentials, ReDoS in regex scrubbers, kernel/nsjail sandbox escapes, or cryptographic library side channels).
- **Mandatory Implementation Grounding:** Every Tier 0 `[sources]` assumption (`SRC_E1`..`SRC_E8`, `SRC_DB`) must remain independently grounded by concrete runtime enforcement and regression tests (pre-encode UTF-16 surrogate rejection, `nh3` + hidden-DOM sanitization, `AirGapGuard` / IP-literal SSRF checks, `O_NOFOLLOW` descriptor walks, `ScriptDepthGuard`, `nsjail` + Kafel seccomp policies, and `FORCE ROW LEVEL SECURITY` under `kanban_app`). Never treat a `PROVEN` lemma verdict or `kb-lemma-receipt/v1` receipt as a substitute for concrete input validation, transport hardening, or fuzz/integration testing.
