# UI / UX & Agent-Experience Specialist Review - KAN-852

- **Ticket:** `KAN-852` (`[KB-AGENT-ONBOARD-01] Add Persona-Tailored kanban-ctl auth bootstrap CLI (--preset developer|security), Progressive /llms-setup.txt & /llms.txt Stages, and Non-Interactive Key-Mint Guard`)
- **Reviewer:** `ux-architect` (Native Read-Only UX & Information Architecture Specialist Subagent)
- **Visual Browser Screenshots:** `N/A - Non-UI Backend/Protocol Ticket` (Web UI surfaces and multi-viewport Playwright captures are scoped to dependent ticket `KAN-853`).
- **Audit Scope:** Progressive-discovery information architecture and cognitive-load budgets (`/llms-setup.txt`, `/llms.txt`, `/llms-setup/stage-{2,3,4}-*.txt`), autonomous persona tailoring UX and custom-field UI metadata (`kanban/cli/auth.py`), cross-ticket 2-tab handoff URL contract parity with `KAN-853`, and plain-ASCII typography hygiene (zero em/en-dashes).

---

## 1. Progressive Discovery & Cognitive-Load Information Architecture

1. **Bounded Stage Payloads for 7B-14B Local & Cloud Coding Agents (`kanban/ops/llms_txt.py`, `llms-setup.txt`, `llms.txt`):**
   - `GET|HEAD /llms-setup.txt` (`1539 / 2048` bytes, `MAX_LLMS_SETUP_BYTES = 2048`): Scoped strictly to Stage 1 Docker health check, `-p 127.0.0.1:8080:8080` loopback default paired with `-e KB_PUBLIC_ORIGIN=http://localhost:8080` (preserving WebAuthn Passkey origin compatibility on `localhost` while avoiding unintended LAN exposure), `kanban-ctl verify-install --strict-storage`, and a single deterministic pointer to `http://localhost:8080/llms.txt`.
   - `GET|HEAD /llms.txt` (`7981 / 12288` bytes, `MAX_LLMS_TXT_BYTES = 12288`): Inserts `### 0. First-Time Local Setup (Progressive Discovery)` cleanly under `## Agents` immediately before `### 1. Platform & 3-Surface MCP Quick-Map`, keeping existing `### 1.`..`### 4.` sections intact and branching deterministically on `GET /api/v1/setup/status` (`{"initialized": false}` vs `{"initialized": true}`).
   - Stage endpoints (`MAX_LLMS_SETUP_STAGE_BYTES = 2400`): `stage-2-admin.txt` (`1821` B), `stage-3-skills.txt` (`1723` B), and `stage-4-handoff.txt` (`1505` B) remain compact, linear, and numbered (`## 1.`..`## 4.`), and `kanban/web_static.py` (`L132-133`) adds `"/llms-setup.txt"` and `"/llms-setup"` to `disallowed_prefixes` so unknown `/llms-setup/*` paths return a true `404` rather than SPA `index.html` noise.
   - Repo-root `llms-setup.txt` and `llms.txt` match the runtime endpoints byte-for-byte.

2. **Autonomous Project & Persona Tailoring UX (`stage-2-admin.txt`, `kanban/cli/auth.py`):**
   - Eliminates mid-setup interrogation ("Act autonomously. Do NOT pause for a multi-question setup interview"), guiding the agent to infer a meaningful `--project-name` and uppercase `^[A-Z][A-Z0-9]{1,9}$` `--project-key` from repository manifests (or fall back cleanly to `"General"` / `"GEN"`).
   - `--preset security` (`kanban/cli/auth.py:189-236`) seeds three ergonomic, high-signal issue fields rendered in the Create Issue modal (`show_in_create_modal=True`) with canonical UI design-system metadata:
     1. `cve-id` (`CVE / Advisory ID`): `text`, `max_length: 64`, `monospace: True` (`--font-mono` alignment), `placeholder: "CVE-YYYY-NNNNN or CWE-NNN"`, `sort_order=10`.
     2. `impact` (`Impact`): `select` mapped to WCAG 2.2 AA semantic `color_token` values (`Critical -> danger`, `High -> warning`, `Medium -> accent`, `Low -> info`, `Informational -> neutral`), `sort_order=20`.
     3. `likelihood` (`Likelihood`): `select` mapped to semantic `color_token` values (`High -> danger`, `Medium -> warning`, `Low -> info`), `sort_order=30`.
   - `--preset developer` (default) seeds `0` extra custom fields so standard software engineering boards remain uncluttered.

3. **Repo-Local Skill Custody & Standing Auto-Triggers (`stage-3-skills.txt`):**
   - Enforces strict repo-local persistence (`.agents/skills/` and `AGENTS.md`, forbidding unrequested `~/.claude`, `~/.codex`, `~/.gemini`, or `~/.agents` dotfile edits), mandates verbatim preservation of `/llms-skills/reality-checker.md`, wires cross-harness symlinks (`CLAUDE.md -> AGENTS.md`, `.claude/skills -> ../.agents/skills`), and installs the fenced `<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->` Trigger 1 (`kanban-ticket`) and Trigger 2 (`kanban-agent-manager` + `kanban-ticket`) block prior to opening browser tabs.

---

## 2. Two-Tab Handoff URL Contract Parity (`KAN-852` <-> `KAN-853`) & Copy Hygiene

1. **Exact Secret-Free URL Contract Parity (`stage-4-handoff.txt`):**
   - **Tab 1 URL:** `http://localhost:8080/settings/profile?onboarding=password#change-password` (matches `KAN-853` `PersonalSettingsPage.tsx` `searchParams.get('onboarding') === 'password'` and `#change-password` spotlight anchor 1:1).
   - **Tab 2 URL:** `http://localhost:8080/settings/mcp?scope=project&project=<KEY>&onboarding=token` (matches `KAN-853` `McpAccessStudio.tsx` `scope=project`, `PROJECT_KEY_REGEX`-validated `project=<KEY>`, and `onboarding=token` callout 1:1).
   - Zero secrets (`temp_password`, `kb_adm_*`, or `kb_setup_*`) appear in any URL query string, fragment, or persisted file; headless environments receive clickable plain-text fallback URLs alongside a concise trust-building handoff summary reporting the tailored project name, key, preset, Ollama status, and one-time `temp_password`.

2. **Typography & Prose Hygiene:**
   - All progressive-discovery prompts, CLI help text, field placeholders, and stage instructions use direct technical prose with plain ASCII hyphens (`-`) and zero Unicode em-dashes or en-dashes (`uv run python -m scripts.check_no_dashes --all` exit `0`).

---

Verdict: APPROVED
