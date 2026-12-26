# KAN-886 Telemetry, Product Analytics & Usage Data Collection Research Citations

**Verification Date:** `2026-12-26`
**Scope:** Primary-source audit of built-in telemetry, product analytics, and usage data collection across all 8 platforms in `docs/FEATURE_COMPARISON.md` Section 6 ("When 👍kanban Is Not the Right Fit").

## Summary Matrix (Section 6 Row 7)

| Platform | Token | Default Behavior (Cloud vs Self-Hosted) | Primary Evidence |
| --- | --- | --- | --- |
| **👍kanban** | `❌` | Zero telemetry/analytics SDKs; `Content-Security-Policy: default-src 'none'; connect-src 'self' wss:` blocks third-party egress; `KB_AIR_GAP_MODE=true` fails closed on external services. | `kanban/security/headers.py`, `docs/FEATURE_COMPARISON.md` |
| **Jira** | `✅` | **Cloud:** Automatic interaction, search, and device telemetry under Atlassian Privacy Policy. **Data Center:** Built-in Atlassian Analytics (`analytics-logs`), Basic/Advanced levels, opt-out via Administration > System > Usage data sharing. | Atlassian Privacy Policy (`atlassian.com/trust/privacy`), Jira Data Center Usage Data Sharing docs (`support.atlassian.com`) |
| **Plane** | `✅` | **Cloud:** Pre-configured analytics & Sentry error tracking. **Self-Hosted CE:** Built-in anonymized usage telemetry (instance ID, admin email, workspace counts, PostHog/Sentry hooks); opt-out via God Mode > General or air-gapped commercial edition. | Plane Data Collection & Usage docs (`docs.plane.so`), `makeplane/plane` (`POSTHOG_API_KEY`, `POSTHOG_HOST`, `SENTRY_BASE_URL`) |
| **GitHub** | `✅` | **GitHub.com (Cloud):** Server-side usage analytics, insights, audit logs, and Copilot interaction telemetry (individual plans opt-out of training; Business/Enterprise excluded). **GH CLI (`gh`):** Opt-out client telemetry (`GH_TELEMETRY=false`). **GHES (Self-Hosted):** No outbound phone-home by default; local `collectd`/OpenTelemetry (`3.18+`) and Enterprise Monitor. | GitHub Privacy Statement (`docs.github.com`), GitHub CLI Telemetry docs, GHES Monitoring docs |
| **Vibe Kanban** | `⚠️` | **Apache-2.0:** Integrates PostHog (`POSTHOG_API_KEY`, `POSTHOG_API_ENDPOINT`, `eu.i.posthog.com/capture/`). Disabled if build-time keys are empty; published builds expose a Settings > General > Telemetry opt-in/opt-out toggle. | `github.com/BloopAI/vibe-kanban` README & Settings docs (`vibekanban.com`) |
| **OpenAI Symphony** | `⚠️` | **Apache-2.0:** Self-hosted orchestrator daemon with local structured logs, session status, and runtime token/rate-limit metrics extracted from coding-agent protocol (`SPEC.md`); no built-in outbound product analytics SDK. | `github.com/openai/symphony` (`SPEC.md`) |
| **Businessmap** | `✅` | **SaaS (`businessmap.io`):** Built-in application telemetry/diagnostics in web, mobile, and add-ins (user/device IDs, feature usage, crash logs), website analytics (Google Analytics with GDPR Cookiebot consent), and built-in workflow metrics. | Businessmap Privacy Policy (`businessmap.io`), Businessmap Product Analytics docs |
| **Codebeamer** | `✅` | **Self-Hosted / Enterprise:** Built-in System Monitoring telemetry (JVM, DB, logged-in user counts, license usage retained 3 days), FlexLM/key license usage & audit trails, and optional opt-in OpenTelemetry analytics for Codebeamer AI (`aiAtlasConfiguration.spr`). | PTC Codebeamer Administrator's Guide (System Monitoring, Licensing, Audit Trails) & Codebeamer AI Design and Architecture (`support.ptc.com`) |

## Honest Caveats & Legend Token Rationale

1. **FOSS Zero-Paywall Invariant:** Pure Apache-2.0 columns (`👍kanban`, `Vibe Kanban`, `OpenAI Symphony`) never use `🔐` or `💰`.
2. **Nuance on `⚠️` for Vibe Kanban & OpenAI Symphony:** Neither ships commercial paywalled telemetry. Vibe Kanban receives `⚠️` because PostHog hooks exist in the codebase and published binaries, while source builds with empty `POSTHOG_API_KEY`/`POSTHOG_API_ENDPOINT` disable it and the UI exposes a toggle. OpenAI Symphony receives `⚠️` because `SPEC.md` specifies local structured logging and runtime token/session metrics without outbound product analytics.
3. **Nuance on GitHub Enterprise Server (GHES) & Jira Data Center:** Both platforms offer `✅` (built-in telemetry/analytics) at the platform level, with self-hosted/on-prem editions providing administrator opt-out controls (Jira DC Usage data sharing = Disabled; GHES isolated without outbound phone-home unless diagnostic bundles are uploaded).
4. **👍kanban Companion Routing:** Operators needing infrastructure or web traffic observability pair `👍kanban` with operator-owned OpenTelemetry Collector, Prometheus + Grafana, Umami, or Plausible CE at the reverse proxy or container host layer.
