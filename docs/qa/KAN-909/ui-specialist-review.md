Status: APPROVED

# KAN-909 UI Specialist Review (Refreshed Verification)

- **Reviewer:** `ui-designer` (native custom subagent)
- **Worktree / Commit:** `swarm-b-kan909-886-07ef856b` @ `40dbf70b9601b4656436e438a49615fffc2b0b78` (verification packet cites source commit `0a2496cbc562c1b1d385862d7879be5ee752fa11`)
- **External Wiki Stage:** `fix/kan909-886-wiki-sync` @ `830f575` (parent `ffad214fa93bc54a1514e842167241cecfa4a979`, awaiting `@integrator` apply and push)

## Verification Summary
- **Strict `connect-src 'self'` CSP Fallback:** Verified across `docs/FEATURE_COMPARISON.md:137` (`connect-src 'self'` baseline fallback), `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md:448` (`connect-src 'self'; -- narrowed baseline; build_csp_policy adds wss://<authority> when KB_PUBLIC_ORIGIN is configured`), and `docs/qa/KAN-909/wiki-diff.patch` (`Feature-Comparison.md:137`).
- **Wiki & Doc Accuracy Fixes Verified in `wiki-diff.patch` and `docs/SECURITY.md`:**
  - `Automating-Workflows-and-QA-Gates.md`: `repo_read_file` 800 lines / `64 KiB` (`65,536` bytes), `repo_view_image` `5 MiB` / `16` images / `16 MiB`, `MAX_TURNS_LIMIT = 12`, `MAX_TOOL_CALLS_LIMIT = 80`, `256 KiB` (`262,144` bytes) output, and `/mcp/docs` vs in-process read aliases clarified.
  - `Using-AI-Agents-and-Runners.md`: `MAX_CHAT_IMAGES = 16`, `MAX_IMAGE_BASE64_CHARS = 7,000,000`, `read_timeout_s` (`1.0..3600.0`), and `/mcp/docs` vs in-process aliases clarified.
  - `Workspace-Project-and-Admin-Settings.md`: `mcp_allowed_tools` clarified against external `/mcp/docs` (`search`, `create`, `update`).
  - `docs/SECURITY.md:158` and `Security-Architecture-and-Threat-Model.md:151`: nonexistent `deploy/standalone/Caddyfile` removed while preserving `deploy/caddy/Caddyfile`, `kanban/web_static.py`, and `kanban/ops/fake_env_decoy.py`.
  - `Multi-Container-and-5-Network-Architecture.md:30`: updated to `136 Alembic single-head migrations`.
- **Packet & Gate Artifacts Reviewed:**
  - `docs/qa/KAN-909/git-diff.patch` (128 lines, strictly ticket-scoped), `docs/qa/KAN-909/wiki-diff.patch` (110 lines, 6 chapters), `docs/qa/KAN-909/wiki-sync-proof.txt` (`32` chapters, `184` PNGs, `0` taxonomy violations), `docs/qa/KAN-909/unit-test-results.txt` (`73 passed` + `14 passed` = `87 passed`, `EXIT=0`), `docs/qa/KAN-909/build-check.txt` (all `make check` steps incl. `136` migrations single head `p6_69_harden_system_settings_and_rls_gucs` + `pnpm --dir kanban/web build` `1.34s`, `EXIT=0`), `docs/qa/KAN-909/message-to-reality-checker.md`, and `docs/qa/KAN-909/changed-files-manifest.txt`.
  - `docs/qa/KAN-909/test-results.json` confirms isolated execution of `e2e/docs/docs-parity-kan909.spec.ts` across `desktop`, `tablet-portrait`, and `mobile`.

## Visual Spot-Check (7/14 PNGs inspected directly)
- `01-mcp-tools-24-surface1-light-mobile.png`: Crisp heading wrapping, clean contrast, clamped annotation box inside `390px`.
- `03-config-reference-secret-files-light-desktop.png` & `03-config-reference-secret-files-light-tablet-portrait.png`: Fixed label `KANBAN_DB_PASSWORD_FILE (*_FILE DSN)` verified; all 4 Configuration columns and all 5 `Persistent Docker Volumes and Paths` columns fit cleanly with zero right-rail overflow or unnecessary scroll cues.
- `03-config-reference-secret-files-light-mobile.png` & `04-config-reference-secret-files-dark-mobile.png`: Clamped red highlight boxes stay cleanly inside the `390px` viewport with visible scroll cue and right fade mask.
- `05-config-reference-col-3-default-dark-mobile.png`: Cleanly isolated `Col 3: Default (*_FILE paths)` showing all four `/run/secrets/*` pills (`kanban_db_password`, `kanban_migrator_password`, `kanban_master_kek`, `kanban_valkey_password`) completely uncovered and legible.
- `06-config-reference-col-4-desc-dark-mobile.png`: Cleanly isolated `Col 4: Description` showing all four description texts completely legible in dark mode (`database/dsn.py`, `kanban_migrator DDL`, `root MASTER_KEK`, `Valkey 8 ACL password on data_net.`).

## Non-Blocking Follow-Up Notes
- `docs/qa/KAN-909/test-results.json` starts with 3 pnpm stdout banner lines before the JSON object; strict parsers must skip lines 1-3 (consider piping raw Playwright JSON output in future runs).
- `03-config-reference-secret-files-light-{desktop,tablet-portrait}.png`: Minor `overflow-wrap: anywhere` single-letter orphan wraps (`E`, `a`, `R`) remain readable and unclipped inside narrow code pills.
- External wiki commit `830f575` is queued for `@integrator` apply and push to `ThumbsUp-HQ/kanban.wiki.git`.
