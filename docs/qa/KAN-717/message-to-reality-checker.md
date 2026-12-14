# Verification Proof Packet: KAN-717 (SEC-AGENT-012)

## Summary of Hardening Changes

1. `kanban/ai_config/net_guard.py`:
   - Added `_NAT64_PREFIX` (`64:ff9b::/96`), `_NAT64_LOCAL_PREFIX` (`64:ff9b:1::/48`), and `_unwrap_nat64_ip` to unwrap NAT64-embedded IPv4 addresses alongside `ip.ipv4_mapped` inside `is_hard_denied`. Any NAT64 address embedding a hard-denied or private/loopback IPv4 address (such as `64:ff9b::169.254.169.254`, `64:ff9b::127.0.0.1`, `64:ff9b::10.0.0.1`, or `64:ff9b:1::*`) is rejected fail-closed with `OLLAMA_METADATA_DENIED`.
   - Added `198.18.0.0/15`, `240.0.0.0/4`, `255.255.255.255/32`, and `fec0::/10` to `HARD_DENIED_NETWORKS` (aligned with `kanban/security/ssrf.py` reserved/site-local/broadcast blocks while preserving RFC 5737 / RFC 3849 test-net fixtures).
   - Wrapped `_resolve_ips` (`await loop.getaddrinfo(host, port)` and `await resolver(host, port)`) in `async with asyncio.timeout(_DNS_RESOLVE_TIMEOUT_SECONDS):` (`2.0` seconds), translating `TimeoutError` into `SSRFBlockedError(..., code="SSRF_BLOCKED")`.

2. `kanban/ai_config/service.py`:
   - Added `_validate_pinned_ip(raw_pinned, host)` and updated both `resolve_and_pin` call sites in `AIProviderConfigService.probe_provider` (the primary target pin and the Gemini `AQ.` Vertex Express fallback pin).
   - Removed the silent fallback to `127.0.0.1` on non-IP/unexpected values; `_validate_pinned_ip` validates concrete `IPv4Address`/`IPv6Address` or valid IP string values, verifies `not is_hard_denied(pinned_ip)`, and raises `SSRFBlockedError(..., code="SSRF_BLOCKED")` fail-closed otherwise.
   - Preserved authorized local/LAN Ollama probing (`http://127.0.0.1:11434`, `http://ollama.lan:11434` -> RFC1918/loopback) across normal and `air_gap_mode=True` paths.

3. Test Suites & Approved Legacy Mock Updates:
   - Created `kanban/tests/api/test_sec_agent_012.py` covering all 4 required categories: positive non-regression (local/LAN Ollama, cloud HTTPS, `FixtureLLMProvider`), negative security invariants (NAT64, `fec0::/10`, `240.0.0.0/4`, `255.255.255.255`, 2.0s DNS timeout, non-IP pin fail-closed without `127.0.0.1` coercion), environment/mode parity (`air_gap_mode`, `enforce_local_private_egress`, offline `kanban-agent` CLI `validate-echo`), and `SAVEPOINT`-isolated `kanban_app` `FORCE RLS` + concurrent probe isolation.
   - Updated `resolve_and_pin` `AsyncMock` `return_value` in `kanban/tests/ai_config/test_service.py`, `kanban/tests/api/admin/test_ai_providers_api.py`, and `kanban/tests/security/test_ai_provider_kek_enforcement.py` per coordinator approval (#87).

## Observed Verification Evidence

- Full test run (`KB_TEST_DB_PREFIX=kan717 uv run pytest kanban/tests/api/test_sec_agent_012.py agent/tests/ kanban/tests/ai_config/ kanban/tests/api/admin/test_ai_providers_api.py kanban/tests/security/test_ai_provider_kek_enforcement.py kanban/tests/api/test_sec_agent_009.py kanban/tests/api/test_sec_agent_010.py --cov=kanban.ai_config.net_guard --cov=kanban.ai_config.service --cov-report=term-missing -v`): **1275 passed, 0 failed** (`PYTEST_EXIT=0`).
  - `kanban/ai_config/net_guard.py`: **100%** coverage (194 stmts, 0 missed, 88 branches, 0 partial).
  - `kanban/ai_config/service.py`: **97%** coverage (684 stmts, 12 missed).
  - Combined targeted coverage: **98%**.
- Offline CLI verification (`uv run kanban-agent --help` and `uv run kanban-agent validate-echo --provider fixture --cassette tests/fixtures/ai/echo_stream_ok.yaml --prompt "KAN-717 CLI validation"`): exited `0` (`Valid: true | Status: ok`).
- Static gates (`docs/qa/KAN-717/build-check.txt`): `ruff check .` (0 errors), `ruff format --check .` (4237 files formatted), `mypy` (1717 files, 0 issues), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` (`NO_DASHES_EXIT=0`) all passed.
- Specialist reviews: `ui-specialist-review.md` = N/A, `api-specialist-review.md` = N/A.
