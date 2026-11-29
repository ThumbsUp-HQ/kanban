# KAN-562 Reality Checker Report

Grade: A
Verdict: READY

## Reality Check Validation
- Passive forensic, read-only audit conducted against `docs/qa/KAN-562/` (`git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `live-gemma4-vision-run.txt`, `api-specialist-review.md`, `ui-specialist-review.md`) and directly inspected on-disk source and test files (tests not re-executed by this auditor).
- Cross-checked `docs/qa/KAN-562/git-diff.patch` (2,884 lines) against `agent/providers/base.py`, `agent/providers/ollama.py`, `agent/providers/openai_provider.py`, `agent/providers/gemini.py`, `agent/tools/repo_tools.py`, `agent/harnesses/in_app_sdk.py`, `kanban/api/v1/admin/ai_schemas.py`, `agent/tests/tools/test_repo_view_image.py`, and `agent/tests/providers/test_multimodal_and_num_ctx.py`.

## Complete System Evidence
- **Configurable `num_ctx` Support:**
  - `agent/providers/base.py`: `StructuredRequest` and `ChatTurnRequest` define `num_ctx: StrictInt | None = Field(default=None, ge=2048, le=262_144)` and reject `num_ctx <= max_output_tokens`.
  - `agent/providers/ollama.py`: `OllamaSettings` defaults `num_ctx` to `DEFAULT_OLLAMA_NUM_CTX` (`65_536`, `2048..262_144`) with `KANBAN_OLLAMA_NUM_CTX` / `OLLAMA_NUM_CTX` fallback when omitted (rejecting boolean strings), and `chat_turn()` / `generate_structured()` enforce `effective_num_ctx > max_output_tokens` (`INVALID_NUM_CTX`) and serialize `"num_ctx": effective_num_ctx` in `payload["options"]`.
  - `kanban/api/v1/admin/ai_schemas.py`, `agent/gates/runner.py`, and `agent/cli_commands/validate_transition.py`: enforce `2048..262_144` non-bool `num_ctx` parity across admin provider schemas, `AIProviderConfig.settings_json` forwarding, and `--num-ctx` CLI overrides.
- **Hardened `repo_view_image` & Passive Raster Validation:**
  - `agent/tools/repo_tools.py` (`BareGitRepoToolkit.repo_view_image` and `_inspect_raster_image`): enforces `normalize_repo_relpath()`, `is_secret_repo_path()`, `_require_regular_blob()` (rejecting symlinks `120000`, submodules `160000`, and directories `040000`), pre-read and post-read `MAX_IMAGE_READ_BYTES` (2 MiB), `.svg`/`.svgz` and `<svg`/`<?xml`/`<!doctype`/`<html` polyglot rejection, passive PNG/JPEG/WebP header parsing without pixel-decoding libraries, and `1..8192` / `<= 16_777_216` pixel bounds (`REPO_IMAGE_UNSUPPORTED`).
- **Multimodal Budgets, Visual Spotlighting, & Provider Wire Serialization:**
  - `agent/harnesses/in_app_sdk.py`: enforces `MAX_IMAGES_PER_RUN = 6`, `MAX_IMAGES_PER_TURN = 4`, `MAX_TOTAL_IMAGE_BYTES = 6 MiB`, path-normalized deduplication (`[IMAGE_ALREADY_ATTACHED ...]`), zero base64 in `ToolCallTrace` or `scrub_text()`, delimited `user` `UNTRUSTED_VISUAL_SCREENSHOTS` attachment, and explicit `UNTRUSTED VISUAL DATA` instructions in `HARDENED_GATE_PREAMBLE` and `_REALITY_CHECKER_GUIDANCE`.
  - `agent/providers/ollama.py`, `agent/providers/openai_provider.py`, and `agent/providers/gemini.py`: serialize `ChatMessage.images` as Ollama `"images"` base64 strings, OpenAI inline `data:<mime>;base64,...` `image_url` blocks (splitting `tool` attachments into a following `user` message), and Gemini `types.Part.from_bytes`.
- **Test, Build, Live Vision, & Specialist Gates:**
  - `docs/qa/KAN-562/unit-test-results.txt`: `661 passed, 1 warning in 29.99s` at `96%` combined coverage (`validate_transition.py` 96%, `runner.py` 95%, `in_app_sdk.py` 97%, `base.py` 98%, `gemini.py` 96%, `ollama.py` 95%, `openai_provider.py` 97%, `fixtures.py` 98%, `repo_path_guard.py` 98%, `repo_tools.py` 96%, `schemas.py` 100%) plus `1 passed in 0.18s` with `99%` coverage on `kanban/api/v1/admin/ai_schemas.py`.
  - `docs/qa/KAN-562/build-check.txt`: `ruff check`, `ruff format --check` (155 files), `mypy` (152 source files), `lint-imports` (1,231 files, 2 contracts kept, 0 broken), and `check_no_dashes.py --all` all exit `0`.
  - `docs/qa/KAN-562/live-gemma4-vision-run.txt`: live `gemma4:31b` (`num_ctx=65536`, `head_commit=89c26291dbc7664a271764d8c05b9e41e6788e0d`) invoked `repo_view_image` (`('repo_view_image', 'ok', 136043)`) on `docs/qa/KAN-447/screenshots/desktop-dark-1440x900.png` and returned `decision=approve`, `grade=A`, accurately identifying the modal footer button layout.
  - `docs/qa/KAN-562/api-specialist-review.md` (`Verdict: APPROVED`) and `docs/qa/KAN-562/ui-specialist-review.md` (`Verdict: APPROVED`, `N/A - Non-UI Ticket` for browser layout screenshots) are both present and consistent.

## Comprehensive Issue Assessment
- No blocking defects or missing proof artifacts.
- Non-blocking observations: `live-gemma4-vision-run.txt` records `tokens_in=0 tokens_out=0` in its summary line despite completing the live `gemma4:31b` vision inspection and citing exact modal details; `unit-test-results.txt` records 1 pre-existing `pytest_socket` warning in `test_validate_sparkle.py`; and `stream_complete()` (`CompletionRequest` `/api/generate`) does not accept `num_ctx`, matching the ticket scope focused on `chat_turn()` and `generate_structured()`.

## Deployment Readiness Assessment
- **Certification Status:** `READY`
- **Quality Rating:** `A`
