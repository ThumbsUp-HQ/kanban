# Reality Checker Forensic Verification Packet - KAN-853

## 1. Exact Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

Batch-read these exact git-tracked non-QA source & test line ranges on `HEAD` (no sequential paging needed).
Note: `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository (`.gitignore` line 39); its 1:1 synchronized git-tracked mirror in this repository is `kanban/web/src/features/docs-center/wikiManifest.ts`, verified by `scripts/check_docs_taxonomy.py`.

| File | Exact `start_line..end_line` Ranges | Feature Verified |
| :--- | :--- | :--- |
| `README.md` | `52..100`, `137..143`, `160..166`, `188..194` | Hero table, 38-word prompt, custody receipt, `127.0.0.1:8080:8080` |
| `deploy/dockerhub/README.md` | `37..63`, `87..93`, `127..140`, `156..162`, `181..187` | Docker Hub hero & loopback port sync (`0` curl, `https://` links) |
| `deploy/standalone/compose.yaml` | `5..11` | Loopback `"127.0.0.1:8080:8080"` binding |
| `kanban/web/src/features/docs-center/wikiManifest.ts` | `34..127` | Synchronized `home` wiki chapter (`Setup: Just copy it to your agent`) |
| `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx` | `1..251` | Shared roving-tablist onboarding card & `role="status"` copy UX |
| `kanban/web/src/components/onboarding/AgentQuickSetupCard.css` | `1..200` | 4-tier tokens, `11ch` min-width, `44px` coarse-pointer targets |
| `kanban/web/src/features/auth/authBroadcast.ts` | `1..104` | Secret-free `kb_auth` / `kb_auth_sync` cross-tab notifier |
| `kanban/web/src/features/auth/authApi.ts` | `23..34`, `56..64`, `102..108`, `201..235` | `mfa_enrollment_required` type + `#fragment` safe-next validation |
| `kanban/web/src/features/auth/useSessionGuard.ts` | `24..30`, `83..94`, `152..166`, `242..255`, `310..318`, `393..412` | `buildLoginRedirectTarget(pathname, search, hash)` on `mfa_pending` |
| `kanban/web/src/features/auth/SetupClaimPage.tsx` | `19..27`, `58..73`, `126..136`, `393..404`, `460..468`, `709..715` | Bare `/setup` rescue card, `?next=` preservation, zero inline `style` |
| `kanban/web/src/features/auth/LoginPage.tsx` | `27..61`, `95..113`, `143..206`, `225..259`, `340..379`, `456..465`, `616..642` | `mfa_enrollment_required` -> `/setup?next=`, Tab 2 auto-forward, `/llms.txt` footer |
| `kanban/web/src/features/auth/auth.css` | `626..710` | Quiet Tier-2 `/llms.txt` footer styles & `44px` touch target |
| `kanban/web/src/features/settings/PersonalSettingsPage.tsx` | `106..112`, `164..173`, `202..228`, `496..512`, `970..1040`, `1410..1455` | Tab 1 `#change-password` spotlight, `replace-totp-btn`, MCP link |
| `kanban/web/src/features/settings/PersonalSettingsPage.css` | `72..112` | `#change-password` `scroll-margin-top: 88px` & onboarding callout styles |
| `kanban/web/src/features/settings/McpAccessStudio.tsx` | `246..261`, `296..320`, `437..447`, `617..643`, `863..872`, `934..983`, `1113..1121`, `1962..1985` | CWE-451 `PROJECT_KEY_REGEX`, `0`-keys badge, quick-mint, overprivileged warning |
| `kanban/web/src/features/settings/McpAccessStudio.css` | `986..1034` | Custody callout, zero-keys badge, & danger callout styling |
| `kanban/tests/docs/test_first_run_onboarding.py` | `43..50`, `87..139`, `159..179` | README / Docker Hub / Compose loopback & hero parity assertions |

## 2. Exact Visual Proof Paths (`repo_view_image(path)`)

