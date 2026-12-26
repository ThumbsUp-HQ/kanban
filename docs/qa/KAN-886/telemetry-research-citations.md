# KAN-886 Telemetry, Product Analytics & Usage Data Collection Research Citations

**Verification Date:** `2026-12-26`
**Scope:** Primary-source forensic audit of built-in product usage telemetry, analytics SDKs, and vendor usage reporting across all 8 platforms in `docs/FEATURE_COMPARISON.md` Section 6 ("When 👍kanban Is Not the Right Fit", Row 7: `Telemetry & Usage Data Collection`), plus Linear (`README.md`).

---

## Symmetric Scoring Rubric (Outbound Product Telemetry vs. Local Operational Metrics)

To score all 8 platforms symmetrically without penalizing or crediting normal self-hosted process operations:

1. **What Counts (`✅` or `⚠️`):** Built-in product usage telemetry, vendor phone-home beacons, embedded third-party analytics/crash-reporting SDKs (`posthog-js`, `@sentry/*`, Google Analytics, OTLP vendor telemetry pushers such as `telemetry.plane.so`), or built-in license/usage data sharing pipelines.
   - `✅` **Included:** Built into the core platform (even when self-hosted or enterprise editions offer an administrator opt-out toggle).
   - `⚠️` **Partial / Conditional (FOSS Zero-Paywall):** Product analytics or crash-reporting SDKs are integrated into the codebase (`posthog-js`, `@sentry/react`), disabled when build-time keys are empty and toggleable in UI settings.
2. **What Does NOT Count (`❌`):** Local structured application logs (`stdout`/file sinks), local operator health/status views, or local in-process/PostgreSQL token-accounting counters that never phone home to a vendor analytics collector.
   - Applying this rule symmetrically scores **both `👍kanban` (`❌`) and `OpenAI Symphony` (`❌`)** as `None`, because both emit local structured runtime logs and local token/status counters while shipping **zero** outbound product analytics SDKs or phone-home telemetry collectors.

---

## Summary Matrix (Section 6 Row 7)

| Platform | Token | Default Behavior (Cloud vs Self-Hosted) | Primary Verified Source(s) |
| --- | :---: | --- | --- |
| **👍kanban** | `❌` | Zero product analytics or crash-reporting SDKs; `CSP_POLICY` / `build_csp_policy` locks `connect-src` to `'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` is set (`'self' wss:` fallback); `KB_AIR_GAP_MODE=true` fails closed server-side on cloud LLMs, external media fetches, non-local Git mirrors, and webhooks. | `kanban/security/headers.py:55-71,151-176`, `kanban/settings.py:103-106,575-587`, `pyproject.toml`, `kanban/web/package.json` |
| **Jira** | `✅` | **Cloud:** Automatic clickstream, feature interaction, and device telemetry under Atlassian Privacy Policy + Rovo/AI Data Contribution controls. **Data Center:** Built-in Usage data sharing (`Basic`, `Advanced`, or `Disabled` opt-out under `Administration > System > Advanced > Usage data sharing`). | <https://www.atlassian.com/legal/privacy-policy>, <https://www.atlassian.com/trust/ai/data-contribution/faqs>, <https://confluence.atlassian.com/enterprise/sharing-usage-data-in-data-center-1431241272.html> |
| **Plane** | `✅` | **Cloud:** Managed product analytics and error tracking. **Self-Hosted CE:** `Instance.is_telemetry_enabled` defaults to `True` (`models.BooleanField(default=True)`), periodically exporting anonymized OTLP usage gauges to `https://telemetry.plane.so` unless toggled off in `/god-mode` (`General > Chat + telemetry`). | <https://developers.plane.so/self-hosting/telemetry>, `makeplane/plane@6f1405541db8882ba343e8cf428ad1f56568735c` (`instance.py:35`, `otlp_endpoints.py:19`, `telemetry_metrics.py:80-81`) |
| **GitHub** | `✅` | **GitHub.com:** First-party web/service usage telemetry and Copilot analytics. **GitHub CLI (`gh`):** Opt-out pseudonymous command telemetry (`GH_TELEMETRY=false` or `GH_TELEMETRY=log`; disabled automatically against GHES hosts). **GHES (`3.18+` / `3.23`):** Local OpenTelemetry metrics stack (retiring `collectd` in `3.23`) with zero default outbound phone-home. | <https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement>, <https://docs.github.com/en/github-cli/github-cli/github-cli-telemetry>, <https://docs.github.com/en/enterprise-server@3.20/admin/monitoring-and-managing-your-instance/monitoring-your-instance/opentelemetry-metrics/about-opentelemetry-metrics> |
| **Vibe Kanban** | `⚠️` | **Apache-2.0:** Ships `posthog-js` (`^1.434.0`) and `@sentry/react` (`^9.47.1`) in `packages/web-core/package.json` with `POSTHOG_API_KEY`, `POSTHOG_API_ENDPOINT`, and `SENTRY_DSN` build/runtime args (`Dockerfile`); disabled when build-time keys are empty and toggleable in `Settings > General > Telemetry`. | <https://www.vibekanban.com/docs/settings>, `BloopAI/vibe-kanban@09576b3e6589abe3ee11d090fc1abd506bc39272` (`README.md:118-119`, `Dockerfile:5-13,37-47`, `packages/web-core/package.json:45-46,75`) |
| **OpenAI Symphony** | `❌` | **Apache-2.0:** Zero outbound product analytics or crash-reporting SDKs (`elixir/mix.exs`). `SPEC.md` specifies only local structured runtime logs (`Section 3.1`, `Section 13.1-13.2`) and in-memory orchestrator session token/rate-limit accounting (`Section 13.5`, `Section 17.6`), symmetric with `👍kanban` (`❌`). | `openai/symphony@be10a1b79df723d6d7612b5651c8522704dafb2e` (`SPEC.md:115-116,1359-1434,2158-2177`, `elixir/mix.exs:70-85`) |
| **Businessmap** | `✅` | **SaaS (`businessmap.io`):** Built-in web/mobile/add-in usage and diagnostic telemetry, crash/error tracking, workflow analytics, and consent-gated web analytics under Businessmap Privacy Policy. | <https://businessmap.io/privacy-policy> |
| **Codebeamer** | `✅` | **Enterprise / Self-Hosted:** Built-in System Monitoring / Server Status Dashboards (JVM, DB, active user & FlexLM/key license usage metrics) and documented OpenTelemetry Collector export for containerized deployments. | <https://codebeamer.com/cb/wiki/12508>, <https://www.ptc.com/en/documents/policies/privacy> |

