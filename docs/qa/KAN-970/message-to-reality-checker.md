# Reality Checker Verification Packet: KAN-970 (Round 5)

## First-Step Direct Read List (Exact Disk Line Counts)
1. `docs/qa/KAN-970/primary-source-excerpts.md` (**248 lines**, `EXCERPT_MISMATCHES=0`, `205` verbatim disk lines checked across all 13 security guards, incl. fixed `agent/providers/router.py:190-225`)
2. `docs/qa/KAN-970/unit-test-results.txt` (**512 lines**; summary, `EXIT=0`, all 7 module branch-coverage tables `>=95%`, and `validate-sparkle` `EXIT=0` are in **L1-L70**)
3. `docs/qa/KAN-970/build-check.txt` (**39 lines**; full `make check` 7/7, `EXIT=0`)
4. `docs/qa/KAN-970/manifest-verify.txt` (**25 lines**; raw `sha256sum -c` output, `0 FAILED`, `SHA256SUM_EXIT=0`)
5. `docs/qa/KAN-970/changed-files-manifest.txt` (**23 lines**; excludes itself and `manifest-verify.txt`)
6. `docs/qa/KAN-970/api-specialist-review.md` (preserved intact for fresh replacement against merged HEAD)
7. `docs/qa/KAN-970/ui-specialist-review.md` (`N/A - Non-UI Ticket`; `screenshots/ = N/A - Non-UI Ticket`)
8. Mandated test files:
   - `agent/tests/sparkle/test_sparkle_security.py` (**2019 lines**, 14 test functions)
   - `agent/tests/sparkle/test_latency_budget.py` (**154 lines**, 1 test function)
   - `agent/tests/sparkle/test_retrieval.py` (**544 lines**, 6 test functions)
   - `kanban/tests/ai_config/test_service.py` (**2033 lines**, 27 test functions)
   - `agent/tests/providers/test_router.py` (**905 lines**, 23 test functions)
   - `agent/tests/sparkle/test_router_endpoint.py` (**709 lines**, 11 test functions)

Use `read_file` with `StartLine` / `EndLine` on any file above to verify directly against HEAD.

## Environment & Non-UI Notes
- Read-only QA gate environment: zero destructive probes, configuration mutations, or load tests were run against the protected pre-production instance.
- All DB-backed tests and `validate-sparkle` ran strictly against isolated ephemeral `pgvector/pgvector:pg16` containers (`COMPOSE_PROJECT_NAME=kan970r5`, Unix socket `/tmp/kb-kan970r5-pgsock`, prefix `kanban_test_kan970r5`, torn down cleanly via `testdb_down.sh`) under non-superuser `kanban_app` and offline `FixtureLLMProvider`.
- `screenshots/`: `N/A - Non-UI Ticket` (pure backend/security hardening ticket).

## Fail-Closed Justifications for Residual Broad Handlers
1. **`agent/sparkle/pipeline.py:773`** (`with contextlib.suppress(Exception): await stream_iter.aclose()`): Executed inside the outer `finally:` solely to close the async stream iterator after streaming/error handling has already completed. It cannot mask budget or RLS failures: the `budget_enforcer.release(reservation)` block immediately follows at L776-L787 and runs only when `not reservation_finalized` (failed settlement keeps `reservation_finalized = True` so consumed tokens are never refunded).
2. **`agent/sparkle/retrieval.py:204`** (`except Exception: pass` around `SET LOCAL hnsw.iterative_scan = 'relaxed_order'`): Wrapped in a nested savepoint (`session.begin_nested()`) inside the read-only `app_rls_reader` transaction strictly for older pgvector compatibility where the GUC may not exist. On failure, only the savepoint rolls back; RLS context binding (`bind_rls_context`) and `app_has_object_capability(object_id, 1)` filtering remain enforced, leaking zero unauthorized documents.
3. **`agent/sparkle/retrieval.py:257`** (`except Exception as exc:`): Fails closed with `([], "empty")` (or `([], "timeout")` on `57014`/`statement_timeout`) and logs `type(exc).__name__`. Required by `test_retrieve_context_statement_timeout_and_db_error` and `test_sparkle_security.py`; zero snippets returned on any binding or driver failure.
4. **`agent/sparkle/router.py:92-94`** (`_resolve_sparkle_client_ip` returning `"unknown"` for non-mapping scope): Matches `kanban/security/client_ip.py` fail-closed contract; peerless callers share a single capped `60/60s` IP bucket instead of bypassing rate limits via unique keys or forwarding headers, while per-principal limiting (`30/60s`) runs first.

