# API & Security Backend Specialist Review: KAN-604 (`[KB-PUBLIC-PROJECT-SHARE-BACKEND-SECURITY]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API & Security Backend Specialist)
- **Reviewed Commit:** `83a6a995` (remediation of `mypy` findings and KEK test fallback hygiene from `2eaf652d`)
- **Scope:** `project_public_shares` migration & FORCE RLS, `kb_auth.resolve_public_share_token` SECURITY DEFINER RPC, `CRYP-04` AAD envelope sealing, Workspace-Admin AAL2 vs Project-Admin AAL1 governance split, `shr_*` log scrubbing, read-only FORCE-RLS public share containment, allowlist DTOs, sandboxed attachments, security headers, timing floor, and IP rate limiting.

---

## 1. Remediation Verification (`2eaf652d` -> `83a6a995`)

1. **`mypy` zero-error parity restored (`docs/qa/KAN-604/build-check.txt`):**
   - `kanban/tests/api/test_public_shares_api.py:37` now imports `MAX_ACTIVE_SHARES_PER_PROJECT` directly from `kanban.api.v1.schemas.public_share`.
   - `kanban/tests/api/test_public_shares_api.py:120` annotates `valid_payload: dict[str, Any]` for clean dict unpacking.
   - `uv run mypy` passes cleanly: `Success: no issues found in 1521 source files`.
2. **Test KEK fallback hygiene (`kanban/api/v1/public_shares.py:104`):**
   - `_get_kek_provider()` now generates an ephemeral CSPRNG key via `secrets.token_bytes(32)` under `PYTEST_CURRENT_TEST` (replacing static `b"k" * 32`), while continuing to fail closed with `500 KEY_MATERIAL_UNAVAILABLE` in production.

---

## 2. Files & Artifacts Audited

- `database/migrations/sql/p6_35_project_public_shares.up.sql`, `p6_35_project_public_shares.down.sql`, `database/migrations/versions/p6_35_project_public_shares.py`
- `database/models/public_share.py`, `database/models/__init__.py`
- `kanban/storage_contracts.py` (`CRYP-04` AAD registration)
- `kanban/logging.py` (`_RE_PUBLIC_SHARE_TOKEN` scrubbing)
- `kanban/api/v1/schemas/public_share.py` (strict `extra="forbid"` allowlist DTOs)
- `kanban/api/v1/public_shares.py` (admin governance + unauthenticated public share routers)
- `kanban/services/public_share_service.py` (token sealing, governance logic, FORCE-RLS containment, history scrubbing, attachment reference verification)
- `kanban/tests/api/test_public_shares_api.py` and `kanban/tests/security/test_public_shares_rls_and_scrubbing.py`
- `docs/qa/KAN-604/migration-and-rls-check.txt` (11 passed)
- `docs/qa/KAN-604/unit-test-results.txt` (31 passed, 95% combined coverage)
- `docs/qa/KAN-604/build-check.txt` (`ruff`, `ruff format`, `mypy`, `lint-imports`, `check_no_dashes` all clean)

---

## 3. Security & Architecture Verification Matrix

