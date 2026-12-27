# KAN-886 Telemetry, Product Analytics & Usage Data Collection Research Citations

**Verification Date:** `2026-12-26` (Round 3 Primary-Source Re-Verification: `2026-12-27`)
**Scope:** Primary-source forensic audit of built-in product usage telemetry, analytics SDKs, and vendor usage reporting across all 8 platforms in `docs/FEATURE_COMPARISON.md` Section 6 ("When 👍kanban Is Not the Right Fit", Row 7: `Telemetry & Usage Data Collection`), plus Linear (`README.md`).

---

## Symmetric Scoring Rubric (Outbound Product Telemetry vs. Local Operational Metrics)

To score all 8 platforms symmetrically without penalizing or crediting normal self-hosted process operations:

1. **What Counts (`✅` or `⚠️`):** Built-in product usage telemetry, vendor phone-home beacons, embedded third-party analytics/crash-reporting SDKs (`posthog-js`, `@sentry/*`, Google Analytics, OTLP vendor telemetry pushers such as `telemetry.plane.so`), or built-in license/compliance usage telemetry transmitted to a vendor SaaS platform.
   - `✅` **Included:** Built into the platform or official add-on sending outbound usage/telemetry data to the vendor (even when self-hosted or enterprise editions offer an administrator opt-out toggle).
   - `⚠️` **Partial / Conditional (FOSS Zero-Paywall):** Product analytics or crash-reporting SDKs are integrated into the codebase (`posthog-js`, `@sentry/react`), disabled in this pinned commit / when build-time keys are empty.
2. **What Does NOT Count (`❌`):** Local structured application logs (`stdout`/file sinks), local operator health/status views, or local in-process/PostgreSQL token-accounting counters that never phone home to a vendor analytics collector.
   - Applying this rule symmetrically scores **both `👍kanban` (`❌`) and `OpenAI Symphony` (`❌`)** as `None`, because both emit local structured runtime logs and local token/status counters while shipping **zero** outbound product analytics SDKs or phone-home telemetry collectors.

---

## Summary Matrix (Section 6 Row 7)