Representative Light/Dark Desktop + Mobile screenshots first, followed by remaining state captures:

| # | Viewport & Theme | Repo-Relative Screenshot Path |
| :-: | :--- | :--- |
| 1 | `1440x900` Light | `docs/qa/KAN-853/screenshots/01-setup-bare-rescue-desktop-light-1440x900.png` |
| 2 | `1440x900` Dark | `docs/qa/KAN-853/screenshots/01-setup-bare-rescue-desktop-dark-1440x900.png` |
| 3 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/01-setup-bare-rescue-mobile-light-390x844.png` |
| 4 | `1440x900` Light | `docs/qa/KAN-853/screenshots/04-profile-password-custody-desktop-light-1440x900.png` |
| 5 | `1440x900` Dark | `docs/qa/KAN-853/screenshots/05-mcp-token-custody-desktop-dark-1440x900.png` |
| 6 | `1440x900` Light | `docs/qa/KAN-853/screenshots/06-mcp-mint-overprivileged-warning-desktop-light-1440x900.png` |
| 7 | `1440x900` Light | `docs/qa/KAN-853/screenshots/01b-setup-bare-manual-tab-desktop-light-1440x900.png` |
| 8 | `1024x768` Light | `docs/qa/KAN-853/screenshots/01-setup-bare-rescue-tablet-light-1024x768.png` |
| 9 | `1440x900` Light | `docs/qa/KAN-853/screenshots/02-login-llms-footer-desktop-light-1440x900.png` |
| 10 | `1440x900` Dark | `docs/qa/KAN-853/screenshots/02-login-llms-footer-desktop-dark-1440x900.png` |
| 11 | `1024x768` Light | `docs/qa/KAN-853/screenshots/02-login-llms-footer-tablet-light-1024x768.png` |
| 12 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/02-login-llms-footer-mobile-light-390x844.png` |
| 13 | `1440x900` Light | `docs/qa/KAN-853/screenshots/03-docs-home-hero-desktop-light-1440x900.png` |
| 14 | `1440x900` Dark | `docs/qa/KAN-853/screenshots/03-docs-home-hero-desktop-dark-1440x900.png` |
| 15 | `1024x768` Light | `docs/qa/KAN-853/screenshots/03-docs-home-hero-tablet-light-1024x768.png` |
| 16 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/03-docs-home-hero-mobile-light-390x844.png` |
| 17 | `1440x900` Dark | `docs/qa/KAN-853/screenshots/04-profile-password-custody-desktop-dark-1440x900.png` |
| 18 | `1024x768` Light | `docs/qa/KAN-853/screenshots/04-profile-password-custody-tablet-light-1024x768.png` |
| 19 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/04-profile-password-custody-mobile-light-390x844.png` |
| 20 | `1440x900` Light | `docs/qa/KAN-853/screenshots/04b-profile-replace-totp-desktop-light-1440x900.png` |
| 21 | `1440x900` Dark | `docs/qa/KAN-853/screenshots/04b-profile-replace-totp-desktop-dark-1440x900.png` |
| 22 | `1024x768` Light | `docs/qa/KAN-853/screenshots/04b-profile-replace-totp-tablet-light-1024x768.png` |
| 23 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/04b-profile-replace-totp-mobile-light-390x844.png` |
| 24 | `1440x900` Light | `docs/qa/KAN-853/screenshots/05-mcp-token-custody-desktop-light-1440x900.png` |
| 25 | `1024x768` Light | `docs/qa/KAN-853/screenshots/05-mcp-token-custody-tablet-light-1024x768.png` |
| 26 | `390x844` Mobile Light | `docs/qa/KAN-853/screenshots/05-mcp-token-custody-mobile-light-390x844.png` |
| 27 | `1440x900` Dark | `docs/qa/KAN-853/screenshots/06-mcp-mint-overprivileged-warning-desktop-dark-1440x900.png` |

**Scope:** Main-Page `Setup: Just copy it to your agent` Hero, `127.0.0.1:8080:8080` Loopback Default, Wiki Sync, Shared `<AgentQuickSetupCard />`, Bare `/setup` Rescue, Cross-Tab AAL2 Sync, and 2-Tab Custody Takeover UX (`KAN-853`).

## Primary Source & Test Files

| File | Purpose |
| :--- | :--- |
| `README.md` | Promoted `### Setup: Just copy it to your agent` above the fold under `## Getting Started` with 3-column pipeline table, exact 38-word wrapped (`<= 77` chars/line) `text` fence, 3-bullet Zero-Trust Custody Receipt, and `127.0.0.1:8080:8080` loopback port bindings across Options 1/2/3 |
| `deploy/dockerhub/README.md` | Synchronized hero section, `127.0.0.1:8080:8080` loopback defaults, `0` `curl` substrings, and `https://`-only Markdown links |
| `deploy/standalone/compose.yaml` | Bound ports strictly to `"127.0.0.1:8080:8080"` while preserving `KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-http://localhost:8080}"` |
| `thumbs-up-kanban.wiki/Home.md` & `kanban/web/src/features/docs-center/wikiManifest.ts` | Added matching `Setup: Just copy it to your agent` hero section and regenerated offline wiki bundle via `scripts/sync_wiki_bundle.py` |
| `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx` & `AgentQuickSetupCard.css` | Shared zero-inline-style onboarding card (`data-testid="agent-quick-setup-card"`) with 4-tier CSS tokens, WAI-ARIA roving tablist (`handleRovingTablistKeyDown`), `44px` coarse-pointer targets, and `role="status"` `aria-live="polite"` copy button with plain-HTTP fallback |
| `kanban/web/src/features/auth/authBroadcast.ts` | Minimal `{ type: 'AUTH_STATE_CHANGED', ts }` cross-tab notifier over `BroadcastChannel('kb_auth')` and `localStorage('kb_auth_sync')` |
| `kanban/web/src/features/auth/authApi.ts` & `useSessionGuard.ts` | Additive `mfa_enrollment_required?: boolean` typing, safe fragment `#...` support in `resolveSafeNext` and `buildSafeNextTarget`, and `buildLoginRedirectTarget(pathname, search, hash)` preservation on `mfa_pending` redirects |
| `kanban/web/src/features/auth/SetupClaimPage.tsx` | Bare `/setup` renders `<AgentQuickSetupCard variant="setup-recovery" />` with manual token command and `/login` recovery link, preserves validated `?next=` across `?token=` strip, removes legacy inline `style`, and emits `emitAuthStateChanged()` on Step 3 completion |
| `kanban/web/src/features/auth/LoginPage.tsx` & `auth.css` | Routes `mfa_enrollment_required: true` to `/setup?next=...`, auto-forwards Tab 2 on mount/`BroadcastChannel`/`storage`/`visibilitychange` with strict same-origin + loop guards, and renders quiet 1-line `/llms.txt` footer |
| `kanban/web/src/features/settings/PersonalSettingsPage.tsx` & `PersonalSettingsPage.css` | Added `#change-password` (`scroll-margin-top: 88px`), strict `onboarding === 'password'` check, reduced-motion-safe auto-scroll/focus/spotlight, `Replace Authenticator App` (`replace-totp-btn`), `onboarding` param cleanup on rotation, and `Continue to Step 2: Mint MCP Key ->` link |
| `kanban/web/src/features/settings/McpAccessStudio.tsx` & `McpAccessStudio.css` | Closed CWE-451 `<option>` reflection via `PROJECT_KEY_REGEX` (`/^[A-Z][A-Z0-9]{1,9}$/`), added `onboarding-mcp-token-callout` with live `0`-keys vs `>0`-keys integrity badge, `+ Mint Recommended Agent Key` preset, and `mint-overprivileged-agent-warning` callout |
| `kanban/tests/docs/test_first_run_onboarding.py`, `AgentQuickSetupCard.test.tsx`, `SetupClaimPage.test.tsx`, `LoginPage.test.tsx`, `PersonalSettingsPage.onboarding.test.tsx`, `McpAccessStudio.onboarding.test.tsx`, `useSessionGuard.test.tsx`, `authApi.test.ts`, `SEC_WEBAUTH_002.test.tsx`, `SEC_WEBAUTH_004.test.tsx` | Comprehensive Python + Vitest unit and regression test coverage |
| `kanban/web/e2e/agent-onboarding-ux.spec.ts` | Zero-mock Playwright E2E spec verifying live FastAPI + PostgreSQL responses across `1440x900` Light/Dark, `1024x768`, and `390x844` |

