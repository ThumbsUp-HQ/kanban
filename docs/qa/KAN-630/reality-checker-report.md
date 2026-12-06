## 🔍 Reality Check Validation (Passive Clean-Room Forensic Audit - `KAN-630`)

**Ticket**: `KAN-630` (`[KB-GATE-HYDROGEN-PARITY] Enable Native Thinking, Evidence-First Verdict Schema, 800-Line File Reads & Indexed All-Viewport Vision Parity`)
**Audit Mode**: Strict Passive Forensic Mode (`read_file` across `docs/qa/KAN-630/` artifacts, source modules, and unit test suites + read-only MCP `kanban/read_ticket` and `dash/get_status`; zero shell commands executed, zero file mutations).

**Evidence Inspected**:
- Authoritative Kanban Ticket Spec (`KAN-630` via `kanban/read_ticket` `lod="full"`)
- `docs/qa/KAN-630/message-to-reality-checker.md`
- `docs/qa/KAN-630/changed-files-manifest.txt`
- `docs/qa/KAN-630/git-diff.patch`
- `docs/qa/KAN-630/unit-test-results.txt` (`1,122 passed, 0 failed` + `17 passed` AI schema/provider API suite, `>=96%` coverage across all modified production modules and `100%` on `ai_schemas.py`)
- `docs/qa/KAN-630/build-or-typecheck.txt` (`ruff check`, `ruff format --check`, `mypy` across 1,522 source files, `lint-imports` 2/2 contracts kept, `check_no_dashes --all`, `check-migrations` all 97 valid)
- `docs/qa/KAN-630/api-specialist-review.md` (`backend-architect`: `APPROVED`)
- `docs/qa/KAN-630/ui-specialist-review.md` (`ux-architect`: `APPROVED`, `N/A - Non-UI Ticket`)
- Direct source & test cross-verification on disk:
  - `agent/harnesses/in_app_sdk.py`
  - `agent/providers/ollama.py`
  - `agent/providers/base.py`
  - `agent/providers/schema_utils.py`
  - `agent/tools/repo_tools.py`
  - `agent/tools/schemas.py`
  - `agent/harnesses/context_compressor.py`
  - `agent/cli_commands/validate_transition.py`
  - `kanban/ai_config/model_capabilities.py`
  - `kanban/ai_config/service.py`
  - `kanban/api/v1/admin/ai_schemas.py`
  - `kanban/web/src/features/admin-ai/aiAdminApi.ts`
  - `agent/tests/harnesses/test_hydrogen_parity_harness.py`
  - `kanban/tests/api/test_ai_schemas_num_ctx.py`

---

## 📸 Visual System Evidence
- **Classification**: `N/A - Non-UI Ticket` (matches ticket Scoped Definition of Done: *"Visual Proof: N/A - Non-UI Ticket (backend harness, provider, repo toolkit, and prompt parity changes only)"*).
- `ux-architect` (`docs/qa/KAN-630/ui-specialist-review.md`) verified full forward/backward compatibility of `GateTranscriptModal` and `ModelCapabilityInfo` with `metadata.thinking`, `supports_vision`, `supports_thinking`, and 1:1 `untrusted_visual_screenshots` user carrier messages.

---

## 🧪 Specification vs. Implementation Forensic Cross-Check

### 1. Native Chain-of-Thought (`think=None`) & Assistant Wire Continuity
- **DTO Defaults (`agent/providers/base.py`)**: `StructuredRequest`, `ChatTurnRequest`, and `ToolCallRequest` all default `think: bool | None = None`. `ChatMessage` carries `thinking: str | None = None`.
- **Harness Propagation (`agent/harnesses/in_app_sdk.py`)**: `_run_inner` extracts `effective_think` strictly when `isinstance(raw_think, bool)` (ignoring non-bool strings/nulls and defaulting to `None`), forwarding `think=effective_think` into `_run_tool_loop`, `FINAL VERDICT TURN`, `repair_turn`, and single-turn `StructuredRequest`.
- **Ollama Wire & Length Retry (`agent/providers/ollama.py`)**:
  - `_message_to_wire` preserves multi-turn reasoning continuity on assistant turns (`if m.role == "assistant" and m.thinking: out["thinking"] = m.thinking`).
  - `chat_turn` omits `"think"` from `/api/chat` payload when `req.think is None` so `gemma4:31b` uses its native `thinking.default=true` scratchpad, deletes `"think"` and retries if an older Ollama daemon returns HTTP 400, and bumps `num_predict` to `max(budget * 2, _MIN_THINKING_OUTPUT_TOKENS)` (`8192`) on `done_reason == "length"` when `thinking` consumed the initial budget. `stream_complete` preserves `"think": False` to protect Sparkle FIM `<150ms` TTFT SLA.
