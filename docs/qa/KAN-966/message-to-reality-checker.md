# KAN-966 Verification Proof Packet (Round 3 Remediation)

Ticket: `KAN-966` (`[SEC-RTIME-001] Scrub Public Share Fields, History, Attachment Links, and Cross-Tenant Analytics Cache`)
Branch: `fix/kan966-r3` (branched from `86c8f1ed128b978d57433b5f3427da6ed60757e1`)
Environment Safety: All tests ran strictly against an isolated local PostgreSQL 16 test database (`COMPOSE_PROJECT_NAME=kan966r3`, `KB_TEST_DB_PREFIX=kanban_test_kan966r3`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan966r3`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` enabled. Zero destructive probes or mutations were executed against `k.hackedyour.info` or `192.168.1.101`. Isolated PG16 container torn down cleanly after execution.

## Round 3 Remediation Summary

1. **Verified and proved saved-view `"non-private, same-project"` restriction (no production bug found; added explicit negative PG16 tests):**
   - Schema constraint (`database/migrations/sql/p1_10_views.up.sql:139-140,157`): `views.visibility` is constrained to `CHECK (visibility IN ('private', 'project', 'workspace'))` with `CHECK (visibility <> 'project' OR project_id IS NOT NULL)`.
   - Service allowlist (`kanban/services/public_share_service.py:3280`): `_ALLOWED_PUBLIC_VIEW_VISIBILITIES: Final[tuple[str, ...]] = ("project",)` is a strict positive allowlist that excludes both `'private'` and `'workspace'` views (and any unknown value).
   - Service query (`kanban/services/public_share_service.py:3473-3482`): `list_public_views` joins `View` to `ObjectRecord` and enforces all six predicates:
     - `View.workspace_id == bundle.share.workspace_id`
     - `View.project_id == bundle.project.id`
     - `ObjectRecord.project_id == bundle.project.id`
     - `View.visibility.in_(_ALLOWED_PUBLIC_VIEW_VISIBILITIES)`
     - `ObjectRecord.deleted_at.is_(None)`
     - `ObjectRecord.archived_at.is_(None)`
   - API route (`kanban/api/v1/public_shares.py:768-786`): `GET /api/v1/public/shares/{token}/views` calls `svc.list_public_views(bundle, limit=limit, offset=offset)`.
   - Expanded `test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` in `kanban/tests/services/test_public_share_sanitization.py` to seed and explicitly assert exclusion of:
     - a **private** saved view on `proj_a` (`visibility="private"`, `"Private View A"`),
     - a **workspace-scoped** saved view on `proj_a` (`visibility="workspace"`, `"Workspace View A"`), and
     - a **cross-project** saved view on `proj_b` (`visibility="project"`, `project_id=proj_b`, `"Cross Project View B"`),
     in addition to cross-project filter UUID stripping.
2. **Prior Round 2 Remediations Retained:**
   - Strict positive allowlist for custom field dicts (`PUBLIC_USER_CF_DICT_KEYS`, `PUBLIC_DISPLAY_CF_DICT_KEYS`, `ALLOWED_PUBLIC_CF_DICT_KEYS`) at `kanban/api/v1/schemas/public_share.py:394-419,507-524` and imported at `kanban/services/public_share_service.py:82-83,925-926`.
   - All 39 `BaseModel` subclasses in `kanban/api/v1/schemas/public_share.py` (including `PublicShareHistoryItem` at `L663`) enforce `model_config = ConfigDict(extra="forbid")`.
   - `_PUBLIC_ANALYTICS_CACHE` keyed by `(workspace_id, project_id, share_id, policy_hash, query_params)` (`kanban/services/public_share_service.py:3605-3621,3725-3737`) with invalidation on update, rotate, revoke, and revoke-all.
3. **Static checks and repo-wide `mypy` note:**
   - `ruff check .` -> `All checks passed!` (`RUFF_CHECK_EXIT=0`).
   - `ruff format --check .` -> `5097 files already formatted` (`RUFF_FORMAT_EXIT=0`).
   - `lint-imports` -> `Contracts: 2 kept, 0 broken.` (`LINT_IMPORTS_EXIT=0`).
   - `python3 scripts/check_no_dashes.py --all` -> `CHECK_NO_DASHES_EXIT=0`.
   - `python3 -I -B scripts/ci/secret_scan_gate.py --staged` -> `SECRET GATE PASSED (staged diff): 0 un-allowlisted secrets detected.` (`SECRET_SCAN_EXIT=0`).
   - Targeted `mypy` on `kanban/api/v1/public_shares.py`, `kanban/api/v1/schemas/public_share.py`, `kanban/services/public_share_service.py`, and `kanban/tests/services/test_public_share_sanitization.py` -> `Success: no issues found in 4 source files`.
   - Worktree literal `uv run --no-sync mypy` (saved verbatim in `build-check.txt`) checked `1963` source files and reported 5 pre-existing errors exclusively in unrelated `docs/tickets/publish_to_board.py` (`255,257,258,299,320`), outside KAN-966 owned paths (untouched here; coordinator confirmed clean `1977`-file `uv run mypy` `EXIT=0` on `main` `86c8f1ed1` for Wave 5 merge capture).

## Exact File:Line Map

- `database/migrations/sql/p1_10_views.up.sql:139-140,157`: `views.visibility` `CHECK` constraint (`'private'`, `'project'`, `'workspace'`)
- `kanban/api/v1/public_shares.py:768-786`: `GET /api/v1/public/shares/{token}/views`
- `kanban/services/public_share_service.py:3280`: `_ALLOWED_PUBLIC_VIEW_VISIBILITIES = ("project",)`
- `kanban/services/public_share_service.py:3459-3489`: `list_public_views` enforcing `View.workspace_id`, `View.project_id`, `ObjectRecord.project_id`, `View.visibility.in_(_ALLOWED_PUBLIC_VIEW_VISIBILITIES)`, `deleted_at IS NULL`, `archived_at IS NULL`
- `kanban/api/v1/schemas/public_share.py:394-419,507-524,663-683`: strict allowlist and `extra="forbid"` DTO validation
- `kanban/services/public_share_service.py:82-83,925-926,1018,3605-3621,3725-3737`: shared allowlist imports and tenant/policy analytics cache keying
- `kanban/tests/services/test_public_share_sanitization.py`: negative PG16 assertions excluding private, workspace-scoped, and cross-project saved views

## Verification Proof Artifacts

- `docs/qa/KAN-966/unit-test-results.txt`: verbatim stdout/stderr of 119-test isolated PG16 `FORCE RLS` pytest + coverage run (`119 passed in 324.28s`, `-W error`, `0` warnings, `EXIT_CODE=0`). Coverage: `kanban/api/v1/schemas/public_share.py` 96%, `kanban/services/public_share_service.py` 96%, `kanban/api/v1/public_shares.py` 91%, `TOTAL` 95%.
- `docs/qa/KAN-966/build-check.txt`: verbatim `uv run --no-sync mypy`, `ruff check .`, `ruff format --check .`, `lint-imports`, `python3 scripts/check_no_dashes.py --all`, and `python3 -I -B scripts/ci/secret_scan_gate.py --staged`.
- `docs/qa/KAN-966/git-diff.patch`: diff against `86c8f1ed1` scoped to `kanban/`.
- `docs/qa/KAN-966/changed-files-manifest.txt`: SHA-256 manifest computed last and verified via `sha256sum -c`.
- `docs/qa/KAN-966/api-specialist-review.md`: preserved prior review (`APPROVED`).
- `docs/qa/KAN-966/ui-specialist-review.md`: `N/A - Non-UI Ticket`.
