# Reality Checker QA Handoff: KAN-895

## Turn-1 Primary Source Files

Batch-read these exact modified line ranges (`<120` lines per slice):

| File | Exact `L<start>-L<end>` Ranges | Feature Verified |
| :--- | :--- | :--- |
| `docs/qa/KAN-895/llms-variants-proof.txt` | `L1-L15` | Deterministic byte sizes (`level_1_manual` `1687`B `<= 2048`B), `RECONFIGURE_HANDOFF_NOTICE` across all 4 levels in `/llms.txt`/`/llms-setup.txt`/`stage-4-handoff`, canonical `reality-checker.md` `sha256` equality, and 3-tuple cache keys |
| `kanban/ops/llms_txt.py` | `L85-L135`, `L168-L280`, `L398-L412`, `L598-L686`, `L870-L880`, `L1439-L1455`, `L1590-L1650` | `RECONFIGURE_HANDOFF_NOTICE`, `OnboardingCastConfig(extra="forbid")`, `parse_onboarding_cast_config`, `_SKILL_SIGNATURE_CACHE` `(key_id, asset.slug, asset.sha256)` + `resolve_skill_signing_public_metadata`, verbatim `_SKILL_REALITY_CHECKER_MD`, and stage/setup casting |
| `kanban/api/v1/system.py` | `L17-L23`, `L434-L454` | `GET /api/v1/system/skills` strict query parsing & cast wiring |
| `kanban/api/v1/user_settings.py` | `L43-L51`, `L1055-L1165`, `L1306-L1337`, `L1487-L1570` | `AgentOnboardingPrefs`, `AgentOnboardingPrefsPatch`, `UpdateUserPreferencesRequest`, `to_cast_config()`, `_merge_agent_onboarding_prefs` |
| `llms.txt` | `L1-L89` | Repo-root sync with default `get_llms_txt_content()` (Section `0.` dial-down rule + `RECONFIGURE_HANDOFF_NOTICE`) |
| `llms-setup.txt` | `L1-L42` | Repo-root sync with default `get_llms_setup_txt_content()` (`RECONFIGURE_HANDOFF_NOTICE`) |
| `kanban/tests/test_llms_txt_casting.py` | `L1-L115` | 4-level casting, `400 BAD_REQUEST` anti-injection query validation, Level 1 `<=2048B` & 0-skill `503` guard, sacred RC `sha256`, Ed25519 variant cache/ETags |
| `kanban/tests/api/test_llms_txt.py` | `L750-L765` | Updated `_SKILL_SIGNATURE_CACHE` 3-tuple key length assertion (`len(cached_key) == 3`) |
| `agent/tests/test_onboarding_casting_behavior.py` | `L1-L115` | `FixtureLLMProvider` behavioral verification for Level 1 MCP-only execution, Level 4 -> Level 1 idempotent dial-down cleanup, and Level 3 `planning_subagents=none` |

## Ticket Summary
- **Ticket:** `KAN-895` (`[KB-ONBOARD-4L-01] Backend 4-Level /llms.txt & Skill Casting, Ed25519 Variant Signatures, Reconfigure Notice & Preferences Schema`)
- **Scope:** Pure backend 4-level onboarding casting, strict `400 BAD_REQUEST` query validation, deterministic block assembly, Ed25519 variant signature caching, `AgentOnboardingPrefs` schema & merge extension, and behavioral/integration test coverage.
- **Screenshots:** `N/A - Non-UI Backend Casting Ticket`

## Verification Evidence Index
- **Unit & Integration Tests:** `docs/qa/KAN-895/unit-test-results.txt`
- **Static & Security Checks (`ruff`, `mypy`, `lint-imports`, `check_no_dashes`, `secret_scan_gate`):** `docs/qa/KAN-895/build-check.txt`
- **Git Diff:** `docs/qa/KAN-895/git-diff.patch`
- **Artifact Checksums:** `docs/qa/KAN-895/changed-files-manifest.txt`

## Implementation Highlights Verified
1. **`OnboardingCastConfig(extra="forbid")` & Strict Query Parsing (`kanban/ops/llms_txt.py`, `kanban/api/v1/system.py`):**
   - Frozen `OnboardingCastConfig` supports `level` (`level_1_manual | level_2_exec | level_3_plan_exec | level_4_factory`, default `level_4_factory`) and 6 overrides (`install_ticket_skill`, `install_manager_skill`, `planning_subagents`: `none|single|multi`, `enable_closing_gates`, `execution_topology`, `persistence_scope`).
   - `parse_onboarding_cast_config` inspects `request.query_params.multi_items()` across `/llms.txt`, `/llms-full.txt`, `/llms-setup.txt`, `/llms-setup/{stage}.txt`, `/llms-skills`, `/llms-skills/{slug}.md`, and `/api/v1/system/skills`, rejecting unknown params, duplicates, control chars/surrogates, and invalid enums/booleans with HTTP `400 BAD_REQUEST` (`ProblemException`) without echoing raw query input.
2. **Deterministic Block Assembly & Sacred Reality-Checker Invariant:**
   - `level_1_manual` emits a `<= 2,048`-byte MCP-only `/llms.txt`, explicit no-skills/no-gates guardrail, `0` skills on `/llms-skills` and `/api/v1/system/skills` (resolved via `resolve_skill_signing_public_metadata` without `IndexError` and still failing closed `503` without `MASTER_KEK` in production), and a `stage-3-skills.txt` skip to `stage-4-handoff.txt`.
   - `level_2_exec` serves lean `kanban-agent-manager.md` only; `level_3_plan_exec` serves `kanban-ticket.md` + `kanban-agent-manager.md` (`planning_subagents=none` omits specialist consultation and `ui/api-specialist-review.md` blocks); `level_4_factory` preserves full default parity.
   - `RECONFIGURE_HANDOFF_NOTICE` appears across all 4 levels in `/llms.txt`, `/llms-setup.txt` (`<= 2048` B), and `stage-4-handoff.txt` (`<= 2400` B), with an idempotent dial-down rule in Section `0.`.
   - `reality-checker.md` serves `CANONICAL_REALITY_CHECKER_SUBAGENT_MD` byte-for-byte verbatim (`sha256` identical across all 4 levels).
3. **Ed25519 Variant Cache & `AgentOnboardingPrefs` Persistence:**
   - `_SKILL_SIGNATURE_CACHE` is keyed by `(key_id, asset.slug, asset.sha256)` under `_SKILL_SIGNATURE_CACHE_LOCK`, producing distinct valid Ed25519 signatures and distinct ETags per cast variant.
   - `AgentOnboardingPrefs`, `AgentOnboardingPrefsPatch`, `UpdateUserPreferencesRequest`, and `_merge_agent_onboarding_prefs` support optional `level` + 6 overrides while deterministically hydrating legacy prefs without `level`.
