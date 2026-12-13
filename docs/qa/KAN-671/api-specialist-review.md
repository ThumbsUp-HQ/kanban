# API Specialist Gate Review - KAN-671 (SEC-CNTWEB-015 / CWE-798)

- **Ticket:** `KAN-671` (`[SEC-CNTWEB-015][MEDIUM] Hardcoded Fallback Master KEK (b'k' * 32) Without Test Guard in Three Production API Routers`)
- **Vulnerability Class:** `CWE-798` (Use of Hard-coded Credentials / Cryptographic Key)
- **Reviewed Commit:** `5487c8c256877dc545e1ff0d24b4045b7d5389da` (`main`)
- **Specialist Role:** Backend Architect (`backend-architect`)
- **Verdict:** **APPROVED**

---

## 1. Scope & Evidence Inspected

The following production modules, test suites, and forensic QA artifacts were read directly from disk and cross-checked against `git-diff.patch` at commit `5487c8c256877dc545e1ff0d24b4045b7d5389da`:

1. `kanban/api/v1/kek_deps.py` (lines 1-65)
2. `kanban/api/v1/repo_bindings.py` (lines 1-458)
3. `kanban/api/v1/webhooks_scm.py` (lines 1-987)
4. `kanban/api/v1/admin/webhooks.py` (lines 1-422)
5. `kanban/tests/api/test_sec_cntweb_015.py` (lines 1-1490)
6. `docs/qa/KAN-671/git-diff.patch` (lines 1-1690)
7. `docs/qa/KAN-671/unit-test-results.txt` (lines 1-336)
8. `docs/qa/KAN-671/contract-sample.json` (lines 1-89)
9. Supporting platform contracts verified for alignment: `kanban/security/keys.py` (lines 244-281), `kanban/api/problems.py` (lines 243-430), `kanban/storage_contracts.py` (lines 224-239, 410-434), and `kanban/tests/repos/test_repo_bindings_api.py` (lines 14, 438-461).

---

## 2. Fail-Closed Security Verification (SEC-CNTWEB-015 / CWE-798)

### 2.1 Complete Removal of Unconditional `b"k" * 32` Fallback from Production Routers

Prior to commit `5487c8c256877dc545e1ff0d24b4045b7d5389da`, three production API routers independently defined a local `def _get_kek(request: Request) -> KekProvider` helper that fell back to `StaticKekProvider({"kek-v1": b"k" * 32}, current="kek-v1")` and mutated `request.app.state.kek_provider = fallback` whenever `app.state.kek_provider` and `app.state.key_material` were unset (`docs/qa/KAN-671/git-diff.patch`, lines 20-34, 135-150, 176-190).

Direct source audit confirms complete removal across all three routers:

- **`kanban/api/v1/repo_bindings.py`:**
  - Imports centralized `get_kek_provider` at line 25 (`from kanban.api.v1.kek_deps import get_kek_provider`).
  - Drops unused `KekProvider` and `StaticKekProvider` imports at line 38 (`from kanban.security.envelope import seal_bound`).
  - Replaces the local `_get_kek` function definition with the direct alias `_get_kek = get_kek_provider` at line 128, preserving import compatibility for `kanban/tests/repos/test_repo_bindings_api.py:14`.
  - All KEK resolution call sites (`create_repo_binding` at lines 274, 302, 305; `refresh_repo_binding` at lines 379, 382) route exclusively through `get_kek_provider`. Zero occurrences of `b"k" * 32` or `b'k' * 32` remain.
- **`kanban/api/v1/webhooks_scm.py`:**
  - Imports centralized `get_kek_provider` at line 23 (`from kanban.api.v1.kek_deps import get_kek_provider`).
  - Drops unused `KekProvider` and `StaticKekProvider` imports at line 27 (`from kanban.security.envelope import SealedSecret, open_bound`).
  - Replaces the local `_get_kek` function definition with `_get_kek = get_kek_provider` at line 76.
  - `_unseal_webhook_secret` (lines 286-341) calls `_get_kek(request)` at line 293 prior to envelope parsing and HMAC/token verification (`receive_scm_webhook`, lines 911-912), and prior to opening the deduplication/persistence database transaction (line 923). Zero occurrences of `b"k" * 32` or `b'k' * 32` remain.
- **`kanban/api/v1/admin/webhooks.py`:**
  - Imports centralized `get_kek_provider` at line 24 (`from kanban.api.v1.kek_deps import get_kek_provider`).
  - Drops unused `KekProvider` and `StaticKekProvider` imports at line 26 (`from kanban.security.envelope import seal_bound`).
  - Replaces the local `_get_kek` function definition with `_get_kek = get_kek_provider` at line 42.
  - `create_subscription` (line 218) and `update_subscription` secret rotation (line 325) resolve KEK via `get_kek_provider` before mutating ORM ciphertext attributes or flushing. Zero occurrences of `b"k" * 32` or `b'k' * 32` remain.

