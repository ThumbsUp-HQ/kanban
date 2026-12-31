# KAN-980 Verification Packet Guide (`[SEC-AGENTS-001]`)

## Sacred `Reality Checker` Byte-Parity Attestation
Zero edits were made to any `Reality Checker` file (`git diff` is `0` bytes):
- `.agents/agents/reality-checker.md`: `49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92`
- `.agents/skills/kanban-agent-manager/references/reality-checker.md`: `49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92`
- `kanban/agents/reality_checker_persona.py`: `372137e9669ba713aa66854b37d38fdb3993c9f1adc07e45cb60e15b7c19f82f`

Asserted programmatically by `test_sacred_reality_checker_files_unchanged_sha256` in `kanban/tests/docs/test_llms_and_skills.py`.

## Turn-1 Primary Source Files
- `kanban/ops/llms_txt.py` (`L940-L1068`, `L1615-L1640`, `L2230-L2245`) - Stage 1-4 templates, safe symlinks, trust anchor, zero `--json-out -`.
- `llms-setup.txt` (`L1-L40`) - Synced digest-pinned hardened Stage 1 Docker boot guide.
- `llms.txt` (`L1-L32`) - Synced Key Links and Section 0 trust anchor / safe dial-down / secrets-out-of-chat.
- `.agents/skills/kanban-admin/SKILL.md` (`L96-L103`, `L150-L154`) - `STOR-03` bare-git mirrors fix and per-mutation approval / allowlist / no downgrade for `ai_provider_configs.base_url`.
- `.agents/skills/kanban-agent-manager/SKILL.md` (`L64-L66`) - Mandatory `codex exec -s read-only -` sandbox flag for Codex `reality-checker`.
- `agent/tests/test_onboarding_casting_behavior.py` (`L56-L86`, `L305-L338`) - Symlink-refusal & repo-containment dial-down helper and negative test.
- `kanban/tests/api/test_llms_txt.py` (`L855-L866`) - Updated Stage 1 assertions for pinned image digest and hardening flags.
- `kanban/tests/docs/test_llms_and_skills.py` (`L125-L145`) - Sacred `Reality Checker` SHA-256 parity test and full KAN-980 / `llms_txt.py` branch coverage (`99%`).

Total Turn-1 cited lines: `357` (`<= 360`).

## Requirement-to-Source Verification Map
1. **Upstream Ed25519 Trust Anchor & Safe Dial-Down / Symlink Guards**
   - `kanban/ops/llms_txt.py#L1010-L1035` and `L1615-L1640`: Requires verifying `X-Kanban-Skill-Signature` / `sha256` against a pinned upstream release Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) before writing `.agents/skills/` or creating symlinks; explicitly forbids trusting same-response `public_key_ed25519` (TOFU bypass). Enforces `[ ! -L AGENTS.md ] && [ ! -L .agents ] && [ ! -L .claude ]`, `realpath -m` containment checks, and symlink-safe `CLAUDE.md` / `.claude/skills` handling before `ln -sf` / `ln -sfn`.
   - `kanban/ops/llms_txt.py#L2230-L2245`: Adds explicit `Trust Anchor:` warning on `/llms-skills` index metadata.
   - `llms.txt#L1-L32`: Synced verbatim with `get_llms_txt_content()` (key links, Section 0 trust anchor, safe dial-down, zero `--json-out -`).
   - `agent/tests/test_onboarding_casting_behavior.py#L56-L86`, `L305-L338`: `_assert_contained_non_symlink` hardens `_apply_idempotent_dial_down_to_level_1` and negative test proves symlinked skill dirs, `.agents/skills`, and `AGENTS.md` are refused without touching outside sentinels.
2. **Keep Admin Secrets Out of Agent Context, Safe Shell Passing & Hardened Image**
   - `kanban/ops/llms_txt.py#L940-L1068` and `llms-setup.txt#L1-L40`:
     - Replaces unpinned `adamoutler/thumbs-up-kanban:latest` with digest-pinned `ghcr.io/thumbsup-hq/thumbs-up-kanban@sha256:<RELEASE_DIGEST>` (`cosign verify --key cosign.pub`) plus `--security-opt no-new-privileges:true`, `--cap-drop=ALL`, `--pids-limit 512`, and `--memory 2g`.
     - Stage 2 removes `kanban-ctl auth bootstrap --json-out -` in favor of `umask 077` writing to operator-only `0600` `/run/kanban/bootstrap.json` (or human TTY), never stdout/chat; passes `KB_PROJECT_NAME`, `KB_PROJECT_KEY`, and `KB_PRESET` via `docker exec -e` + single-quoted `sh -eu -c` (no `"<NAME>"`/`"<KEY>"` interpolation); requires explicit user confirmation before configuring Ollama `base_url` (`http://host.docker.internal:11434`, SSRF policy note) or discovered models.
     - Stage 4 passes `KB_PROJECT_KEY` via `os.environ` with strict `re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", key)` and `urllib.parse.urlencode` (no `python3 -c` `<KEY>` interpolation) and keeps `temp_password` out of agent chat context.
   - Strict byte budgets enforced across all 4 levels and worst-case cast query strings (`setup`: `1655/2048` default, `1849/2048` worst; `l1 llms.txt`: `1953/2048`; `l4 llms.txt`: `9249/12288`; all stages `<= 2400`).
3. **Hardened Project Skills**
   - `.agents/skills/kanban-admin/SKILL.md#L96-L103`, `L150-L154`: Fixes bare-git mirror typo (`STOR-02` -> `STOR-03`) and requires explicit per-mutation user approval, a strict host allowlist, and zero HTTPS-to-HTTP downgrade before editing `ai_provider_configs.base_url`.
   - `.agents/skills/kanban-agent-manager/SKILL.md#L64-L66`: Adds mandatory external sandbox flag `codex exec -s read-only -` in the Codex `reality-checker` cross-harness mapping row.

## Proof Artifacts & Specialist Status
- `docs/qa/KAN-980/unit-test-results.txt`: Literal unfiltered `-q -W error --cov=kanban.ops.llms_txt --cov-branch --cov-report=term-missing` (`14 passed`, `0` warnings, `99%` branch coverage on `kanban/ops/llms_txt.py`, `EXIT_CODE=0`). Adjacent `kanban/tests/api/test_llms_txt.py` updated at line 858 for pinned image/hardening flags (`15 passed in 9.27s`, `-W error`).
- `docs/qa/KAN-980/build-check.txt`: Full-repo `ruff check .`, `ruff format --check .` (`4952 files`), `mypy` (`1949 source files`), `lint-imports` (`2 kept, 0 broken`), and `scripts.check_no_dashes --all` (`EXIT_CODE=0`).
- `docs/qa/KAN-980/git-diff.patch`: Commit-scoped diff excluding `docs/qa/` (`1379` lines).
- `docs/qa/KAN-980/api-specialist-review.md`: `Verdict: APPROVED` (`security-engineer` / `backend-architect`).
- `docs/qa/KAN-980/ui-specialist-review.md`: `Verdict: APPROVED` (`ux-architect` Frontend/UX & Agent Onboarding Consumption Audit).
- `docs/qa/KAN-980/changed-files-manifest.txt`: Verified via `kanban-ctl verify-qa-packets --ticket KAN-980 --refresh-manifests`.
