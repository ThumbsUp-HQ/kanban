# UI, UX & Frontend Contract Specialist Gate Review - KAN-895

- **Ticket:** `KAN-895` (`[KB-ONBOARD-4L-01]`)
- **Reviewed Commit:** `34f3448dddc8104f366e0fca98e7130e20cbbc5f`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Screenshots:** `N/A - Non-UI Backend Casting Ticket`
- **Reviewed Artifacts:**
  - `docs/qa/KAN-895/git-diff.patch`
  - `docs/qa/KAN-895/message-to-reality-checker.md`
  - `docs/qa/KAN-895/unit-test-results.txt`
  - `docs/qa/KAN-895/build-check.txt`
  - `kanban/ops/llms_txt.py`
  - `kanban/api/v1/system.py`
  - `kanban/api/v1/user_settings.py`
  - `llms.txt`
  - `llms-setup.txt`

---

## 1. Frontend Contract Readiness for `KAN-896` & `KAN-897` (`user_settings.py`, `system.py`)

- **Backward-Compatible Schema Extension (`kanban/api/v1/user_settings.py:1060-1207, 1306-1337`):**
  - `AgentOnboardingPrefs`, `AgentOnboardingPrefsPatch`, and `UpdateUserPreferencesRequest` cleanly expose optional `level` (`"level_1_manual" | "level_2_exec" | "level_3_plan_exec" | "level_4_factory"`) alongside the 6 typed override fields (`install_ticket_skill: bool | None`, `install_manager_skill: bool | None`, `planning_subagents: "none" | "single" | "multi" | None`, `enable_closing_gates: bool | None`, `execution_topology: "single_thread" | "teamwork" | "swarm" | None`, `persistence_scope: "local_only" | "global_allowed" | None`), while preserving all existing legacy fields (`scope`, `execution_mode`, `model_strategy`, `qa_rigor`, `custom_notes`) under `ConfigDict(extra="forbid")`.
  - `_resolve_optional_patch_field()` (`user_settings.py:1487-1498`) inspects `model_fields_set` on both top-level and nested `agent_onboarding_prefs` payloads so future UI controls in `KAN-896`/`KAN-897` can either override individual toggles or explicitly pass `null` to reset overrides back to level defaults.
  - `AgentOnboardingPrefs.to_cast_config()` (`user_settings.py:1114-1149`) deterministically hydrates `OnboardingCastConfig` from either modern `level` rows or legacy preference rows without breaking existing `PersonalSettingsPage` / `AgentOnboardingPromptCard` consumers.
- **Dynamic Skills Catalog & Prompt Contract (`kanban/api/v1/system.py:434-454`, `kanban/ops/llms_txt.py:1872-1927`):**
  - `GET /api/v1/system/skills` parses `OnboardingCastConfig` query parameters and returns level-aware `llms_txt_url`, `llms_full_url`, `onboarding_prompt`, `skills` (with canonical `build_cast_query_string` URLs, `sha256`, and Ed25519 signatures), and valid `key_id` / `public_key_ed25519` metadata even when `skills` is `[]` under `level_1_manual`.

---

## 2. 4-Level `/llms.txt` & `/llms-setup*` Human-Agent Handoff Ergonomics (`llms_txt.py`, `llms.txt`, `llms-setup.txt`)

- **Clear Progressive Level Hierarchy & Compact Level 1 Budget:**
  - **Level 1 (`level_1_manual`):** `_build_llms_txt_level_1()` (`llms_txt.py:1609-1657`) produces a concise `<= 2,048`-byte (`MAX_LEVEL_1_LLMS_TXT_BYTES`) MCP-only map with an explicit `No-Skills & No-Gates Guardrail` (`0` skills, `planning_subagents: none`, `closing_gates: disabled`), and `_build_stage_3_skills_content()` (`L1479-1505`) renders an explicit `Skip Repo-Local Skills (Level 1 Manual MCP-Only)` stage advancing directly to `stage-4-handoff.txt`.
  - **Levels 2, 3 & 4 (`level_2_exec`, `level_3_plan_exec`, `level_4_factory`):** Assembled from deterministic composable blocks (zero regex stripping), omitting specialist review requirements cleanly when `planning_subagents="none"`, emitting minimal canonical query strings via `build_cast_query_string()` (`""` for default Level 4), and keeping repo-root `llms.txt` and `llms-setup.txt` synchronized with default output.
- **Reconfiguration Handoff & Idempotent Dial-Down UX:**
  - `RECONFIGURE_HANDOFF_NOTICE` (`"Point me at `/llms.txt` at any time to reconfigure your automation level (Levels 1-4), skills, planning specialists, or closing gates."`) appears across all 4 levels in `/llms.txt`, `/llms-setup.txt` (`<= 2,048` B), and `/llms-setup/stage-4-handoff.txt` (`<= 2,400` B).
  - Section `0.` and `stage-3-skills.txt` provide an idempotent dial-down rule instructing agents to remove unselected `.agents/skills/kanban-*` directories (without touching user-authored custom skills) and prune `<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->` from `AGENTS.md` when switching down levels.
- **Sacred `Reality Checker` & Ed25519 Variant Integrity:**
  - `reality-checker.md` always serves `CANONICAL_REALITY_CHECKER_SUBAGENT_MD` byte-for-byte verbatim across every enabled configuration, and `_SKILL_SIGNATURE_CACHE` (`L354`) keys entries on `(key_id, asset.slug, asset.sha256)` under `_SKILL_SIGNATURE_CACHE_LOCK` so every cast skill variant serves a valid Ed25519 signature and distinct HTTP `ETag`.

---

## 3. Error Message Ergonomics & Hostile Input Protection (`llms_txt.py:189-264`)

- `parse_onboarding_cast_config()` validates `request.query_params.multi_items()` across `/llms.txt`, `/llms-full.txt`, `/llms-setup.txt`, `/llms-setup/{stage}.txt`, `/llms-skills`, `/llms-skills/{slug}.md`, and `/api/v1/system/skills`.
- Unknown keys, duplicate keys, ASCII control characters, UTF-16 lone surrogates, and invalid boolean/enum values return HTTP `400 BAD_REQUEST` (`ProblemException`) with concise, static diagnostic copy (`"Unsupported onboarding query parameter."`, `"Duplicate onboarding query parameter."`, `"Invalid boolean onboarding query parameter value."`, `"Invalid onboarding query parameter value."`) and **zero raw query value reflection**, preventing reflected prompt-injection or log/response smuggling.

---

## 4. Test & Build Verification

- **Unit, RLS & Behavioral Tests (`unit-test-results.txt`):** `117 passed` across `test_llms_txt_casting.py`, `test_llms_txt.py`, and user preferences suites (`99%` coverage on `kanban/api/v1/system.py`, `97%` coverage on `kanban/ops/llms_txt.py`), plus `7 passed` in `agent/tests/test_onboarding_casting_behavior.py` (`FixtureLLMProvider` behavioral verification of Level 1 MCP-only flow, Level 4 -> Level 1 idempotent dial-down, and Level 3 `planning_subagents=none`) and sacred `Reality Checker` parity tests.
- **Static & Hygiene Gates (`build-check.txt`):** `ruff format --check`, `ruff check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), and `check_no_dashes` all exited `0` with plain ASCII punctuation throughout.

Verdict: APPROVED
