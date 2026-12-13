## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/providers/gemini.py` | `L46-L1019` | Primary Source |
| `agent/providers/net_guard.py` | `L5-L62, L69-L284` | Primary Source |
| `agent/providers/openai_provider.py` | `L53-L839` | Primary Source |
| `agent/tests/test_sec_agent_006.py` | `L1-L1460` | Test |
| `agent/validation/service.py` | `L32-L1202` | Primary Source |

---

# Forensic Verification Orientation for KAN-720 (SEC-AGENT-006)

## Vulnerability Summary (CWE-918)
`OpenAIProvider`, `GeminiProvider`, and `AgentValidationService` previously validated configured `base_url` values with static literal-IP syntax checks only (`_validate_openai_base_url`, `_check_custom_base_url`) or ran Phase 1 DNS checks in `AgentValidationService._check_sdk_network_policy` and discarded the resolved IP before Phase 2 SDK execution. An attacker able to configure a `base_url` and control DNS records or trigger DNS rebinding between requests or validation phases could pivot to host loopback (`127.0.0.1`, `::1`), RFC 1918 / ULA private networks, or cloud metadata (`169.254.169.254`, `fd00:ec2::254`).

## Additive Hardening Applied
1. **Shared Pinning Transport (`agent/providers/net_guard.py`):**
   - Added `resolve_and_pin_egress`, `PinnedEgressTransport(httpx.AsyncBaseTransport)`, `EgressPolicy`, `build_pinned_transport`, and `unwrap_provider_error`.
   - On every outbound HTTP/HTTPS request, `PinnedEgressTransport.handle_async_request` validates scheme (`http`/`https` only), rejects userinfo and empty hosts, runs `resolve_and_pin_egress` at request time (blocking `HARD_DENIED_NETWORKS` unconditionally and blocking `PRIVATE_LAN_NETWORKS` across all DNS answer records on cloud endpoints unless private IPs / `LOCAL_AND_PRIVATE_CIDRS` are permitted), rewrites `request.url` to connect directly to the pinned IP, and preserves the original `Host` header, `request.stream`, and TLS `sni_hostname` extension.
2. **OpenAI & Gemini Provider Wiring (`agent/providers/openai_provider.py`, `agent/providers/gemini.py`):**
   - Attached `PinnedEgressTransport` by default via `build_pinned_transport` in `OpenAIProvider.__init__` and `GeminiProvider.__init__` (plus optional `resolver`, `allowed_cidrs`, `allow_private_ips` parameters for explicit policy & hermetic testing while preserving legacy `MockTransport` / `CassetteTransport` tests when `resolver` and policy overrides are unset).
   - Stripped trailing dots on host checks in `_validate_openai_base_url` and `_check_custom_base_url`, invoked `_check_custom_base_url` consistently across `GeminiProvider` RPCs (`stream_complete`, `generate_structured`, `chat_turn`, `probe_tool_call`, `embed_batch`, `health_probe`), and preserved `EgressDenied` / `ProviderError` across SDK error wrappers via `unwrap_provider_error`.
3. **Validation Service Phase 1 -> Phase 2 Continuity (`agent/validation/service.py`):**
   - Updated `_check_sdk_network_policy` to enforce `resolve_and_pin_egress` with private-IP blocking on cloud URLs and `LOCAL_AND_PRIVATE_CIDRS` on local/air-gapped endpoints.
   - Updated `_construct_sdk_provider` and `_default_build_provider` (`_build_ollama_provider`, `_build_openai_provider`, `_build_gemini_provider`) to forward `self._resolver` and `air_gap_active` policy into Phase 2 providers so DNS rebinding between Phase 1 and Phase 2 is blocked fail-closed (`status="policy_violation"`, `ExitCode.SCHEMA_OR_POLICY_VIOLATION`) and releases budget reservations cleanly.

## Verification Artifacts
- `agent/tests/test_sec_agent_006.py`: 25 tests across Positive happy paths (OpenAI, Gemini, HTTP local, `FixtureLLMProvider`), Negative `SEC-AGENT-006` exploits (request-to-request and Phase 1 -> Phase 2 DNS rebinding, multi-record DNS smuggling, scheme/userinfo/trailing-dot/`localhost` smuggling, air-gap `.internal` public-IP escape, `GeminiProvider` method parity), Environment/Mode parity (local loopback HTTP, air-gap local OpenAI, dynamic `_resolver`), and Resource/Concurrency boundaries (concurrent isolation, system `getaddrinfo`, PG `SAVEPOINT`-isolated `FORCE ROW LEVEL SECURITY` validation rollback).
- `docs/qa/KAN-720/unit-test-results.txt`: Standalone 25/25 passed (`-q -W error`, 0 warnings), CLI help smoke check, and 529/529 passed across `agent/tests/` and `kanban/tests/` regression suites with statement+branch coverage: `net_guard.py` 98%, `validation/service.py` 98%, `openai_provider.py` 95%, `gemini.py` 95%, `test_sec_agent_006.py` 98% (96% total).
- `docs/qa/KAN-720/build-check.txt`: All 5 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`) passed with exit code 0.
- `docs/qa/KAN-720/ui-specialist-review.md` & `docs/qa/KAN-720/api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
