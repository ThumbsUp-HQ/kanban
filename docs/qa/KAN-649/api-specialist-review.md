# API Specialist Review - KAN-649 (`[SEC-CNTWEB-005][HIGH]`)

- **Ticket:** `KAN-649` - Git Mirror SSRF Bypass via Invalid `http.curloptResolve` Config Key, Unpinned SSH, and CGNAT/NAT64 Gaps
- **Commit Reviewed:** `4e018996` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `4e018996` closes all three `CWE-918` SSRF and DNS-rebinding vectors in Git mirror cloning/fetching while preserving HTTPS/SSH mirror functionality, `allowed_git_cidrs` enterprise overrides, and `air_gap_mode` enforcement:

1. **SSRF IP Classification & Async Bounded DNS (`kanban/repos/url_policy.py`, `kanban/api/v1/repo_bindings.py`):**
   - `classify_ip_address` (`kanban/repos/url_policy.py:L166-L191`) delegates to `kanban.security.ssrf._unwrap_ip` and `is_public_global_ip`, blocking loopback, cloud metadata/link-local, multicast/unspecified/reserved, RFC1918/ULA, CGNAT (`100.64.0.0/10`), and NAT64 (`64:ff9b::/96` and `64:ff9b:1::/48`) while preserving `allowed_git_cidrs` allowlists (`_is_ip_in_cidrs`, `L194-L213`).
   - Adds `DNS_RESOLVE_TIMEOUT_SECONDS = 2.0`, `async_resolve_host_ips` (`L137-L163`) using `asyncio.wait_for(loop.getaddrinfo(...), timeout=timeout)`, bounded `resolve_host_ips` (`ThreadPoolExecutor(max_workers=1)`), and `async_validate_remote_url` (`L359-L396`), wired into `kanban/api/v1/repo_bindings.py:L258` and `kanban/repos/mirror.py`.
2. **True HTTPS Egress IP Pinning (`kanban/repos/mirror.py`):**
   - Removes the silently ignored `-c http.curloptResolve=...` config option.
   - Introduces loopback-only (`127.0.0.1`) `_PinnedHttpConnectProxy`, which validates `CONNECT <expected_host>:<target_port> HTTP/1.x` with an 8 KiB header cap, 5s header timeout, 15s upstream timeout, and pre-dial `_ensure_pinned_ip_allowed(...)`, wired into `git` via `-c http.proxy=http://127.0.0.1:{proxy.listen_port}`.
3. **True SSH Egress IP Pinning (`kanban/repos/mirror.py`):**
   - Introduces loopback-only `_PinnedTcpForwarder` and `_build_pinned_ssh_command` (`ssh -F /dev/null -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=... -o HostName=127.0.0.1 -o Port={local_port} -o HostKeyAlias={validated.host} -o ProxyCommand=none`), eliminating independent DNS resolution inside `ssh` while preserving strict host-key verification against the logical remote hostname.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Preserves structured `RepoUrlRejectedError` (`422`) codes (`LOOPBACK_ADDRESS_FORBIDDEN`, `METADATA_OR_LINK_LOCAL_ADDRESS`, `RFC1918_ADDRESS_FORBIDDEN`, `DISALLOWED_IP_RANGE`, `AIR_GAP_HOST_NOT_ALLOWED`, `HOST_RESOLUTION_FAILED`, `INVALID_RESOLVED_IP`) and `MirrorTimeoutError`.
- **Tests & Coverage (`docs/qa/KAN-649/unit-test-results.txt`, `-W error`):**
  - `323 passed in 33.13s` across `test_sec_cntweb_005.py`, `kanban/tests/repos/`, `kanban/tests/content/`, and `mcp/tests/admin/test_bind_project_repo.py`.
  - Coverage (`TOTAL: 1083 stmts, 208 branches -> 96%`): `kanban/api/v1/repo_bindings.py` **95%**, `kanban/repos/__init__.py` **100%**, `kanban/repos/mirror.py` **95%**, `kanban/repos/url_policy.py` **96%**, `kanban/tests/api/test_sec_cntweb_005.py` **98%**.
- **Static Gates (`docs/qa/KAN-649/build-check.txt`, all passed):** `ruff check`, `ruff format --check` (`3628 files`), `mypy` (`1544 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `check_no_dashes`.

## Final Verdict

**APPROVED** - Commit `4e018996` closes `SEC-CNTWEB-005` with genuine loopback-pinned HTTPS/SSH egress relays, CGNAT/NAT64 blocking, bounded async DNS resolution, and `95%-96%` coverage on touched modules.
