# KAN-962 Forensic QA Evidence Packet

**Ticket:** KAN-962 (`[SEC-AUTH-002] Enforce Proxy-Aware Client IP and Fail-Closed Atomic Rate Limits Across LDAP and OAuth`)
**Branch:** `fix/kan962-drift` (drift refresh on top of `main` `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`)
**Environment & Safety:** Read-only QA gate environment. All tests executed locally against hermetic `FakeValkey` doubles and an isolated `pgvector/pgvector:pg16` container (`COMPOSE_PROJECT_NAME=kan962r2`, `FORCE ROW LEVEL SECURITY`, torn down cleanly after execution). Zero destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`.
**Screenshots:** `screenshots/ = N/A - Non-UI Ticket` (see `docs/qa/KAN-962/ui-specialist-review.md`).
**Specialist Review Note:** `docs/qa/KAN-962/api-specialist-review.md` is preserved intact for fresh replacement against the final merged HEAD SHA.
**Manifest:** `docs/qa/KAN-962/changed-files-manifest.txt` tracks **17/17** SHA-256 entries (7 QA proof files, 7 target source modules, and 3 mandatory test files).

## First-Step Direct Read List

Read these exact files on disk first (line counts verified via `wc -l`):

- `docs/qa/KAN-962/primary-source-excerpts.md` (`L1-L250`, 250 lines) - generated programmatically straight from disk at `2f4733a04178ca20e13b07054f8cfeb84b44a3ef` (`VERIFIED_LINES=225`, `EXCERPT_MISMATCHES=0`): wildcard/`/0` rejection in `kanban/security/client_ip.py` (`L74-L83`), all 5 `fail_mode="closed"` `OAUTH_*` policies in `kanban/security/ratelimit/base.py` (`L145-L178`), fail-closed Lua reply validation in `kanban/security/ratelimit/valkey.py` (`L433-L456`), NFKC + `.strip().casefold()` + hostile Unicode rejection and fail-closed LDAP limit in `kanban/auth/ldap/router.py` (`L142-L170`, `L190-L204`, `L226-L234`), `_is_trusted_proxy_peer` in `kanban/oauth/server.py` (`L518-L547`), `enforce_device_rate_limit` + `Retry-After` clamp in `kanban/oauth/device.py` (`L81-L128`), and `_resolve_oauth_client_ip` + `bucket_ipv6=False` workload CIDR enforcement in `kanban/api/v1/oauth.py` (`L571-L584`, `L2173-L2184`).
- `docs/qa/KAN-962/api-specialist-review.md` (`L1-L28`, 28 lines) - preserved prior `backend-architect` `APPROVED` review (to be replaced fresh against merged HEAD).
- `docs/qa/KAN-962/build-check.txt` (`L1-L41`, 41 lines) - verbatim `make check` (`7/7`, `EXIT=0`: `ruff check .`, `ruff format --check .` 5102 files, `mypy` 1963 files, `lint-imports` 2 kept / 0 broken, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only` 139 migrations, single head `p6_72_customizable_rework_breaker_bounds`).
- `docs/qa/KAN-962/unit-test-results.txt` (`L1-L386`, 386 lines) - verbatim `COVERAGE_CORE=ctrace` branch-coverage run under `pytest -v -W error` across 17 test files on isolated PG16 (including `kanban/tests/contracts/test_storage_and_url_contracts.py` 11/11): **217 passed in 93.42s, 0 failed, 0 warnings, literal `EXIT=0`**. Branch coverage: `base.py` `100%`, `ldap/router.py` `98%`, `valkey.py` `98%`, `oauth/server.py` `97%`, `client_ip.py` `96%`, `oauth/device.py` `95%`, `api/v1/oauth.py` `89%` (`TOTAL` `93%`; all KAN-962 lines covered, `api/v1/oauth.py` gap reflects subsequent KAN-967 endpoint additions outside this ticket's rate-limit diff).
- `docs/qa/KAN-962/ui-specialist-review.md` (`L1-L1`, 1 line) - `N/A - Non-UI Ticket`.

Zero `git-diff.patch` read is needed in Turn 1.

## AST-Verified Case-Level Test Mapping

| Case Type | DoD Requirement | Exact Test Function (`path::name`) | AST Lines |
| :--- | :--- | :--- | :--- |
| Negative | Wildcard `*` and `/0` CIDR rejection in trusted proxy parsing | `kanban/tests/auth/test_ldap_ratelimit.py::test_parse_trusted_networks_rejects_wildcards_and_zero_prefix` | `L110-L133` |
| Boundary | NFKC normalization, lone surrogate & control-char rejection | `kanban/tests/auth/test_ldap_ratelimit.py::test_normalize_ldap_username_nfkc_and_hostile_chars` | `L136-L158` |
| Positive / Negative | Trusted proxy IP resolution and spoofed `X-Forwarded-For` rejection (LDAP) | `kanban/tests/auth/test_ldap_ratelimit.py::test_ldap_trusted_proxy_and_spoofed_xff_rejection` | `L162-L198` |
| Positive | NFKC bucket equivalence across primary and alias LDAP login routes | `kanban/tests/auth/test_ldap_ratelimit.py::test_ldap_nfkc_bucket_equivalence_and_alias_route` | `L202-L238` |
| Negative | Missing `app.state.rate_limiter` and Valkey outage fail closed (`503`) | `kanban/tests/auth/test_ldap_ratelimit.py::test_ldap_missing_limiter_and_valkey_outage_fail_closed` | `L242-L281` |
| Negative | Hostile Unicode username rejected with `400` | `kanban/tests/auth/test_ldap_ratelimit.py::test_ldap_hostile_username_rejected_with_400` | `L285-L295` |
| Boundary | Concurrent async burst atomicity (LDAP) | `kanban/tests/auth/test_ldap_ratelimit.py::test_ldap_concurrent_async_burst_atomicity` | `L299-L319` |
| Negative | `fail_mode="open"` preserves original backend exception | `kanban/tests/auth/test_ldap_ratelimit.py::test_valkey_fail_open_preserves_backend_exception` | `L323-L334` |
| Boundary | `Retry-After` clamped `>= 1` and LDAP router error/helper branches | `kanban/tests/auth/test_ldap_ratelimit.py::test_ldap_retry_after_clamped_and_router_edge_branches` | `L338-L444` |
| Negative | Removed unbounded in-memory `_history` / `_failed_attempts` dicts | `kanban/tests/oauth/test_oauth_ratelimit.py::test_no_unbounded_in_memory_dicts_remain` | `L156-L173` |
| Negative | `_is_trusted_proxy_peer` rejects wildcards and `/0` CIDRs | `kanban/tests/oauth/test_oauth_ratelimit.py::test_oauth_is_trusted_proxy_peer_rejects_wildcards_and_zero_prefix` | `L176-L190` |
| Negative | All 6 OAuth routes fail closed (`503`) when limiter missing or broken | `kanban/tests/oauth/test_oauth_ratelimit.py::test_all_six_oauth_routes_fail_closed_when_limiter_missing_or_broken` | `L194-L239` |
| Positive | All 6 OAuth routes use trusted proxy IP and `CRYP-03` HMAC keying | `kanban/tests/oauth/test_oauth_ratelimit.py::test_all_six_oauth_routes_use_trusted_proxy_ip_and_cryp03_keys` | `L243-L285` |
| Negative | Valid device code lookup/activation does not reset IP brute-force bucket | `kanban/tests/oauth/test_oauth_ratelimit.py::test_device_valid_code_does_not_reset_ip_brute_force_bucket` | `L289-L355` |
| Boundary | Device spoofed XFF rejection and concurrent async burst atomicity | `kanban/tests/oauth/test_oauth_ratelimit.py::test_device_spoofed_xff_and_concurrent_burst_atomicity` | `L359-L378` |
| Boundary | Registration limiter atomic burst and sync fail-closed `503` | `kanban/tests/oauth/test_oauth_ratelimit.py::test_registration_rate_limiter_atomic_burst_and_fail_closed` | `L382-L411` |
| Positive / Negative | Exact IPv6 `/128` workload CIDR check without `/64` bucketing | `kanban/tests/oauth/test_oauth_ratelimit.py::test_workload_cidr_uses_exact_ipv6_without_64_bucketing` | `L415-L508` |
| Negative | Spoofed XFF traversal across trusted proxy hops | `kanban/tests/security/test_client_ip.py::test_case_04_xff_spoof_and_trusted_traversal` | `L34-L57` |
| Boundary | IPv6 `/64` subnet bucketing for rate-limit keys | `kanban/tests/security/test_client_ip.py::test_case_05_ipv6_rotation_subnet_bucketing` | `L60-L82` |
| Positive | Valkey sliding-window rate-limit positive contract | `kanban/tests/security/test_ratelimit_valkey.py::test_case_02_valkey_positive_sliding_window` | `L32-L47` |
| Positive | Shared contract parity across PG and Valkey backends | `kanban/tests/security/test_ratelimit_valkey.py::test_shared_contract_pg_and_valkey` | `L130-L154` |
| Positive | Frozen `CRYP-03` HKDF and storage/URL contract parity (11/11) | `kanban/tests/contracts/test_storage_and_url_contracts.py::test_frozen_hkdf_and_aes_gcm_aad_kat_vectors` | `L690-L736` |

## Current Line-Number Drift Summary (Since `85d68746d`)

Subsequent merge `KAN-967` modified `kanban/api/v1/oauth.py`, `kanban/oauth/device.py`, and `kanban/oauth/server.py`. All KAN-962 invariants were re-verified intact at `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`:

- `kanban/security/client_ip.py` (219 lines): `_is_overbroad_network` (`L27, L66, L81`), wildcard rejection (`L74`), `resolve_client_ip` (`L185`).
- `kanban/security/ratelimit/base.py` (178 lines): all 5 `OAUTH_*` policies declare `fail_mode="closed"` (`L145-L178`).
- `kanban/security/ratelimit/valkey.py` (482 lines): `fail_mode == "closed"` wrapping and Lua reply check (`L433-L456`).
- `kanban/auth/ldap/router.py` (462 lines): `_normalize_ldap_username` (`L142-L170`), fail-closed `RATE_LIMIT_UNAVAILABLE` (`L190-L204`), `resolve_client_ip` (`L226-L234`), zero `request.client.host` reads.
- `kanban/oauth/server.py` (994 lines): `_is_trusted_proxy_peer` shifted to `L518-L547` (zero `_history`, zero `raw_proxies == "*"`).
- `kanban/oauth/device.py` (1515 lines): `enforce_device_rate_limit` shifted to `L81-L128` (zero `_failed_attempts`, zero `clear_failed_attempts`).
- `kanban/api/v1/oauth.py` (3342 lines): `_resolve_oauth_client_ip` at `L571-L584`, `bucket_ipv6=False` workload CIDR enforcement shifted to `L2173-L2184`, zero `request.client.host` reads.

## Additional Proof Artifacts

- `docs/qa/KAN-962/git-diff.patch` - refreshed scoped diff against `1b50ab3bd^1..2f4733a04178ca20e13b07054f8cfeb84b44a3ef` for KAN-962 files (excluding `docs/qa`)
- `docs/qa/KAN-962/changed-files-manifest.txt` - SHA-256 manifest recomputed last across all 17 entries (7 QA proof files + 7 target modules + 3 mandatory test files)
