# API Specialist Review - KAN-630

**Ticket**: `KAN-630` (`[KB-GATE-HYDROGEN-PARITY] Enable Native Thinking, Evidence-First Verdict Schema, 800-Line File Reads & Indexed All-Viewport Vision Parity`)
**Reviewed Commit**: `2ae335c7f11cd6c6132de3968343897c97998f2b`
**Reviewer**: Backend Architect (`backend-architect`)
**Verdict: APPROVED**

---

## Architectural & Security Verification Summary

### 1. Evidence-First Verdict Schema Ordering
- `StrictVerdictSchema` and `StrictRcVerdictSchema` (`agent/harnesses/in_app_sdk.py:316-336`) declare fields in exact Evidence-First causal order: `["cited_files", "reason_markdown", "grade", "decision", "add_labels"]`.
- `StrictRcVerdictSchema` subclasses `StrictVerdictSchema` while enforcing mandatory `cited_files: list[str]` and `grade: VerdictGrade`, forcing constrained decoders (Ollama/GGUF grammar, Gemini/OpenAI structured output) to emit inspected citations, forensic reasoning, and diagnostic grade tokens prior to committing to `decision`.
- Server-side nonce sealing (`ctx.verdict_nonce`) remains withheld from the LLM during both the tool loop and `FINAL VERDICT TURN` (`agent/harnesses/in_app_sdk.py:1859-1863`, `2377-2380`) and is injected deterministically by `_normalize_and_validate_verdict` / `InAppSdkHarness._run_inner`.

### 2. Native Thinking (`think=None`), Wire Round-Trip & Secret Scrubbing
- `ChatTurnRequest`, `StructuredRequest`, and `ToolCallRequest` (`agent/providers/base.py:193,461,524`) default to `think: bool | None = None`, and `ChatMessage` (`agent/providers/base.py:434`) carries `thinking: str | None = None`.
- `InAppSdkHarness._run_inner` (`agent/harnesses/in_app_sdk.py:2184-2188`) strictly accepts only `bool` overrides (`isinstance(raw_think, bool)`), propagating `effective_think` (`None` by default) across all tool-loop turns, `FINAL VERDICT TURN`, `repair_turn`, and `StructuredRequest` (`agent/harnesses/in_app_sdk.py:1371,1899,1958,2417`).
- `OllamaProvider.chat_turn` (`agent/providers/ollama.py:944-945`) omits `"think"` from `/api/chat` wire JSON when `req.think is None` (allowing reasoning-capable models such as `gemma4` to use native thinking), falls back gracefully if an older Ollama server returns HTTP 400 (`ollama.py:960-962`), bumps `num_predict` to at least `_MIN_THINKING_OUTPUT_TOKENS = 8192` when `done_reason == "length"` with empty content + non-empty `thinking` (`ollama.py:988-1004`), and preserves `stream_complete` at `"think": False` (`ollama.py:1244`) for low-TTFT Sparkle completions.
- `_message_to_wire` (`agent/providers/ollama.py:309-310`) round-trips assistant `thinking` across multi-turn `/api/chat` history, while `_scrub_thinking_text` (`agent/harnesses/in_app_sdk.py:611-620`) scrubs `ephemeral_token` and `verdict_nonce` via `scrub_transcript_text` before persisting `metadata["thinking"]` in `TranscriptCollector` (`in_app_sdk.py:1422-1423,1910-1914,1971-1975`).

### 3. `INV-RC-CITED-01` Blind-Approval Prevention
- Post-validation enforcement in `_run_tool_loop` (`agent/harnesses/in_app_sdk.py:2007-2021`) and `_downgrade_rc_uncited_approve` (`in_app_sdk.py:573-608`) guarantees that when `effective_is_rc` is active and `repo_toolkit is not None`, any `approve` verdict lacking `>= 1` `status == "ok"` tool call or `>= 1` `cited_files` entry is deterministically downgraded to `decision="reject"`, `grade="F"`, `add_labels=["qa-needs-work"]` (capped cleanly), cleared `field_updates`/`add_links`, and an explicit `[Gate policy INV-RC-CITED-01: ...]` audit note. Non-repo evaluations (`repo_toolkit is None`) remain unaffected.

