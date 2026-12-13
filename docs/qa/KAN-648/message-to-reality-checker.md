## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/llms_txt.py` | `L14-L947` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_002.py` | `L1-L341` | Test |

---

# Forensic Verification Orientation: KAN-648 (`SEC-OPSIO-002`)

## Summary of Hardening
`SEC-OPSIO-002` (`CWE-400` / `A05:2021`, High) caused unauthenticated floods on `/llms-skills` and `/llms-skills/{slug}.md` to repeatedly read `keyring.json`, execute HKDF-SHA256 (`derive_subkey`), and materialize `Ed25519PrivateKey` in RAM before checking `_SKILL_SIGNATURE_CACHE`, and caused `standalone` / `standalone_embedded_pg` deployments without `MASTER_KEK` to fail open with an ephemeral key instead of returning HTTP 503.

## Requirements Mapping
1. **Pre-Cache Source Fingerprint -> `key_id` Resolution (`kanban/ops/llms_txt.py`)**:
   - Added `_MAX_KEY_ID_CACHE_ENTRIES` (`16`), `_SOURCE_KEY_ID_CACHE`, `_kek_fingerprint`, `_stat_keyring_descriptor`, `_resolve_env_kek_descriptor`, and `_resolve_source_descriptor`.
   - `sign_skill_asset` resolves a lightweight, non-secret source fingerprint (from `key_material.master_kek` digest, env var payload digest, or `os.lstat` metadata on valid regular non-symlink `0600`/`0400` keyrings) and checks `_SOURCE_KEY_ID_CACHE` + `_SKILL_SIGNATURE_CACHE` BEFORE any `load_key_material()`, `derive_subkey()`, or `Ed25519PrivateKey.from_private_bytes()` call.
   - `llms_skills_index_endpoint` and `llms_skill_endpoint` record the active public `key_id` on `request.app.state.llms_signing_key_id`, while cache rotation/tampering (`chmod 0644`, symlink replacement, or new keyring file/KEK) misses the descriptor cleanly and re-derives or fails closed.
   - `clear_skill_signature_cache()` clears both `_SKILL_SIGNATURE_CACHE` and `_SOURCE_KEY_ID_CACHE`.
2. **Standalone & `standalone_embedded_pg` Fail-Closed Mode Guard (`kanban/ops/llms_txt.py`)**:
   - Added `_FAIL_CLOSED_DEPLOYMENT_MODES = frozenset({"production", "standalone", "standalone_embedded_pg"})` and updated `_is_production_fail_closed(settings)` so missing `MASTER_KEK` raises `KeyMaterialError` (HTTP `503 SIGNING_KEY_UNAVAILABLE`) across `production`, `standalone`, and `standalone_embedded_pg` both outside pytest and when explicitly configured inside pytest.
3. **Mandatory 4-Case Test Suite (`kanban/tests/ops/test_sec_opsio_002.py`)**:
   - Case 1: Authorized standalone keyring happy-path across `/api/v1/system/skills`, `/llms-skills`, and `/llms-skills/{slug}.md`.
   - Case 2a & 2b: Flood verification proving 0 disk reads (`load_key_material`), 0 `derive_subkey` HKDF calls, and 0 `Ed25519PrivateKey` instantiations after cache fill, plus HTTP 503 / `KeyMaterialError` fail-closed checks in `standalone` and `standalone_embedded_pg`.
   - Case 3: Disk rotation detection, `0644`/symlink fail-closed rejection, env var caching, incomplete env failure, and pytest fallback parity.
   - Case 4: Bounded `_MAX_KEY_ID_CACHE_ENTRIES` LRU eviction, zero secret bytes in caches, and 404 bypass of signing.

## Verification Results
- **Test Execution (`docs/qa/KAN-648/unit-test-results.txt`)**: `28 passed in 39.00s` (`0` warnings, `TESTS_EXIT=0`) across `kanban/tests/ops/test_sec_opsio_002.py`, `kanban/tests/api/test_llms_txt.py`, and `kanban/tests/contracts/test_storage_and_url_contracts.py`. Branch+statement coverage: `kanban/ops/llms_txt.py` **98%**, `kanban/tests/ops/test_sec_opsio_002.py` **100%**, combined **99%**.
- **Static Gates (`docs/qa/KAN-648/build-check.txt`)**: `ruff check .`, `ruff format --check .` (3790 files), `mypy` (1583 files, 0 errors), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0` (`STATIC_GATES_EXIT=0`).
- **Visual Screenshots**: `N/A - Non-UI Ticket (pure internal backend/DB/CLI/infrastructure security hardening with zero UI changes)`.
- **Specialist Reviews**: `docs/qa/KAN-648/ui-specialist-review.md` and `docs/qa/KAN-648/api-specialist-review.md` recorded as `N/A - Non-UI / Non-API Internal Ticket`.