## Round-4 Security Fix: Cross-Residency Circuit-Breaker Failover (`agent/providers/router.py:190-225`)
Fixed the defect where an `OPEN` circuit breaker on Priority 0 (`local-eu`) allowed `first_candidate` to skip to Priority 1 (`cloud-us`) and lock failover to the cloud tier. `_select_eligible_from_candidates` now locks `primary_residency = sorted_candidates[0].residency_tier` **before** checking circuit breakers, raises `AllProvidersUnavailable(code="NO_PROVIDER_IN_RESIDENCY_TIER")` if no candidates exist in the locked tier or if all candidates in the locked tier have `OPEN` breakers, and never falls over across residency tiers. Verified by regression tests `test_provider_router_open_primary_breaker_never_fails_over_cross_residency` (`agent/tests/sparkle/test_sparkle_security.py:1270`) and `test_open_primary_skips_cloud_and_routes_to_same_tier_priority_2` (`agent/tests/providers/test_router.py:740`).

## Fresh Test, Coverage, CLI, and Static Check Results
- `docs/qa/KAN-970/unit-test-results.txt` (L1-L70, `COVERAGE_CORE=ctrace`, `-v -W error`, `EXIT=0`, isolated PG16 `kan970r5`, torn down cleanly; **ALL 7 modified modules >=95%**):
  - `AGENT_SPARKLE_EXIT=0`: `agent/sparkle/pipeline.py` **98%**, `agent/sparkle/retrieval.py` **99%**, `agent/sparkle/router.py` **97%**
  - `AGENT_PROVIDER_ROUTER_EXIT=0`: `agent/providers/router.py` **98%** (337 stmts, 3 miss, 104 branches, 6 partial; missing: `152-153, 179->183, 234->246, 279->exit, 331->316, 472`)
  - `KANBAN_AICONFIG_EXIT=0`: `kanban/ai_config/net_guard.py` **96%**, `kanban/ai_config/service.py` **95%**
  - `KANBAN_SSRF_EXIT=0`: `kanban/security/ssrf.py` **99%**
  - `LEGACY_COMPANION_EXIT=0`: `test_router_endpoint.py`, `test_sec_agent_002.py`, `test_sec_agent_003.py`, `test_sec_agent_005.py`, `test_sec_agent_013.py`, `test_probe_tool_call.py`, `test_validate_tool_call.py`, `test_validate_sparkle.py`
  - `VALIDATE_SPARKLE_EXIT=0`: `kanban-agent validate-sparkle --provider fixture --cassette tests/fixtures/ai/sparkle_cli_pkce_ldap.yaml --project KAN --as-user @adam` against non-superuser `kanban_app` (`TTFT: 20.3ms | Total: 20.4ms | Tokens: 32 in, 4 out | Valid: true | Status: ok | Breaker: CLOSED`)
