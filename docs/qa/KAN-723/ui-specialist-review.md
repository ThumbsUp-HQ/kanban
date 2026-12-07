# UI Specialist Review - KAN-723 (`SEC-AGENT-009`)

- **Ticket:** KAN-723 (`SEC-AGENT-009` - AI Provider `base_url` origin change clears stored API key and scrubs probe responses)
- **Commit Reviewed:** `e0efb1f0` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/ai_config/service.py`, `kanban/api/v1/admin/ai_providers.py`, and tests.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## AI Provider Studio (`AiStudioPage.tsx` & `AiProviderEditorDrawer.tsx`) Compatibility Verification
- Updating a provider's `base_url` to a different RFC-6454 origin `(scheme, host, port)` without supplying a new `api_key` clears the stored encrypted key and returns `ProviderConfigPublic` with `api_key_set: false`, which `AiStudioPage.tsx` and `AiProviderEditorDrawer.tsx` immediately reflect on the provider card and drawer state.
- Probing a saved API key against a different `base_url` origin returns a clean `ProviderProbeResult` (`ok: false`, `error_code: "PROBE_ORIGIN_MISMATCH"`, `message: "Saved API key cannot be probed against a different base_url origin"`), and all upstream error snippets and connection exceptions are scrubbed (`[REDACTED:API_KEY]`, max `200` chars) before rendering in `AiStudioPage.tsx` `CardTestStatus` banners.

## Verdict
**APPROVED** - Commit `e0efb1f0` introduces zero frontend regressions and integrates cleanly with `AiStudioPage.tsx` and `AiProviderEditorDrawer.tsx`.
