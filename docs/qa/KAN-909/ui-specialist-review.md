# Docs/UX Specialist Review (Round 2): KAN-909

- **Ticket:** `KAN-909` (`[KB-AUDIT-DOCS-01]` Remediate Wiki-Manifest Drift, 28 Factual Doc Drift Items, `IMAGE_DIMENSIONS` PNG Metadata, Broken Links & Reverse-Proxy Hardening)
- **Worktree / Commit:** `swarm-b-docs-6dec15ff` (`b0be4b11d2376c49b0520ccbf87b82645953a151`)
- **Reviewer Role:** `ux-architect` (ArchitectUX, read-only `read_file` sandbox)
- **Deferred `merge-ci` Scope:** External wiki commit & push (`thumbs-up-kanban.wiki`) and visual `ui-designer` sign-off on `KAN-909` PNGs will execute once after `b-a11y` merges CSS fixes and `merge-ci` recaptures screenshots.

## Round 1 Blocking Defects Confirmation

1. **`docs/ARCHITECTURE_DELTA.md` internal contradictions - RESOLVED:**
   - `docs/ARCHITECTURE_DELTA.md:217` (Section 8) now documents the 3 consolidated `/mcp/docs` tools (`search`, `create`, `update`), matching `docs/ARCHITECTURE_DELTA.md:221,283`.
   - `docs/ARCHITECTURE_DELTA.md:14,294,427,459` consistently report `332` paths, `439` operations, and `469` schemas (no stale `275/366/384` or `242+/316+/314+` counts remain).
   - `docs/ARCHITECTURE_DELTA.md:16,292,438` consistently report the `<= 2,450` `/mcp/agent` token ceiling (no stale `<= 1,850` ceiling remains).
   - `docs/ARCHITECTURE_DELTA.md:15-19,297-300,395-476` clearly mark previously resolved items (`KAN-78` dense vector hybrid search, `Dockerfile` `sandbox` build target + `RemoteSandboxTierBRunner`, OpenAPI synchronization, `workflow_transition_*` exports in `database/models/__init__.py`, `mcp/tests/test_protocol.py` 9-tool list, and Tool 6 repo-binding tests) as `Resolved` / `COMPLETE`.
2. **`docs/qa/KAN-909/message-to-reality-checker.md` line-range & content citations - RESOLVED:**
   - `docs/qa/KAN-909/message-to-reality-checker.md:12`: tightened `scripts/sync_wiki_bundle.py` Turn-1 slice to `L1027-L1062` (exact bounds of `parse_png_dimensions` and `collect_image_dimensions`).
   - `docs/qa/KAN-909/message-to-reality-checker.md:26`: updated `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md` reference to `L720-L758`.
   - `docs/qa/KAN-909/message-to-reality-checker.md:27`: updated `docs/ARCHITECTURE_DELTA.md` reference to `L14-L19`, `L216-L220`, `L281-L299`, `L424-L476`.
   - `docs/qa/KAN-909/message-to-reality-checker.md:28`: updated `docs/CUTOVER.md` `L3`, `L25` description to `https://legacy-tracker.example.com/kanban/`.
   - `docs/qa/KAN-909/message-to-reality-checker.md:29`: updated `docs/DESIGN_LANGUAGE.md` reference to `L38` (noting `53` lines total).
3. **Additional docs polish - RESOLVED:**
   - `docs/SECURITY.md:247`: explicitly documents `/llms.txt` supporting the 4-level onboarding casting configurator (`project` / `workflow` / `execution` / `verification` axes) with zero inline script execution.
   - `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Configuration-Value-Reference.md:87`: confirmed trailing newline is present (no missing-EOF-newline marker).
