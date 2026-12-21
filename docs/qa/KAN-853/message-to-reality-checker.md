# Reality Checker Forensic Verification Packet - KAN-853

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
