## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/kek_deps.py` | `L1-L62` | New Centralized KEK Helper |
| `kanban/api/v1/repo_bindings.py` | `L25, L128, L271, L299-L302, L376-L379` | Primary Router |
| `kanban/api/v1/webhooks_scm.py` | `L23, L76, L293` | Primary Router |
| `kanban/api/v1/admin/webhooks.py` | `L24, L42, L218, L325` | Primary Router |
| `kanban/tests/api/test_sec_cntweb_015.py` | `L1-L1395` | Feature & Security Test Suite |

---

# Message to Reality-Checker - KAN-671 (SEC-CNTWEB-015)

## Scope and Security Closure
`SEC-CNTWEB-015` (`CWE-798`) removed the unguarded hardcoded fallback Master KEK (`b"k" * 32`) from `_get_kek` in `kanban/api/v1/repo_bindings.py`, `kanban/api/v1/webhooks_scm.py`, and `kanban/api/v1/admin/webhooks.py`, centralizing KEK resolution into `kanban/api/v1/kek_deps.py` (`get_kek_provider`):

1. **Centralized Fail-Closed KEK Dependency (`kanban/api/v1/kek_deps.py`)**:
   - Resolution order:
     1. `request.app.state.kek_provider` when already configured.
     2. `request.app.state.key_material` (constructs and caches `StaticKekProvider`).
     3. `kanban.security.keys.load_key_material()` (constructs and caches `StaticKekProvider`).
     4. When running inside an isolated pytest harness (`PYTEST_CURRENT_TEST` is set) and no key material is configured, returns a non-cached test-only `StaticKekProvider` without mutating `request.app.state.kek_provider`.
     5. Outside pytest, fails closed with `ProblemException(code="KEY_MATERIAL_UNAVAILABLE", status=500, title="Server Configuration Error", detail="Platform KEK material is not configured")`.
2. **Router Hardening (`repo_bindings.py`, `webhooks_scm.py`, `admin/webhooks.py`)**:
   - Removed the local `_get_kek` function and hardcoded `b"k" * 32` fallback from all three routers.
   - Bound `_get_kek = get_kek_provider` from `kanban.api.v1.kek_deps` so all secret sealing/unsealing paths enforce the fail-closed check while preserving existing test imports and authorized functionality when `kek_provider`, `key_material`, or `load_key_material()` is configured.
3. **Zero Out-of-Scope Modifications**:
   - No shared files outside the three target routers, the centralized `kek_deps.py` helper, `kanban/tests/api/test_sec_cntweb_015.py`, and `docs/qa/KAN-671/` were modified.

## Forensic Proof Inventory (`docs/qa/KAN-671/`)
- `unit-test-results.txt` - Verbatim test and branch-coverage outputs across `kanban/tests/api/test_sec_cntweb_015.py` + `kanban/tests/content/` (`259 passed`, `-W error`, `100%` `kek_deps.py`, `99%` `repo_bindings.py`, `97%` `admin/webhooks.py`, `95%` `webhooks_scm.py`, `96%` combined) and existing router regression suites (`46 passed`, `-W error`).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized happy-path requests/responses and fail-closed `500 KEY_MATERIAL_UNAVAILABLE` contracts.
- `git-diff.patch` - Scoped unified diff across modified/added code and test files against base `6a0250e4`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