- **Forensic Transcript Scrubbing (`agent/harnesses/in_app_sdk.py`)**: `_scrub_thinking_text` scrubs `ctx.ephemeral_token` and `ctx.verdict_nonce` via `scrub_transcript_text` before recording `metadata={"thinking": ...}` in `TranscriptCollector`.
- **Status**: **PASS**

### 2. Evidence-First Verdict Schema Ordering, Nonce Omission & `INV-RC-CITED-01`
- **Explicit Field Order (`agent/harnesses/in_app_sdk.py:316-336`)**: Both `StrictVerdictSchema` and `StrictRcVerdictSchema` explicitly declare fields in exact Evidence-First order: `["cited_files", "reason_markdown", "grade", "decision", "add_labels"]` without relying on subclass inheritance order.
- **Contradictory Nonce Prompt Removed**: `final_prompt_msg` cleanly states `"FINAL VERDICT TURN. Tools are disabled. Produce the final decision conforming to schema 'kb-transition-verdict/v1'."` with zero `with nonce = ...` leakage; Python seals `ctx.verdict_nonce` server-side.
- **`INV-RC-CITED-01` Blind-Approval Guard**: When `effective_is_rc` is true, `repo_toolkit is not None`, and `parsed.decision == "approve"`, requires both `any(t.status == "ok" for t in self.last_tool_traces)` and `len(parsed.cited_files) >= 1`; otherwise deterministically downgrades to `decision="reject"`, `grade="F"`.
- **Status**: **PASS**

### 3. 800-Line Clamped `repo_read_file` & Unstarved Budgets
- **800-Line Span & Graceful Clamping (`agent/tools/repo_tools.py` & `agent/tools/schemas.py`)**:
  - `MAX_FILE_READ_LINES_SPAN = 800`; default `end_line: int = 800` in both `BareGitRepoToolkit.repo_read_file` and `_RepoReadFileArgs`.
  - Rejects `start < 1 or end < start` with `CODE_REPO_LINE_RANGE_INVALID`, while wide spans `(end - start + 1) > 800` gracefully clamp to `end = start + 799`.
- **Unstarved Harness Budgets (`in_app_sdk.py`)**:
  - `MAX_TOOL_OUTPUT_BYTES = 65_536` (`64 KiB`), `MAX_TURN_TOOL_OUTPUT_BYTES = 262_144` (`256 KiB`), `MAX_TOTAL_TOOL_OUTPUT_BYTES = 262_144`, `MAX_TURNS_LIMIT = 12`, `MAX_TOOL_CALLS_LIMIT = 80`.
- **Status**: **PASS**

### 4. 1:1 Per-Screenshot Image Carrier, 5 MiB / 16-Image Caps & All-Viewport Prompt Parity
- **Wire Split & Caps**: `_messages_to_ollama_wire` strips `"images"` from `role == "tool"` dicts and emits an immediately following `role="user"` carrier; `MAX_CHAT_IMAGES = 16`, `MAX_IMAGE_READ_BYTES = 5 MiB`, `MAX_TOTAL_IMAGE_BYTES = 16 MiB`, and `MAX_IMAGES_PER_TURN = 16` + `_TOKENS_PER_IMAGE_ESTIMATE = 512`.
- **1:1 Outside-Delimiter Per-Screenshot Carrier**: Emits one `ChatMessage(role="user", images=(img_obj,))` per screenshot with `UNTRUSTED_VISUAL_SCREENSHOT [i/N]` outside `ctx.delimiter` and `[i/N] path=... dims=WxH sha256=...` inside `ctx.delimiter`.
- **Capability Discovery**: `model_capabilities.py`, `service.py`, `ai_schemas.py`, and `aiAdminApi.ts` expose `supports_vision` and `supports_thinking` across `/api/show` and OpenWebUI payloads.
- **Status**: **PASS**

### 5. Mandatory Feature Unit Tests, Coverage & Quality Gates
- **Unit Test Suite**: `1,122 passed, 0 failed` (`97%` aggregate coverage) + `17 passed` AI provider API/schema tests (`100%` coverage on `ai_schemas.py`).
- **Static Checks**: `make check` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations`) exited `0`.
- **Status**: **PASS**

---

## 🎯 Realistic Quality Certification
- **Overall Quality Rating**: **A**
- **Design Implementation Level**: **Excellent**
- **System Completeness**: **100%** of `KAN-630` Scoped Technical Actions, Mandatory Feature Unit Tests, and Definition of Done verified on disk.
- **Production Readiness**: **READY**

## 🔄 Deployment Readiness Assessment
- **Status**: **READY** (Grade **A**)
- **Revision Cycle Required**: **NO** - all security invariants, 800-line/256 KiB/16-image parity budgets, unit test coverage, and specialist approvals are forensically verified.
