## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/custom_fields/executor.py` | `L44-L50, L792-L798, L1112-L1123, L1183-L1189` | Primary Source |
| `kanban/custom_fields/service.py` | `L4-L11, L48-L54, L159-L215, L463-L475, L639-L671, L688-L717` | Primary Source |
| `kanban/tests/custom_fields/test_executor_unit.py` | `L285-L300` | Test |
| `kanban/tests/workflows/test_sec_sndbx_011.py` | `L1-L1352` | Test |
| `kanban/workflows/engine.py` | `L10-L16, L137-L189, L845-L882` | Primary Source |

---
# Verification Proof Packet - KAN-749 (SEC-SNDBX-011)

## Summary of Changes
- **Target Module 1 (`kanban/custom_fields/executor.py`):**
  - `CustomFieldExecutor.execute_for_issue`:
    - Changed `resolve_wasm_module_bytes(..., allow_raw_bytecode=False)` so custom fields with `wasm_module_sha256=None` can no longer execute arbitrary unapproved raw base64 or hex WebAssembly bytecode. All Wasm custom fields must resolve either a built-in preset from `kanban/custom_fields/builtin_wasm.py` or a verified workspace `ApprovedWasmModule` row.
  - `CustomFieldExecutor.test_execute`:
    - Replaced the `not body.script_source.startswith("AGFzbQ")` bypass with `validate_script_source_safety(body.script_source, tier=str(body.tier), field="script_source")`, enforcing unconditional lone-surrogate rejection and tier-aware secret push-protection while keeping KAN-713 AAL2 freshness, metadata secret scanning, and `PROJECT` / `INVOKING_USER` scope clamping 100% intact.
    - Explicitly passed `allow_raw_bytecode=False` to `resolve_wasm_module_bytes`.
- **Target Module 2 (`kanban/custom_fields/service.py`):**
  - Added `validate_script_source_safety(script_source, *, tier="wasm", field="script_source")`:
    - Unconditionally executes `_check_surrogates_or_422` on `script_source` (never skipped for `"AGFzbQ"` or any prefix).
    - For non-Wasm tiers (`nsjail`, editable), unconditionally executes `enforce_secret_push_protection` on the full `script_source`.
    - For `wasm` tier, always scans `//` and `#` comment lines with `enforce_secret_push_protection`, and only treats non-comment code as base64 Wasm binary when it decodes strictly via `base64.b64decode(..., validate=True)` AND starts with the 8-byte WebAssembly v1 header (`b"\x00asm\x01\x00\x00\x00"`), while still scanning decoded UTF-8-decodable sections (`errors="replace"`) with `enforce_secret_push_protection`. Otherwise scans the raw `script_source` string unconditionally.
  - Wired `validate_script_source_safety` into both `CustomFieldDefinitionService.create_definition` and `CustomFieldDefinitionService.update_definition` (using `row.tier` when `payload.tier` is omitted on update).
- **Target Module 3 (`kanban/workflows/engine.py`):**
  - Replaced unbounded global `_WASM_BYTES_CACHE: dict[bytes, bytes]` with a tenant-isolated, bounded `OrderedDict[tuple[uuid.UUID, bytes], bytes]` LRU cache (`_WASM_BYTES_CACHE_MAX_ENTRIES = 64`, `_WASM_BYTES_CACHE_MAX_BYTES = 16 * 1024 * 1024`).
  - Added `_cache_wasm_bytes` (enforcing both max entry count and max cumulative byte cap via LRU eviction) and `invalidate_wasm_bytes_cache(workspace_id=None, wasm_module_sha256=None)`.
  - Updated `TransitionEngine._fetch_wasm_bytes` to key by `(workspace_id, sha_bytes)` and on cache hits verify active `ApprovedWasmModule.id` existence in PostgreSQL for that `workspace_id`, promoting MRU entries via `move_to_end` or evicting revoked entries fail-closed.
