## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/repo_bindings.py` | `L28-L34, L273-L279` | Primary Source |
| `kanban/repos/__init__.py` | `L19-L36, L45-L52` | Primary Source |
| `kanban/repos/mirror.py` | `L7-L850` | Primary Source |
| `kanban/repos/url_policy.py` | `L5-L51, L102-L205, L223-L273, L315-L437` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_005.py` | `L1-L649` | Test |
| `kanban/tests/repos/test_mirror_manager.py` | `L93-L100` | Test |
| `mcp/tests/admin/test_bind_project_repo.py` | `L311-L322` | Test |

---

# Forensic Verification Packet - KAN-649 (SEC-CNTWEB-005)

- **Ticket:** `KAN-649` (`SEC-CNTWEB-005` / `CWE-918`)
- **Title:** Git Mirror SSRF Bypass via Invalid `http.curloptResolve` Config Key, Unpinned SSH, and CGNAT/NAT64 Gaps
- **Branch:** `fix/KAN-649-git-mirror-ssrf` (stacked on `fix/KAN-770-sigstore-gpg-git-injection`)

## Implemented Defenses
1. **CGNAT & NAT64 SSRF Closure + Shared SSRF Policy (`kanban/repos/url_policy.py`):**
   - `classify_ip_address` now unwraps NAT64/IPv4-mapped IPv6 addresses via `kanban.security.ssrf._unwrap_ip`, preserves explicit reason codes (`LOOPBACK_ADDRESS_FORBIDDEN`, `METADATA_OR_LINK_LOCAL_ADDRESS`, `RFC1918_ADDRESS_FORBIDDEN`), blocks NAT64 translation prefixes (`64:ff9b::/96`, `64:ff9b:1::/48`), and delegates remaining special-use/non-public IP checks (including CGNAT `100.64.0.0/10`, Teredo `2001::/32`, benchmarking `198.18.0.0/15`) to `kanban.security.ssrf.is_public_global_ip`.
   - Preserves `allowed_git_cidrs` override behavior and `air_gap_mode` enforcement.
2. **Async DNS Resolution with 2.0s Bounded Timeout (`kanban/repos/url_policy.py`, `kanban/api/v1/repo_bindings.py`):**
   - Added `DNS_RESOLVE_TIMEOUT_SECONDS = 2.0`, `async_resolve_host_ips`, and `async_validate_remote_url` (supporting both synchronous and asynchronous resolver callbacks cleanly).
   - Enforced bounded DNS resolution timeout in both `resolve_host_ips` (non-blocking executor shutdown on timeout) and `async_resolve_host_ips` (`asyncio.wait_for`).
   - Updated `MirrorManager._clone_or_fetch_locked` and `create_repo_binding` (`kanban/api/v1/repo_bindings.py`) to invoke `await async_validate_remote_url(...)`.
3. **Genuine Pinned-IP Egress for Both HTTPS and SSH (`kanban/repos/mirror.py`):**
   - Removed the invalid `-c http.curloptResolve=...` option completely.
   - Added `_PinnedHttpConnectProxy` bound strictly on `127.0.0.1:0` and wired via `-c http.proxy=http://127.0.0.1:<port>`. Rejects non-`CONNECT` methods (`405`), host/port mismatches (`403`), oversized/malformed heads (`400`/`431`), re-verifies `pinned_ip` right before `asyncio.open_connection(pinned_ip, port)`, and preserves full upstream TLS SNI/certificate verification against the validated hostname.
   - Added `_PinnedTcpForwarder` and `_build_pinned_ssh_command` for all `ssh` remotes (with or without deploy keys), configuring `-F /dev/null -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=<tmp> -o HostName=127.0.0.1 -o Port=<local_port> -o HostKeyAlias=<validated.host> -o ProxyCommand=none` so SSH never performs its own DNS resolution.

## Verification Summary
- **Pytest + Branch Coverage (`-W error`, 0 warnings):**
  - `323 passed in 33.13s` across `kanban/tests/api/test_sec_cntweb_005.py`, `kanban/tests/repos/`, `kanban/tests/content/`, and `mcp/tests/admin/test_bind_project_repo.py`.
  - Branch + statement coverage: `kanban/repos/__init__.py` 100%, `kanban/repos/url_policy.py` 96%, `kanban/repos/mirror.py` 95%, `kanban/api/v1/repo_bindings.py` 95%, `kanban/tests/api/test_sec_cntweb_005.py` 98%, total 96%.
- **Static Gates (all exited 0):**
  - `uv run ruff check .` (All checks passed!)
  - `uv run ruff format --check .` (3628 files already formatted)
  - `uv run mypy` (Success: no issues found in 1544 source files)
  - `uv run lint-imports` (Contracts: 2 kept, 0 broken)
  - `uv run python -m scripts.check_no_dashes --all`
