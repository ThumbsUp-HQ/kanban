# UI/UX Specialist Gate Audit - KAN-671 (SEC-CNTWEB-015 / CWE-798)

- **Ticket:** `KAN-671` (`[SEC-CNTWEB-015][MEDIUM] Hardcoded Fallback Master KEK (b'k' * 32) Without Test Guard in Three Production API Routers`)
- **Weakness Classification:** `CWE-798` (Use of Hard-coded Credentials / Cryptographic Key)
- **Evaluated Commit:** `5487c8c256877dc545e1ff0d24b4045b7d5389da` (`main`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Subagent)
- **Verdict:** **APPROVED**

---

## 1. Scope & Zero UI Component/Style Regression Verification

Inspection of `docs/qa/KAN-671/git-diff.patch` (lines 1-1690) confirms that commit `5487c8c256877dc545e1ff0d24b4045b7d5389da` is strictly scoped to backend router KEK dependency hardening and regression testing across five files:

1. `kanban/api/v1/kek_deps.py` (lines 1-65) - Introduces centralized `get_kek_provider(request)` fail-closed dependency helper.
2. `kanban/api/v1/repo_bindings.py` (lines 25, 38, 128) - Removes local `_get_kek` hardcoded `b"k" * 32` fallback and aliases `_get_kek = get_kek_provider`.
3. `kanban/api/v1/webhooks_scm.py` (lines 23, 27, 76) - Removes local `_get_kek` hardcoded `b"k" * 32` fallback and aliases `_get_kek = get_kek_provider`.
4. `kanban/api/v1/admin/webhooks.py` (lines 24, 26, 42) - Removes local `_get_kek` hardcoded `b"k" * 32` fallback and aliases `_get_kek = get_kek_provider`.
5. `kanban/tests/api/test_sec_cntweb_015.py` (lines 1-1490) - Comprehensive happy-path, exploit-closure, mode-parity, and concurrency test suite.

**UI Surface Impact:** Zero files under `kanban/web/` (React components, CSS design tokens, layout stylesheets, or generated OpenAPI TypeScript definitions) were altered. There are zero visual, layout, theme, CSP, or whitespace regressions.

---

## 2. Frontend/UX Consumption & DTO Compatibility Audit

### 2.1 Studio Git Repository Bindings Flow (`GitRepoBindingsSection`)
- **Backend Contract (`kanban/api/v1/repo_bindings.py`):**
  - `RepoBindingCreateRequest` (lines 58-106) and `RepoBindingResponse` (lines 109-126) remain 100% unchanged across `GET /projects/{project}/repo-bindings` (lines 173-214), `POST /projects/{project}/repo-bindings` (lines 217-340), `POST /repo-bindings/{binding_id}/refresh` (lines 343-408), and `DELETE /repo-bindings/{binding_id}` (lines 411-458).
- **Frontend Consumer Alignment (`kanban/web/src/features/workflows/api.ts` & `GitRepoBindingsSection.tsx`):**
  - `RepoBindingDetail` (`kanban/web/src/features/workflows/api.ts` lines 148-161) and `CreateRepoBindingPayload` (lines 165-171) consumed by `fetchRepoBindings`, `createRepoBinding`, `refreshRepoBinding`, and `deleteRepoBinding` (lines 481-526) match the backend request/response DTOs 1:1 when KEK material is configured (`app.state.kek_provider`, `app.state.key_material`, or `load_key_material()`).
  - **UX Security Promise Alignment:** In `GitRepoBindingsSection.tsx` (lines 492-494), the PAT input helper explicitly tells project administrators: *"Token is securely encrypted at rest. Never stored in shell history or logs."* Prior to `5487c8c256877dc545e1ff0d24b4045b7d5389da`, an uninitialized `kek_provider` silently sealed user PATs and deploy keys with a public constant (`b"k" * 32`) and cached that weak provider onto `app.state.kek_provider`, violating the UI's explicit security guarantee. With `get_kek_provider` (`kanban/api/v1/kek_deps.py` lines 22-65), credentials are never sealed under a public fallback key in production (`kanban/tests/api/test_sec_cntweb_015.py` lines 243-263, 662-694).
  - Anti-enumeration (`404 NOT_FOUND` for non-admin callers, `repo_bindings.py` lines 186-187, 234-365, 432-433) and WebSudo step-up (`403 AAL2_REQUIRED`, lines 141-149) remain intact (`test_sec_cntweb_015.py` lines 272-304).

### 2.2 Admin Outbound Webhooks Flow (`/api/v1/admin/webhooks`)
- **Backend Contract (`kanban/api/v1/admin/webhooks.py`):**
  - Router-level `Depends(require_admin_aal2)` protection (lines 32-36) and all Pydantic DTOs - `WebhookSubscriptionCreateRequest` (lines 45-58), `WebhookSubscriptionUpdateRequest` (lines 60-70), `WebhookSubscriptionResponse` (lines 72-87), and `WebhookDeliveryResponse` (lines 89-106) - are completely unchanged.
  - When KEK is configured, `POST /api/v1/admin/webhooks` (`201 Created`, lines 200-250) and `PATCH /api/v1/admin/webhooks/{subscription_id}` (`200 OK`, lines 286-346) continue to return the one-time `secret` field upon creation/rotation while `GET` endpoints omit `secret` (`secret=None`, lines 184-197, 273-283), verified in `test_sec_cntweb_015.py` (lines 473-555) and `docs/qa/KAN-671/contract-sample.json` (lines 43-58).