4. **`docs/qa/KAN-909/build-check.txt` exact CLI commands & exit codes - RESOLVED:**
   - `docs/qa/KAN-909/build-check.txt:1-101` records all 13 explicit `$ <command>` invocations (plus `9b` re-run after spec edit) with individual `EXIT=0` codes, including `uv run python -m scripts.sync_wiki_bundle`, `uv run python -m scripts.check_docs_taxonomy`, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`), `eslint --max-warnings 0` on both edited E2E specs, `pnpm --dir kanban/web build`, `python3 scripts/check_no_dashes.py --all`, `python3 scripts/ci/secret_scan_gate.py --full-history`, and `python3 scripts/ci/secret_scan_gate.py --staged`.
5. **`docs/qa/KAN-909/test-results.json` isolation - RESOLVED:**
   - `docs/qa/KAN-909/test-results.json:1-508` confirms an isolated Playwright run strictly executing `e2e/docs/docs-parity-kan909.spec.ts` across `desktop`, `tablet-portrait`, and `mobile` with `"expected": 6, "skipped": 0, "unexpected": 0, "flaky": 0`.

## Non-Blocking Note

- `docs/qa/KAN-909/message-to-reality-checker.md:26` mentions `60m`/`5m` gate ceilings inside the `docs/ARCHITECTURE_AND_PRODUCT_SPEC.md` `L720-L758` row summary; those exact constants (`3,600,000 ms` / `300,000 ms`) are documented in `docs/SECURITY.md:232` (covered by Turn-1 row `docs/SECURITY.md:L158-L235`), while `L720-L758` covers the `24` tools, `9` `/mcp/agent` tools, and `45s` gate wait. Non-blocking cross-reference note only.

**KAN-909 Verdict: `APPROVED`**

---

# UI Specialist Review (Round 4): KAN-909

**Reviewer:** `ui-designer` (native custom subagent)
**Worktree:** `swarm-merge-ci-f6cc644c`
**Verdict:** `APPROVED`

## Artifacts Inspected (13/13 PNGs)
- `docs/qa/KAN-909/screenshots/01-mcp-tools-24-surface1-light-{desktop,tablet-portrait,mobile}.png`
- `docs/qa/KAN-909/screenshots/02-mcp-tools-24-surface1-dark-{desktop,tablet-portrait,mobile}.png`
- `docs/qa/KAN-909/screenshots/03-config-reference-secret-files-light-{desktop,tablet-portrait,mobile}.png`
- `docs/qa/KAN-909/screenshots/04-config-reference-secret-files-dark-{desktop,tablet-portrait,mobile}.png`
- `docs/qa/KAN-909/screenshots/05-config-reference-cols-3-4-dark-mobile.png`

## Round 3 Blockers Confirmed Resolved
1. **Desktop Overflow Under Right Sidebar (`03-config-reference-secret-files-light-desktop.png`, `04-config-reference-secret-files-dark-desktop.png`):** Resolved. All 4 Configuration columns (`Variable`, `Type`, `Default`, `Description`) and all 5 `Persistent Docker Volumes and Paths` columns (`Contract`, `Container Path`, `Compose Volume`, `Env Override`, `Purpose`) fit cleanly within the desktop center column in both Light and Dark modes, with zero overflow under `ON THIS PAGE`, zero unnecessary scroll cues, and crisp cell gutters.
2. **Tablet Portrait Fitting (`03`/`04-config-reference-secret-files-*-tablet-portrait.png`):** Resolved. All 4 Configuration columns and all 5 `Persistent Docker Volumes and Paths` columns fit within `768x1024` with zero horizontal clipping or unnecessary scroll affordances.
3. **Mobile Sticky Obstruction (`05-config-reference-cols-3-4-dark-mobile.png`):** Resolved. Disabling sticky Column 1 on `--prose` tables below `640px` lets the full `Default` paths (`/run/secrets/kanban_db_password (compose)`, `/run/secrets/kanban_migrator_password (compose)`, `/run/secrets/kanban_master_kek (compose)`, `/run/secrets/kanban_valkey_password (compose)`) render completely uncovered and readable edge-to-edge.
4. **MCP Tools Light & Dark Matrix (`01`/`02-mcp-tools-24-surface1-*`):** All 6 captures are clean, high-contrast, properly wrapped, and free of clipped headings or inaccurate off-screen Mermaid captions (`02-*` caption now accurately describes only in-frame content).
5. **Sidebar & Right-Rail TOC:** Zero truncation on `Welcome to 👍kanban Documentation`, `👍kanban` stays together on `Comparing 👍kanban against the others`, and `3. manage_principals_and_groups` wraps cleanly inside the right rail.

## Non-Blocking Follow-Up Polish Notes
- `05-config-reference-cols-3-4-dark-mobile.png`: Full Column 3 (`Default`) is cleanly visible, while Column 4 (`Description`) sits further right beyond `390px`. Either rename the annotation caption to `"Col 3: Default"` or add a dedicated Column 4 scrolled capture so caption text strictly matches visible pixels during `reality-checker` audit.
- `03`/`04` desktop & tablet: `overflow-wrap: anywhere` produces occasional single-letter orphan wraps on long env/path tokens (`KANBAN_MIGRATO` / `R_PASSWORD_FIL` / `E`, `KANBAN_VALKEY_PASSWORD_FIL` / `E`, `attachments_d` / `ata`, `backups_dat` / `a`, `KB_BACKUP_DI` / `R`). Adding optional `<wbr>` hints after `/` and `_` is a nice future readability upgrade.
- `03`/`04` mobile: Red annotation badge `1` slightly overlaps `KANBAN_SANDBOX_ADDR`.
- Dark-mode active sidebar link (`Comparing 👍kanban against the others`): Visually legible; continue to ensure measured WCAG AA >= 4.5:1 contrast.
