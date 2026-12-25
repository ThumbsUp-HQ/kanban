# Kanban Core Module Manifest (`kanban-core`)

## Responsibility
Core web application, static asset server, and API service layer for the Kanban platform. Implements:
- Single ASGI application factory (`create_app`) mounting canonical `/api/v1` router, legacy `/api` fallback, `/ws`, `/sse`, `/mcp` placeholders, and static SPA.
- Configuration management (`kanban.settings.Settings`) with `KB_` environment prefix and unified cascading storage path resolution (`kanban.storage_contracts`, `STOR-01`..`STOR-08`) under `KB_DATA_DIR=/var/lib/kanban/data/{attachments,git-mirrors,backups,imports,secrets}` accepting singular/plural legacy aliases (`KANBAN_ATTACHMENT_DIR`, `KANBAN_ATTACHMENTS_DIR`, `KB_ATTACHMENT_DIR`, `KANBAN_REPO_MIRROR_DIR`, `KANBAN_GIT_MIRRORS_DIR`, `KB_BACKUP_DIR`, `KANBAN_IMPORTS_DIR`, `KANBAN_KEYRING_FILE`, `KB_KEYRING_PATH`) with zero `/tmp` production defaults.
- Startup ephemeral storage detector (`kanban.ops.storage_audit.audit_storage_persistence`, `run_startup_storage_audit`) auditing stateful storage contracts against `/tmp`, `tmpfs`, `overlay`, and anonymous Docker volumes during `lifespan` startup (`EPHEMERAL_STORAGE_WARNING [<CONTRACT_ID>]`) and surfacing `ephemeral_storage_warnings` exclusively to `SERVER_ADMIN` principals on `GET /api/v1/system/status`.
- Persisted URI & cryptographic derivation contracts (`URI-01`..`URI-04`, `CRYP-01`..`CRYP-04` in `kanban.storage_contracts`): canonical `attachment://att_<uuid>` emission (with backward-compatible resolution of legacy `attachment://<uuid>` and `/api/v1/attachments/<uuid>`), content-addressed `sha256/aa/bb/<64hex>` blobs, `?v=<sha12>` entity icon/avatar routes, stable WebAuthn `rp_id`, and frozen HKDF-SHA256 `purpose` + AES-256-GCM `AAD` KAT vectors across `MASTER_KEK`, `KB_AUTH_PEPPER`, and `SESSION_HMAC_KEY`.
- Static SPA and UI design system: follows the canonical 4-tier surface hierarchy, typography tokens, `<Callout>` / `<ExampleSnippet>` primitives, and strict CSP zero-inline-style rules documented in [`docs/DESIGN_LANGUAGE.md`](../docs/DESIGN_LANGUAGE.md).
- Hardened static file delivery (`kanban.web_static.PrecompressedSPAStaticApp`) with Brotli/Gzip content negotiation, SPA fallback, 50 MiB file limits, 64 KiB streaming, path traversal prevention, and strong ETags.
- Security headers middleware (`kanban.security.headers.SecurityHeadersMiddleware`) enforcing Section 5.4 Content-Security-Policy, anti-framing, nosniff, permissions policy, and standalone cleartext host protection.
- Outbound secret scrubber (`kanban.security.scrubber`) preventing sensitive credential egress.
- Pure ASGI Request-ID middleware (`kanban.api.request_id.RequestIdMiddleware`) validating inbound `^[A-Za-z0-9-]{8,64}$` identifiers or generating 32-hex UUIDv4 tokens, with logging filter injection.
- Canonical RFC 7807 problem details model (`kanban.api.problems.Problem`, `ProblemException`, `not_found`, and non-leaking exception handlers for 422, Starlette HTTP, and 500 errors).
- Cryptographic key material provider (`kanban.security.keys.KeyMaterial`, `load_key_material`, `derive_subkey`) enforcing mode 0600 keyring files, symlink rejection, 32-byte key boundaries, and purpose-separated HKDF-SHA256 derivations.
- Principal identity and RLS session dependencies (`kanban.api.deps.PrincipalContext`, `PrincipalResolver`, `DenyAllResolver`, `get_principal`, `get_rls_session`) rejecting client-supplied headers and binding context inside transactions.
- Timing equalization engine (`kanban.api.timing.TimingFloor`, `timing_floor`, `load_or_404`) enforcing a 25.0ms timing floor and indistinguishable 404 responses for non-existent and RLS-hidden objects.
- Multi-Card Auth Studio envelope encryption (`kanban.security.envelope`) using AES-256-GCM, per-card DEK wrapping, and AAD context binding.
- Multi-Card Auth repository and schemas (`kanban.auth.cards`) interacting with `kb_auth` database boundary.
- Permission evaluator, OBO intersection and anti-enumeration access manifest (`kanban.security.permissions`, `kanban.security.access_manifest`, `GET /api/v1/objects/{id}/access`, `GET /api/v1/attachments/{id}/access`): unified single/batch `hydrate_access_manifest_batch` + `assemble_access_manifest_for_object` enforcing `VIEW`-bit concrete reader conservation (`len(users) + len(agents) + redacted_count == actual_active_era_viewers`), `PrincipalRoleLabel` + multi-role precedence union, group `DENY` subtraction (omitting groups lacking `VIEW`), merged direct+inherited `deny_overrides`, active cross-workspace redaction accounting, and `build_attachment_access_manifest` (intersecting `page` attachments with parent `Doc` and returning `"Private Draft"` without `SHARE`/`ADMIN` for unbound drafts).
- Attachment owner confinement, reference guard & authorized re-parenting (`kanban.attachments.reference_guard`, `kanban.attachments.service`, `kanban.attachments.storage`, `kanban.services.destructive_lifecycle`, `kanban.services.public_share_service`): write-time `Refs(new) - Refs(old)` guard failing closed with uniform `422 ATTACHMENT_NOT_ACCESSIBLE` and auto-binding caller drafts; `SAVEPOINT` `ERA`-checked `reparent_attachment` (`409 ATTACHMENT_REPARENT_WIDENS_ACCESS` without `SHARE`/`ADMIN` approval, `ATTACHMENT_REPARENTED` activity record) wired into `promote_sticky_to_doc`; post-commit ref-counted CAS blob unlink queue in `permanent_purge`; and public-share owner confinement with `public-share:<project_id>` `VIEW` clamping and deactivation at zero active shares.
- Compositional QF_BV lemma-based security engine, PostgreSQL `pgrls` equivalence prover, and zero-DB credential boundary primitives (`kanban.security.lemmas`, `kanban.security.lemmas.rls_prover`, `kanban.security.rls_bridge`, `kanban.security.boundary`, `kanban-ctl db audit-rls`): zero-dependency pure-Python 4-tier `LemmaDAG` (`[sources] -> [reuse] -> [invariant] -> [theorem]`), component-local interleaved-bit ROBDD prover (`FiniteDomainProver` with `MAX_BDD_NODES_PER_LEMMA = 16_384`, mandatory non-vacuity `SAT(Assumptions)` check, 8-permutation `node_count_cv <= 0.15` stability gate, and mutation-kill canaries), `(set-logic QF_BV)` SMT-LIB v2.6 exporter cross-verified against dev-only `z3-solver` in CI, deterministic seeded Differential Random Testing (`run_drt_suite`), 4-verdict PostgreSQL RLS catalog & `SAVEPOINT` SQL-vs-Python capability equivalence prover (`verify_rls_catalog_equivalence` emitting `kb-pgrls-audit/v1` via `kanban.security.rls_bridge` so `kanban.security.lemmas` retains zero `database` imports), and unified fail-closed `CredentialBoundary` shared across `kanban` and `mcp` within a `<120ms` full-catalog proof budget.
- GDP proof-carrying witness capabilities, FastAPI witness guards, and AMEP `I1..I6` delegation attenuation (`kanban.security.lemmas.witness`, `kanban.security.lemmas.attenuation`, `kanban.security.lemmas.guards`, `kanban.api.problems`): PEP 695 sealed `LemmaWitness[L]` with BLAKE2b process-keyed `_seal`, non-widening `combine_witnesses` (ambient mask intersection when either witness has `object_id=None`, concrete union only on matching non-`None` `object_id`), `rls_tx_epoch` TOCTOU verification, zero-DB `DelegationStep` / `verify_attenuation_chain` wired into `ephemeral_mcp_tokens` and `mcp_keys` with RFC 7807/9457 codes `DELEGATION_ATTENUATION_VIOLATION` (403) and `DELEGATION_CHAIN_REVOKED` (401), and FastAPI guards (`require_admin_aal2_witness`, `require_admin_aal2_tx_witness`, `require_capability_witness` with 25.0ms S3.4 404-before-403 and coherent `request.state.witness_request_id` / `X-KB-Scope-Workspace` resolution; `guards.py` is intentionally excluded from `kanban.security.lemmas.__init__` to preserve `mcp -/-> database`).
- Shared activity helper (`kanban.services.activity`): `record_activity` (16384 byte payload cap, hash-chained `append_activity`, SAVEPOINT-scoped fail-closed listeners), `ActivityEventType` + `EVENT_CATEGORY`, `emit_ephemeral_event`. Payloads carry `sha256` digests, never Markdown bodies.
- Project API (`kanban.api.v1.projects`, `kanban.services.projects`, `kanban.api.v1.schemas.projects`): create/list/get/patch projects and `PUT .../module-defaults`, all under the RLS request transaction with jitter-equalized 404s.
- Custom field definitions and execution configuration (`kanban.custom_fields`, `kanban.api.v1.custom_fields`, `kanban.api.v1.schemas.custom_fields`): admin-only definition gate across RBAC, API, and Postgres `WITH CHECK` RLS; 7-format output schema (`text`, `number`, `badge`, `markdown_snippet`, `url`, `json_table`, `severity_pill`), zero raw HTML, deterministic `manifest_sha256`, and partitioned `user_access_hash` cache isolation.
- Custom field cryptographic escalation approvals (`kanban.custom_fields.approvals`, `kanban.api.v1.custom_field_approvals`): S13.2 Scope x Principal matrix enforcement, AAL2 freshness gate (<= 900s), dual-control `SERVER_ADMIN` distinct approvals, HKDF-derived HMAC-SHA256 signatures, single-byte tamper auto-revocation trigger, and fail-closed `assert_execution_authorized` gate.
- Typed object links API and canonical URL helper (`kanban.api.v1.links`, `kanban.services.links`, `kanban.api.v1.schemas.links`, `kanban.services.object_ref`): create/list/delete typed links between registered objects with restricted-target masking and server-authoritative canonical URLs.
- Sticky to Doc AI promotion preview and confirm contracts (`kanban.api.v1.sticky_promo_ai`, `kanban.services.stickies`, `kanban.api.v1.schemas.stickies`): `POST /api/v1/stickies/{id}/promote-preview` returns zero-write AI structured proposal, canonical markdown, original sha256, and access manifest preview; `POST /api/v1/stickies/{id}/promote-to-doc` supports optional `structured_body_markdown` and `expected_sticky_sha256` TOCTOU protection (`409 STICKY_MODIFIED_SINCE_PREVIEW`), copying direct ACL entries verbatim to the new Doc and Pages.
- Tier B nsjail sandbox runner (`kanban.sandbox.nsjail_runner.TierBNsjailRunner`, `NsjailCommandBuilder`, `SubprocessLauncher`) enforcing cgroup v2 RAM limits (<= 128 MiB), execution timeouts (<= 3,000ms), isolated netns (`--disable_clone_newnet=false`), seccomp-BPF profile (`deploy/seccomp/sandbox-profile.json`), stdout capped at 64 KiB, and zero raw token exposure inside sandbox.
- Out-of-sandbox Unix-socket token-injecting egress proxy (`kanban.sandbox.egress_proxy.TokenInjectingEgressProxy`, `EgressProxyPolicy`) over 0600 stream socket in 0700 runtime directory, enforcing TTL <= 15s, <= 10 GET requests, allowlisted `/api/v1/...` routes, header scrubbing, and mutable bytearray zeroing in finally.
- Script recursion depth guard middleware (`kanban.api.middleware.script_depth.ScriptDepthGuardMiddleware`) rejecting `X-Kanban-Script-Depth` >= 1 on custom field execution, transitions, and MCP endpoints with HTTP 409 `SCRIPT_RECURSION_BLOCKED`.
- Startup Linux user namespace isolation probe (`kanban.sandbox.probe.probe_nsjail_userns`, `SandboxProbeResult`, `SandboxUnavailableError`) verifying nsjail binary UID 0 ownership, non-writable permissions, and dry self-test, failing closed with `SANDBOX_UNAVAILABLE_IN_STANDALONE`.
- Standardized semantic emoji logging system (`kanban.logging`): prefixes all application, MCP, agent, database, and standalone log lines with semantic status icons (`👍` for DEBUG/INFO, `⛔` for WARNING policy blocks and rate limits, `❌` for ERROR/CRITICAL exceptions), authenticated user/agent attribution (`[user=<principal_id>@agent:<agent_id>]`), request ID correlation (`[req=<request_id>]`), causal exception chain summaries (`summarize_exception_chain`), per-exception/traceback diagnostic lines in `DEBUG` mode (`↳ exception ...` / `↳ cause[N] ...`), CRLF/ANSI control sanitization, UTF-16 surrogate escaping, and credential scrubbing (`Bearer`, `kb_pat_*`, `kb_runner_*`, `kb_setup_*`, `__Host-kb_session`, database DSN passwords, PEM private keys, and key-value secrets).
- Test harness: `kanban.tests.contract.ContractRecorder` (`KB_CONTRACT_OUT`, `KB_TICKET_ID`, credential header redaction) and `kanban/tests/api/conftest.py` fixtures `api_env`, `as_principal`, `make_user`, `make_project`, `make_module`, `contract_recorder`.

