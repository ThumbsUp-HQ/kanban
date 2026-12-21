# QA Verification Packet: KAN-860 (`[KB-PROJECT-SETTINGS-IN-APP-HELP]`)

## 1. Core Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

Note: `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository (`.gitignore` line 39); its 1:1 synchronized git-tracked mirror is `kanban/web/src/features/docs-center/wikiManifest.ts` (`L816-939`, `L1652-1805`, `L2524-2867`), verified by `scripts/check_docs_taxonomy.py`. All other modified files are indexed in `docs/qa/KAN-860/changed-files-manifest.txt`.

| File Path | Line Range | Verification Target |
| :--- | :--- | :--- |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | `L2060-2072`, `L2148-2410`, `L2635-2855` | 14-Tab Project Settings Studio `<FieldHelpHint>` (`?`) coverage + `forControlId` + `#header` anchors |
| `kanban/web/src/features/settings/AgentOnboardingPromptCard.tsx` | `L135-305` | All 5 prompt controls wired to `/docs/multi-provider-ai-engine-and-runners#agent-onboarding-prompt-axes` |
| `kanban/web/src/features/settings/ProjectPublicSharePanel.tsx` | `L520-535` | `public-share-overview-help` (`tabbable={true}`, `#public-project-sharing`) on header |
| `kanban/web/src/features/custom-fields/CustomFieldDefinitionEditor.tsx` | `L946-990`, `L1175-1365`, `L2358-2528` | `custom-fields-overview-help` (`tabbable={true}`) and `forControlId` hints across field types |
| `kanban/web/src/features/docs-center/wikiManifest.ts` | `L816-939`, `L1652-1805`, `L2524-2867` | Synced `enterprise-whitespace-and-kanban-board`, `multi-provider-ai-engine-and-runners`, `studio-configuration-reference` |
| `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx` | `L4885-5235` | 14-Tab `?` Coverage Matrix, `HelpDrawer` deep-link integration, and keyboard accessibility suites |

## 2. Core Desktop & Mobile Visual Proofs (`repo_view_image(path)`)

| # | Viewport & Theme | Repo-Relative Screenshot Path |
| :-: | :--- | :--- |
| 1 | `1440x900` Desktop Light | `docs/qa/KAN-860/screenshots/01-standard-general-popover-desktop-light-1440x900.png` |
| 2 | `390x844` Mobile Dark | `docs/qa/KAN-860/screenshots/05-standard-priorities-popover-mobile-dark-390x844.png` |
| 3 | `1440x900` Desktop Dark | `docs/qa/KAN-860/screenshots/07-security-mcp-popover-desktop-dark-1440x900.png` |
| 4 | `390x844` Mobile Light | `docs/qa/KAN-860/screenshots/12-advanced-custom-fields-popover-mobile-light-390x844.png` |
| 5 | `1440x900` Desktop Dark | `docs/qa/KAN-860/screenshots/14-helpdrawer-ai-agents-deeplink-desktop-dark-1440x900.png` |

All 15 zero-mock Playwright PNGs (`01`-`15`) across `1440x900`, `1024x768`, and `390x844` (Light & Dark) covering all 3 groups and live `HelpDrawer` deep-links are attached in `docs/qa/KAN-860/screenshots/`.

## Summary & Verification Evidence

- **Specialist Reviews:** `ui-reviewer-860` returned `Verdict: APPROVED` (`docs/qa/KAN-860/ui-specialist-review.md`); `api-specialist-review.md` (`N/A - Non-API Frontend UX & Documentation Ticket`).
- **Tests & Coverage (`docs/qa/KAN-860/unit-test-results.txt`):** 11 Vitest files / 269 tests passed (`98.88% Stmts / 95.60% Branch / 98.98% Funcs / 99.29% Lines` across all 8 owned source files); 35 passed Python docs taxonomy & wiki sync tests (`-W error`).
- **Build & Taxonomy (`docs/qa/KAN-860/build-check.txt`):** `check_docs_taxonomy` (0 violations), `check_no_dashes --all` (0 violations), `ruff`/`mypy`, `tsc -b --noEmit`, `eslint --max-warnings 0`, and `vite build` all exited `0`.
- **Integrity:** `docs/qa/KAN-860/git-diff.patch` and `docs/qa/KAN-860/changed-files-manifest.txt`.