### 4. 800-Line Clamped `repo_read_file`, Byte Budgets & Turn Caps
- `BareGitRepoToolkit.repo_read_file` (`agent/tools/repo_tools.py:58,528-546`) and `_RepoReadFileArgs` / `REPO_TOOL_DEFINITIONS` (`agent/tools/schemas.py:40-45,114-118`) raise the default and span limit to `MAX_FILE_READ_LINES_SPAN = 800`, clamping oversized spans (`end - start + 1 > 800`) to `start + 799` instead of throwing an error, while still raising `CODE_REPO_LINE_RANGE_INVALID` on `start < 1` or `end < start`.
- `_read_repo_blob_text` (`agent/harnesses/in_app_sdk.py:832-847`) paginates duck-typed fallback toolkits in 800-line increments bounded by `_MAX_RAW_PROOF_BLOB_BYTES = 1_048_576`.
- Harness budgets in `agent/harnesses/in_app_sdk.py:94-98` are cleanly aligned: `MAX_TOOL_OUTPUT_BYTES = 65_536` (64 KiB, matching `repo_tools.MAX_OUTPUT_BYTES`), `MAX_TURN_TOOL_OUTPUT_BYTES = 262_144` (256 KiB), `MAX_TOTAL_TOOL_OUTPUT_BYTES = 262_144` (256 KiB), `MAX_TURNS_LIMIT = 12`, and `MAX_TOOL_CALLS_LIMIT = 80`.

### 5. All-Viewport Vision Parity, 1:1 Indexed Carrier Framing & Ollama Wire Safety
- Size and count bounds are consistent end-to-end: `MAX_IMAGE_READ_BYTES = 5 * 1024 * 1024` (5 MiB in `agent/tools/repo_tools.py:63`), `MAX_IMAGE_BASE64_CHARS = 7_000_000` and `MAX_CHAT_IMAGES = 16` (`agent/providers/base.py:110-111`), `MAX_IMAGES_PER_RUN = 16` and `MAX_TOTAL_IMAGE_BYTES = 16 * 1024 * 1024` (`agent/harnesses/in_app_sdk.py:99-101`), and `context_compressor.MAX_IMAGES_PER_TURN = 16` with `_TOKENS_PER_IMAGE_ESTIMATE = 512` (`agent/harnesses/context_compressor.py:23-24`).
- `_run_tool_loop` (`agent/harnesses/in_app_sdk.py:1750-1801`) emits 1:1 per-screenshot `role="user"` carrier messages (`images=(img_obj,)`) with `UNTRUSTED_VISUAL_SCREENSHOT [i/N]` framing outside `ctx.delimiter`, `[i/N] path=... dims=... sha256=...` manifest inside `ctx.delimiter`, and explicit `SECURITY & VISUAL AUDIT REMINDER` instructions against pixel-embedded prompt injection.
- `_find_tool_turns` (`agent/harnesses/context_compressor.py:244-245`) groups all consecutive `role="user"` image carrier messages into their originating tool turn span, and `compress_older_tool_messages` preserves prior-turn screenshots (`always_evict_prior_images=False`) until token watermark or image count pressure requires eviction.
- `_messages_to_ollama_wire` (`agent/providers/ollama.py:328-345`) strips `"images"` from `role="tool"` wire dicts and splits them into a synthetic `role="user"` message prefixed with `_UNTRUSTED_VISUAL_DATA_HEADER`, preventing Ollama daemon rejection or silent image drops on tool-role attachments.

### 6. Capability Discovery (`/api/show` & OpenWebUI Vision/Thinking) & Legacy Prompt Scrubbing
- `kanban/ai_config/model_capabilities.py` (`ParsedModelMetadata`, `_parse_capabilities_extended`, `parse_ollama_show_capabilities`, `parse_openai_model_entry`), `agent/providers/base.py` (`ModelContextProfile`), `agent/providers/ollama.py` (`_probe_ps_and_show`), and `kanban/ai_config/service.py` (`_build_probe_model_summary`, `_probe_ollama_models`, `_merge_owui_show`) cleanly parse and expose `supports_vision` and `supports_thinking` across both list-form (`["completion", "vision", "tools", "thinking"]`) and dict-form capability payloads without breaking backward-compatible `parse_ollama_show_metadata` tuple unpacking.
- `_build_system_prompt_and_strip_meta` (`agent/harnesses/in_app_sdk.py:170-177,239-271`) strips legacy rushing directives (`within 3-5 turns`, `Strict Speed Budget`, `Fast & Focused`, `1-2 key PNG/JPEG/WebP screenshots`, `approve only for grade B-`) and appends non-overridable terminal invariants requiring exhaustive all-DoD-clause line-by-line verification and all-viewport CSS box-model math checks.

### 7. Test Coverage Verification
- `agent/tests/harnesses/test_hydrogen_parity_harness.py` thoroughly exercises schema property order, raised constants, 800-line `repo_read_file` clamping and duck-typed fallback pagination, `think=None`/`False` propagation + transcript secret scrubbing + Ollama 8192 thinking-length retry, `INV-RC-CITED-01` downgrade invariants, 16-image retention + 512-token estimation + 1:1 indexed screenshot carrier framing, `/api/show` + OpenWebUI `vision`/`thinking` capability extraction, and legacy prompt scrubbing.

**Blocking Defects**: None.
**Final Status**: **APPROVED**