## Depends On
- `database` (`kanban-database` package for PostgreSQL data layer, ORM models, and `RLSSessionFactory`).

## Depended On By
- `mcp` (`kanban-mcp` gateway via internal HTTP API endpoints).
- Root deployment harnesses (Docker standalone and runtime-slim images).

## Inbound Contracts
- ASGI 3.0 protocol interface via Uvicorn.
- HTTP/1.1, HTTP/2, WebSocket, and SSE connections from clients and reverse proxy (Caddy).
- Standalone cleartext HTTP requests are permitted by default (`KB_BLOCK_CLEARTEXT_HTTP=false`) and restricted to loopback hosts (`localhost`, `127.0.0.1`, `[::1]`) or `KB_STANDALONE_CLEARTEXT_HOSTS` when `KB_BLOCK_CLEARTEXT_HTTP=true` is enabled.
- Authenticated requests must resolve identity via server-side `PrincipalResolver`; client headers (`X-Principal-Id`, `X-Workspace-Id`) are strictly ignored.
- **Protected Pre-Production Instance Boundary (`test kanban` / `inferrence1` / `192.168.1.101` / `k.hackedyour.info`):** The live `👍kanban` instance hosted at `k.hackedyour.info` / `192.168.1.101` on `inferrence1` is used by the user via human interfaces to track progression and will eventually become the production `👍kanban` instance. It MUST NOT be treated as a test bed or subjected to destructive modifications, config/auth mutations, or automated test teardowns. Only non-destructive validation (e.g., creating an isolated test workspace, project, ticket, list, view, cycle, module, doc, or sticky) or actions explicitly requested by the user (e.g., catastrophic database problems, login troubleshooting, or issue examples) are permitted against it. All automated and destructive tests must target local hermetic ASGI/Playwright/PostgreSQL fixtures.

