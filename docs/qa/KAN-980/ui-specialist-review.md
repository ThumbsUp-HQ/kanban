# UI, Human Custody & Agent-Onboarding UX Specialist Review - KAN-980

- **Ticket:** KAN-980 (`[SEC-AGENTS-001]` Harden `llms.txt` Skill Verification, Onboarding Secrets/Shell Safety, and Skill Sandboxes)
- **Verdict:** APPROVED
- **Specialist:** `ux-architect` (Dual Specialist Gate - Human & Agent Onboarding UX Audit)
- **Branch Commit Audited:** `0b66642693cbb2704a016615370381adc1f65794` (`feat/KAN-980` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-980/changed-files-manifest.txt`)

## 1. Scope & Onboarding Surfaces Audited

Audited `llms.txt` (`97` lines), `llms-setup.txt` (`42` lines), `kanban/ops/llms_txt.py` (`2556` lines), `.agents/skills/kanban-admin/SKILL.md` (`160` lines), `.agents/skills/kanban-agent-manager/SKILL.md` (`161` lines), `agent/tests/test_onboarding_casting_behavior.py` (`338` lines), `kanban/tests/api/test_llms_txt.py` (`1056` lines), `kanban/tests/docs/test_llms_and_skills.py` (`780` lines), and `docs/qa/KAN-980/{message-to-reality-checker.md,unit-test-results.txt,build-check.txt,changed-files-manifest.txt}`.

## 2. Progressive Human & Agent Information Architecture (`llms.txt` & `llms-setup.txt`)

1. **Clear Progressive Onboarding Hierarchy (`llms.txt:L6-L97`):**
   - Preserves an scannable, low-friction structure: `## Key Links` (direct pointers to `/llms-setup.txt`, `/llms-skills`, `/docs/getting-started`, `/docs/feature-comparison`, and `ThumbsUp-HQ/kanban`) -> `## Humans` (2-option paste-or-URL handoff for Claude Code, OpenAI Codex, Gemini CLI / Antigravity, and Cursor) -> `## Agents` (`### 0. First-Time Local Setup (Progressive Discovery)` -> `### 1. Platform & 3-Surface MCP Quick-Map` -> `### 1b. Low-Context Agent Workflow` -> `### 2. How to Create & Approach Tickets` -> `### 3. Mandatory Interactive Onboarding Directive` -> `### 4. Recommended Skills Catalog`).
   - Maintains 1:1 root-file parity between `llms.txt` / `llms-setup.txt` and `get_llms_txt_content()` / `get_llms_setup_txt_content()`, including the persistent reconfiguration footer (`"Point me at /llms.txt at any time to reconfigure your automation level (Levels 1-4), skills, planning specialists, or closing gates."`).
2. **Strict Context & Byte Budgets Preserved (`kanban/tests/docs/test_llms_and_skills.py:L226-L271`):**
   - Verified across all 4 onboarding levels (`level_1_manual`..`level_4_factory`) and worst-case cast query-string combinations:
     - `llms-setup.txt`: `1655 / 2048` bytes default (`1849 / 2048` worst-case cast, `<= 2048`).
     - `level_1_manual` `/llms.txt`: `1953 / 2048` bytes (`<= 2048`).
     - `level_4_factory` `/llms.txt`: `9249 / 12288` bytes (`<= 12288`).
     - Stage 2-4 progressive documents (`stage-2-admin`, `stage-3-skills`, `stage-4-handoff`): all `<= 2400` bytes (`MAX_LLMS_SETUP_STAGE_BYTES`).

## 3. Secret-Free Human Custody Handoff & Explicit Consent UX

1. **Operator-Only `0600` Bootstrap vs Human TTY Flow (`kanban/ops/llms_txt.py:L992-L1068`):**
   - Eliminates `--json-out -` so `temp_password` and `bootstrap_api_key` never enter agent stdout or LLM chat history.
   - Stage 2 writes bootstrap credentials under `umask 077` to `/run/kanban/bootstrap.json` inside the container's `noexec,nosuid,nodev` `/run/kanban` tmpfs (`STOR-07`, `0600` operator-only permissions) using `docker exec -e KB_PROJECT_NAME -e KB_PROJECT_KEY -e KB_PRESET` environment passing (zero shell-interpolated `"<NAME>"`/`"<KEY>"` placeholders), then revokes the bootstrap token via `kanban-ctl auth revoke-bootstrap`.
   - Stage 4 opens two clean, secret-free SPA routes (`/settings/profile?onboarding=password#change-password` and `/settings/mcp?scope=project&project=<KEY>&onboarding=token`) via `os.environ["KB_PROJECT_KEY"]` + `re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", key)` + `urllib.parse.urlencode`, instructing the human operator to read `temp_password` directly from `/run/kanban/bootstrap.json` or TTY, enroll MFA (TOTP/Passkey), set a permanent password, delete the `0600` file, and mint a scoped `kb_agt_*` key.
2. **Explicit User Confirmation on AI Provider Endpoints (`kanban/ops/llms_txt.py:L1004-L1006`, `.agents/skills/kanban-admin/SKILL.md:L96-L103`, `L150-L154`):**
   - Stage 2 requires explicit user confirmation before configuring local Ollama (`base_url: "http://host.docker.internal:11434"`, with SSRF allowlist notice) and directs application through the Admin UI or an operator-side script.
   - `kanban-admin/SKILL.md` aligns bare-git mirror documentation to `STOR-03` and mandates explicit per-mutation user approval, a strict host allowlist, and zero HTTPS-to-HTTP downgrade before any `ai_provider_configs.base_url` edit.
3. **Anti-TOFU Skill Verification, Safe Symlink Containment & Sandboxed Codex Gate (`kanban/ops/llms_txt.py:L1014-L1035`, `L1615-L1640`, `L2230-L2245`, `.agents/skills/kanban-agent-manager/SKILL.md:L64-L66`):**
   - Stage 3 and `/llms-skills` clearly warn agents and humans to verify `X-Kanban-Skill-Signature` / `sha256` against a pinned upstream release Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) rather than trusting same-response `public_key_ed25519` (TOFU).
   - Both Stage 3 symlink creation and Level 4 -> Level 1 idempotent dial-down refuse symlinked `AGENTS.md`, `.agents`, `.claude`, or `kanban-*` directories and enforce repo-root containment while preserving user-authored `AGENTS.md` content and custom skills.
   - `kanban-agent-manager/SKILL.md` specifies `codex exec -s read-only -` for external Codex `reality-checker` runs.

## 4. Sacred `Reality Checker` Byte-Parity & QA Packet Verification

- Verified `Reality Checker` files remain 100% untouched (`0`-byte diff), enforced by `test_sacred_reality_checker_files_unchanged_sha256`:
  - `.agents/agents/reality-checker.md`: `49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92`
  - `.agents/skills/kanban-agent-manager/references/reality-checker.md`: `49211fa7ae65a94a4afd97639e010a26d26d0ee21d40cbac746e60a40c33ce92`
  - `kanban/agents/reality_checker_persona.py`: `372137e9669ba713aa66854b37d38fdb3993c9f1adc07e45cb60e15b7c19f82f`
- Verified all Turn-1 `file:Lstart-Lend` citations (`357` total lines `<= 360`) are strictly `<= wc -l`, `unit-test-results.txt` passes with `99%` branch coverage on `kanban/ops/llms_txt.py` (`14 passed`, `0` warnings, `EXIT_CODE=0`), and `build-check.txt` passes all 5 full-repo gates (`EXIT_CODE=0`).

**Final UI/UX & Agent-Onboarding Gate Decision:** `APPROVED`