- `docs/qa/KAN-970/build-check.txt` (L1-L39): `make check` 7/7 (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`), **`EXIT=0`**.
- Note: Third-party `.venv/.../google/genai/types.py` bytecode was precompiled prior to running `-W error` so its upstream docstring escape sequence did not raise a spurious Python 3.12 `SyntaxWarning` during collection.

## AST-Verified Case-Level Test Mapping
| Requirement / Security Invariant | Source Guard | Test File & Line | Test Function |
| :--- | :--- | :--- | :--- |
| Scrub prefix/suffix before 1,500/500 slice | `agent/sparkle/pipeline.py` | `agent/tests/sparkle/test_sparkle_security.py:291` | `test_pipeline_scrubs_secrets_straddling_prefix_and_suffix_boundaries` |
| Scrub chunk before 400-char cap under `kanban_app` RLS | `agent/sparkle/retrieval.py` | `agent/tests/sparkle/test_sparkle_security.py:380` | `test_retrieval_scrubs_before_400_char_cap_under_kanban_app_rls` |
| Retrieval scope & timeout/driver branches | `agent/sparkle/retrieval.py` | `agent/tests/sparkle/test_sparkle_security.py:595` | `test_retrieval_branches_and_scopes` |
| Budget `RLSContext` preserves OBO/credentials | `agent/sparkle/pipeline.py` | `agent/tests/sparkle/test_sparkle_security.py:781` | `test_budget_rls_context_preserves_obo_and_credentials` |
| `bind_rls_context` failure fails closed | `agent/sparkle/pipeline.py` | `agent/tests/sparkle/test_sparkle_security.py:851` | `test_pipeline_bind_rls_context_failure_fails_closed` |
| Settle failure never refunds consumed tokens | `agent/sparkle/pipeline.py:776` | `agent/tests/sparkle/test_sparkle_security.py:899` | `test_pipeline_settle_failure_does_not_refund_tokens` |
| Residency locked regardless of `air_gap_mode` | `agent/providers/router.py:190-225` | `agent/tests/sparkle/test_sparkle_security.py:1216` | `test_provider_router_locks_residency_regardless_of_air_gap_mode` |
| OPEN primary breaker never fails over cross-residency | `agent/providers/router.py:190-225` | `agent/tests/sparkle/test_sparkle_security.py:1270` | `test_provider_router_open_primary_breaker_never_fails_over_cross_residency` |
| OPEN Priority 0 skips cloud P1 and routes to same-tier P2 | `agent/providers/router.py:190-225` | `agent/tests/providers/test_router.py:740` | `test_open_primary_skips_cloud_and_routes_to_same_tier_priority_2` |
| `_is_candidate_available`, `_get_eligible_candidates`, egress denial, probe edges | `agent/providers/router.py:136-246,420-506` | `agent/tests/providers/test_router.py:770` | `test_router_remaining_coverage_branches` |
| Per-workspace `air_gap_mode` fails closed to `True` | `agent/sparkle/router.py` | `agent/tests/sparkle/test_sparkle_security.py:1299` | `test_sparkle_reads_workspace_air_gap_mode_and_fails_closed` |
| Fail-closed 30/60s principal & 60/60s IP + `"unknown"` bucket | `agent/sparkle/router.py:85-98` | `agent/tests/sparkle/test_sparkle_security.py:1461` | `test_sparkle_rate_limits_principal_ip_and_fail_closed` |
| RLS bind error returns `([], "empty")` + logs type | `agent/sparkle/retrieval.py:257-265` | `agent/tests/sparkle/test_sparkle_security.py:1578` | `test_retrieve_context_rls_bind_error_fails_closed_and_logs_type` |
| Surface-matched `COMMENT` vs `EDIT` capability under RLS | `agent/sparkle/router.py:78-83,280-283` | `agent/tests/sparkle/test_sparkle_security.py:1612` | `test_sparkle_surface_matched_capabilities_real_rls` |
| Statement timeout returns `timeout`; DB error returns `empty` | `agent/sparkle/retrieval.py:257-265` | `agent/tests/sparkle/test_retrieval.py:515` | `test_retrieve_context_statement_timeout_and_db_error` |
| `KAN-922` isolated `kanban_agent_runtime` secret pool | `kanban/ai_config/service.py:760-786` | `kanban/tests/ai_config/test_service.py:1630` | `test_unwrap_and_probe_via_isolated_agent_runtime_pool` |
| All 3 metadata IPs, 6to4/Teredo/NAT64, `ollama` air-gap | `kanban/ai_config/net_guard.py:48-62,131-157` | `kanban/tests/ai_config/test_service.py:1771` | `test_kan970_ollama_metadata_ssrf_and_net_guard_branches` |
| Air-gap blocks cloud-only candidates without fallback | `agent/providers/router.py:251-275` | `agent/tests/providers/test_router.py:170` | `test_case_8_air_gap_with_only_cloud_candidates_never_falls_back` |
| Required residency tier isolates failover | `agent/providers/router.py:190-225` | `agent/tests/providers/test_router.py:300` | `test_required_residency_tier_isolates_failover` |
| Latency budget 200 iterations | `agent/sparkle/pipeline.py` | `agent/tests/sparkle/test_latency_budget.py:61` | `test_case_10_latency_budget_200_iterations` |
| Unreadable resource returns 404; CSRF/413/SSE contract | `agent/sparkle/router.py` | `agent/tests/sparkle/test_router_endpoint.py:364` | `test_unreadable_resource_returns_404` |