---

## Verification Proof & Specialist Sign-Off

1. **Specialist Reviews:**
   - **UI Specialist Review:** Attached and APPROVED in `ui-specialist-review.md` (independent read-only audit across JSX/CSS, WCAG 2.2 AA contrast, roving tablist, coarse-pointer targets, CWE-451 hygiene, and rendered screenshots).
   - **API Specialist Review:** `api-specialist-review.md` (`N/A - Frontend & Documentation Ticket (Backend/Protocol covered in KAN-852)`).
2. **Unit Tests & >=95% Coverage (`docs/qa/KAN-853/unit-test-results.txt`):**
   - Python docs, wiki bundle, parity, and Docker Hub sync tests: **85 passed in 3.63s** (`0` warnings).
   - Full Vitest frontend suite + global coverage: **338/338 test files passed, 5190/5190 tests passed** (`98.8%` Stmts, `95.4%` Branch, `98.63%` Funcs, `99.17%` Lines).
   - Owned files coverage: `AgentQuickSetupCard.tsx` (`100%` Stmts / `98.11%` Branch / `100%` Lines), `SetupClaimPage.tsx` (`98.15%` Stmts / `95.77%` Branch / `99.52%` Lines), `authApi.ts` (`100%` Stmts / `95.95%` Branch / `100%` Lines), `useSessionGuard.ts` (`100%` Stmts / `97.53%` Branch / `100%` Lines), `McpAccessStudio.tsx` (`98.86%` Stmts / `96.03%` Branch / `99.58%` Lines), `PersonalSettingsPage.tsx` (`99.3%` Stmts / `96.5%` Branch / `99.76%` Lines), `LoginPage.tsx` (`96.17%` Stmts / `97.48%` Lines), `authBroadcast.ts` (`100%` Stmts / `100%` Lines).
