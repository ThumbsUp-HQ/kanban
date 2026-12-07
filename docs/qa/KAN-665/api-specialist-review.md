# API Specialist Review - KAN-665 (`[SEC-AGENT-003][CRITICAL]`)

- **Ticket:** `KAN-665` - Sparkle FIM Cross-Project Authorization Bypass, Dropped Scoped Credential Boundaries, Fail-Open Session Guard, and Legacy CSRF Fallback
- **Commit Reviewed:** `83992b89` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `83992b89` closes all five security defects identified in `SEC-AGENT-003` across `POST /api/v1/sparkle/complete` and its pgvector RAG retrieval engine (`agent/sparkle/router.py` and `agent/sparkle/retrieval.py`) while preserving full SSE wire compatibility, `FixtureLLMProvider` offline tests, and `kanban-agent` CLI behavior:

1. **Cross-Project Authorization Bypass Closed:** `verify_sparkle_access` now resolves `req.object_id`'s owning project (including `pages JOIN docs`), verifies `object_proj_id == target_proj_id` when both are supplied, and enforces **both** `EDIT` (bit 4) on `req.object_id` and `VIEW` (bit 1) on `target_proj_id` under `timing_floor()`.
2. **Canonical RLS & Scoped Credential Boundaries Enforced:** Both `router.py` and `retrieval.py` build full `RLSContext` instances via `_to_rls_context` (preserving `user_access_hash`, `agent_principal_id`, `ephemeral_project_id`, `read_only`, `scoped_project_id`, and `credential_boundary`), bind them via canonical `bind_rls_context`, and enforce `app_has_object_capability(...)` in SQL.
3. **Fail-Closed Session Guard:** `verify_sparkle_access` rejects `session_factory is None` with `503 SERVICE_UNAVAILABLE` instead of returning `req.project_id` unverified.
4. **Legacy CSRF Fallback Removed:** `verify_csrf` drops the cookie-tossable `kb_csrf` fallback and validates strictly against `__Host-kb_csrf` (or typed `request.state.csrf_token`) using `hmac.compare_digest`.
5. **Streaming 16 KiB Body Cap:** `_read_bounded_body` enforces both `Content-Length` pre-checks and streaming chunk accumulation capped at 16,384 bytes (`413 PAYLOAD_TOO_LARGE`) without unbounded memory buffering.

---

## Detailed Technical Audit

### 1. Cross-Project Ownership & Dual Capability Enforcement (`agent/sparkle/router.py:L211-L307`)

- **Object-to-Project Ownership (`L251-L264`):** Whenever `req.object_id is not None`, `verify_sparkle_access` queries the object's owning `project_id` across `issues`, `docs`, `stickies`, and `pages` (`JOIN docs d ON d.id = p.doc_id`, fixing the prior broken `pages.project_id` query). If `target_proj_id is not None and object_proj_id != target_proj_id` (`L261-L262`), it fails closed with timing-equalized `404` (`not_found()`). If `target_proj_id is None`, it derives `target_proj_id = object_proj_id` (`L263-L264`).
- **Missing Target Rejection (`L266-L267`):** Requests supplying neither `object_id` nor a resolvable `project_id` fail closed with `404`.
- **Dual Capability Checks (`L279-L305`):** Replaced the mutually exclusive `if ... elif ...` with two independent guards:
  - `if req.object_id is not None:` (`L279-L291`) verifies `EDIT` (`(era.allow_mask & 4) = 4 AND (era.deny_mask & 4) = 0`) AND `app_has_object_capability(:obj_id, 4)`.
  - `if target_proj_id is not None:` (`L293-L305`) verifies `VIEW` (`(era.allow_mask & 1) = 1 AND (era.deny_mask & 1) = 0`) AND `app_has_object_capability(:proj_id, 1)`.
- **Enumeration Defense:** All authorization denials execute within `async with timing_floor():` (`L178`) and emit uniform `404` responses.

### 2. Canonical RLS Binding & Scoped Credential Boundaries (`agent/sparkle/router.py`, `agent/sparkle/retrieval.py`)

- **Unified `RLSContext` Normalization:**
  - `agent/sparkle/router.py:_to_rls_context` (`L55-L81`) and `agent/sparkle/retrieval.py:_to_rls_context` (`L47-L93`) preserve `user_access_hash` (deriving canonical SHA-256 fallback if absent), `agent_principal_id`, `ephemeral_project_id`, `read_only`, `credential_projects` (mapping `scoped_project_id` when `credential_boundary` is `None`), and `credential_boundary`.
  - `_mint_completion_nonce` (`agent/sparkle/router.py:L323-L336`) now uses `_to_rls_context(principal)` (`L332`), ensuring nonce persistence never drops scoped credential or OBO context.