### 2.3 Inbound SCM Webhooks & Issue Link Surfacing (`/api/v1/webhooks/git/{provider}`)
- **Backend Contract (`kanban/api/v1/webhooks_scm.py`):**
  - `receive_scm_webhook` (lines 845-987) preserves identical `200 OK` payloads (`status: "ok"` and `status: "duplicate_ignored"`) across GitHub, GitLab, Forgejo, and Gitea when KEK is configured, creating typed `object_links` (`IMPLEMENTED_IN_PR`, `REFERENCED_BY_COMMIT`, `TRACKED_ON_BRANCH`) displayed on ticket views (`test_sec_cntweb_015.py` lines 314-452; `docs/qa/KAN-671/contract-sample.json` lines 24-42).
  - When KEK is uninitialized outside pytest, `_unseal_webhook_secret` (`webhooks_scm.py` line 293) fails closed with `500 KEY_MATERIAL_UNAVAILABLE` even if an attacker signs a payload using a secret previously wrapped with `b"k" * 32`, mutating zero `scm_webhook_deliveries` or `object_links` rows (`test_sec_cntweb_015.py` lines 695-709, 745-746).

---

## 3. Fail-Closed RFC 7807 Problem Details & Frontend Error UX Verification

1. **Non-Leaking RFC 7807 Payload (`kanban/api/v1/kek_deps.py` & `kanban/api/problems.py`):**
   - Outside pytest (`PYTEST_CURRENT_TEST` unset), when `app.state.kek_provider`, `app.state.key_material`, and `load_key_material()` are unavailable, `get_kek_provider` (`kek_deps.py` lines 55-63) does not mutate `request.app.state.kek_provider` and raises:
     - `status`: `500`
     - `code`: `"KEY_MATERIAL_UNAVAILABLE"`
     - `title`: `"Server Configuration Error"`
     - `detail`: `"Platform KEK material is not configured"`
   - `problem_exception_handler` (`kanban/api/problems.py` lines 362-429) emits standard `application/problem+json` (`type: "urn:kanban:problem:KEY_MATERIAL_UNAVAILABLE"`) with `request_id`, `x-request-id` header, `doc_href: "/docs/admin-diagnostics-and-link-inspector-studio#operational-runbooks-inspections-and-remediation"`, and `help_summary` (`problems.py` lines 129-132, 295-297), suppressing internal causal exception details (`from None` at `kek_deps.py` line 63).
2. **Client-Side State & Error Alert Ergonomics (`kanban/web/src/api/client.ts`, `problem.ts`, `GitRepoBindingsSection.tsx`, `ErrorHelpHint.tsx`):**
   - `executeRequest` (`kanban/web/src/api/client.ts` lines 287-389) parses `application/problem+json` into `ApiProblem` (`kanban/web/src/api/problem.ts` lines 37-92) with `err.status === 500`, `err.code === "KEY_MATERIAL_UNAVAILABLE"`, and `err.message === "Platform KEK material is not configured"`.
   - Because `status` is `500` (not `401` or `403`), the client does not falsely clear session/CSRF state, does not trigger false AAL2 WebSudo step-up prompts (`isAal2StepUpCode` matches `AAL2_REQUIRED|AAL2_STALE` only, `problem.ts` lines 106-108), and does not perform spurious CSRF retries (`client.ts` lines 366-370).
   - In `GitRepoBindingsSection.tsx`, `handleCreateSubmit` (lines 194-202) preserves the open modal and user form inputs while surfacing `"Platform KEK material is not configured"` inside `<div className="workflow-alert workflow-alert-danger" role="alert">` (lines 338-342); `handleRefresh` (lines 107-115) surfaces the message in the section's `role="alert"` banner (lines 229-233).
   - `GlobalErrorAlertEnhancer` (`kanban/web/src/components/help/ErrorHelpHint.tsx` lines 106-200) automatically enhances `[role="alert"]` and `.workflow-alert-danger` banners with an accessible `(?)` `FieldHelpHint` and `More info ->` link to `/docs/admin-diagnostics-and-link-inspector-studio#operational-runbooks-inspections-and-remediation` (`kanban/web/src/components/help/errorHelpCatalog.ts` lines 228-236, 332).
3. **Zero Partial Persistence on Failure:**
   - Verified via `test_2c_all_three_routers_fail_closed_500_when_kek_unset_outside_pytest` (`test_sec_cntweb_015.py` lines 608-751) and `test_4a_concurrent_fail_closed_and_key_material_resolution` (lines 1188-1216) that failed requests leave `app.state.kek_provider` as `None` and commit zero partial `ProjectRepoBinding`, `ScmWebhookDelivery`, or `WebhookSubscription` mutations.

---

## 4. Final Gate Determination

- **Frontend/UX DTO & Flow Compatibility:** PASS (100% request/response schema parity across Studio Repo Bindings, Inbound SCM Webhooks, and Admin Outbound Webhooks when KEK is configured; clean RFC 7807 `500 KEY_MATERIAL_UNAVAILABLE` Problem Details with zero partial state mutation when unconfigured).
- **UI Component & Style Non-Regression:** PASS (zero frontend component, stylesheet, or token modifications).
- **ASCII Punctuation Compliance:** PASS (strict ASCII hyphens only).

**Gate Status:** **APPROVED**
