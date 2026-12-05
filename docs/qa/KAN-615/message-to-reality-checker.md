# Verification Packet for KAN-615

- **Ticket:** `KAN-615` - `[KB-HARNESS-PARALLEL-TOOL-CAP] Raise Provider Per-Turn Tool-Call Ceiling to MAX_TOOL_CALLS_PER_TURN = 16 & Align HARDENED_GATE_PREAMBLE Batching Guidance`
- **Branch:** `feat/KAN-615`
- **Specialist Gate Status:** `N/A - Non-UI / Non-API Ticket` (internal agent provider protocol constants, structured `chat_turn` tool-call cap, `HARDENED_GATE_PREAMBLE` batching guidance, and unit tests).

## Summary of Changes

1. `agent/providers/base.py`:
   - Exported `MAX_TOOL_CALLS_PER_TURN: Final[int] = 16` and `MAX_PROBE_TOOL_CALLS: Final[int] = 8` in `__all__`.
2. `agent/providers/ollama.py`, `agent/providers/openai_provider.py`, `agent/providers/gemini.py`:
   - Bound `_MAX_TOOL_CALLS: Final[int] = MAX_TOOL_CALLS_PER_TURN` (`16`) for `chat_turn` structured tool-call parsing (`_parse_tool_calls`, `_parse_openai_tool_calls`, `_extract_function_calls`).
   - Kept `probe_tool_call` bounded at `MAX_PROBE_TOOL_CALLS` (`8`) in `ollama.py` (`_parse_probe_tool_calls`) and `gemini.py`.
   - Preserved `_MAX_TOOL_ARGS_BYTES = 64 * 1024`, `_MAX_STREAM_BYTES` / `_MAX_RESPONSE_BYTES = 8 MiB`, and all `InAppSdkHarness` cumulative caps (`MAX_TOOL_CALLS_LIMIT = 28`, `MAX_TOTAL_TOOL_OUTPUT_BYTES = 81_920`, `MAX_IMAGES_PER_TURN = 4`, `MAX_IMAGES_PER_RUN = 6`, `MAX_TOTAL_IMAGE_BYTES = 6 MiB`).
3. `agent/harnesses/in_app_sdk.py`:
   - Updated `HARDENED_GATE_PREAMBLE` batching guidance to: `"batch related file reads in parallel (up to 8-12 tool calls per turn, hard max 16; up to 4 repo_view_image calls per turn)"`.
4. Unit Tests:
   - `agent/tests/providers/test_ollama_chat_turn.py` (new): tests `9` and `16` parallel tool calls accepted, `17` rejected with `TOO_MANY_TOOL_CALLS`, and `probe_tool_call` bounded at `8`.
   - `agent/tests/providers/test_openai_chat_turn.py`: tests `8`, `9`, and `16` parallel tool calls accepted, `17` rejected with `TOO_MANY_TOOL_CALLS`.
   - `agent/tests/providers/test_gemini_chat_turn.py`: tests `9` and `16` parallel tool calls accepted, `17` rejected with `TOO_MANY_TOOL_CALLS`.
   - `agent/tests/harnesses/test_in_app_sdk.py`: tests `HARDENED_GATE_PREAMBLE` strings (`"hard max 16"`, `"up to 4 repo_view_image calls per turn"`), 12-call Turn-1 batch approving cleanly, and two 16-call turns (`32 > 28`) emitting `[TOOL_BUDGET_REACHED: call not executed]` on calls 29..32 without crashing.

## Evidence Artifacts

- `docs/qa/KAN-615/git-diff.patch`
- `docs/qa/KAN-615/unit-test-results.txt` (70 passed in targeted `--cov` run; full `uv run pytest agent/tests/ -v` passed 853/853)
- `docs/qa/KAN-615/build-check.txt` (`ruff check`, `ruff format --check`, `mypy`, `scripts.check_no_dashes --all` all exited 0)
- `docs/qa/KAN-615/cli-validation-proof.txt` (`kanban-agent validate-transition --help` + deterministic `FixtureLLMProvider`-backed 12-call Turn-1 `InAppSdkHarness` trace)
- `docs/qa/KAN-615/reality-checker-report.md`
- `docs/qa/KAN-615/changed-files-manifest.txt`
