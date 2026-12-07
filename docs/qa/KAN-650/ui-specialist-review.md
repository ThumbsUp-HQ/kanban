# UI Specialist Review - KAN-650 (`SEC-CNTWEB-006`)

- **Ticket:** KAN-650 (`[SEC-CNTWEB-006][HIGH] Git Config Injection via Multiline Deploy Credential Leading to OS Command Execution`)
- **Commit Reviewed:** `e29d55ea` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/v1/repo_bindings.py`, `kanban/repos/mirror.py`, `kanban/repos/url_policy.py`, `kanban/repos/__init__.py`, and `kanban/tests/api/test_sec_cntweb_006.py`.
- Zero visual, component, styling, or WCAG AA accessibility regressions.

## `GitRepoBindingsSection.tsx` UI Consumer Compatibility Verification
1. **HTTPS Personal Access Token (PAT) Compatibility (`kanban/web/src/features/workflows/GitRepoBindingsSection.tsx`):**
   - `GitRepoBindingsSection.tsx` submits `POST /api/v1/projects/{projectKey}/repo-bindings` (`CreateRepoBindingPayload`) with trimmed single-line `patToken` values for HTTPS repositories.
   - `validate_repo_credential` (`kanban/repos/url_policy.py`) accepts all legitimate single-line printable ASCII Bearer/PAT tokens (up to `16384` chars) while rejecting CR, LF, NUL, TAB, DEL, and non-ASCII characters at both `RepoBindingCreateRequest` validation and `MirrorManager._clone_or_fetch_locked`.
   - `MirrorManager` now passes HTTPS Bearer tokens via `GIT_CONFIG_COUNT=1` / `GIT_CONFIG_KEY_0=http.extraHeader` / `GIT_CONFIG_VALUE_0` environment variables (and clears them in `finally`) rather than writing a `git-cred.conf` INI file, requiring zero frontend payload changes.
2. **SSH Multiline PEM Deploy Key Compatibility:**
   - `is_ssh_remote_url` accurately identifies both `ssh://` and SCP (`git@host:path`) URLs.
   - For SSH remotes, `validate_repo_credential` explicitly permits LF (`\n`) and CR (`\r`) newlines required by multiline PEM private keys while blocking NUL and forbidden control/non-ASCII characters. Existing SSH deploy key workflows in `GitRepoBindingsSection.tsx` remain 100% compatible.
3. **Validation Error Feedback UX:**
   - Rejected credentials fail closed with deterministic 422 validation errors (`INVALID_CREDENTIAL`), which `GitRepoBindingsSection.tsx` catches in `handleCreateSubmit` and renders directly inside its inline `formError` alert without closing the modal or losing form context.

## Verdict
**APPROVED** - Commit `e29d55ea` introduces zero frontend regressions and preserves full HTTPS PAT and SSH PEM deploy key compatibility in `GitRepoBindingsSection.tsx`.