### 2.2 Centralized `get_kek_provider` Resolution Order & State Hygiene

`kanban/api/v1/kek_deps.py` (lines 22-65) implements a deterministic 5-tier resolution contract:

1. **Pre-configured Provider (`lines 33-35`):** Returns `request.app.state.kek_provider` immediately if present.
2. **Application KeyMaterial (`lines 37-44`):** If `request.app.state.key_material` is present, builds `StaticKekProvider({key_material.master_kek_kid: key_material.master_kek}, current=key_material.master_kek_kid)`, caches it on `request.app.state.kek_provider`, and returns it.
3. **Keyring / Environment Loader (`lines 46-55, 64-65`):** Invokes `kanban.security.keys.load_key_material()`, which enforces `STOR-06` keyring file mode (`0600`/`0400`), non-symlink, and UID ownership checks or strict 32-byte base64url environment variable decoding (`kanban/security/keys.py`, lines 244-281). On success, caches and returns the resulting `StaticKekProvider`.
4. **Isolated Pytest Guard (`lines 56-57`):** Inside `except Exception:`, checks `if os.environ.get("PYTEST_CURRENT_TEST"):`. Only when running inside an active pytest test item does it return an ephemeral `StaticKekProvider({_TEST_KEK_KID: _TEST_KEK_BYTES}, current=_TEST_KEK_KID)` - and critically **does not** write to `request.app.state.kek_provider`, preventing cross-request or cross-test fallback pollution.
5. **Production Fail-Closed Rejection (`lines 58-63`):** Outside `PYTEST_CURRENT_TEST`, raises:
   ```python
   raise ProblemException(
       code="KEY_MATERIAL_UNAVAILABLE",
       status=500,
       title="Server Configuration Error",
       detail="Platform KEK material is not configured",
   ) from None
   ```
   Using `from None` suppresses internal filesystem paths and environment variable names from leaking while `problem_exception_handler` (`kanban/api/problems.py`, lines 362-429) emits a standard RFC 7807 `application/problem+json` payload with `type="urn:kanban:problem:KEY_MATERIAL_UNAVAILABLE"`, `status=500`, `code="KEY_MATERIAL_UNAVAILABLE"`, `request_id`, `doc_href`, `help_summary`, and `x-request-id`.

### 2.3 Transactional Atomicity on Fail-Closed Rejection

- In `admin/webhooks.py` (`create_subscription` line 218; `update_subscription` line 325) and `webhooks_scm.py` (`_unseal_webhook_secret` line 293, called at line 911 before `session_factory.session(proc_ctx)` at line 923), `get_kek_provider` fails before any database write or flush occurs.
- In `repo_bindings.py` (`create_repo_binding`), when `body.credential` is provided, `_get_kek(request)` fails at line 274 prior to `session.add(binding)` (line 294). When `body.credential` is `None`, `_get_kek(request)` fails at lines 302/305 after `session.flush()` (line 295), causing the `get_rls_session` context manager to roll back the uncommitted transaction cleanly.
- `test_2c_all_three_routers_fail_closed_500_when_kek_unset_outside_pytest` (`kanban/tests/api/test_sec_cntweb_015.py`, lines 608-751) explicitly verifies across all 6 mutating/unsealing call paths (including a pre-seeded binding encrypted under legacy `b"k" * 32`) that `app.state.kek_provider` remains `None` and zero `ProjectRepoBinding`, `ScmWebhookDelivery`, or `WebhookSubscription` mutations persist.
- `test_4a_concurrent_fail_closed_and_key_material_resolution` (`kanban/tests/api/test_sec_cntweb_015.py`, lines 1188-1217) confirms 16 concurrent `asyncio.gather` invocations fail closed deterministically with `500:KEY_MATERIAL_UNAVAILABLE` and never race-cache a fallback provider.

---

## 3. Wire Contract Stability, Cryptographic Contracts & Access Control Audit

