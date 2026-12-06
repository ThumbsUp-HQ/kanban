# Message to Reality Checker - KAN-617

## Ticket Summary
- **Ticket:** KAN-617 - `[KB-CI-WASM-CACHE]` Cache Compiled Wasmtime Modules by SHA-256 & Decouple JIT Compile Time from 500ms Execution Timeout in Dry-Run Hooks
- **Branch:** `feat/KAN-617`
- **Scope Classification:** **Non-UI / Non-API** internal sandbox runtime and workflow dry-run execution change. No REST/WebSocket/MCP schemas, endpoints, or frontend UI surfaces were added or altered. Therefore, UI Specialist and API Specialist reviews are not applicable to this ticket.

## Summary of Changes
1. **`kanban/sandbox/wasm_runner.py`**:
   - Bounded `_ModuleLRU` strictly to `_MODULE_CACHE_MAXSIZE = 64` (down from 128) and keyed entries by `(engine_id, wasm_sha256)` (`ModuleCacheKey = tuple[int, bytes]`) so compiled `wasmtime.Module` objects are reused without re-JIT while remaining isolated per Wasmtime engine.
   - Consolidated compilation and ABI/import/export/memory validation into `_compile_and_validate_module` + `_validate_compiled_module_abi` so cache hits in both `validate_module` and `get_or_compile_module` bypass re-compilation.
   - Added public cache inspection helpers `clear_module_cache()`, `is_module_cached(wasm_sha256)`, and `"cache_maxsize": 64` in `get_diagnostics_snapshot()`.
   - Factored `_execute_compiled_module` so the 500ms execution wall-clock timeout and epoch deadline start strictly around guest `Linker.instantiate` + exported function calls (`kb_alloc` and `kb_run`), decoupling Cranelift JIT compilation from the execution stopwatch in both `run_sync` and async `run` while strictly preserving `<= 50_000_000` fuel and `<= 32 MiB` linear memory limits.
2. **`kanban/workflows/dry_run.py`**:
   - Pre-warms the `(engine_id, wasm_sha256)` module LRU via `runner.get_or_compile_module(wasm_bytes)` before starting `t0 = time.perf_counter()`, and invokes `runner.run_sync` with full `WasmRunLimits()` (`timeout_ms=500`, `max_fuel=50_000_000`, `max_memory_bytes=33_554_432`) so JIT compilation is decoupled from the 500ms execution stopwatch under xdist load while preserving cumulative sync budget enforcement.
3. **`kanban/tests/sandbox/test_wasm_runner.py` & `kanban/tests/workflows/test_dry_run.py`**:
   - Positive cache reuse & dry-run commit test (`test_dry_run_reuses_cached_wasm_module_by_sha256`): verifies repeated dry-run calls reuse cached `wasmtime.Module` by SHA-256 with zero re-JIT and deterministically return `would_commit is True`.
   - Negative hostile infinite-loop fuel exhaustion test (`test_dry_run_infinite_loop_fuel_exhaustion_fails_closed` + `test_infinite_loop_fuel_exhaustion`): verifies hostile infinite-loop WASM modules trap deterministically on `<= 50M` fuel (`fail_closed` -> `would_commit is False`).
   - Boundary LRU eviction test (`test_module_lru_boundary_maxsize_64_eviction`): inserts 80 distinct compiled WASM modules and verifies cache size remains strictly capped at `maxsize=64`, oldest 16 entries are evicted, and most recent 64 entries hit cache without re-JIT.
   - Decoupled JIT compilation vs execution timeout test (`test_jit_compile_time_decoupled_from_execution_timeout`): verifies 80ms simulated cold JIT compilation does not trip a 25ms execution timeout in `run_sync` or `run`.

## Definition of Done to Proof File Mapping
| DoD Requirement | Proof File |
| :--- | :--- |
| Full code and test diff (`git diff main...HEAD` on code/tests) | `docs/qa/KAN-617/git-diff.patch` |
| Bounded LRU (`maxsize=64`) keyed by `(engine_id, wasm_sha256)` + decoupled 500ms execution timeout around `Linker.instantiate` + guest call | `docs/qa/KAN-617/git-diff.patch` |
| Positive module-cache & dry-run commit test, negative infinite-loop fuel exhaustion test, boundary `maxsize=64` LRU eviction test, >=95% coverage on touched modules, and 20x stress loop of `test_dry_run_pipeline_steps_and_rowcount_invariance` | `docs/qa/KAN-617/unit-test-results.txt` |
| Clean `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes`, `check-migrations`) exit code 0 | `docs/qa/KAN-617/build-check.txt` |
| SHA-256 integrity manifest verified with `sha256sum -c` | `docs/qa/KAN-617/changed-files-manifest.txt` |
