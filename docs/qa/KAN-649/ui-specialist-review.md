# UI Specialist Review - KAN-649 (SEC-CNTWEB-005)

- **Ticket:** `KAN-649` (`[SEC-CNTWEB-005][HIGH] Git Mirror SSRF Bypass via Invalid http.curloptResolve Config Key, Unpinned SSH, and CGNAT/NAT64 Gaps`)
- **Commit Reviewed:** `4e018996` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-649` is a pure backend Git mirror URL policy and pinned-IP egress hardening change scoped to:
- `kanban/repos/url_policy.py`
- `kanban/repos/mirror.py`
- `kanban/repos/__init__.py`
- `kanban/api/v1/repo_bindings.py`
- `kanban/tests/api/test_sec_cntweb_005.py`

Zero frontend files, stylesheets, or REST response DTO shapes (`RepoBindingDetail`, `CreateRepoBindingPayload`) were modified.

---

## 2. Project Git Repository Bindings UI (`GitRepoBindingsSection.tsx`) Compatibility Audit

- **API Contract Preservation (`kanban/web/src/features/workflows/GitRepoBindingsSection.tsx`):**
  - `fetchRepoBindings`, `createRepoBinding`, `refreshRepoBinding`, and `deleteRepoBinding` retain unchanged request/response payloads and AAL2 step-up handling (`L93-L180`).
  - Switching `create_repo_binding` (`kanban/api/v1/repo_bindings.py:L258`) from synchronous `validate_remote_url` to `await async_validate_remote_url(...)` with a `2.0s` DNS timeout prevents stalled DNS lookups from blocking the FastAPI event loop or freezing UI responsiveness during repository creation.
- **Error Handling & Feedback (`GitRepoBindingsSection.tsx:L112-L113, L141-L142`):**
  - Rejections for CGNAT (`100.64.0.0/10`), NAT64 (`64:ff9b::/96`), loopback, RFC1918, metadata IPs, or `air_gap_mode` raise `RepoUrlRejectedError` -> RFC 7807 `ProblemException`, whose `detail` maps cleanly to `ApiProblem.message` and displays in `formError` / `actionError`.
- **Transparent Pinned-IP Egress (`kanban/repos/mirror.py`):**
  - Replacing the invalid `-c http.curloptResolve=...` key with `_PinnedHttpConnectProxy` (HTTPS) and `_PinnedTcpForwarder` (SSH) is 100% transparent to the UI while preserving full upstream TLS SNI and SSH host-key verification for legitimate Git remotes and `allowed_git_cidrs` overrides.

---

## 3. Final Verdict

**`APPROVED`** - Git mirror SSRF, CGNAT/NAT64, async DNS timeout, and pinned-IP HTTPS/SSH egress hardening in commit `4e018996` (`kanban/repos/url_policy.py`, `kanban/repos/mirror.py`, `kanban/api/v1/repo_bindings.py`) are 100% compatible with `GitRepoBindingsSection.tsx` with zero UI regressions.
