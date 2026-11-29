# UI/UX Specialist Review: KAN-562

- **Ticket:** `KAN-562` (`[KB-GATE-VISION-AND-NUM-CTX] Add Multimodal repo_view_image Screenshot Inspection & Ollama num_ctx Wiring for gemma4:31b Transition Gates`)
- **Reviewer Role:** UX Architect (`.agents/agents/ux-architect.md`)
- **UI Layout Scope:** N/A - Non-UI Ticket
- **Inspected Artifacts:**
  - `docs/qa/KAN-562/git-diff.patch`
  - `kanban/api/v1/admin/ai_schemas.py`
  - `agent/cli_commands/validate_transition.py`
  - `agent/tools/schemas.py`
  - `agent/harnesses/in_app_sdk.py`

## 1. Direct UI Layout & Theme Impact

- **N/A - Non-UI Ticket:** `docs/qa/KAN-562/git-diff.patch` modifies only backend/agent Python modules, schemas, documentation (`agent/GEMINI.md`), and tests. Zero HTML, CSS, JavaScript/TypeScript, layout, or theme files are changed.

## 2. Frontend / API / CLI Consumption Parity (`settings.num_ctx`)

- **Admin API Schemas (`kanban/api/v1/admin/ai_schemas.py`):**
  - `_validate_provider_settings` enforces consistent validation across `ProviderConfigCreate` (`settings`), `ProviderConfigUpdate` (`settings`), `ProviderProbeRequest` (`settings_json`), and `SavedProviderProbeRequest` (`settings_json`).
  - `settings.num_ctx` accepts `int` within `_MIN_NUM_CTX = 2048` and `_MAX_NUM_CTX = 262_144`, explicitly rejects `bool` values (avoiding Python `isinstance(True, int)` pitfalls), and allows `None` or omission.
  - `ProviderConfigPublic` exposes `settings: dict[str, Any]`, preserving round-trip parity for admin UI forms and API clients.
  - Range bounds (`2048..262_144`) match `OllamaSettings.num_ctx`, `ChatTurnRequest.num_ctx`, `StructuredRequest.num_ctx`, and the CLI help range.
- **Note (Non-Blocking):** `ProviderConfigCreate`/`ProviderConfigUpdate` use `settings` while `ProviderProbeRequest`/`SavedProviderProbeRequest` use `settings_json` (pre-existing API convention). Both fields share `@field_validator("settings", "settings_json", check_fields=False)` and `_validate_provider_settings`, so validation parity holds.

## 3. CLI Ergonomics (`--num-ctx` in `agent/cli_commands/validate_transition.py`)

- `configure_validate_transition_parser` defines `--num-ctx` with `type=int`, `default=None`, and clear help text specifying valid bounds and default behavior: `"Ollama context window size (num_ctx, 2048..262144; defaults to 65536)."`.
- Precedence is intuitive and predictable: explicit `--num-ctx` overrides `agent_config["num_ctx"]`, which overrides environment fallbacks (`KANBAN_OLLAMA_NUM_CTX` / `OLLAMA_NUM_CTX`) and `DEFAULT_OLLAMA_NUM_CTX = 65_536`.
- `handle_validate_transition` writes `--num-ctx` into `agent_config["num_ctx"]` before harness dispatch, ensuring parity between `_build_ollama_provider` and `InAppSdkHarness._run_inner` -> `_run_tool_loop` / `StructuredRequest`.

## 4. `repo_view_image` Tool Description & UI Screenshot Inspection Clarity

- **Tool Schema (`agent/tools/schemas.py`):**
  - `_RepoViewImageArgs` strictly requires `path: _Str` (`extra="forbid"`, `strict=True`).
  - `REPO_TOOL_DEFINITIONS` describes `repo_view_image` concisely for model callers: `"Inspect a commit-pinned raster image screenshot (PNG, JPEG, or WebP) visually. "` combined with `_PATH_NOTE` (repo-relative path rules, no `..`).
  - Minor non-blocking observation: concatenating `"visually. "` with `_PATH_NOTE` (which begins with a space) produces a double space before `Paths are repo-relative`, matching the sibling tool definitions in the file.
- **Harness Guidance & Error Recovery (`agent/harnesses/in_app_sdk.py` & `agent/tools/repo_tools.py`):**
  - `HARDENED_GATE_PREAMBLE` and `_REALITY_CHECKER_GUIDANCE` explicitly direct evaluators to use `repo_view_image` for `docs/qa/<TICKET_ID>/screenshots/*.png, .jpg, .webp`, clarify that `.svg` is text read via `repo_read_file`, and establish the `UNTRUSTED VISUAL DATA` isolation rule.
  - When a caller mistakenly passes `.svg` or `.svgz` to `repo_view_image`, `_inspect_raster_image` in `agent/tools/repo_tools.py` returns an actionable `REPO_IMAGE_UNSUPPORTED` message directing the caller to `repo_read_file`.
  - `_run_tool_loop` attaches validated screenshots in a delimited `user` message (`UNTRUSTED_VISUAL_SCREENSHOTS`) with bounded run/turn/byte caps (`MAX_IMAGES_PER_RUN = 6`, `MAX_IMAGES_PER_TURN = 4`, `MAX_TOTAL_IMAGE_BYTES = 6 MiB`) and avoids placing base64 payloads in tool traces.

## 5. Gate Summary

- Direct UI layout changes: N/A - Non-UI Ticket.
- API/CLI `num_ctx` contract and ergonomics: Consistent across admin schemas, provider settings, gate runner, harness, and CLI flags.
- Multimodal screenshot tool UX for AI gate reviewers: Clear format distinction (`PNG`/`JPEG`/`WebP` via `repo_view_image` vs `.svg` via `repo_read_file`) with actionable error recovery and prompt-injection isolation.

Verdict: APPROVED
