# API Specialist Gate Review - KAN-619

- **Ticket:** `KAN-619` (`[KB-SANE-HARDWARE-CTX] Hardware-Aware Context Window Policy & Exclusion Gates`)
- **Branch / Commit Reviewed:** `feat/KAN-619` (`dff31173bf2ecca976e78551ef3441049fe86720`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Date:** 2026-12-05

## 1. Scope & Artifacts Inspected

1. `kanban/ai_config/model_capabilities.py` (lines 1-589)
2. `kanban/ai_config/service.py` (lines 680-1447)
3. `kanban/ai_config/net_guard.py` (lines 1-250)
4. `kanban/api/v1/admin/ai_schemas.py` (lines 1-344)
5. `kanban/api/v1/admin/ai_providers.py` (lines 1-500)
6. `agent/providers/base.py` (lines 1-705)
7. `agent/providers/ollama.py` (lines 60-1439)
8. `agent/providers/openai_provider.py` (lines 1-1231)
9. `agent/providers/gemini.py` (lines 1-1007)
10. `agent/harnesses/context_compressor.py` (lines 1-449)
11. `agent/harnesses/in_app_sdk.py` (lines 750-1657)
12. `agent/gates/runner.py` (lines 515-670)
13. `agent/validation/service.py` (lines 1-1327)
14. `agent/validation/canary.py` (lines 1-503)
15. `agent/tests/harnesses/test_context_compressor.py` (lines 1-564)
16. `docs/qa/KAN-619/contract-sample.json`, `docs/qa/KAN-619/unit-test-results.txt`, and `docs/qa/KAN-619/build-check.txt`

---

## 2. Architectural & Security Audit

### 2.1 Direct Ollama Context Resolution, Bearer Auth & OOM Step-Down (`ollama.py`, `model_capabilities.py`, `service.py`)

- **Auto Default (`num_ctx: None`) & Env Override:** `OllamaSettings.num_ctx` (`agent/providers/ollama.py:134-136`) now defaults to `None` (`auto`), while preserving explicit `KANBAN_OLLAMA_NUM_CTX` / `OLLAMA_NUM_CTX` env overrides (`lines 167-181`) and optional `max_context_tokens` operator caps (`lines 137-139`).
- **Authenticated Proxy Support:** Both `OllamaProvider._resolve_target` (`ollama.py:463-466`) and `AIProviderConfigService._probe_ollama_models` (`service.py:765-767`) inject `Authorization: Bearer <api_key>` when `api_key` is configured, scrubbed from `__repr__` and error responses (`ollama.py:706-713`).
- **Hardware-Aware Precedence (`compute_ollama_effective_ctx` in `model_capabilities.py:251-320`):**
  1. Explicit `pinned_num_ctx` (capped by `user_cap` / `oom_ceiling`) -> `send_explicit_num_ctx=True`, `source="pinned"` (or `"oom_stepdown"`).
  2. Active warm slot via `GET /api/ps` (`slot_ctx >= 16_384` and `not cpu_spill` where `cpu_spill` checks `0 < size_vram < size`) -> preserves the loaded runner slot without reload (`send_explicit_num_ctx=False` when uncapped; `True` only when `user_cap < slot_ctx`), `source="ps_active_slot"`.
  3. `<24 GiB` `4k` floor rescue (`slot_ctx <= 4_096` and `native_max_ctx >= 16_384` from `POST /api/show`) -> upgrades to `min(32_768, native_max_ctx)` (capped by `user_cap`), `send_explicit_num_ctx=True`, `source="rescue_4k_floor"`.
  4. Modelfile `PARAMETER num_ctx >= 16_384` (`parse_modelfile_num_ctx`) -> preserves Modelfile setting with `send_explicit_num_ctx=False` when uncapped, `source="modelfile_num_ctx"`.
  5. Cold stock `>128k` safety cap (`native_max_ctx > 131_072`) -> caps at `131_072` (`COLD_STOCK_SAFE_CAP_CTX`) to prevent `256k x OLLAMA_NUM_PARALLEL` VRAM allocation failure, `send_explicit_num_ctx=True`, `source="cold_stock_128k_cap"`.
  6. `native_max_ctx <= 131_072` -> `effective_ctx = min(native_max_ctx, cap)`, `send_explicit_num_ctx=True`.
- **Wire Payload Omission:** Verified in `OllamaProvider.chat_turn` (`ollama.py:880-881`), `OllamaProvider.generate_structured` (`ollama.py:1261-1262`), and `InAppSdkHarness._run_inner` (`in_app_sdk.py:1492-1494`): when `send_explicit_num_ctx` is `False` and `raw_num_ctx` is `None`, `"num_ctx"` is completely omitted from `payload["options"]`, preventing unnecessary Ollama runner reloads.
- **HTTP 500 OOM Step-Down Ladder:** `OOM_STEPDOWN_LADDER = (131_072, 65_536, 32_768, 16_384)` (`model_capabilities.py:50`). On HTTP `500` matching `OOM_ERROR_MARKERS` (`requires more system memory`, `out of memory`, `cudamalloc`, `ggml`, `unable to allocate`), `_try_oom_stepdown` (`ollama.py:680-704`) steps `payload["options"]["num_ctx"]` down strictly above `min_output_tokens`, caches the ceiling in `_oom_ceiling[(base_url, model)]`, and retries cleanly within the turn deadline.

### 2.2 Open WebUI -> Ollama Proxy Normalization, Isolation & SSRF Defense (`openai_provider.py`, `service.py`, `model_capabilities.py`)

- **URL Normalization & HTML 200 Fallback:** `normalize_openai_models_urls` (`model_capabilities.py:323-351`) handles `http://host:3000`, `http://host:3000/api`, `http://host:3000/api/v1`, and `http://host:8000/v1` cleanly. Both `AIProviderConfigService._probe_openai_models` (`service.py:919-932`) and `OpenAIProvider._probe_models_list` (`openai_provider.py:403-426`) parse responses via `try_parse_json_dict` (`model_capabilities.py:578-589`), safely skipping SPA `200 text/html` responses on `/v1/models` or `/models` and advancing to `/api/v1/models` (updating `self._client.base_url = f"{api_v1_base}/"` when matched).
- **Flavor Detection & `info.params.num_ctx` Precedence:** `parse_openai_model_entry` (`model_capabilities.py:370-396`) classifies `owned_by == "ollama"` or `isinstance(entry.get("ollama"), dict)` as `backend_flavor="openwebui_ollama"`, extracting `info.params.num_ctx`, `ollama.model_info.*.context_length`, `ollama.parameters`, and `info.meta.capabilities` / `ollama.capabilities`. When `info_params_num_ctx` is set, `_build_profile_from_raw` (`openai_provider.py:589-605`) honors it with `send_explicit=False` unless lowered by `user_cap` or `oom_ceiling`.
- **RBAC-Tolerant Sub-Probes:** `_probe_openwebui_ollama_meta` (`openai_provider.py:428-487`) and `_probe_openai_models` (`service.py:970-980, 1019-1040`) perform best-effort `GET <root>/ollama/api/ps` and `POST <root>/ollama/api/show` with a 2.0s timeout and graceful fallback if non-admin Open WebUI RBAC returns `401`/`403`.
- **Strict `extra_body.options.num_ctx` Isolation:** Verified in `OpenAIProvider._prepare_openwebui_extra_body` (`openai_provider.py:705-738`) and `_create_completion_with_oom_stepdown` (`lines 740-778`):
  - `kwargs["extra_body"] = {"options": {"num_ctx": target_ctx}}` is populated **exclusively** when `profile.backend_flavor == "openwebui_ollama"` and `should_send` is `True`.
  - Non-OpenWebUI backends (`vllm`, `lmstudio`, `llamacpp`, `litellm`, `openai_cloud`, `openai_compat`) hit `if profile.backend_flavor != "openwebui_ollama": return False, None` (`line 723-724`), guaranteeing `extra_body.options.num_ctx` is **never** emitted to vLLM, LM Studio, `llama.cpp`, LiteLLM, or Cloud OpenAI (which reject unknown `extra_body` fields with HTTP `400`).
  - `GeminiProvider` (`gemini.py:528`) hardcodes `send_explicit_num_ctx=False` and never emits `num_ctx`.
- **SSRF & DNS-Pinning Integrity:**
  - In `AIProviderConfigService.probe_provider` (`service.py:1180-1230`), `resolve_and_pin` resolves and validates the target IP against `HARD_DENIED_NETWORKS` and `LOCAL_AND_PRIVATE_CIDRS` before constructing the literal IP `pinned_base_url` with pinned `Host` header and TLS `sni_hostname` extension. Every new sub-probe (`/api/ps`, `/api/show`, `/ollama/api/ps`, `/ollama/api/show`, `/props`) uses `pinned_base_url` + `follow_redirects=False` + `trust_env=False` + `bytearray` API key zeroization in `finally` (`lines 1445-1447`).
  - In `OllamaProvider._probe_ps_and_show` (`ollama.py:499, 514`), both `/api/ps` and `/api/show` route through `await self._resolve_target(...)` (`resolve_and_pin` + literal IP URL + `follow_redirects=False`).
  - In `OpenAIProvider` (`openai_provider.py:226-258, 331-336`), `_validate_openai_base_url` blocks userinfo/query/fragment, `is_hard_denied` link-local/metadata IPs, and non-local cleartext HTTP, while `self._http_client` enforces `follow_redirects=False`, `trust_env=False`, and the 8 MiB `enforce_response_cap` hook on all metadata probes.
  - All `/api/v1/admin/ai/*` routes (`ai_providers.py:45-51`) retain router-level `Depends(require_admin_aal2)`, scope capability checks (`_assert_admin_for_scope`), and `timing_floor(floor_ms=25.0)`.

### 2.3 Task-Eligibility Exclusion & Runtime Enforcement (`model_capabilities.py`, `ai_schemas.py`, `in_app_sdk.py`, `validation/service.py`)

- **Canonical Task Requirements (`model_capabilities.py:86-114`):**
  - `agent_gate`: `min_ctx_tokens=16_384`, `recommended_ctx_tokens=32_768`, `min_output_tokens=4_096`, `target_output_tokens=8_192`, `requires_tools=True`, `exclude_embedding=True`.
  - `structured_synthesis`: `min_ctx_tokens=8_192`, `min_output_tokens=4_096`, `exclude_embedding=True`.
  - `sparkle_fim`: `min_ctx_tokens=4_096`, `min_output_tokens=256`, `exclude_embedding=True`.
- **Admin Probe Filtering & REST Schema (`ai_schemas.py:269-337`, `service.py:694-753`):**
  - `ProviderProbeResult` cleanly extends the response schema (backwards-compatibly with defaults and `ConfigDict(extra="forbid")`) with `excluded_models: list[ExcludedModelInfo]`, `model_capabilities: dict[str, ModelCapabilityInfo]`, `backend_flavor: str | None`, and `server_max_ctx_tokens: int | None`.
  - Embedding models (`EMBEDDING_MODEL`), models advertising `supports_tools=False` (`NO_TOOL_SUPPORT`), models with known effective context `< 16_384` (`CONTEXT_BELOW_MIN_16K`), and models with `max_output_tokens < 4_096` (`OUTPUT_BELOW_MIN_4K`) are excluded from `models` and surfaced with structured diagnostics in `excluded_models`.
  - Saved-provider probe endpoints (`ai_providers.py:334-405`) accept optional `SavedProviderProbeRequest` (`settings_json` override) and fall back to persisted `ai_provider_configs.settings_json` (`service.py:1244-1250`).
- **Runtime `MODEL_INELIGIBLE_FOR_TASK` Enforcement:**
  - `InAppSdkHarness._run_inner` (`in_app_sdk.py:1481-1487`) resolves `ModelContextProfile` and calls `_ensure_profile_eligible`, raising `ProviderPolicyError(..., code="MODEL_INELIGIBLE_FOR_TASK")` before entering the tool loop or structured synthesis.
  - Direct provider calls (`OllamaProvider._resolve_turn_num_ctx`, `OllamaProvider.probe_tool_call`, `OpenAIProvider._prepare_openwebui_extra_body`, `GeminiProvider._assert_task_eligible`) also enforce `MODEL_INELIGIBLE_FOR_TASK`, which `AgentValidationService` maps cleanly into `_POLICY_VIOLATION_CODES` and `_REMEDIATION_HINTS` (`agent/validation/service.py:102, 178-182`).

### 2.4 Scaled Output Budgets, Lazy `78%` Watermark Compression & Runner Forwarding (`context_compressor.py`, `in_app_sdk.py`, `runner.py`, `validation/service.py`)

- **Scaled Output Budgets (`compute_context_budgets` in `context_compressor.py:79-107`):**
  - Correctly scales `effective_max_output_tokens` to accommodate `2x` Reality-Checker BPE verbosity: `4_096` for `8k..31k` (`16k` min gate -> `12,288` prompt budget, `9,584` watermark), `8_192` for `32k..95k` (`32k` -> `19,169` watermark), and `16_384` for `>=96k` (`128k` -> `114,688` prompt budget, `89,456` watermark), clamped by `model_max_output_tokens` when smaller.
- **Lazy `78%` Watermark Compression (`_compress_lazy_watermark` in `context_compressor.py:260-356`):**
  - Calibrates token estimates with `measured_prompt_tokens` from prior provider turns (`overhead = max(0, measured_prompt_tokens - raw_before)`).
  - Below `watermark_tokens` (`78%` of `effective_ctx - effective_max_output`), performs **zero** tool-output digest compression (`compressed_messages == 0`), keeping all tool reads 100% verbatim on large-context servers like `128k` `inferrence1`.
  - Note that `in_app_sdk.py` (`lines 810, 1115`) passes `always_evict_prior_images=True` so multi-turn screenshot attachments from older turns are still hygienically evicted while tool text remains uncompressed until `est_before > watermark_tokens`, at which point turns are compressed oldest-first (`for t_idx in range(protected_start)`) preserving `assistant.tool_calls <-> role="tool"` `tool_call_id` 1:1 pairing and spotlight framing.
- **Gate Runner & Validation Service Forwarding:**
  - `agent/gates/runner.py` (`lines 579-656`) extracts `num_ctx` and `max_context_tokens` via `_extract_valid_ctx_int`, forwards them to `agent_dict` and `OllamaSettings` / `GeminiSettings` / `OpenAISettings`, and leaves `OllamaSettings.num_ctx` unset (`None`) when not explicitly pinned in `settings_json`.
  - `agent/validation/service.py` (`lines 462-537`) forwards `num_ctx` and `max_context_tokens` identically during live 3-phase canary validation.

---

## 3. Non-Blocking Observations

1. **Direct Single-Call `OpenAIProvider` Without Prior `resolve_context_profile`:** In `OpenAIProvider._prepare_openwebui_extra_body` (`agent/providers/openai_provider.py:710-715`), auto-probing on cold cache triggers automatically when `settings.base_url_kind == "openwebui"` or when `resolve_context_profile` was already called (which `InAppSdkHarness._run_inner` always calls at line 1481 before `chat_turn` or `generate_structured`). No action required for `KAN-619` since `InAppSdkHarness` always resolves and populates the 300s cache upfront.

---

## 4. Verification Evidence Confirmed

- **Backend Unit & Integration Suite (`docs/qa/KAN-619/unit-test-results.txt`):** `1046 passed` in `50.72s`, with `96%` coverage on `agent/harnesses/context_compressor.py` and `97%` coverage on `kanban/ai_config/model_capabilities.py` (`97%` combined).
- **Frontend Admin AI Suite (`docs/qa/KAN-619/unit-test-results.txt`):** `5 passed` test files (`144 passed` tests) across `aiAdminApi`, `AiProvidersStudio`, `AiBudgetModal`, `AiStudioPage`, and `AiProviderEditorDrawer`.
- **Static Analysis & Contract Gates (`docs/qa/KAN-619/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy` (`Success: no issues found in 1499 source files`), `lint-imports` (`15 contracts kept, 0 broken`), `scripts.check_no_dashes`, `kanban-ctl db check-migrations`, and `tsc -b --noEmit` all passed with zero errors.

Verdict: APPROVED
