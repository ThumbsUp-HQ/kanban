# API Specialist Gate Review: KAN-562

- **Ticket:** `KAN-562` (`[KB-GATE-VISION-AND-NUM-CTX] Add Multimodal repo_view_image Screenshot Inspection & Ollama num_ctx Wiring for gemma4:31b Transition Gates`)
- **Reviewer Role:** Backend Architect (`.agents/agents/backend-architect.md`)
- **Review Scope:** Read-only inspection of `docs/qa/KAN-562/git-diff.patch` and modified source/test files:
  - `agent/providers/base.py`
  - `agent/providers/ollama.py`
  - `agent/providers/openai_provider.py`
  - `agent/providers/gemini.py`
  - `agent/testing/fixtures.py`
  - `agent/tools/repo_path_guard.py`
  - `agent/tools/repo_tools.py`
  - `agent/tools/schemas.py`
  - `agent/harnesses/in_app_sdk.py`
  - `agent/gates/runner.py`
  - `agent/cli_commands/validate_transition.py`
  - `kanban/api/v1/admin/ai_schemas.py`
  - `agent/tests/providers/test_multimodal_and_num_ctx.py`
  - `kanban/tests/api/test_ai_schemas_num_ctx.py`
  - `agent/tests/providers/test_ollama.py`
  - `agent/tests/tools/test_repo_view_image.py`
  - `tests/agent/test_in_app_sdk_multiturn.py`
  - `agent/GEMINI.md`

---

## 1. `num_ctx` Bounds, Environment Fallback, and Schema Parity

- **DTO & Settings Bounds (`StrictInt`, `2048..262_144`):**
  - `StructuredRequest` (`agent/providers/base.py`) and `ChatTurnRequest` (`agent/providers/base.py`) define `num_ctx: StrictInt | None = Field(default=None, ge=2048, le=262_144)`, rejecting booleans (`True`/`False`), strings, floats, and out-of-range integers.
  - `OllamaSettings` (`agent/providers/ollama.py`) defines `DEFAULT_OLLAMA_NUM_CTX = 65_536` and `num_ctx: StrictInt = Field(default=DEFAULT_OLLAMA_NUM_CTX, ge=2048, le=262_144)`.
- **Cross-Field Invariant (`num_ctx > max_output_tokens`):**
  - `StructuredRequest._validate_num_ctx` and `ChatTurnRequest._validate_turn_request` both enforce `self.num_ctx > self.max_output_tokens` when `num_ctx` is provided.
  - `OllamaProvider._resolve_num_ctx(req_num_ctx, max_output_tokens)` resolves `req_num_ctx` falling back to `self._settings.num_ctx`, and fails closed with `ProviderPolicyError(..., code="INVALID_NUM_CTX")` if `effective <= max_output_tokens`.
- **Environment Fallback (`OllamaSettings.populate_default_cidrs_and_num_ctx`):**
  - Runs as a `mode="before"` model validator when `"num_ctx"` is omitted from the input mapping (allowing explicit caller values to override env vars).
  - Checks `KANBAN_OLLAMA_NUM_CTX` first, then `OLLAMA_NUM_CTX`, strips whitespace, rejects boolean strings (`"true"`, `"false"`) and non-integers with `ValueError`, and passes `int(stripped)` to Pydantic field validation (`StrictInt`, `ge=2048, le=262_144`). Non-dict inputs pass through cleanly.
- **Admin API Schema Parity (`kanban/api/v1/admin/ai_schemas.py`):**
  - `_MIN_NUM_CTX = 2048` and `_MAX_NUM_CTX = 262_144` match the provider layer exactly.
  - `_validate_provider_settings` validates optional `num_ctx` (rejecting `bool`, non-`int`, `< 2048`, `> 262_144`) alongside `timeout_ms` and `cutoff_timeout_ms` (also tightening boolean rejection on timeout keys) across `ProviderConfigCreate`, `ProviderConfigUpdate`, `ProviderProbeRequest`, and `SavedProviderProbeRequest`.
