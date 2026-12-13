## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/deps.py` | `L217-L291` | Primary Source |
| `kanban/auth/mfa/policy.py` | `L5-L24, L276-L303, L368-L374, L410-L417` | Primary Source |
| `kanban/tests/api/test_sec_auth_007.py` | `L1-L580` | Test |
| `kanban/tests/auth/test_websudo_sliding_aal2.py` | `L839-L847` | Test |

---

# Verification Proof Packet: KAN-822 (SEC-AUTH-007 / SEC-AUTH-008)

- **Branch:** `fix/KAN-822-scope-workspace-admin-aal2` (branched from `e0efb1f0`)
- **Ticket:** `KAN-822` (`[SEC-AUTH-007][HIGH] Unvalidated X-KB-Scope-Workspace Header on Cookie Sessions Creates Cross-Workspace Admin Split-Brain with require_admin_aal2`)

## Requirement-to-Proof Mapping

| Requirement | Implementation Location | Verification Proof |
| :--- | :--- | :--- |
| Eliminate `X-KB-Scope-Workspace` cross-workspace admin split-brain in `require_admin_aal2` | `kanban/auth/mfa/policy.py` (`require_admin_aal2`): calls `resolve_scoped_workspace_id(request, principal, session_factory)` first, binds `RLSContext.workspace_id = target_ws_id` and `touch_ctx.workspace_id = target_ws_id`, and checks `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) OR EXISTS (SELECT 1 FROM role_bindings ...)` under `target_ws_id` RLS | `kanban/tests/api/test_sec_auth_007.py::test_split_brain_cross_workspace_admin_aal2_closed`, `test_split_brain_exploit_closure`, `test_mode_parity_cookie_boundary_and_fallback` (`4 passed in 2.99s`, `-q -W error`) |
| Eliminate unvalidated `X-KB-Scope-Workspace` duplication in `_resolve_admin_target_workspace` | `kanban/auth/mfa/policy.py` (`_resolve_admin_target_workspace`): delegates directly to `resolve_scoped_workspace_id(request, principal, session_factory)`, enforcing `kb_auth_can_access_workspace` and `CredentialBoundary` consistently | `test_split_brain_exploit_closure` (`_assert_direct_and_defense_in_depth_blocks` asserts `403 INSUFFICIENT_CAPABILITY`) |
| Enforce `X-KB-Scope-Workspace` length and control-character bounds and safe ASGI/mock header extraction | `kanban/api/deps.py` (`_extract_scope_workspace_header`, `resolve_scoped_workspace_id`): rejects ASCII control chars (`< 0x20` or `0x7F`), raw length `> 256`, or stripped length `> 128` with `400 VALIDATION_FAILED`, and safely falls back when `headers` is absent or non-`str` | `test_scope_header_bounds_and_concurrent_isolation` (NUL byte, `0x07`, 129-char slug, 260-char whitespace -> `400 VALIDATION_FAILED`; bare ASGI Request / `SimpleNamespace(headers=None)` / `MagicMock` -> home workspace) |
| Preserve existing `CredentialBoundary` & AAL2 test contract | `kanban/tests/auth/test_websudo_sliding_aal2.py` (`test_aal2_policy_coverage_edges`): passes `scope_tier="global"` for global `CredentialBoundary(surface="admin", has_aal2_provenance=True)` | `47 passed in 12.68s` across 9 auth/API/security suites (`-q -W error`, 0 warnings) |

## Verification Summary

- **Target suite (`-q -W error`):** `kanban/tests/api/test_sec_auth_007.py` -> `4 passed in 2.99s`, `0` warnings.
- **Auth/API/Security regression (`-q -W error`):** `47 passed in 12.68s`, `0` warnings (`test_sec_auth_007.py`, `test_sec_auth_001.py`, `test_sec_dbrls_009_api.py`, `test_global_and_scoped_resolution.py`, `test_rls_dependency.py`, `test_websudo_sliding_aal2.py`, `test_aal2_policy.py`, `test_admin_auth_cards_access.py`, `test_credential_boundary_rest.py`).
- **Branch + statement coverage (`56 passed in 27.09s`, adding `test_kan583_media_proxy.py`):**
  - `kanban/api/deps.py`: `99%` (`183` stmts, `1` miss, `68` branches, `1` partial)
  - `kanban/auth/mfa/policy.py`: `97%` (`183` stmts, `1` miss, `82` branches, `7` partial)
  - `kanban/tests/api/test_sec_auth_007.py`: `100%` (`249` stmts, `0` miss, `24` branches, `0` partial)
  - Total: `99%`
- **Static Gates (all exit `0`):** `ruff check .`, `ruff format --check .` (4014 files), `mypy` (4 files), `lint-imports` (1466 files, 2 kept / 0 broken), `python -m scripts.check_no_dashes --all`.
- **Proof Artifacts (`docs/qa/KAN-822/`):** `git-diff.patch` (diffed strictly against `e0efb1f0`), `unit-test-results.txt`, `build-or-typecheck.txt`, `build-check.txt`, `contract-sample.json`, `message-to-reality-checker.md`, `changed-files-manifest.txt`.
