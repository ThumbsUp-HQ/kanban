# KAN-980 Verification Packet Guide (`[SEC-AGENTS-001]`)

- **Ticket:** `KAN-980` (`[SEC-AGENTS-001]` Harden `llms.txt` Skill Verification, Onboarding Secrets/Shell Safety, and Skill Sandboxes)
- **Branch:** `fix/kan980-drift` (refreshed from base `348be2e544aee99a58ff67fe2ef41e95dd935326`)
- **Environment Note:** Read-only QA gate environment (`reality-checker` has read-only file access). All tests, coverage, `make check`, and SHA-256 verification were executed offline before packet refresh.
- **Screenshots:** `screenshots/ = N/A - Non-UI Ticket` (changes target `llms.txt`, `llms-setup.txt`, `kanban/ops/llms_txt.py`, project `SKILL.md` files, and unit/doc tests only).
- **Specialist Reviews:** `docs/qa/KAN-980/api-specialist-review.md` (`31` lines) and `docs/qa/KAN-980/ui-specialist-review.md` (`46` lines) are preserved intact from pre-drift commit `0b6664269` for fresh replacement against merged HEAD.

## First-Step Direct Read List (Exact Disk Line Counts)
1. `docs/qa/KAN-980/primary-source-excerpts.md` (`230` lines) - Verbatim 1-indexed excerpts generated programmatically from disk (`183` lines checked, `EXCERPT_MISMATCHES=0`).
2. `docs/qa/KAN-980/unit-test-results.txt` (`191` lines; summary/coverage + `EXIT=0` at `L180-L191`) - `COVERAGE_CORE=ctrace`, `-v -W error`, isolated PG16 (`29 passed in 35.26s`, `0` warnings, `kanban/ops/llms_txt.py` branch coverage `99%`).
3. `docs/qa/KAN-980/build-check.txt` (`44` lines; `EXIT=0` at `L44`) - Full 7/7 `make check` (`STEP_EXIT=0` on every step).
4. `docs/qa/KAN-980/changed-files-manifest.txt` - SHA-256 digests for all target, test, and QA packet files (recomputed last; `sha256sum -c`: `15/15 OK, 0 FAILED`).
5. Target & mandated test files (disk line counts):
   - `kanban/ops/llms_txt.py` (`2556` lines)
   - `llms-setup.txt` (`42` lines)
   - `llms.txt` (`97` lines)
   - `.agents/skills/kanban-admin/SKILL.md` (`160` lines)
   - `.agents/skills/kanban-agent-manager/SKILL.md` (`92` lines)
   - `agent/tests/test_onboarding_casting_behavior.py` (`338` lines)
   - `kanban/tests/api/test_llms_txt.py` (`1056` lines)
   - `kanban/tests/docs/test_llms_and_skills.py` (`780` lines)

## Sacred `Reality Checker` Byte-Parity Attestation
Zero edits were made to any `Reality Checker` file:
- `.agents/agents/reality-checker.md`: `49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92`
- `.agents/skills/kanban-agent-manager/references/reality-checker.md`: `49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92`
- `kanban/agents/reality_checker_persona.py`: `372137e9669ba713aa66854b37d38fdb3993c9f1adc07e45cb60e15b7c19f82f`

Asserted programmatically by `test_sacred_reality_checker_files_unchanged_sha256` (`kanban/tests/docs/test_llms_and_skills.py:L141-L157`).

## AST-Verified Case-Level Test Mapping

