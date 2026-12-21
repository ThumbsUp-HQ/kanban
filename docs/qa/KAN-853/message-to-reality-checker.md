# Reality Checker Forensic Verification Packet - KAN-853

## 1. Core Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

Note: `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository (`.gitignore` line 39); its 1:1 synchronized git-tracked mirror is `kanban/web/src/features/docs-center/wikiManifest.ts` (`L34-127`), verified by `scripts/check_docs_taxonomy.py`. All other modified files are indexed in `docs/qa/KAN-853/changed-files-manifest.txt`.

| File Path | Line Range | Verification Target |
| :--- | :--- | :--- |
| `README.md` | `L52-100`, `L137-194` | `Setup: Just copy it to your agent` hero, 38-word prompt, custody receipt, `127.0.0.1:8080:8080` |
| `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx` | `L1-251` | Shared roving-tablist onboarding card & `role="status"` copy UX (`0` inline `style={{}}`) |
| `kanban/web/src/features/auth/SetupClaimPage.tsx` | `L19-73`, `L393-468` | Bare `/setup` rescue card (`<AgentQuickSetupCard />`), `?next=` preservation, `emitAuthStateChanged()` |
| `kanban/web/src/features/auth/LoginPage.tsx` | `L143-259`, `L340-379`, `L616-642` | `mfa_enrollment_required` -> `/setup?next=`, cross-tab auto-forward, quiet `/llms.txt` footer |
| `kanban/web/src/features/settings/PersonalSettingsPage.tsx` | `L970-1040`, `L1410-1455` | Tab 1 `#change-password` spotlight, `Replace Authenticator App` (`replace-totp-btn`), Step 2 MCP link |
| `kanban/web/src/features/settings/McpAccessStudio.tsx` | `L246-261`, `L934-983`, `L1962-1985` | CWE-451 `PROJECT_KEY_REGEX`, `0`-keys badge, quick-mint preset, `mint-overprivileged-agent-warning` |

## 2. Core Desktop & Mobile Visual Proofs (`repo_view_image(path)`)

| # | Viewport & Theme | Repo-Relative Screenshot Path |
| :-: | :--- | :--- |
| 1 | `1440x900` Desktop Light | `docs/qa/KAN-853/screenshots/01-setup-bare-rescue-desktop-light-1440x900.png` |
| 2 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/01-setup-bare-rescue-mobile-light-390x844.png` |
| 3 | `1440x900` Desktop Dark | `docs/qa/KAN-853/screenshots/03-docs-home-hero-desktop-dark-1440x900.png` |
| 4 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/04-profile-password-custody-mobile-light-390x844.png` |
| 5 | `1440x900` Desktop Dark | `docs/qa/KAN-853/screenshots/05-mcp-token-custody-desktop-dark-1440x900.png` |

All 27 zero-mock Playwright PNGs across `1440x900`, `1024x768`, and `390x844` (Light & Dark) covering `/setup`, `/login`, `/docs/home`, `/settings/profile`, and `/settings/mcp` are attached in `docs/qa/KAN-853/screenshots/`.

## Summary & Verification Proof

- **Specialist Reviews:** Attached and `APPROVED` in `docs/qa/KAN-853/ui-specialist-review.md`; `api-specialist-review.md` (`N/A - Frontend & Documentation Ticket`).
- **Tests & Coverage (`docs/qa/KAN-853/unit-test-results.txt`):** 85 passed Python docs/bundle/parity tests (`0` warnings); 338/338 Vitest files / 5190/5190 tests (`>=95%` coverage across all 8 owned TS/TSX files).
- **Static & Hygiene Gates (`docs/qa/KAN-853/build-check.txt`):** `typecheck`, `eslint --max-warnings 0`, `vite build`, `check_docs_taxonomy`, `check_no_dashes --all`, `sync_dockerhub_readme.py --dry-run`, `compose.yaml`, and `secret_scan_gate.py --staged` all exited `0`.
- **Integrity:** `docs/qa/KAN-853/git-diff.patch` and `docs/qa/KAN-853/changed-files-manifest.txt`.
