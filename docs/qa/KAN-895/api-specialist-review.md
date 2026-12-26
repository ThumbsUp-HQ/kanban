# API & Backend Architecture Specialist Review - KAN-895

- **Ticket:** `KAN-895` (`[KB-ONBOARD-4L-01] Implement 4-Level Agent Onboarding Casting Engine, Query Params & Signed Skill Pack Resolution on /llms*`)
- **Reviewed Worktree Commit:** `34f3448dddc8104f366e0fca98e7130e20cbbc5f`
- **Reviewer:** `backend-architect` (Read-Only Sub-Agent Audit)
- **Scope Audited:**
  - `kanban/ops/llms_txt.py`
  - `kanban/api/v1/system.py`
  - `kanban/api/v1/user_settings.py`
  - `llms.txt` and `llms-setup.txt`
  - `kanban/tests/test_llms_txt_casting.py` and `kanban/tests/api/test_llms_txt.py`
  - `agent/tests/test_onboarding_casting_behavior.py`
  - `docs/qa/KAN-895/git-diff.patch`, `changed-files-manifest.txt`, `unit-test-results.txt`, `build-check.txt`, and `message-to-reality-checker.md`

---

## 1. Strict Query-Parameter Validation & Hostile-Input Defense (`400 BAD_REQUEST`)

- **Frozen Pydantic Cast Model (`kanban/ops/llms_txt.py:173-201`):** `OnboardingCastConfig(frozen=True, extra="forbid")` defines `level` (`level_1_manual | level_2_exec | level_3_plan_exec | level_4_factory`, defaulting to `level_4_factory`) and all 6 orthogonal overrides (`install_ticket_skill`, `install_manager_skill`, `planning_subagents`, `enable_closing_gates`, `execution_topology`, `persistence_scope`), automatically hydrating omitted fields from `_LEVEL_DEFAULTS[level]` via `@model_validator(mode="before")`.
- **Fail-Closed Query Parsing Without Reflected Input (`kanban/ops/llms_txt.py:209-309`):** `parse_onboarding_cast_config(request)` iterates `request.query_params.multi_items()` and rejects:
  1. ASCII control characters (`< 0x20`, `0x7F`) and UTF-16 lone surrogates (`0xD800..0xDFFF`) in either key or value (`_has_control_or_surrogate`),
  2. Unknown query keys outside `ALLOWED_CAST_QUERY_PARAMS`,
  3. Duplicate query keys (`seen_keys`),
  4. Whitespace-padded or non-`"true"`/`"false"` boolean strings (`_parse_bool_query_value`), and
  5. Out-of-domain enum values (`_validate_enum_query_value`).
- Every failure raises `ProblemException(code="BAD_REQUEST", status=400, ...)` with static detail messages and zero raw query reflection, blocking reflected prompt-injection and XSS vectors across all `/llms*` and `/api/v1/system/skills` surfaces.

## 2. Deterministic Block Assembly Across All 7 Endpoints & Static Parity

- **Unified 7-Endpoint Cast Wiring (`kanban/ops/llms_txt.py:2112-2255`, `kanban/api/v1/system.py:434-454`):** `parse_onboarding_cast_config(request)` drives deterministic block assembly across:
  1. `GET /llms.txt` (`MAX_LEVEL_1_LLMS_TXT_BYTES = 2048` on Level 1; `MAX_LLMS_TXT_BYTES = 8192` on Levels 2-4),
  2. `GET /llms-full.txt`,
  3. `GET /llms-setup.txt` (`<= 2048` bytes across all 4 levels),
  4. `GET /llms-setup/{stage_slug:path}` (`stage-2-admin.txt`, `stage-3-skills.txt`, `stage-4-handoff.txt` `<= 2400` bytes),
  5. `GET /llms-skills`,
  6. `GET /llms-skills/{skill_slug:path}` (returns `404` when a skill is excluded by the active cast configuration), and
  7. `GET /api/v1/system/skills`.
- **Canonical Query Propagation (`kanban/ops/llms_txt.py:312-336`):** `build_cast_query_string(cast_config)` returns `""` for default `level_4_factory` and emits deterministic `?level=...` query suffixes across progressive-discovery links when non-default cast options are active. Repo-root `llms.txt` and `llms-setup.txt` match default `get_llms_txt_content()` and `get_llms_setup_txt_content()` byte-for-byte with zero Unicode dashes.

## 3. Level 1 MCP-Only Budget, 0-Skill Fail-Closed `503` Policy & Idempotent Dial-Down

