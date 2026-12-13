## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_38_shred_confirmation_tokens.down.sql` | `L1-L4` | Migration |
| `database/migrations/sql/p6_38_shred_confirmation_tokens.up.sql` | `L1-L62` | Migration |
| `database/migrations/versions/p6_38_shred_confirmation_tokens.py` | `L1-L28` | Migration |
| `database/models/__init__.py` | `L96-L102, L208-L214` | Primary Source |
| `database/models/shred_token.py` | `L1-L117` | Primary Source |
| `database/tests/migrations/test_p6_38_shred_confirmation_tokens_migration.py` | `L1-L24` | Test |
| `kanban/api/v1/admin/audit_shred.py` | `L12-L18, L32-L43, L142-L150` | Primary Source |
| `kanban/services/crypto_shred.py` | `L5-L555` | Primary Source |
| `kanban/tests/api/test_sec_rbac_002.py` | `L1-L738` | Test |
| `kanban/tests/security/test_audit_crypto_shred.py` | `L60-L66, L184-L190, L259-L265` | Test |

---

# KAN-692 (SEC-RBAC-002) Forensic Audit Orientation for Reality-Checker

## Summary of Additive Hardening
This change closes `SEC-RBAC-002` (`CWE-862`, `A01:2021 - Broken Access Control`) in `kanban/api/v1/admin/audit_shred.py` and `kanban/services/crypto_shred.py` backed by PostgreSQL migration `p6_38_shred_confirmation_tokens` (`database/models/shred_token.py`), preserving all authorized Stage-1/Stage-2 DTO shapes while failing closed on role, TOCTOU blast drift, replay, and phrase leakage.

## Requirement-to-Proof Mapping

1. **Enforce `Depends(require_server_admin)` at router and service layers:**
   - Router: `kanban/api/v1/admin/audit_shred.py:L32-L38` mounts `dependencies=[Depends(require_admin_aal2), Depends(require_server_admin)]` and `Caller = Annotated[PrincipalContext, Depends(require_server_admin)]`.
   - Service: `kanban/services/crypto_shred.py:L186-L211` (`_assert_server_admin`) enforces `aal_level >= 2` and `SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` at entry to both `request_crypto_shred` (`L307`) and `execute_crypto_shred` (`L385`).
   - Database RLS: `database/migrations/sql/p6_38_shred_confirmation_tokens.up.sql:L31-L58` enforces `FORCE ROW LEVEL SECURITY` requiring `workspace_id = app_current_workspace_id() AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`.
   - Tests: `kanban/tests/api/test_sec_rbac_002.py::test_2_sec_rbac_002_role_authz_and_rls_blocked` and `_assert_service_and_rls_blocked` prove both AAL2 `WORKSPACE_MEMBER` and AAL2 `WORKSPACE_ADMIN` are rejected with HTTP 403 at router, service, and PG RLS layers; `kanban/tests/security/test_audit_crypto_shred.py` Cases 1-3 updated to `SERVER_ADMIN`.

2. **Persist shred tokens in PostgreSQL with atomic `UPDATE ... RETURNING` and bounded pruning:**
   - Migration & ORM: `database/migrations/versions/p6_38_shred_confirmation_tokens.py`, `database/migrations/sql/p6_38_shred_confirmation_tokens.up.sql`, and `database/models/shred_token.py` (`ShredConfirmationTokenRecord`).
   - Stage 1 (`request_crypto_shred`, `kanban/services/crypto_shred.py:L314-L358`): Prunes expired/consumed tokens for the workspace and persists SHA-256 token digest, target, blast counts, `blast_hash`, `confirm_phrase`, and `expires_at` (`<= 300s`).
   - Stage 2 (`execute_crypto_shred`, `kanban/services/crypto_shred.py:L397-L448`): Atomically claims the token via `UPDATE shred_confirmation_tokens SET consumed_at = clock_timestamp() WHERE token_sha256 = :token_digest AND consumed_at IS NULL AND expires_at > clock_timestamp() RETURNING ...`, commits `consumed_at` before raising on subsequent mismatches (preventing brute-force/replay), and detects expired tokens (`409 TOKEN_EXPIRED`).
   - Tests: `database/tests/migrations/test_p6_38_shred_confirmation_tokens_migration.py`, `database/tests/test_p1_17_models.py`, `database/tests/test_p1_14_rls_catalog.py`, `kanban/tests/api/test_sec_rbac_002.py::test_1_authorized_happy_path_non_regression`, `test_2b_sec_rbac_002_blast_hash_toctou_and_no_phrase_leak`, `test_4_boundaries_and_opportunistic_pruning`.

3. **Recompute and compare `blast_hash` under row locks in Stage 2 (`412` on drift) and validate Stage-2 targets:**
   - Implementation: `kanban/api/v1/admin/audit_shred.py:L139-L148` forwards `activity_id`, `object_id`, and `subject_principal_id` from `AuditShredExecuteIn` to `execute_crypto_shred`.
   - `kanban/services/crypto_shred.py:L388-L393, L453-L460` validates optional Stage-2 target selectors (`422 INVALID_TARGET` if >1, `409 TOKEN_TARGET_MISMATCH` on mismatch).
   - `kanban/services/crypto_shred.py:L269-L294, L474-L499` locks matching `ActivityRecordKey` rows with `FOR UPDATE`, recomputes `blast_hash` over live `records_matched` and `records_to_shred`, and raises `412 BLAST_RADIUS_DRIFT` on any drift before `UPDATE activity_record_keys`.
   - Tests: `kanban/tests/api/test_sec_rbac_002.py::test_2b_sec_rbac_002_blast_hash_toctou_and_no_phrase_leak`.

4. **Stop echoing `confirm_phrase` in 409 responses:**
   - Implementation: `kanban/services/crypto_shred.py:L462-L472` uses constant-time `hmac.compare_digest` and returns `detail="Confirmation phrase does not match the shred request."` without leaking expected or submitted phrases.
   - Tests: `kanban/tests/api/test_sec_rbac_002.py::test_2b_sec_rbac_002_blast_hash_toctou_and_no_phrase_leak`.

## Verification Evidence Index
- `docs/qa/KAN-692/git-diff.patch` - Unified diff against `fix/KAN-691-rbac-share-escalation` containing strictly KAN-692 hunks.
- `docs/qa/KAN-692/unit-test-results.txt` - Unedited pytest output and branch+line coverage report (`audit_shred.py` 100%, `crypto_shred.py` 100%, `shred_token.py` 100%).
- `docs/qa/KAN-692/build-check.txt` & `docs/qa/KAN-692/build-or-typecheck.txt` - Unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `kanban-ctl db check-migrations --static-only`, and `scripts.check_no_dashes --all` (all exit 0).
- `docs/qa/KAN-692/contract-sample.json` - Wire contract samples (`N/A - Non-UI Ticket` for screenshots).
- `docs/qa/KAN-692/changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
