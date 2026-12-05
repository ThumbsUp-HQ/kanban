# Reality Checker Forensic Handoff: KAN-618

## Ticket
- **ID:** `KAN-618`
- **Title:** `[KB-HARNESS-ZERO-CRASH-COMPRESSION] Replace Arbitrary Tool-Call Count Crashes with Sliding-Window Older Tool-Call Compression, Inline Tool-Error Recovery & Fail-Closed Verdict Sealing`
- **Branch:** `feat/KAN-618`

## Implemented Pillars
1. **Sliding-Window Older Tool-Call & Image Compression (`agent/harnesses/context_compressor.py`, `agent/harnesses/in_app_sdk.py`):**
   - `compress_older_tool_messages` groups `messages` by tool turn boundaries (`assistant` with `tool_calls` + following `role="tool"` messages), keeps `keep_recent_turns` verbatim within `active_tool_byte_budget` (49,152 bytes), compresses older tool outputs (`> max_digest_bytes=512`) into bounded Forensic Evidence Digests preserving `role="tool"`, `tool_name`, `tool_call_id`, and `ctx.delimiter` spotlight framing.
   - Evicts `images` (`ChatImage`) from all prior-turn messages (`images=()`, appending `[PRIOR_TURN_IMAGES_EVICTED count=K]`) before building `ChatTurnRequest` for subsequent turns and `FINAL VERDICT TURN`.
   - Raised `MAX_TOOL_CALLS_LIMIT` from `28` to `64` and `MAX_IMAGES_PER_RUN` from `6` to `16`, replaced the run-wide `80 KiB` dead-end with a per-turn `65_536`-byte active turn output budget (`MAX_TURN_TOOL_OUTPUT_BYTES`), while `ctx.transcript_collector` records lossless unedited tool calls.
2. **Non-Throwing Wire Tool Deserialization (`agent/providers/{base,ollama,openai_provider,gemini}.py`):**
   - Added `MAX_WIRE_TOOL_CALLS_PER_TURN = 128`, `parse_error`, `dropped_excess_count`, and shared `build_wire_tool_call` in `agent/providers/base.py`.
   - `OllamaProvider._parse_tool_calls`, `OpenAIProvider._parse_openai_tool_calls`, and `GeminiProvider._extract_function_calls` (`chat_turn` path only) slice excess calls at 128 (`dropped_excess_count`), clamp names to `<= 128` chars, and record per-call `parse_error` (`TOOL_NOT_ALLOWED`, `TOOL_ARGS_TOO_LARGE`, `PROTOCOL_ERROR`) without raising or dropping valid sibling calls.
   - Kept `probe_tool_call` / `_parse_probe_tool_calls` strict at `MAX_PROBE_TOOL_CALLS = 8` and `STREAM_TOO_LARGE` / `REDIRECT_REFUSED` strict.
3. **Zero-Crash In-Loop Tool Policy & Ollama HTTP 500 Recovery (`agent/harnesses/in_app_sdk.py`):**
   - `_run_tool_loop` converts `call.parse_error`, unlisted tools, `RepoToolPolicyError` (`TOOL_NOT_PERMITTED`, `MCP_CALL_CAP_EXCEEDED`, etc.), and `(ValueError, OSError)` into scrubbed spotlighted `TOOL_ERROR` `ChatMessage(role="tool")` entries preserving 1:1 `tool_call_id` pairing.
   - Catches `ProviderProtocolError(code="MALFORMED_PROVIDER_OUTPUT")` on `provider.chat_turn`, retrying once if `>= 10_000ms` remain before `tool_loop_cutoff_ms`, else breaking cleanly into `FINAL VERDICT TURN`.
   - Updated `HARDENED_GATE_PREAMBLE` to remove `"hard max 16"` and document automatic older-turn compression.
4. **3-Stage Final Verdict Extraction, 1-Shot Repair & Fail-Closed Sealing (`agent/providers/schema_utils.py`, `agent/context/verdict.py`, `agent/harnesses/in_app_sdk.py`):**
   - Added `extract_json_objects` and `extract_first_json_object` using `json.JSONDecoder().raw_decode` after stripping `<think>` tags, markdown code fences, and XML wrappers.
   - Normalized recoverable case/label/field quirks in `InAppSdkHarness._normalize_and_validate_verdict`.
   - Added 1-shot bounded repair (`>= 5_000ms` remaining) and deterministic nonce-sealed fail-closed `decision="reject", grade="F"` fallback (`_build_fail_closed_verdict`).

## Proof Artifacts in `docs/qa/KAN-618/`
- `git-diff.patch`
- `unit-test-results.txt`
- `build-check.txt`
- `compression-and-chaos-proof.txt`
- `changed-files-manifest.txt`
- `reality-checker-report.md`