1. **REST Request/Response Schemas & Status Codes:** Zero breaking changes to OpenAPI routes, HTTP methods, status codes (`200`, `201`, `204`, `400`, `401`, `403`, `404`, `409`, `413`, `422`, `500`), `Location` headers (`repo_bindings.py:325`), or Pydantic models (`RepoBindingCreateRequest`, `RepoBindingResponse`, `WebhookSubscriptionCreateRequest`, `WebhookSubscriptionUpdateRequest`, `WebhookSubscriptionResponse`, `WebhookDeliveryResponse`). Verified against `docs/qa/KAN-671/contract-sample.json` (lines 1-89).
2. **Frozen AES-256-GCM AAD Contracts (`CRYP-04`):**
   - `repo_bindings.py:276` and `webhooks_scm.py:296` preserve `f"kanban/repo-binding/v1|{binding_id}|{project_id}".encode()`, matching `kanban/storage_contracts.py:420`.
   - `admin/webhooks.py:220` and `admin/webhooks.py:326` preserve `f"kanban/webhook-sub/v1|{sub_id}|{caller.workspace_id}".encode()`, matching `kanban/storage_contracts.py:421`.
   - Envelope binary framing (`2-byte big-endian wrapped_dek length + wrapped_dek + encrypted_secret_blob`) is unchanged across all seal and unseal operations.
3. **Admin AAL2 & Anti-Enumeration Invariants:**
   - `admin/webhooks.py:32-38` retains `dependencies=[Depends(require_admin_aal2)]` at both router and `Caller` dependency layers (`test_assert_admin_routes_protected_compliance` PASSED in `unit-test-results.txt:333`).
   - `repo_bindings.py:184-187, 232-236, 355-366, 423-434` retains `timing_floor(floor_ms=25.0)`, S3.4 `404` anti-enumeration for non-project-admins, and `_require_aal2(caller)` (`403 AAL2_REQUIRED`) for mutations.
   - `webhooks_scm.py:849-858` retains `rate_limited(SCM_WEBHOOK_IP)` (`fail_mode="closed"`, 120 req/60s per client IP), `timing_floor(floor_ms=25.0)`, streaming `1 MiB` body cap (`_read_bounded_body`), uniform `401 INVALID_SIGNATURE` anti-enumeration, and `pg_advisory_xact_lock` single-transaction replay deduplication.

---

## 4. Automated Test & Coverage Audit

From `docs/qa/KAN-671/unit-test-results.txt`:

- **Primary Security & Branch Coverage Suite (`lines 1-279`):**
  - Command: `KB_TEST_DB_PREFIX=kan671 uv run coverage run --branch -m pytest -W error -v kanban/tests/api/test_sec_cntweb_015.py kanban/tests/content/`
  - Result: **259 passed in 32.00s** (15 new security/regression tests in `test_sec_cntweb_015.py` + 244 content sanitization tests), **0 warnings** (`-W error`), **0 failures**.
  - Branch Coverage across touched API files (`>=95%` requirement):
    - `kanban/api/v1/kek_deps.py`: **100%** (27 stmts, 0 miss, 6 branches, 0 partial)
    - `kanban/api/v1/repo_bindings.py`: **99%** (184 stmts, 1 miss, 36 branches, 1 partial)
    - `kanban/api/v1/admin/webhooks.py`: **97%** (165 stmts, 2 miss, 28 branches, 3 partial)
    - `kanban/api/v1/webhooks_scm.py`: **95%** (457 stmts, 12 miss, 190 branches, 22 partial)
    - **Aggregate Total:** **96%** (833 stmts, 15 miss, 260 branches, 26 partial)
- **Cross-Router Regression & Route Protection Suite (`lines 280-336`):**
  - Command: `KB_TEST_DB_PREFIX=kan671 uv run pytest -W error -v kanban/tests/repos/test_repo_bindings_api.py kanban/tests/webhooks/test_inbound_scm_webhooks.py kanban/tests/api/test_sec_cntweb_004.py kanban/tests/api/test_sec_cntweb_001.py kanban/tests/webhooks/test_outbound_webhook_dispatcher.py kanban/tests/api/test_sec_dbrls_009_api.py kanban/tests/security/test_admin_routes_protected.py`
  - Result: **46 passed in 27.44s**, **0 warnings** (`-W error`), **0 failures**.
- **Combined Verification Total:** **305 passed, 0 failed, 0 warnings**.

---

## 5. Final API Specialist Verdict

**Verdict: `APPROVED`**

Commit `5487c8c256877dc545e1ff0d24b4045b7d5389da` eliminates the hardcoded `b"k" * 32` fallback KEK vulnerability (`SEC-CNTWEB-015` / `CWE-798`) across `repo_bindings.py`, `webhooks_scm.py`, and `admin/webhooks.py`, enforces fail-closed RFC 7807 `500 KEY_MATERIAL_UNAVAILABLE` semantics without polluting `app.state` or leaking partial database state, maintains 100% wire and cryptographic (`CRYP-04`) backward compatibility when key material is configured, and achieves 96% aggregate branch coverage across all modified modules with 305 passing tests under `-W error`.