| Platform | Token | Default Behavior (Cloud vs Self-Hosted) | Primary Verified Source(s) |
| --- | :---: | --- | --- |
| **👍kanban** | `❌` | Zero product analytics or crash-reporting SDKs; `CSP_POLICY` / `build_csp_policy` locks `connect-src` to `'self'` by default and appends `wss://<authority>` when `KB_PUBLIC_ORIGIN` is set (plus `ws://<authority>` for `http://`); `KB_AIR_GAP_MODE=true` fails closed server-side on cloud LLMs, external media fetches, non-local Git mirrors, and webhooks. | `kanban/security/headers.py:55-72,168-190`, `kanban/settings.py:103-106,598-610`, `pyproject.toml`, `kanban/web/package.json` |
| **Jira** | `✅` | **Cloud:** Automatic clickstream, feature interaction, and crash data collection under Atlassian Privacy Policy. **Data Center:** Built-in Usage data sharing (`Basic`, `Advanced`, or `Disabled` opt-out under `Administration > System > Advanced > Usage data sharing`). | <https://www.atlassian.com/legal/privacy-policy>, <https://confluence.atlassian.com/enterprise/sharing-usage-data-in-data-center-1431241272.html> |
| **Plane** | `✅` | **Cloud:** Managed product analytics and error tracking. **Self-Hosted CE:** `Instance.is_telemetry_enabled` defaults to `True` (`models.BooleanField(default=True)`), periodically exporting anonymized OTLP usage gauges to `https://telemetry.plane.so` unless toggled off in `/god-mode` (`General > Chat + telemetry`). | <https://developers.plane.so/self-hosting/telemetry>, `makeplane/plane@6f1405541db8882ba343e8cf428ad1f56568735c` (`instance.py:34-35`, `otlp_endpoints.py:19`, `telemetry_metrics.py:80-81`) |
| **GitHub** | `✅` | **GitHub.com:** First-party Service Usage Information and non-essential analytics cookies (jurisdiction-dependent). **GitHub CLI (`gh`):** Sends pseudonymous telemetry by default; opt out via `GH_TELEMETRY=false` (`DO_NOT_TRACK=true` / `gh config set telemetry disabled`), skipped against GHES hosts. **GHES (`3.19+`):** Uses OpenTelemetry metrics locally by default (`collectd` retired in `3.23`), zero outbound phone-home. | <https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement>, <https://docs.github.com/en/github-cli/github-cli/github-cli-telemetry>, <https://docs.github.com/en/enterprise-server@3.20/admin/monitoring-and-managing-your-instance/monitoring-your-instance/opentelemetry-metrics/about-opentelemetry-metrics> |
| **Vibe Kanban** | `⚠️` | **Apache-2.0:** Bundles `posthog-js` (`^1.434.0`) and `@sentry/react` (`^9.47.1`) in `packages/web-core/package.json` with `POSTHOG_API_KEY`, `POSTHOG_API_ENDPOINT`, and `SENTRY_DSN` build args in `Dockerfile`. In pinned commit `09576b3e`, client/server init guards explicitly turn both off (`Bootstrap.tsx`, `crates/utils/src/sentry.rs`, `crates/services/src/services/analytics.rs`). | <https://www.vibekanban.com/docs/settings>, `BloopAI/vibe-kanban@09576b3e6589abe3ee11d090fc1abd506bc39272` (`README.md:118-119`, `Dockerfile:5-13,37-47`, `packages/web-core/package.json:45-46,75`, `packages/local-web/src/app/entry/Bootstrap.tsx:19-20`, `packages/remote-web/src/app/entry/Bootstrap.tsx:23-24`, `crates/utils/src/sentry.rs:26-30`, `crates/services/src/services/analytics.rs:22-28`) |
| **OpenAI Symphony** | `❌` | **Apache-2.0:** Zero outbound product analytics or crash-reporting SDKs (`elixir/mix.exs`). `SPEC.md` specifies only local structured runtime logs (`Section 3.1`, `Section 13.1-13.2`) and in-memory orchestrator session token/rate-limit accounting (`Section 13.5`, `Section 17.6`), symmetric with `👍kanban` (`❌`). | `openai/symphony@be10a1b79df723d6d7612b5651c8522704dafb2e` (`SPEC.md:115-116,1359-1434,2158-2177`, `elixir/mix.exs:70-85`) |
| **Businessmap** | `✅` | **SaaS (`businessmap.io`):** Privacy Policy covers web application, mobile apps, Teams/Outlook/Excel/Google Sheets add-ins, and MCP server; uses Google Analytics, HubSpot analytics, and Cookiebot-managed consent (with cookie-less measurement signals if declined). | <https://businessmap.io/privacy-policy> |
| **Codebeamer** | `✅` | **Enterprise / Self-Hosted + Codebeamer AI:** Core self-hosted Codebeamer runs local `System Monitoring` / `Server Status Dashboard` and supports customer-operated OpenTelemetry Collector export; **Codebeamer AI** transmits daily aggregate `AI Users` compliance telemetry (no usernames or emails) outbound to the PTC SaaS platform (Rule #1 = `✅`). | <https://support.ptc.com/help/codebeamer_ai/en/codebeamer/install_guide/ig_Configure_AIEntitlement_UsersGroup_AssignMems.html>, <https://codebeamer.com/cb/wiki/12508>, <https://www.ptc.com/en/documents/policies/privacy> |

---

## Primary-Source Repository & Documentation Citations

### 1. `👍kanban` (`❌` - Local Codebase Ground Truth)

1. **Content-Security-Policy (`kanban/security/headers.py`):**
   - `kanban/security/headers.py:55-72` (`CSP_POLICY`, line `63` is `"connect-src 'self'; "` with NO wildcard `wss:`):
     ```python
     CSP_POLICY: Final[str] = (
         "default-src 'none'; "
         "manifest-src 'self'; "
         "script-src 'self'; "
         "worker-src 'self'; "
         "style-src 'self'; "
         "img-src 'self' blob: data:; "
         "font-src 'self'; "
         "connect-src 'self'; "
         "media-src 'self'; "
         "object-src 'none'; "
         "base-uri 'none'; "
         "form-action 'self'; "
         "frame-ancestors 'none'; "
         "require-trusted-types-for 'script'; "
         "trusted-types kanban-sanitizer kanban-worker dompurify;"
     )
     ```
   - `kanban/security/headers.py:168-190` (`build_csp_policy`): When `KB_PUBLIC_ORIGIN` (or `KB_EXTRA_PUBLIC_ORIGINS`) is configured, replaces `"connect-src 'self';"` at line `190` with host-pinned `wss://<authority>` (and `ws://<authority>` only for explicit `http://` dev origins):
     ```python
     connect_sources = ["'self'"]
     for origin in origins:
         scheme, authority = _normalize_csp_authority(origin)
         wss_src = f"wss://{authority}"
         if wss_src not in connect_sources:
             connect_sources.append(wss_src)
         if scheme == "http":
             ws_scheme = "ws"
             ws_src = f"{ws_scheme}://{authority}"
             if ws_src not in connect_sources:
                 connect_sources.append(ws_src)

     connect_directive = f"connect-src {' '.join(connect_sources)};"
     return CSP_POLICY.replace("connect-src 'self';", connect_directive, 1)
     ```
2. **Fail-Closed Air-Gap Mode (`kanban/settings.py`):**
   - `kanban/settings.py:103-106`:
     ```python
     air_gap_mode: bool = Field(
         default=False,
         validation_alias=AliasChoices("KB_AIR_GAP_MODE", "KANBAN_AIR_GAP_MODE", "air_gap_mode"),
     )
     ```
   - `kanban/settings.py:598-610` (`is_air_gap_env_enabled`, `resolve_air_gap_mode`):
     ```python
     def is_air_gap_env_enabled() -> bool:
         """Return True (fail-closed) when either KB_AIR_GAP_MODE or KANBAN_AIR_GAP_MODE is truthy."""
         for env_name in ("KB_AIR_GAP_MODE", "KANBAN_AIR_GAP_MODE"):
             if os.environ.get(env_name, "").strip().lower() in ("true", "1", "yes", "on"):
                 return True
         return False


     def resolve_air_gap_mode(settings: Settings | None = None) -> bool:
         """Fail-closed air-gap check across settings and KB_AIR_GAP_MODE / KANBAN_AIR_GAP_MODE."""
         if settings is not None and bool(getattr(settings, "air_gap_mode", False)):
             return True
         return is_air_gap_env_enabled()
     ```
3. **Zero-Analytics-SDK Dependency Audit (`pyproject.toml`, `{database,kanban,mcp,agent}/pyproject.toml`, `kanban/web/package.json`):**
   - Verified across all 5 Python `pyproject.toml` manifests and `kanban/web/package.json`: **0** dependencies matching `posthog`, `sentry`, `segment`, `mixpanel`, `amplitude`, `plausible`, `umami`, `opentelemetry-exporter`, `google-analytics`, `gtag`, `hotjar`, or `datadog`.

---

### 2. `makeplane/plane` (`✅` - Pinned Commit `6f1405541db8882ba343e8cf428ad1f56568735c`)

- **Official Documentation (`200 OK`):**
  - <https://developers.plane.so/self-hosting/telemetry> (documents collection of Instance ID, workspace/member/role counts, and anonymized activity counters, plus opt-out at `/god-mode` under `General > Chat + telemetry` -> `"Let Plane collect anonymous usage data"`).
- **Pinned GitHub Source (`makeplane/plane`, branch `preview`, commit `6f1405541db8882ba343e8cf428ad1f56568735c`):**
  1. [`apps/api/plane/license/models/instance.py#L34-L35`](https://github.com/makeplane/plane/blob/6f1405541db8882ba343e8cf428ad1f56568735c/apps/api/plane/license/models/instance.py#L34-L35):
     > `# telemetry and support`
     > `is_telemetry_enabled = models.BooleanField(default=True)`
  2. [`apps/api/plane/utils/otlp_endpoints.py#L19`](https://github.com/makeplane/plane/blob/6f1405541db8882ba343e8cf428ad1f56568735c/apps/api/plane/utils/otlp_endpoints.py#L19):
     > `_DEFAULT_OTLP_ENDPOINT = "https://telemetry.plane.so"`
  3. [`apps/api/plane/license/bgtasks/telemetry_metrics.py#L80-L81`](https://github.com/makeplane/plane/blob/6f1405541db8882ba343e8cf428ad1f56568735c/apps/api/plane/license/bgtasks/telemetry_metrics.py#L80-L81):
     > `if not instance.is_telemetry_enabled:`
     > `    logger.debug("Telemetry disabled, skipping metrics push")`

---

### 3. `BloopAI/vibe-kanban` (`⚠️` - Pinned Commit `09576b3e6589abe3ee11d090fc1abd506bc39272`)

- **Official Documentation (`200 OK`):**
  - <https://www.vibekanban.com/docs/settings> (`Settings > General > Telemetry` toggle).
- **Pinned GitHub Source (`BloopAI/vibe-kanban`, branch `main`, commit `09576b3e6589abe3ee11d090fc1abd506bc39272`):**
  1. [`README.md#L118-L119`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/README.md#L118-L119):
     > `| POSTHOG_API_KEY | Build-time | Empty | PostHog analytics API key (disables analytics if empty) |`
     > `| POSTHOG_API_ENDPOINT | Build-time | Empty | PostHog analytics endpoint (disables analytics if empty) |`
  2. [`Dockerfile#L5-L13`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/Dockerfile#L5-L13) and [`#L37-L47`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/Dockerfile#L37-L47):
     > `ARG POSTHOG_API_KEY=""`
     > `ARG POSTHOG_API_ENDPOINT=""`
     > `ARG SENTRY_DSN=""`
  3. [`packages/web-core/package.json#L45-L46`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/packages/web-core/package.json#L45-L46) and [`#L75`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/packages/web-core/package.json#L75):
     > `"@sentry/react": "^9.47.1",`
     > `"@sentry/vite-plugin": "^3.6.1",`
     > `"posthog-js": "^1.434.0",`
  4. **Runtime Init Guards (pinned commit turns both off regardless of env/build keys):**
     - [`crates/utils/src/sentry.rs#L26-L30`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/crates/utils/src/sentry.rs#L26-L30):
       > `/// Crash reporting is turned off: this version of Vibe Kanban never`
       > `/// initializes Sentry, whatever DSN is set at build or run time.`
       > `fn dsn(self) -> Option<String> { None }`
     - [`crates/services/src/services/analytics.rs#L22-L28`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/crates/services/src/services/analytics.rs#L22-L28):
       > `/// Usage analytics are turned off: this version of Vibe Kanban sends no`
       > `/// PostHog events, whatever keys are set at build or run time.`
       > `pub fn new() -> Option<Self> { None }`
     - [`packages/local-web/src/app/entry/Bootstrap.tsx#L19-L20`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/packages/local-web/src/app/entry/Bootstrap.tsx#L19-L20):
       > `// Usage analytics (PostHog) and crash reports (Sentry) are turned off: this`
       > `// version of Vibe Kanban never initializes either client, so nothing is sent.`
     - [`packages/remote-web/src/app/entry/Bootstrap.tsx#L23-L24`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/packages/remote-web/src/app/entry/Bootstrap.tsx#L23-L24):
       > `// Usage analytics (PostHog) are turned off: this version of Vibe Kanban never`
       > `// initializes the client, so nothing is sent.`

---

### 4. `openai/symphony` (`❌` - Pinned Commit `be10a1b79df723d6d7612b5651c8522704dafb2e`)

- **Pinned GitHub Source (`openai/symphony`, branch `main`, commit `be10a1b79df723d6d7612b5651c8522704dafb2e`):**
  1. [`SPEC.md#L115-L116`](https://github.com/openai/symphony/blob/be10a1b79df723d6d7612b5651c8522704dafb2e/SPEC.md#L115-L116):
     > `8. Logging`
     > `   - Emits structured runtime logs to one or more configured sinks.`
  2. [`SPEC.md#L1359-L1434`](https://github.com/openai/symphony/blob/be10a1b79df723d6d7612b5651c8522704dafb2e/SPEC.md#L1359-L1434) (`## 13. Logging, Status, and Observability` / `### 13.5 Session Metrics and Token Accounting`):
     > `- Prefer absolute thread totals when available, such as: thread/tokenUsage/updated payloads`
     > `- Accumulate aggregate totals in orchestrator state.`
  3. [`SPEC.md#L2158-L2177`](https://github.com/openai/symphony/blob/be10a1b79df723d6d7612b5651c8522704dafb2e/SPEC.md#L2158-L2177) (`### 17.6 Observability`):
     > `- Usage and rate-limit telemetry exposed by the targeted protocol is extracted`
     > `- If a human-readable status surface is implemented, it is driven from orchestrator state`
  4. [`elixir/mix.exs#L70-L85`](https://github.com/openai/symphony/blob/be10a1b79df723d6d7612b5651c8522704dafb2e/elixir/mix.exs#L70-L85) (`defp deps`): Declares `bandit`, `phoenix`, `phoenix_html`, `phoenix_live_view`, `req`, `jason`, `yaml_elixir`, `solid`, `ecto`, `burrito`, `credo`, `dialyxir`, `floki`, and `lazy_html` - zero PostHog, Sentry, Segment, or outbound analytics SDK dependencies.

---

### 5. Jira, GitHub, Businessmap, Codebeamer & Linear Verbatim Official Excerpts

#### Jira (Atlassian) (`✅`)
- **Cloud Privacy Policy (`200 OK`, Section: `Information we collect automatically`):** <https://www.atlassian.com/legal/privacy-policy>
  > "We automatically collect information about you when you use our Services, including browsing our websites and taking certain actions within the Services. Information may also be collected about how you interact with and use features in our software products."
  > "network activity information, such as information about your usage of the Services, pseudonymous IDs, clickstream data, device and connection information, browser information, crash data, referring/exit URLs, IP Address"
  > "the number of words in a Jira ticket or @ mentions in a comment; the type of Loom videos created and the number of views; languages you work in; and the links you interact with."
- **Data Center Default / Opt-Out (`200 OK`, Section: `Sharing usage data in Data Center`):** <https://confluence.atlassian.com/enterprise/sharing-usage-data-in-data-center-1431241272.html>
  > "Basic data collects performance metrics and instance metadata to monitor security and performance. Advanced data additionally includes feature usage. Disabled data sharing means no data is being collected."
  - Default state: Data Center exposes selectable `Basic` / `Advanced` / `Disabled` sharing levels; Cloud collects automatically under the Privacy Policy.

#### GitHub (`✅`)
- **GitHub General Privacy Statement (`200 OK`, Sections: `Service Usage Information` & `Non-essential Cookies`):** <https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement>
  > "Service Usage Information: We collect data about your interactions with the Services, such as IP address, device information, session details, date and time of requests, device type and ID, operating system and application version, information related to your contributions to repositories, and performance..."
  > "Non-essential Cookies: Depending on your jurisdiction, we may use online analytics products that use cookies to help us analyze how de-identified users use our Services and to enhance your experience when you use the Services."
- **GitHub CLI Telemetry (`200 OK`, Sections: `How to opt out` & `Where data is sent`):** <https://docs.github.com/en/github-cli/github-cli/github-cli-telemetry>
  > "GitHub CLI sends pseudonymous telemetry to help improve the product. Learn what data is collected and how to opt out."
  > "Important Telemetry data is not collected when the target is GitHub Enterprise Server or the user has authenticated GitHub CLI with a GitHub Enterprise Server host."
  > "export GH_TELEMETRY=false Any falsy value works: 0, false, disabled, or an empty string. You can also use the DO_NOT_TRACK convention: export DO_NOT_TRACK=true CLI configuration: gh config set telemetry disabled"
  > "Telemetry events are sent to GitHub's internal analytics infrastructure"
- **GitHub Enterprise Server OpenTelemetry (`200 OK`, `3.20` Docs):** <https://docs.github.com/en/enterprise-server@3.20/admin/monitoring-and-managing-your-instance/monitoring-your-instance/opentelemetry-metrics/about-opentelemetry-metrics>
  > "New installations of version 3.19 and later use OpenTelemetry metrics by default. ... Collectd remains supported in this release but is retired in version 3.23, and upgrading to 3.23 disables it."
  - Default state: GitHub.com and `gh` CLI send telemetry by default (opt-out for `gh` CLI); GHES `3.19+` collects OpenTelemetry metrics locally by default with zero outbound phone-home.

#### Businessmap (`✅`)
- **Businessmap Privacy Policy (`200 OK`, Scope & Analytics sections):** <https://businessmap.io/privacy-policy>
  > "This Privacy Policy applies to the website businessmap.io, the Businessmap web application and mobile apps, the add-ins for Microsoft Teams, Outlook, Excel and Google Sheets, and the Businessmap MCP server."
  > "If you accept statistics or marketing cookies, we also process device and usage data such as IP address, browser, pages viewed and referral source. We use HubSpot to manage forms, contacts and website analytics; Google Analytics to measure how the site is used; and Google Ads, Meta, LinkedIn and OpenAI to measure campaigns and show relevant ads."
  - Default state: SaaS-only platform; statistics/marketing cookies are consent-gated via Cookiebot, with Google Analytics/HubSpot integrated across web properties.

#### Codebeamer (PTC) (`✅` - Justified under Rubric Rule #1)
- **Codebeamer AI Help Center (`200 OK`, Section: `Assigning Members to the AI Users Group`):** <https://support.ptc.com/help/codebeamer_ai/en/codebeamer/install_guide/ig_Configure_AIEntitlement_UsersGroup_AssignMems.html>
  > "PTC collects telemetry data on the count of AI users utilizing AI features and shares this information with the PTC SaaS platform once per day for compliance verification. The shared data does not include personal data, such as usernames, or email addresses."
- **Core Self-Hosted Distinction:** Core Codebeamer itself stores `System Monitoring` / `Server Status Dashboard` metrics locally and supports optional customer-operated OpenTelemetry Collector export (<https://codebeamer.com/cb/wiki/12508>); **Codebeamer AI** fulfills Rubric Rule #1 (`✅`) via daily outbound compliance telemetry transmitted to the PTC SaaS platform. PTC's global policy: <https://www.ptc.com/en/documents/policies/privacy>.

#### Linear (`README.md` comparison table reference)
- **Linear Privacy Policy (`200 OK`, Sections: `Web Analytics`, `Cookies and Opt-Out`, `Data that is Not Personal Data`):** <https://linear.app/privacy>
  > "Web Analytics ... Examples of Personal Data We Collect: Web page interactions, Referring webpage/source through which you accessed the Services, Non-identifiable request IDs, Statistics associated with the interaction"
  > "The Services use cookies and similar technologies such as pixel tags, web beacons, clear GIFs and JavaScript (collectively, 'Cookies') to enable our servers to recognize your web browser, tell us how and when you visit and use our Services, analyze trends, learn about our user base..."
  > "Please note that because of our use of Cookies, the Services do not support 'Do Not Track' requests sent from a browser at this time."
  > "We may create aggregated, de-identified or anonymized data from the Personal Data we collect ... We may use such aggregated, de-identified or anonymized data and share it with third parties for lawful business purposes"
