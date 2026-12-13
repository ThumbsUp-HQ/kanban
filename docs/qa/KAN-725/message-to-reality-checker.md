## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/app.py` | `L361-L380, L408-L417` | Primary Source |
| `kanban/security/ratelimit/decorator.py` | `L56-L108, L122-L128` | Primary Source |
| `kanban/security/ratelimit/pg.py` | `L35-L101` | Primary Source |
| `kanban/security/ratelimit/valkey.py` | `L3-L40, L48-L53, L87-L374, L380-L432, L440-L454` | Primary Source |
| `kanban/settings.py` | `L109-L123` | Primary Source |
| `kanban/tests/security/fakes.py` | `L32-L51, L63-L69, L76-L96, L105-L111` | Test |
| `kanban/tests/security/test_ratelimit_decorator.py` | `L289-L304` | Test |
| `kanban/tests/security/test_ratelimit_pg.py` | `L231-L267` | Test |
| `kanban/tests/security/test_sec_perim_002.py` | `L1-L678` | Test |

---

# Verification Proof Packet: KAN-725 (SEC-PERIM-002)

- **Ticket:** KAN-725 (`SEC-PERIM-002`, High, `CWE-400` / Operational Availability and Resource Exhaustion)
- **Branch:** `fix/KAN-725-ratelimit-lifecycle-valkey` (cleanly branched from `main` at `22393015`)
- **UI / API Scope:** Internal rate-limiter backend, runtime lifecycle, and configuration change (`ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`)

## Requirement-to-Implementation Mapping

1. **Eliminate Production Valkey 503 DoS (`kanban/security/ratelimit/valkey.py`, `kanban/security/ratelimit/decorator.py`, `kanban/settings.py`):**
   - Removed `_DeferredValkeyClient` stub from `kanban/security/ratelimit/decorator.py` (`build_rate_limiter`).
   - Implemented zero-dependency async RESP2 `AsyncRespValkeyClient` and `build_valkey_client` in `kanban/security/ratelimit/valkey.py` supporting `redis://`, `rediss://`, `valkey://`, and `valkeys://` URLs with ACL `AUTH`, `SELECT <db>`, strict TLS (`ssl.create_default_context()`), lock-serialized command execution, bounded connect/socket timeouts, stale-EOF reconnect retry, secret-safe `__repr__`, and clean `close()` / `aclose()`.
   - Added `Settings.valkey_url` (`AliasChoices("VALKEY_URL", "KANBAN_VALKEY_URL", "KB_VALKEY_URL", "valkey_url")`) in `kanban/settings.py` and wired `VALKEY_URL` resolution into `build_rate_limiter()` in `kanban/security/ratelimit/decorator.py`.
   - Verified in `kanban/tests/security/test_sec_perim_002.py::test_sec_perim_002_happy_path_live_valkey_and_lifespan_singleton` and `test_sec_perim_002_tls_and_resp_protocol_validation`.

2. **Eliminate Valkey Cluster `CROSSSLOT` Defect (`kanban/security/ratelimit/valkey.py`):**
   - Updated `ValkeyRateLimiter.build_window_keys()` to wrap rate-limit bucket prefixes in Valkey Cluster hash tags (`kb:rl:{<policy.name>:<key_hex>}`) so `curr_key`, `prev_key`, and `next_key` always map to the identical 14-bit CRC16-CCITT cluster slot (`valkey_hash_slot()`).
   - Updated `SLIDING_WINDOW_LUA` (`numkeys=2`, `KEYS = [curr_key, prev_key]`) and `_RESET_LUA` (`numkeys=3`, `KEYS = [curr_key, prev_key, next_key]`) so every accessed key is explicitly passed in `KEYS` without dynamic Lua key concatenation.
   - Updated `kanban/tests/security/fakes.py` (`FakeValkey`) to execute both explicit `KEYS` (`numkeys=2`/`3`) and legacy prefix calls seamlessly.
   - Verified in `kanban/tests/security/test_sec_perim_002.py::test_sec_perim_002_cluster_hash_tags_and_no_503_deferred_dos`.

3. **`KB_DATABASE_URL` Support and Removal of `/tmp/kb-pgsock` Production Fallback (`kanban/security/ratelimit/pg.py`):**
   - Updated `PgRateLimiter._get_engine()` to check `KANBAN_DATABASE_URL`, `KB_DATABASE_URL`, and `DATABASE_URL` in order.
   - Removed the implicit `/tmp/kb-pgsock` default completely from `kanban/security/ratelimit/pg.py`: production mode (or missing explicit `KB_TEST_PGHOST`) fails closed with `RuntimeError`.
   - Added `self._owns_engine` tracking and `async def close()` so lazily created engines can be disposed without closing caller-shared engines.
   - Verified in `kanban/tests/security/test_sec_perim_002.py::test_sec_perim_002_pg_kb_database_url_and_no_tmp_pgsock_in_production`.

4. **Lifecycle Singleton Wiring and Zero Per-Request Engine Leaks (`kanban/app.py`, `kanban/security/ratelimit/decorator.py`):**
   - Updated `lifespan()` in `kanban/app.py` to initialize `app.state.rate_limiter` once at startup (when not pre-configured), reusing shared `app.state.engine` / `session_factory` for `PgRateLimiter` or wiring `AsyncRespValkeyClient` when Valkey is configured, and calling `close()` cleanly during shutdown.
   - Added `_resolve_request_limiter()` in `kanban/security/ratelimit/decorator.py` so even when `lifespan()` is bypassed, `rate_limited` caches the resolved limiter onto `request.app.state.rate_limiter` on first use and reuses `app.state.engine` / `session_factory`, preventing per-request engine/connection pool creation.
   - Verified in `kanban/tests/security/test_sec_perim_002.py::test_sec_perim_002_lifespan_reuses_shared_pg_engine` and `test_sec_perim_002_decorator_singleton_caching` (at most 1 engine across 25 concurrent requests).

## Verification Evidence Summary

- **Feature Gate (`test_sec_perim_002.py -q -W error`):** 10 passed in 0.12s, 0 warnings.
- **Storage & URL Contracts (`test_storage_and_url_contracts.py -q`):** 11 passed in 4.26s.
- **Combined Rate-Limiter, Diagnostics, and Webhook Regression + Branch Coverage (`-q`):** 54 passed in 22.72s (`decorator.py` 99%, `pg.py` 100%, `valkey.py` 97%, `test_sec_perim_002.py` 99%, 98% total).
- **Static Gates (`docs/qa/KAN-725/build-check.txt` and `build-or-typecheck.txt`):** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` all exited 0 with zero errors or warnings.