---

## Primary-Source Repository & Documentation Citations

### 1. `👍kanban` (`❌` - Local Codebase Ground Truth)

1. **Content-Security-Policy (`kanban/security/headers.py`):**
   - `kanban/security/headers.py:55-71` (`CSP_POLICY`):
     ```python
     CSP_POLICY: Final[str] = (
         "default-src 'none'; "
         ...
         "connect-src 'self' wss:; "
         ...
     )
     ```
   - `kanban/security/headers.py:151-176` (`build_csp_policy`): When `KB_PUBLIC_ORIGIN` (or `KB_EXTRA_PUBLIC_ORIGINS`) is configured, replaces wildcard `wss:` with host-pinned `wss://<authority>` (and `ws://<authority>` only for explicit `http://` dev origins):
     ```python
     wss_src = f"wss://{authority}"
     ...
     connect_directive = f"connect-src {' '.join(connect_sources)};"
     return CSP_POLICY.replace("connect-src 'self' wss:;", connect_directive, 1)
     ```
2. **Fail-Closed Air-Gap Mode (`kanban/settings.py`):**
   - `kanban/settings.py:103-106`:
     ```python
     air_gap_mode: bool = Field(
         default=False,
         validation_alias=AliasChoices("KB_AIR_GAP_MODE", "KANBAN_AIR_GAP_MODE", "air_gap_mode"),
     )
     ```
   - `kanban/settings.py:575-587` (`is_air_gap_env_enabled`, `resolve_air_gap_mode`): Evaluates `settings.air_gap_mode`, `KB_AIR_GAP_MODE`, and `KANBAN_AIR_GAP_MODE` fail-closed (`"true"`, `"1"`, `"yes"`, `"on"`), blocking cloud LLM providers, external media-proxy fetches, non-local Git mirrors, and outbound webhooks.
3. **Zero-Analytics-SDK Dependency Audit (`pyproject.toml`, `{database,kanban,mcp,agent}/pyproject.toml`, `kanban/web/package.json`):**
   - Verified across all 5 Python `pyproject.toml` manifests and `kanban/web/package.json`: **0** dependencies matching `posthog`, `sentry`, `segment`, `mixpanel`, `amplitude`, `plausible`, `umami`, `opentelemetry-exporter`, `google-analytics`, `gtag`, `hotjar`, or `datadog`.

---