- **Level 1 (`level_1_manual`) Budget & Zero-Skill Resolution (`kanban/ops/llms_txt.py:1395-1430, 1463-1522`):** Level 1 `/llms.txt` stays strictly `<= 2048` UTF-8 bytes, omits `reality-checker` and closing gates, and yields `0` skills on `/llms-skills` and `/api/v1/system/skills`.
- **Production Fail-Closed `503` Preserved at 0 Skills (`kanban/ops/llms_txt.py:595-631`):** `resolve_skill_signing_public_metadata` resolves `(key_id, public_key_ed25519)` directly from `_resolve_signing_root_kek` rather than indexing `skills[0]`, preventing `IndexError` on empty Level 1 catalogs while still failing closed with HTTP `503 SIGNING_KEY_UNAVAILABLE` when `MASTER_KEK` is missing in production/standalone deployment modes (`test_level_1_empty_skills_production_fail_closed_503`).
- **Idempotent Dial-Down & Reconfiguration Notice:** `stage-3-skills.txt?level=level_1_manual` emits explicit no-op skip plus idempotent cleanup instructions (pruning `.agents/skills/kanban-*` while preserving user-authored non-`kanban-*` skills, and stripping the `<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->` marker block in `AGENTS.md`), and `RECONFIGURE_HANDOFF_NOTICE` is present across `/llms.txt`, `/llms-setup.txt`, and `/llms-setup/stage-4-handoff.txt` across all 4 levels.

## 4. Sacred `Reality Checker` Verbatim Invariant

- **Zero Drift Verification (`kanban/ops/llms_txt.py:932, 1419-1427`):** `_SKILL_REALITY_CHECKER_MD = CANONICAL_REALITY_CHECKER_SUBAGENT_MD` is served byte-for-byte verbatim whenever `enable_closing_gates=True` across all 4 onboarding levels (verified via SHA-256 equality in `test_sacred_reality_checker_verbatim_sha256_across_all_4_levels`).
- **Manifest & Diff Audit:** `changed-files-manifest.txt` and `git-diff.patch` confirm zero modifications to `.agents/agents/reality-checker.md` and `kanban/agents/reality_checker_persona.py`.

## 5. Ed25519 Variant-Safe Signature Cache & Distinct ETags

- **3-Tuple Cache Key & Lock Discipline (`kanban/ops/llms_txt.py:401-405, 634-685`):** `_SKILL_SIGNATURE_CACHE` is keyed on `(key_id, asset.slug, asset.sha256)` and bounded to `_MAX_SIGNATURE_CACHE_ENTRIES = 64` under `_SKILL_SIGNATURE_CACHE_LOCK = threading.RLock()`.
- **Cryptographic Hygiene & HTTP Conditional GETs:** Ephemeral Ed25519 seeds derived via `CRYP-01` (`SKILL_SIGNING_HKDF_PURPOSE = "llms-skills-ed25519-v1"`) are never cached in memory; distinct cast variants of the same skill slug produce distinct valid Ed25519 signatures and distinct content SHA-256 `ETag` headers (`304 Not Modified` on matching variant ETag, `200 OK` on cross-variant ETag).

## 6. `AgentOnboardingPrefs` Persistence Compatibility & Test Coverage

- **Backward-Compatible User Preferences (`kanban/api/v1/user_settings.py:1078-1207, 1306-1337, 1487-1570`):** `AgentOnboardingPrefs`, `AgentOnboardingPrefsPatch`, and `UpdateUserPreferencesRequest` add optional `level` and 6 override fields defaulting to `None`, preserving legacy preferences without `level` via deterministic `to_cast_config()` hydration and supporting explicit `null` field resets via `model_fields_set`.
- **Non-Blocking Wave Integration Note:** Because `KAN-895` observed its backend-only file boundary (zero frontend touches), `merge-ci` should refresh `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` if `pnpm --dir kanban/web check:api` detects the new optional `AgentOnboardingPrefs` schema properties during Wave 3 integration.
- **Coverage & Behavioral Proof:** `unit-test-results.txt` records 117 passed tests in `kanban/` (`kanban/api/v1/system.py` at 99%, `kanban/ops/llms_txt.py` at 97%, and 100% line coverage across all touched blocks in `kanban/api/v1/user_settings.py`) plus 7 passed `FixtureLLMProvider` behavioral tests in `agent/tests/test_onboarding_casting_behavior.py`, with `ruff`, `mypy`, and `lint-imports` all green in `build-check.txt`.

Verdict: APPROVED