3. **Build, Typecheck, Lint, Taxonomy & Dash Checks (`docs/qa/KAN-853/build-check.txt`):**
   - `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint` (`--max-warnings 0`), `pnpm --dir kanban/web build`, `uv run python -m scripts.check_docs_taxonomy`, `uv run python -m scripts.check_no_dashes --all`, `uv run python scripts/ci/sync_dockerhub_readme.py --readme deploy/dockerhub/README.md --dry-run`, `docker compose -f deploy/standalone/compose.yaml config`, and `uv run python scripts/ci/secret_scan_gate.py --staged` all exited `0`.
4. **Zero-Mock Playwright Visual Proofs (`docs/qa/KAN-853/screenshots/`):**
   - Captured 25 zero-mock screenshots against live `uvicorn kanban.app:create_app` + PostgreSQL (`kanban_live853` from `kanban_template`) across `1440x900` Light & Dark, `1024x768`, and `390x844` covering bare `/setup` rescue (Agent + Manual tabs), `/login` `/llms.txt` footer, `/docs/home` onboarding hero, `/settings/profile?onboarding=password#change-password` spotlight + `Replace Authenticator App`, `/settings/mcp?scope=project&project=GEN&onboarding=token` callout + `0`-keys badge, and Mint Modal overprivileged warning.
5. **Integrity Manifest:**
   - `docs/qa/KAN-853/git-diff.patch` and `docs/qa/KAN-853/changed-files-manifest.txt` verified via `sha256sum -c docs/qa/KAN-853/changed-files-manifest.txt`.