### 2. `makeplane/plane` (`✅` - Pinned Commit `6f1405541db8882ba343e8cf428ad1f56568735c`)

- **Official Documentation:**
  - Plane Self-Hosted Telemetry (`200 OK`): <https://developers.plane.so/self-hosting/telemetry> (documents collection of Instance ID, workspace/member/role counts, and anonymized activity counters, plus opt-out at `/god-mode` under `General > Chat + telemetry` -> `"Let Plane collect anonymous usage data"`).
  - Plane Instance Admin / God Mode (`200 OK`): <https://developers.plane.so/self-hosting/govern/instance-admin>
- **Pinned GitHub Source (`makeplane/plane`, branch `preview`, commit `6f1405541db8882ba343e8cf428ad1f56568735c`, `2026-12-24T07:39:05Z`):**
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

- **Official Documentation:**
  - Vibe Kanban Settings (`200 OK`): <https://www.vibekanban.com/docs/settings> (`Settings > General > Telemetry` toggle for user opt-in/opt-out).
- **Pinned GitHub Source (`BloopAI/vibe-kanban`, branch `main`, commit `09576b3e6589abe3ee11d090fc1abd506bc39272`, `2026-12-05T10:39:51Z`):**
  1. [`README.md#L118-L119`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/README.md#L118-L119):
     > `| POSTHOG_API_KEY | Build-time | Empty | PostHog analytics API key (disables analytics if empty) |`
     > `| POSTHOG_API_ENDPOINT | Build-time | Empty | PostHog analytics endpoint (disables analytics if empty) |`
  2. [`Dockerfile#L5-L13`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/Dockerfile#L5-L13) and [`Dockerfile#L37-L47`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/Dockerfile#L37-L47):
     > `ARG POSTHOG_API_KEY=""`
     > `ARG POSTHOG_API_ENDPOINT=""`
     > `ARG SENTRY_DSN=""`
  3. [`packages/web-core/package.json#L45-L46`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/packages/web-core/package.json#L45-L46) and [`#L75`](https://github.com/BloopAI/vibe-kanban/blob/09576b3e6589abe3ee11d090fc1abd506bc39272/packages/web-core/package.json#L75):
     > `"@sentry/react": "^9.47.1",`
     > `"posthog-js": "^1.434.0",`

---

### 4. `openai/symphony` (`❌` - Pinned Commit `be10a1b79df723d6d7612b5651c8522704dafb2e`)

- **Pinned GitHub Source (`openai/symphony`, branch `main`, commit `be10a1b79df723d6d7612b5651c8522704dafb2e`, `2026-09-15T22:12:07Z`):**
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

### 5. Jira, GitHub, Businessmap, Codebeamer & Linear Official URLs (`200 OK`)

- **Jira (Atlassian):**
  - Atlassian Privacy Policy: <https://www.atlassian.com/legal/privacy-policy>
  - Atlassian AI & Data Contribution FAQs: <https://www.atlassian.com/trust/ai/data-contribution/faqs>
  - Jira Data Center Usage Data Sharing (`Basic` / `Advanced` / `Disabled` under `Administration > System > Advanced > Usage data sharing`): <https://confluence.atlassian.com/enterprise/sharing-usage-data-in-data-center-1431241272.html>
- **GitHub:**
  - GitHub General Privacy Statement: <https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement>
  - GitHub CLI Telemetry (`GH_TELEMETRY=false` / `GH_TELEMETRY=log`, excluded on GHES): <https://docs.github.com/en/github-cli/github-cli/github-cli-telemetry> and <https://cli.github.com/manual/gh_help_environment>
  - GitHub Enterprise Server Monitoring & OpenTelemetry (`3.18+`, `collectd` retired in `3.23`): <https://docs.github.com/en/enterprise-server@3.20/admin/monitoring-and-managing-your-instance/monitoring-your-instance/opentelemetry-metrics/about-opentelemetry-metrics> and <https://docs.github.com/en/enterprise-server@3.23/admin/monitoring-and-managing-your-instance/monitoring-your-instance>
- **Businessmap:**
  - Businessmap Privacy Policy: <https://businessmap.io/privacy-policy>
- **Codebeamer (PTC):**
  - Codebeamer Documentation Wiki & System Monitoring: <https://codebeamer.com/cb/wiki/12508>
  - PTC Privacy Policy: <https://www.ptc.com/en/documents/policies/privacy>
- **Linear (`README.md` comparison table reference):**
  - Linear Privacy Policy: <https://linear.app/privacy>