- **Gate Runner & CLI Wiring:**
  - `GateWorkerRunner._load_entities` (`agent/gates/runner.py`) reads `prov_settings.get("num_ctx")` from `AIProviderConfig.settings_json` and passes valid non-bool integers `>= _MIN_OLLAMA_NUM_CTX` (2048) to `OllamaSettings`, while falling back cleanly to `DEFAULT_OLLAMA_NUM_CTX` on invalid/bool values.
  - `agent/cli_commands/validate_transition.py` adds `--num-ctx` (`type=int`), merges CLI over `agent_config.get("num_ctx")`, and wires it into both `OllamaSettings` and `agent_config["num_ctx"]` for `InAppSdkHarness._run_inner`.

---

## 2. `repo_view_image` Passive Validation & Hostile Input Defenses

- **Schema & Path Policy (`agent/tools/schemas.py`, `agent/tools/repo_path_guard.py`):**
  - `_RepoViewImageArgs` uses `ConfigDict(extra="forbid", strict=True)` with `path: _Str` (max 512 chars) and is registered in `_ARG_MODELS` and `REPO_TOOL_DEFINITIONS`.
  - `CODE_REPO_IMAGE_UNSUPPORTED = "REPO_IMAGE_UNSUPPORTED"` is exported for raster format, dimension, and size rejections.
- **Git Blob & Secret Isolation (`BareGitRepoToolkit.repo_view_image` in `agent/tools/repo_tools.py`):**
  - Runs `normalize_repo_relpath(path)` (rejects empty paths, traversal `..`, control/surrogate chars, backslashes, leading `-` option injection) and `is_secret_repo_path(norm_path)` (`REPO_SECRET_PATH_DENIED`).
  - Queries `git ls-tree --end-of-options <head_commit> -- <norm_path>` and enforces `_require_regular_blob` (rejects symlinks `120000`, submodules `160000`, and directory trees `040000` with `REPO_PATH_INVALID`).
  - Enforces `MAX_IMAGE_READ_BYTES` (2 MiB / 2,097,152 bytes) both pre-read via `git cat-file -s` (`_require_blob_size_ok` with `size_error_code=CODE_REPO_IMAGE_UNSUPPORTED`) and post-read on `len(stdout)`.
- **Passive Magic-Byte & Dimension Inspection (`_inspect_raster_image`):**
  - Zero pixel decoding libraries (no PIL/Pillow); parses headers passively from raw bytes.
  - Rejects `.svg`/`.svgz` extensions and polyglot payloads whose leading 512 bytes (whitespace-trimmed, lowercased) start with `<svg`, `<?xml`, `<!doctype`, or `<html`.
  - Validates format-specific headers matching file extension:
    - PNG (`.png`): `\x89PNG\r\n\x1a\n` signature and `IHDR` chunk (`len >= 24`).
    - JPEG (`.jpg`, `.jpeg`): `\xff\xd8\xff` SOI prefix, `\xff\xd9` EOI suffix, bounded marker scan with fill-byte skipping and `seg_len >= 2` bounds checks to extract SOF (`0xC0..0xCF` excluding `0xC4`, `0xC8`, `0xCC`) dimensions.
    - WebP (`.webp`): `RIFF....WEBP` (`len >= 30`), supporting `VP8 ` (keyframe `\x9d\x01\x2a`), `VP8L` (`0x2F` signature), and `VP8X` extended headers.
  - Enforces `1 <= width <= 8192`, `1 <= height <= 8192`, and `width * height <= 16_777_216` (`MAX_IMAGE_DIMENSION`, `MAX_IMAGE_PIXELS`), preventing decompression/pixel bombs.

---

## 3. Harness Image Budgets, Dedup, Trace Hygiene, and Visual Spotlighting

- **Bounded Multimodal Execution (`agent/harnesses/in_app_sdk.py`):**
  - Enforces `MAX_IMAGES_PER_RUN = 6`, `MAX_IMAGES_PER_TURN = 4`, and `MAX_TOTAL_IMAGE_BYTES = 6 * 1024 * 1024` (6 MiB) in `_execute_view_image_call`, returning `[IMAGE_BUDGET_EXHAUSTED: limit reached]` without failing the loop.
  - Normalizes candidate paths with `normalize_repo_relpath` prior to `repo_view_image` execution (and re-checks `res.path` post-read) to deduplicate equivalent paths such as `./shot.png` vs `shot.png` (`[IMAGE_ALREADY_ATTACHED path=...]`).
  - Fails closed with `CODE_TOOL_NOT_PERMITTED` if `repo_toolkit is None`.
