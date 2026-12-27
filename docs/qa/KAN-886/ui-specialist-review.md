Status: APPROVED

# KAN-886 UI Specialist Review (Refreshed Verification)

- **Reviewer:** `ui-designer` (native custom subagent)
- **Worktree / Commit:** `swarm-b-kan909-886-07ef856b` @ `40dbf70b9601b4656436e438a49615fffc2b0b78` (verification packet cites source commit `0a2496cbc562c1b1d385862d7879be5ee752fa11`)
- **External Wiki Stage:** `fix/kan909-886-wiki-sync` @ `830f575` (parent `ffad214fa93bc54a1514e842167241cecfa4a979`, awaiting `@integrator` apply and push)

## Verification Summary
- **Citations & Rubric Verified (`docs/qa/KAN-886/telemetry-research-citations.md`):**
  - **Jira (`✅`):** Verbatim Atlassian Privacy Policy (`Information we collect automatically`) and Data Center `Basic` / `Advanced` / `Disabled` sharing excerpts present.
  - **GitHub (`✅`):** Verbatim GitHub Privacy Statement, `gh` CLI (`GH_TELEMETRY=false`, `DO_NOT_TRACK=true`, skipped on GHES), and GHES `3.19+` default local OpenTelemetry (`collectd` retired in `3.23`) excerpts present.
  - **Businessmap (`✅`):** Verbatim Privacy Policy scope (web/mobile apps, Microsoft/Google add-ins, MCP server) plus Google Analytics / HubSpot / Cookiebot excerpts present.
  - **Linear (`README.md`):** Verbatim Privacy Policy excerpts (`Web Analytics`, `Cookies and Opt-Out`, `Do Not Track`) present.
  - **Vibe Kanban (`⚠️`):** Pinned-SHA `09576b3e` `Dockerfile` (`POSTHOG_API_KEY`, `POSTHOG_API_ENDPOINT`, `SENTRY_DSN`), `packages/web-core/package.json`, and disabled runtime init guards (`crates/utils/src/sentry.rs`, `crates/services/src/services/analytics.rs`, `local-web` / `remote-web` `Bootstrap.tsx`) quoted verbatim.
  - **Codebeamer (`✅` under Rule #1):** Verbatim PTC Codebeamer AI Help Center quote proves daily outbound transmission of aggregate `AI Users` telemetry (no usernames or emails) to the PTC SaaS platform for compliance verification, cleanly distinguishing local core System Monitoring and customer-operated OTel export.
  - **`👍kanban` (`❌`) & `OpenAI Symphony` (`❌`):** Actual `kanban/security/headers.py:55-72,168-190` (`connect-src 'self';` baseline fallback) and `kanban/settings.py:598-610` quoted accurately; `SPEC.md` and `elixir/mix.exs` verified for Symphony.
- **Packet & Gate Artifacts Reviewed:**
  - `docs/qa/KAN-886/git-diff.patch` (415 lines, strictly ticket-scoped), `docs/qa/KAN-886/wiki-diff.patch` (15 lines, `Feature-Comparison.md` 1:1 parity), `docs/qa/KAN-886/wiki-sync-proof.txt`, `docs/qa/KAN-886/unit-test-results.txt` (`87 passed`, `EXIT=0`), `docs/qa/KAN-886/build-check.txt` (`make check` + `pnpm --dir kanban/web build`, `EXIT=0`), `docs/qa/KAN-886/message-to-reality-checker.md`, and `docs/qa/KAN-886/changed-files-manifest.txt`.
  - `docs/qa/KAN-886/test-results.json` confirms isolated execution of `e2e/docs/feature-comparison-telemetry.spec.ts` across `desktop`, `tablet-portrait`, and `mobile`.

## Visual Spot-Check (16/24 PNGs inspected directly)
- **Matrix `thead` & Row 7 Parity (`01-sec6-telemetry-non-goals-light-{desktop,mobile}.png`, `05-sec6-telemetry-non-goals-dark-{desktop,mobile}.png`):** Full `thead` vendor headers clearly visible above all 7 rows in both Light and Dark themes (`❌ | ✅ | ✅ | ✅ | ⚠️ | ❌ | ✅ | ✅`); crisp icon alignment, spacing, and contrast.
- **Dedicated Mobile Column Scrolling (`02-sec6-telemetry-cols-4-6-light-mobile.png`, `02-sec6-telemetry-cols-7-8-light-mobile.png`, `02-sec6-telemetry-col-9-light-mobile.png`):** `128px` sticky Col 1 and `thead` headers stay visible on every frame: `Plane` `✅` / `GitHub` `✅` / `Vibe Kanban` `⚠️`; `OpenAI Symphony` `❌` / `Businessmap` `✅`; and `Codebeamer` `✅` are each cleanly isolated, aligned, and verified against their captions.
- **Mobile Routing Splits (`03-sec6-routing-row-7-col-3-light-mobile.png`, `03-sec6-routing-row-7-col-4-light-mobile.png`):** Both Col 3 (`OpenTelemetry Collector`, `Prometheus + Grafana`, `Umami`, `Plausible CE`, `Datadog`, `PostHog Cloud`, `Sentry SaaS`) and Col 4 (`connect-src 'self' wss://<authority>`, `KB_PUBLIC_ORIGIN`, `KB_AIR_GAP_MODE=true`) wrap cleanly into multi-line legible prose.
- **Mobile FAQ Bottom (`04-faq-telemetry-nuances-bottom-light-mobile.png`):** Displays Businessmap, Codebeamer AI daily telemetry, Vibe Kanban (`SENTRY_DSN` + disabled init guards), `OpenAI Symphony` (`❌`), and `👍kanban` (`❌`) cleanly in frame.
- **Dark-Mode Routing & FAQ (`06-sec6-routing-row-7-dark-{desktop,tablet-portrait,mobile}.png`, `07-faq-telemetry-nuances-dark-{desktop,tablet-portrait,mobile}.png`):** Clean contrast, zero literal backticks inside hyperlinks, clamped mobile outlines inside `390px`, `👍kanban` intact on tablet FAQ, and full updated copy (`Basic`/`Advanced`/`Disabled`, `GHES 3.19+`, `Codebeamer AI`, `SENTRY_DSN`) legible across breakpoints.

## Non-Blocking Follow-Up Notes
- `docs/qa/KAN-886/test-results.json` starts with 3 pnpm stdout banner lines before the JSON object; strict JSON parsers must skip lines 1-3.
- Cosmetic annotation overlap: on `04-faq-telemetry-nuances-bottom-light-mobile.png`, the tall `li` highlight box and badge `1` overlap the sticky header because the bullet originates above the fold; badge `1` also sits close to `"bound"` / `"outbound"` on `07-faq-telemetry-nuances-*`.
- Minor single-character wrap `analytics.r` / `s` inside `04-faq-telemetry-nuances-bottom-light-mobile.png` remains readable.
- External wiki commit `830f575` is queued for `@integrator` apply and push to `ThumbsUp-HQ/kanban.wiki.git`.