## Outbound Contracts
- Hardened HTTP response headers on 100% of responses, including error responses and static files.
- Byte-identical Section 5.4 Content-Security-Policy on every response.
- `X-Request-ID` response header echoed on 100% of HTTP responses.
- RFC 7807 Problem Details JSON format (`application/problem+json`, `urn:kanban:problem:<code>`) for error responses.
- Database access executed under `kanban_app` role with `SET LOCAL` principal session variables.

## Performance Budgets
- Static asset delivery latency <= 5ms for pre-compressed Brotli and Gzip assets.
- Scrubber execution latency <= 1.0ms median on 2,000-char text windows.
- Standard REST API read endpoint latency < 50ms (p95).
- `LemmaWitness.assert_bound` verification overhead < 50us median in-process.
- Timing floor on object retrieval endpoints = 25.0ms (statistical jitter delta <= 5.0ms).
- Realtime WebSocket and SSE broadcast latency < 25ms from trigger event.

## Failure Modes
- Standalone cleartext HTTP on external host returns HTTP 403 `CLEARTEXT_HTTP_BLOCKED` problem JSON.
- Missing Host header in standalone mode returns HTTP 400 Bad Request.
- Static file traversal attempts or symlink escapes return HTTP 404 Not Found.
- Static files exceeding 50 MiB return HTTP 404 Not Found.
- Missing or unverified credentials return HTTP 401 `AUTHENTICATION_REQUIRED`.
- Non-existent objects and RLS-hidden objects return identical HTTP 404 `NOT_FOUND` problem documents.
- Validation failures return HTTP 422 `VALIDATION_FAILED` with stripped user input.
- Missing or permissive keyring files fail closed at startup with `KeyMaterialError`.
- Unhandled server exceptions return HTTP 500 `INTERNAL_ERROR` with server-side correlation logging and zero trace leakage.
- WebSocket access to `/ws` returns policy violation closure code 1008.
- Placeholder routes `/sse` and `/mcp/*` return HTTP 501 Not Implemented problem JSON.
- Tier B sandbox execution without functional Linux user namespaces fails closed with HTTP 503 `SANDBOX_UNAVAILABLE_IN_STANDALONE`.
- Script recursion depth header violations return HTTP 409 `SCRIPT_RECURSION_BLOCKED`.
- Sandbox execution exceeding 3,000ms returns `SCRIPT_TIMEOUT` with process group SIGKILL.
- Sandbox stdout exceeding 64 KiB fails closed with `SCRIPT_OUTPUT_TOO_LARGE`.
- Egress proxy method outside GET returns HTTP 405 `PROXY_METHOD_NOT_ALLOWED`.
- Egress proxy unlisted route or traversal returns HTTP 403 `PROXY_ROUTE_NOT_ALLOWLISTED`.
- Egress proxy request budget exceeding 10 returns HTTP 429 `PROXY_MAX_REQUESTS_EXCEEDED`.
- Egress proxy token expiration returns HTTP 401 `PROXY_TOKEN_EXPIRED`.
