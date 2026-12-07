# Verification Packet for KAN-829 (SEC-DOMAIN-010)

- **Branch:** `fix/KAN-829-query-cursor-signer-buckets` (branched cleanly from `e815794a`)
- **Vulnerability:** `SEC-DOMAIN-010` (`CWE-798`) - Workspace-wide principal enumeration in view query engine and hardcoded default HMAC cursor secrets.

## Implemented Fixes

1. **Project-Scoped Principal Filtering in View Assignee Buckets (`kanban/services/query_engine.py`):**
   - Updated `_fetch_assignee_buckets(session, workspace_id, project_id)` (and `_fetch_axis_buckets`) to join `EffectiveResourceAccess` and restrict buckets strictly to `ACTIVE` `USER`/`AGENT` principals holding `Capability.VIEW` (`(allow_mask & 1) = 1` and `(deny_mask & 1) = 0`) on `project_id`, preventing single-project viewers from enumerating workspace-wide principals, private-project members, `DISABLED` principals, or `GROUP`s.

2. **HKDF-Derived Cursor HMAC Keys & Removal of Hardcoded Fallbacks (`kanban/services/query_engine.py`, `kanban/services/search.py`, `kanban/services/activity_feed.py`):**
   - Removed all hardcoded cursor signing defaults (`_DEFAULT_SIGNING_KEY`, `_DEFAULT_CURSOR_KEY`, `_DEFAULT_CURSOR_SECRET`).
   - Added `resolve_cursor_hmac_key` in `kanban/services/query_engine.py` resolving `SESSION_HMAC_KEY` from `load_key_material()` or `KANBAN_SESSION_HMAC_KEY` / `KB_SESSION_HMAC_KEY_B64` / `KB_SESSION_HMAC_KEY` (failing closed outside `PYTEST_CURRENT_TEST` with HTTP `500 KEY_MATERIAL_UNAVAILABLE`, and using a per-process CSPRNG `secrets.token_bytes(32)` under pytest when unconfigured), then deriving purpose-separated 32-byte subkeys via `derive_subkey(root_key, purpose)`:
     - `cursor/query-engine-v1` (`encode_query_cursor`, `decode_query_cursor`)
     - `cursor/search-v1` (`search._get_signing_key`, returning `bytes`)
     - `cursor/activity-feed-v1` (`activity_feed._get_cursor_secret`)
   - Preserved explicit `secret_key` overrides in `encode_query_cursor` / `decode_query_cursor` for deterministic caller-supplied signing tests.

3. **Security Regression Suite & Test Alignment (`kanban/tests/api/test_sec_domain_010.py`):**
   - Aligned `test_search.py` and `test_activity_feed.py` cursor secret unit checks to verify HKDF derivation from `KANBAN_SESSION_HMAC_KEY`.
   - Added 4 standalone tests (`4 passed in 3.51s`, `-q -W error`) in `kanban/tests/api/test_sec_domain_010.py` covering Positive assignee bucket + cursor pagination, Exploit closure of private/disabled/GROUP principal enumeration + legacy hardcoded cursors + missing-key `500` fail-closed, Mode/keyring parity (`KANBAN_KEYRING_FILE` vs env across standalone/production), and Boundary checks.

## Verification Summary

- **Standalone suite:** `uv run pytest kanban/tests/api/test_sec_domain_010.py -q -W error` -> `4 passed in 3.51s`
- **Predicate compiler timing suite:** `uv run pytest kanban/tests/services/test_predicate_compiler_fts_hnsw.py -q -W error` -> `12 passed in 0.74s`
- **Combined 10-suite regression (`unit-test-results.txt`):** `55 passed in 77.10s (0:01:17)` with 0 warnings (`-W error`)
- **Branch + Statement Coverage:**
  - `kanban/services/activity_feed.py`: `97%`
  - `kanban/services/query_engine.py`: `97%`
  - `kanban/services/search.py`: `95%`
  - `kanban/tests/api/test_sec_domain_010.py`: `100%`
  - Combined TOTAL: `97%`
- **Static Gates (`build-check.txt` / `build-or-typecheck.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all` all exit `0`.
- **Open Coordinator Items:** `api-specialist-review.md` and `ui-specialist-review.md` require coordinator-level `invoke_subagent`.