- **Pre-Query Boundary Checks:**
  - `verify_sparkle_access` checks `credential_workspaces`, `credential_capability_mask <= 0` (`L179-L188`), `ephemeral_project_id` (`L269-L272`), and `credential_projects` (`L274-L277`), rejecting out-of-scope targets with timing-equalized `404`.
  - `retrieve_context` checks `_is_context_scope_allowed(rls_ctx, project_id)` (`agent/sparkle/retrieval.py:L118-L129, L162-L164`), enforcing `ephemeral_project_id`, `credential_workspaces`, `credential_projects`, and `VIEW` bit (`& 1`) on `credential_capability_mask`, returning `([], "skipped")` immediately on out-of-scope calls.
- **Canonical DB GUC Binding & SQL Capability Filter:**
  - `_bind_sparkle_rls_context` (`router.py:L84-L98`) and `retrieve_context` (`retrieval.py:L190-L196`) invoke `bind_rls_context(session, rls_ctx)` for SQLAlchemy sessions (with `_build_rls_bind_stmt_and_params(rls_ctx)` fallback for mock sessions lacking `in_transaction`), ensuring `app.agent_principal_id`, `app.ephemeral_project_id`, `app.read_only`, `app.user_access_hash`, and `app.credential_*` are bound consistently.
  - `retrieve_context` (`retrieval.py:L185-L187, L209-L216`) retains `SET LOCAL ROLE app_rls_reader`, `SET LOCAL TRANSACTION READ ONLY`, and `SET LOCAL statement_timeout = '18ms'`, and adds `AND app_has_object_capability(object_id, 1)` directly to the `object_embeddings` KNN query.

### 3. Fail-Closed Session Guard (`agent/sparkle/router.py:L168-L174`)

- When `session_factory is None`, `verify_sparkle_access` immediately raises `ProblemException(code="SERVICE_UNAVAILABLE", status=503, title="Service Unavailable", detail="Authorization backend is not configured")`, eliminating the fail-open bypass.

### 4. Legacy CSRF Fallback Removal (`agent/sparkle/router.py:L131-L154`)

- `verify_csrf` removes the `kb_csrf` cookie parameter and evaluates strictly against `__Host-kb_csrf` (or `request.state.csrf_token` only when `isinstance(state_token, str)`), comparing via `hmac.compare_digest`. Legacy-only `kb_csrf` requests fail closed with `403 CSRF_TOKEN_MISSING`, and mismatched tokens fail closed with `403 CSRF_TOKEN_INVALID`.

### 5. Streaming 16 KiB Request Body Cap (`agent/sparkle/router.py:L101-L128, L347`)

- `_read_bounded_body` checks digit-only `Content-Length` headers (`L103-L114`) and streams `request.stream()` chunk-by-chunk (`L118-L127`), raising `413 PAYLOAD_TOO_LARGE` the moment `total_bytes > 16384` without calling unbounded `await request.body()`.

---

## API Contract, Error Codes & Compatibility

- **Error Codes:** Canonical RFC 7807 `ProblemException` responses (`403 CSRF_TOKEN_MISSING`, `403 CSRF_TOKEN_INVALID`, `404` via `not_found()`, `413 PAYLOAD_TOO_LARGE`, `422 VALIDATION_FAILED`, `503 SERVICE_UNAVAILABLE`).
- **Wire & Feature Compatibility:** SSE event schema (`event: completion`, `event: done`), `Cache-Control: no-store`, `X-Accel-Buffering: no`, `FixtureLLMProvider` cassettes, and `kanban-agent validate-sparkle` CLI behavior remain unchanged for authorized callers.
- **Diff Hygiene:** `docs/qa/KAN-665/git-diff.patch` is cleanly scoped to `agent/sparkle/retrieval.py`, `agent/sparkle/router.py`, `agent/tests/sparkle/test_router_endpoint.py`, and `agent/tests/test_sec_agent_003.py`.

---

## Verification Evidence Audited

- **Security & Regression Tests (`docs/qa/KAN-665/unit-test-results.txt`):**
  - `agent/tests/test_sec_agent_003.py` (`-W error -q`): **7 passed in 5.18s** (`EXIT_CODE=0`).
  - Combined Sparkle, providers, CLI, and API suite: **403 passed, 3 warnings in 54.43s** (`EXIT_CODE=0`).
- **Touched-File Coverage (`EXIT_CODE=0`, `TOTAL: 852 stmts, 136 branches -> 98%`):**
  - `agent/sparkle/retrieval.py`: `132/132` stmts (`0` miss), `50` branches (`1` partial) (**99%**)
  - `agent/sparkle/router.py`: `188` stmts (`7` miss), `70` branches (`3` partial) (**96%**)
  - `agent/tests/sparkle/test_router_endpoint.py`: **99%**
  - `agent/tests/test_sec_agent_003.py`: **98%**
- **Static & Hygiene Gates (`docs/qa/KAN-665/build-check.txt`, `EXIT_CODE=0`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3627 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1542 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1353 files, 5402 dependencies`)
  - `uv run python -m scripts.check_no_dashes --all`: passed

---

## Final Verdict

**APPROVED** - Commit `83992b89` completely remediates `SEC-AGENT-003` with fail-closed authorization, canonical RLS binding, strict CSRF validation, streaming body caps, and `96%-99%` coverage across touched modules. Ready for `docs/qa/KAN-665/api-specialist-review.md` and Dual-Gate closure.
