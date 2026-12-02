# Forensic QA Proof Packet: KAN-595

- **Merged Commit:** `df2eea2f` (feature commit `830dd450`)
- **Verification Environment:** Local FastAPI (`uvicorn` on `127.0.0.1:18921`) + built Vite frontend (`kanban/web/dist`) + PostgreSQL `kanban-pg-test-1` (`kanban_qa_594_595` at head `p6_32_workspace_admin_rls_parity`, app queries as `kanban_app` with `FORCE ROW LEVEL SECURITY`), zero mocks.

## Requirement-to-Artifact Traceability

| Requirement | Artifact / Proof | Status |
| :--- | :--- | :--- |
| Full diff `78432755..df2eea2f` | `docs/qa/KAN-595/git-diff.patch` | Verified |
| Migration check (`check-migrations --static-only`, `test_p1_17_models.py`, `test_p6_32_workspace_admin_rls_parity_migration.py`, `test_feature_comparison_parity.py`) | `docs/qa/KAN-595/migration-check.txt` | Verified (exit 0) |
| Backend Pytest + coverage (`test_workspace_admin_project_rbac.py`, `custom_fields/`, `services/`: 210 passed) | `docs/qa/KAN-595/unit-test-results.txt` | Verified (exit 0) |
| Frontend Vitest + coverage (`WorkspaceAdminProjectRbac_KAN595.test.tsx`, `Sidebar.test.tsx`, `Topbar.test.tsx`, `routes.test.tsx`, `ProjectSettingsPage.test.tsx`: 169 passed) | `docs/qa/KAN-595/unit-test-results.txt` | Verified |
| Check-migrations, ruff, mypy, import-linter, eslint, tsc, vite build, no-dashes | `docs/qa/KAN-595/build-or-typecheck.txt` | Verified (exit 0) |
| Pure `WORKSPACE_ADMIN` HTTP + `FORCE RLS` proof (`autocomplete` `is_project_admin: true`, `PATCH /projects/{id}` 200, `GET /custom-fields` 200, `POST /custom-fields` 403 `AAL2_REQUIRED`, `MEMBER` negative 403) | `docs/qa/KAN-595/live-fullstack-proof.txt` | Verified |
| `WORKSPACE_ADMIN` Workspace Home + Sidebar links (Light `1440x900`) | `docs/qa/KAN-595/screenshots/workspace-admin-home-and-sidebar-light.png` | Verified |
| `WORKSPACE_ADMIN` Project Settings unlocked (Dark `1440x900`) | `docs/qa/KAN-595/screenshots/workspace-admin-project-settings-dark.png` | Verified |
| `WORKSPACE_ADMIN` Workflows & Custom Fields (Light `1440x900`) | `docs/qa/KAN-595/screenshots/workspace-admin-workflows-and-custom-fields.png` | Verified |
| `WORKSPACE_ADMIN` Mobile `390x844` | `docs/qa/KAN-595/screenshots/workspace-admin-mobile-390x844.png` | Verified |
| Plain `MEMBER` negative restricted view (Light `1440x900`) | `docs/qa/KAN-595/screenshots/member-negative-restricted-light.png` | Verified |

## Findings Discovered During Zero-Mock Container Testing (Reported to `@coordinator`)
1. `GET /api/v1/projects/KAN/approved-wasm-modules` returned HTTP 500 (`InsufficientPrivilegeError: new row violates row-level security policy for table "approved_wasm_modules"`) when `wsadmin` (at AAL1, without MFA) visited `/projects/KAN/settings/custom-fields`, because `approved_wasm_modules_insert_rls` enforces `app_current_aal_level() >= 2` while the `GET` handler attempts to auto-seed `qa-proof-validator`.
2. `GET /api/v1/admin/principals` returned HTTP 403 (`MFA_ENROLLMENT_REQUIRED`) when `wsadmin` (without MFA enrolled) opened `/projects/KAN/settings`.