| DoD / Security Requirement | Test File & AST Line Range | Test Function |
| :--- | :--- | :--- |
| Sacred `Reality Checker` SHA-256 parity | `kanban/tests/docs/test_llms_and_skills.py:L141-L157` | `test_sacred_reality_checker_files_unchanged_sha256` |
| Upstream Ed25519 trust anchor, anti-TOFU bypass, `/llms-skills` warning | `kanban/tests/docs/test_llms_and_skills.py:L160-L196` | `test_kan980_upstream_trust_anchor_and_no_tofu_bypass` |
| Secrets out of chat, safe shell/env passing, digest-pinned hardened image | `kanban/tests/docs/test_llms_and_skills.py:L199-L235` | `test_kan980_secrets_out_of_chat_safe_shell_and_hardened_image` |
| Byte budgets (`2048` / `2400` / `12288`) & root `llms.txt` / `llms-setup.txt` sync | `kanban/tests/docs/test_llms_and_skills.py:L238-L281` | `test_kan980_byte_budgets_and_root_file_sync` |
| `kanban-admin` (`STOR-03`, `base_url` approval/allowlist/no downgrade) & `kanban-agent-manager` (`codex exec -s read-only -`) | `kanban/tests/docs/test_llms_and_skills.py:L284-L299` | `test_kan980_project_skills_hardening` |
| Casting query parsing & all 4 level builders | `kanban/tests/docs/test_llms_and_skills.py:L302-L395` | `test_casting_query_parsing_and_all_level_builders` |
| Signing, base64 keyring, secret files & cache | `kanban/tests/docs/test_llms_and_skills.py:L398-L552` | `test_signing_base64_keyring_secret_files_and_cache` |
| Origin resolution & host guards | `kanban/tests/docs/test_llms_and_skills.py:L555-L667` | `test_origin_resolution_and_host_guards` |
| Byte limit guards & error paths | `kanban/tests/docs/test_llms_and_skills.py:L670-L712` | `test_byte_limit_guards_and_error_paths` |
| HTTP routes GET/HEAD/304/404/503 | `kanban/tests/docs/test_llms_and_skills.py:L716-L780` | `test_http_routes_get_head_304_404_and_503` |
| Level 1 MCP-only behavior | `agent/tests/test_onboarding_casting_behavior.py:L90-L165` | `test_fixture_llm_level_1_mcp_only_behavior` |
| Level 4 -> Level 1 idempotent dial-down | `agent/tests/test_onboarding_casting_behavior.py:L168-L256` | `test_fixture_llm_level_4_to_level_1_idempotent_dial_down` |
| Level 2 & Level 3 no-planning-subagents behavior | `agent/tests/test_onboarding_casting_behavior.py:L259-L301` | `test_fixture_llm_level_2_and_level_3_no_planning_subagents_behavior` |
| Symlink-refusal & repo-root containment negative test | `agent/tests/test_onboarding_casting_behavior.py:L304-L338` | `test_dial_down_refuses_symlinks_and_outside_targets` |
| API GET/HEAD `llms.txt`, `llms-full.txt`, `llms-skills`, `llms-setup.txt` | `kanban/tests/api/test_llms_txt.py:L88-L348`, `L553-L680`, `L894-L943`, `L977-L1013` | `test_llms_txt_positive_get_and_head`, `test_llms_full_txt_positive_get_and_head`, `test_llms_skills_endpoints_positive`, `test_system_skills_catalog_endpoint`, `test_llms_skills_index_and_ed25519_verification`, `test_llms_setup_progressive_stages_and_sync`, `test_llms_setup_repo_sync_limits_and_dockerfile` |
| API security, KEK fail-closed, keyring, OpenAPI parity & descriptor guards | `kanban/tests/api/test_llms_txt.py:L352-L549`, `L684-L838`, `L1016-L1056` | `test_negative_and_security_cases`, `test_content_invariants_and_byte_budgets`, `test_byte_limit_exceeded_guards`, `test_llms_txt_docs_surface_tools_parity`, `test_production_missing_kek_fails_closed`, `test_kek_rotation_keyring_resolution_and_cache_hygiene`, `test_openapi_schema_count_parity_preserved`, `test_llms_txt_stage_unknown_env_kek_and_keyring_descriptor_guards` |

## Summary of Verified Changes
1. **Upstream Ed25519 Trust Anchor & Safe Dial-Down / Symlink Guards:**
   - `kanban/ops/llms_txt.py` (`L1012-L1034`, `L1618-L1636`, `L2236-L2242`) requires verifying `X-Kanban-Skill-Signature` / `sha256` against a pinned upstream release Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) and forbids trusting same-response `public_key_ed25519` (TOFU). Enforces `[ ! -L AGENTS.md ] && [ ! -L .agents ] && [ ! -L .claude ]` and `realpath -m` repo-root containment.
   - `agent/tests/test_onboarding_casting_behavior.py` (`L56-L86`, `L304-L338`) proves symlinked skill dirs, `.agents/skills`, and `AGENTS.md` are refused without touching outside sentinels.
2. **Admin Secrets Out of Chat, Safe Shell Passing & Hardened Container Boot:**
   - `kanban/ops/llms_txt.py` (`L950-L968`, `L989-L1006`, `L1047-L1070`) and `llms-setup.txt` (`L1-L42`): digest-pinned GHCR image (`cosign verify --key cosign.pub`), `--security-opt no-new-privileges:true`, `--cap-drop=ALL`, `--pids-limit 512`, `--memory 2g`; Stage 2 `umask 077` writing `0600` `/run/kanban/bootstrap.json`, `docker exec -e` safe env passing, explicit Ollama confirmation; Stage 4 `os.environ["KB_PROJECT_KEY"]` with `re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", key)` and `urllib.parse.urlencode`.
3. **Hardened Project Skills:**
   - `.agents/skills/kanban-admin/SKILL.md` (`L98-L102`, `L152`): `STOR-03` bare-git mirrors fix and per-mutation approval / strict host allowlist / no HTTPS-to-HTTP downgrade for `ai_provider_configs.base_url`.
   - `.agents/skills/kanban-agent-manager/SKILL.md` (`L69`): mandatory `codex exec -s read-only -` sandbox flag for Codex `reality-checker` runs.