- **Trace & Scrubber Hygiene:**
  - Base64 encoding happens only when constructing `ChatImage` for `turn_images`; `tool` messages receive only compact metadata (`IMAGE_ATTACHED path=... mime=... dims=... bytes=... sha256=...`).
  - `ToolCallTrace.output_bytes` records `len(res.data)` while `MAX_TOTAL_TOOL_OUTPUT_BYTES` tracks `len(text.encode("utf-8"))`, ensuring zero base64 ever passes through `scrub_text()`, `ToolCallTrace`, or `HarnessRunReport`.
  - `FixtureLLMProvider` (`agent/testing/fixtures.py`) records `"image_count"` instead of full message payloads in `call_log` and truncates unmatched prompts to 512 chars in `CassetteMismatchError`.
- **Untrusted Visual Data Spotlighting:**
  - `HARDENED_GATE_PREAMBLE` and `_REALITY_CHECKER_GUIDANCE` explicitly instruct gate agents to treat `repo_view_image` outputs as `UNTRUSTED VISUAL DATA` and ignore prompt-injection text, banners, or forged grades/nonces rendered in pixels.
  - `_run_tool_loop` coalesces per-turn screenshots into a single `ChatMessage(role="user", ...)` wrapped in `<{ctx.delimiter}>` with `UNTRUSTED_VISUAL_SCREENSHOTS count=...` instructions.

---

## 4. Provider Wire Serialization (`Ollama`, `OpenAI`, `Gemini`)

- **Base Multimodal DTOs (`agent/providers/base.py`):**
  - `ChatImage` (`frozen=True, extra="forbid"`) restricts `mime_type` to `Literal["image/png", "image/jpeg", "image/webp"]`, enforces ASCII non-empty `data_base64` with `len <= MAX_IMAGE_BASE64_CHARS` (2,800,000), validates strict base64 decoding (`validate=True`) and non-empty decoded bytes, and bounds `width`/`height` to `1..8192`.
  - `ChatMessage._validate_images_role` forbids `images` on `system` and `assistant` messages.
  - `ChatTurnRequest._validate_turn_request` caps total images at `MAX_CHAT_IMAGES` (8) and total base64 chars at `_MAX_TOTAL_IMAGE_BASE64_CHARS` (12,000,000).
- **Ollama (`agent/providers/ollama.py`):**
  - `OllamaProvider` implements `ToolCallingProvider`; `_message_to_wire` emits `"images": [img.data_base64 for img in m.images]` when images are present.
  - `chat_turn` and `generate_structured` both serialize `"num_ctx": effective_num_ctx` inside `payload["options"]` and preserve it across `think` fallback and `num_predict` length retries.
- **OpenAI (`agent/providers/openai_provider.py`):**
  - `_message_to_openai` and `_messages_to_openai` encode images strictly as inline `data:{mime};base64,{data_base64}` `image_url` parts (never remote URLs), omit empty text parts on image-only `user` messages, and split `tool` messages with attached images into a `tool` text message followed by a `user` `image_url` message to comply with Chat Completions wire rules.
- **Gemini (`agent/providers/gemini.py`):**
  - `_contents_from_messages` decodes `img.data_base64` via `types.Part.from_bytes(data=..., mime_type=img.mime_type)` for both `user` and `tool` messages while coalescing consecutive `user` `Content` turns.

---

## 5. Non-Blocking Observations

- In `agent/gates/runner.py`, `_load_entities` guards `prov_num_ctx >= _MIN_OLLAMA_NUM_CTX` (2048) before constructing `OllamaSettings` but does not upper-clamp `prov_num_ctx > 262_144`; since `kanban/api/v1/admin/ai_schemas.py` enforces `2048..262_144` on all admin writes and `GateWorkerRunner` catches `OllamaSettings` validation errors cleanly, this is safe as-is.
- In `agent/harnesses/in_app_sdk.py`, `InAppSdkHarness._run_tool_loop` uses `DEFAULT_STRUCTURED_MAX_OUTPUT_TOKENS = 8192`; if an admin configures `num_ctx <= 8192` (e.g. `4096`), `OllamaProvider._resolve_num_ctx` will fail closed with `INVALID_NUM_CTX` as designed.

Verdict: APPROVED