### 3.1 Migration, FORCE RLS, ORM Parity & CRYP-04 AAD - PASS
- `p6_35_project_public_shares` establishes single-head migration parity across all 98 migrations (`check-migrations --static-only` OK; lifecycle test + `test_orm_schema_parity` + `test_06_rls_catalog_gate` all pass: 11/11 in `migration-and-rls-check.txt`).
- `project_public_shares` enables and forces RLS (`OWNER TO kanban_migrator`, `ENABLE`/`FORCE ROW LEVEL SECURITY`), enforces `CHECK` constraints (`char_length(trim(name)) BETWEEN 1 AND 80`, `description <= 280`, `octet_length(token_sha256) = 32`, `shared_views_json @> to_jsonb(default_view)`, `show_reactions` requires `show_comments`, `revoked_at`/`revoked_by_id` paired), and creates partial unique index `uq_project_public_shares_active_name` on `(project_id, lower(name)) WHERE revoked_at IS NULL`.
- `kb_auth.resolve_public_share_token(BYTEA)` is `SECURITY DEFINER`, `SET search_path = pg_catalog, public`, owned by `kb_auth_owner`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO kanban_app`, checking `s.token_sha256 = p_token_sha256 AND s.revoked_at IS NULL AND o.deleted_at IS NULL` via join on `projects p` and `objects o` (the soft-delete spine table for `projects`).
- `CRYP-04` AAD `f"kanban/public-share/v1|{share_id}|{workspace_id}|{project_id}".encode()` is registered in `kanban/storage_contracts.py` and bound via `seal_bound`/`open_bound` in `kanban/services/public_share_service.py` with in-place mutable buffer zeroization on unseal.

### 3.2 Governance Split, Limits, Revoke & Log Scrubbing - PASS
- `POST /projects/{project_ref}/public-shares`, `PATCH .../{share_id}`, and `POST .../{share_id}/rotate` enforce `CallerAal2` (`require_admin_aal2`) + `_require_workspace_or_server_admin_in_session` (`WORKSPACE_ADMIN`/`SERVER_ADMIN` only), with `acknowledged_public_exposure: Literal[True]` required on create.
- `GET` list/inspect and `POST revoke` / `revoke-all` permit `PROJECT_ADMIN`+ at `AAL1` (`CallerAal1` + `Capability.ADMIN`).
- Enforces max 25 active shares per project (`409 SHARE_LIMIT_REACHED`), active case-insensitive name uniqueness (`409 SHARE_NAME_CONFLICT`), and permanent one-way revoke (`409 SHARE_REVOKED` on mutation/rotation of revoked shares).
- `kanban/logging.py` scrubs `shr_[A-Za-z0-9_-]{32,}` via `_RE_PUBLIC_SHARE_TOKEN` (verified in `test_logging_scrubs_public_share_tokens`).

### 3.3 FORCE RLS Containment, Allowlist DTOs, Attachments, Headers & Rate Limiting - PASS
- `open_public_share_session()` executes all unauthenticated queries inside a read-only `kanban_app` session bound with `RLSContext(principal_id=share.share_principal_id, workspace_id=share.workspace_id, token_scopes=("read",), aal_level=1, ephemeral_project_id=share.project_id, credential_projects=(share.project_id,), credential_capability_mask=1, read_only=True)` backed by a lazily provisioned `VIEWER` `SERVICE_PRINCIPAL`.
- Soft-deleted (`ObjectRecord.deleted_at.is_(None)`), archived, private, and `DENY`-ACL objects are excluded across issues, cycles, modules, docs, pages, stickies, views, analytics, and attachments.
- All public wire schemas in `kanban/api/v1/schemas/public_share.py` enforce `ConfigDict(extra="forbid")`.
- Custom field hydration queries `IssueCustomFieldValue` joined to `CustomFieldDefinition.field_kind == "editable"` and `is_enabled.is_(True)` ONLY (never `scripted` `CustomFieldValue`).
- History endpoint applies a strict positive allowlist (`_BASE_PUBLIC_HISTORY_EVENTS`, `_ASSIGNEE_PUBLIC_HISTORY_EVENTS` gated on `show_assignees`, `_ALLOWED_FIELD_CHANGE_KEYS`), excluding `GATES`, `SYSTEM`, auth/ACL, and cross-project links.
- Attachments (`/attachments/{attachment_id}`) and icons (`/icon`) verify active reference (`_is_attachment_actively_referenced`) and return `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, and sanitized `Content-Disposition` (forcing `attachment` on SVG/PDF).
- `PublicShareRoute` stamps `Referrer-Policy: no-referrer`, `Cache-Control: no-store, max-age=0`, and `X-Robots-Tag: noindex, nofollow, noarchive` on all 2xx and error (`404`/`429`) responses; all admin and public endpoints wrap execution in `timing_floor(floor_ms=25.0)`; `public_router` enforces IP sliding-window rate limiting (`PUBLIC_SHARE_READ_IP`).

---

## 4. Test & Coverage Summary

- **Migration & RLS Gate (`docs/qa/KAN-604/migration-and-rls-check.txt`):** `11 passed in 1.24s`
- **API, Security, Storage Contracts & Parity (`docs/qa/KAN-604/unit-test-results.txt`):** `31 passed in 23.68s`
  - `kanban/tests/security/test_public_shares_rls_and_scrubbing.py`: 7 passed
  - `kanban/tests/api/test_public_shares_api.py`: 3 passed
  - `kanban/tests/contracts/test_storage_and_url_contracts.py`: 11 passed
  - `kanban/tests/test_feature_comparison_parity.py`: 10 passed
- **Coverage on touched modules:** **95% total** (1,236 stmts, 34 miss, 300 branches, 39 partial)
  - `database/models/public_share.py`: 100%
  - `kanban/api/v1/public_shares.py`: 97%
  - `kanban/api/v1/schemas/public_share.py`: 95%
  - `kanban/services/public_share_service.py`: 95%
- **Static Checks (`docs/qa/KAN-604/build-check.txt`):**
  - `ruff check .`: All checks passed!
  - `ruff format --check .`: 3,546 files already formatted
  - `mypy`: `Success: no issues found in 1521 source files`
  - `lint-imports`: Contracts: 2 kept, 0 broken (1,334 files, 5,278 dependencies)
  - `check_no_dashes --all`: clean

---

## 5. Final Sign-Off

Commit `83a6a995` resolves all prior `mypy` and KEK hygiene findings and satisfies all database migration, FORCE RLS containment, CRYP-04 AAD sealing, governance split, log scrubbing, allowlist DTO, sandboxed attachment, and rate-limiting invariants for KAN-604.

**Status: `APPROVED`**