- **Security Regression Suite (`kanban/tests/workflows/test_sec_sndbx_011.py`):**
  - **Category 1 (Authorized Happy-Path Non-Regression):**
    - `test_sec_sndbx_011_positive_builtin_and_approved_wasm_custom_fields`: Built-in `echo_cvss` presets and workspace `ApprovedWasmModule` custom fields execute cleanly in `create_definition`, `update_definition`, `execute_for_issue`, and `test_execute`.
    - `test_sec_sndbx_011_positive_hooks_cache_sync_mutator_and_hookless_lifecycle`: Approved `sync_mutator` workflow hooks populate `(workspace_id, sha256)` cache, reuse active cache hits across transitions, commit `field_updates` atomically, and hookless `begin-work` / `complete-work` work identically.
  - **Category 2 (Exploit / Bypass Closure):**
    - `test_sec_sndbx_011_exploit_unapproved_raw_wasm_bytecode_blocked`: Unapproved raw base64 and hex Wasm with `wasm_module_sha256=None` fail closed (`404 WASM_MODULE_NOT_FOUND`) in `execute_for_issue` and `test_execute`.
    - `test_sec_sndbx_011_exploit_agfzbq_secret_and_surrogate_bypasses_blocked`: `"AGFzbQ\nAPI_KEY = ..."` (nsjail, wasm, tier-switch), Wasm binaries with embedded secrets in custom/data sections, comment-line secrets, truncated `"AGFzbQ=="`, and `"AGFzbQ\ud800"` lone surrogates fail closed (`422 SECRET_DETECTED_IN_PAYLOAD` / `422 INVALID_UTF8_SURROGATE`) across `create_definition`, `update_definition`, and `test_execute`.
    - `test_sec_sndbx_011_exploit_cross_tenant_wasm_cache_and_revocation`: Workspace A's cached Wasm module fails closed (`422 SYNC_HOOK_OUTPUT_INVALID`) when referenced by Workspace B without a Workspace B `ApprovedWasmModule` row, and deleting Workspace A's `ApprovedWasmModule` row invalidates the cache entry and blocks execution.
  - **Category 3 (Environment & Mode Compatibility Parity):**
    - `test_sec_sndbx_011_mode_parity_http_api_and_standalone_tier_b`: REST HTTP API create/patch parity and standalone `tier_b_sandbox_available=False` guard.
    - `test_sec_sndbx_011_service_lifecycle_and_editable_guard_parity`: Service CRUD by slug/UUID and editable field surrogate/secret parity.
  - **Category 4 (Resource, Concurrency & Boundary Limits):**
    - `test_sec_sndbx_011_boundary_lru_cache_eviction_and_invalidation`: Verifies `_WASM_BYTES_CACHE_MAX_ENTRIES` (64) LRU eviction, `max_bytes` cap, and scoped `invalidate_wasm_bytes_cache`.
    - `test_sec_sndbx_011_savepoint_force_rls_custom_fields_and_cache`: `SAVEPOINT`-isolated `kanban_app` with `FORCE ROW LEVEL SECURITY` verifying cross-workspace isolation.
- **Updated Legacy Unit Test Expectation (`kanban/tests/custom_fields/test_executor_unit.py`):**
  - Updated case `#9` in `test_execute_for_issue_tier_and_format_branches` where a mocked `0061736d01000000` definition with `wasm_module_sha256=None` previously assumed `allow_raw_bytecode=True`; now verifies unapproved raw hex fails closed with `WASM_MODULE_NOT_FOUND` and approved hex reaches `WasmRunError` (`TRAP_UNREACHABLE`).

## Verification Evidence
- `docs/qa/KAN-749/unit-test-results.txt`:
  - Custom fields & workflows (`-W error`, branch+statement coverage): **272 passed** in 168.77s (`kanban/custom_fields/executor.py` = **95%**, `kanban/custom_fields/service.py` = **99%**, `kanban/workflows/engine.py` = **97%**, TOTAL = **97%**).
  - Sandbox non-regression (`uv run pytest kanban/tests/sandbox/ -v` in clean worker matching `local_parallel_gate.py` `py-unit-fast`): **92 passed** in 5.21s.
- `docs/qa/KAN-749/build-check.txt`:
  - `uv run ruff check .`: All checks passed.
  - `uv run ruff format --check .`: 4288 files already formatted.
  - `uv run mypy kanban/custom_fields/ kanban/workflows/ kanban/tests/workflows/test_sec_sndbx_011.py kanban/tests/custom_fields/`: Success: no issues found in 38 source files.
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken.
  - `uv run python -m scripts.check_no_dashes --all`: Exited 0.
- `docs/qa/KAN-749/git-diff.patch`: Generated via `git show --format="" HEAD -- kanban/ > docs/qa/KAN-749/git-diff.patch`.
- `docs/qa/KAN-749/changed-files-manifest.txt`: SHA-256 manifest of all modified/created files verified via `sha256sum -c`.
