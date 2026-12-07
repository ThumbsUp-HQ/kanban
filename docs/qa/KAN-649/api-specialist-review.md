# API Specialist Review - KAN-649 (SEC-CNTWEB-005)

Status: Internal Builder Verification Packet (coordinator-level native `backend-architect` / `api-tester` subagent review required prior to Dual-Gate ticket closure).

## Summary of Changes
- `kanban/repos/url_policy.py`:
  - `classify_ip_address` now delegates to `kanban.security.ssrf._unwrap_ip` and `kanban.security.ssrf.is_public_global_ip`, closing CGNAT (`100.64.0.0/10`) and NAT64 (`64:ff9b::/96`, `64:ff9b:1::/48`) SSRF bypasses while preserving `allowed_git_cidrs` overrides and existing `RepoUrlRejectedError.reason` codes.
  - Added `DNS_RESOLVE_TIMEOUT_SECONDS = 2.0`, `async_resolve_host_ips`, and `async_validate_remote_url` with bounded timeout enforcement (`2.0s` default) on both sync and async DNS paths.
- `kanban/repos/mirror.py`:
  - Removed invalid `-c http.curloptResolve=...` git config injection.
  - Added `_PinnedHttpConnectProxy` (bound strictly to `127.0.0.1:<port>`, enforcing HTTP `CONNECT` method and exact `expected_host:target_port`, re-validating `pinned_ip` right before opening upstream TCP directly to `pinned_ip`).
  - Added `_PinnedTcpForwarder` and `_build_pinned_ssh_command` (enforcing `-F /dev/null`, `-o HostName=127.0.0.1`, `-o Port=<local_port>`, `-o HostKeyAlias=<validated.host>`, `-o ProxyCommand=none`, `-o StrictHostKeyChecking=yes`, `-o BatchMode=yes`) for all `ssh` remotes (with or without deploy key).
  - Updated `MirrorManager._clone_or_fetch_locked` to use `await async_validate_remote_url(...)`.
- `kanban/api/v1/repo_bindings.py`:
  - Updated `create_repo_binding` to call `await async_validate_remote_url(...)` so API request handling performs non-blocking async DNS with the 2.0s timeout. No REST schema, status code, or response payload changed.
