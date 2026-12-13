## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/repos/mirror.py` | `L773-L783` | Primary Source |
| `kanban/repos/url_policy.py` | `L38-L44, L62-L75, L259-L302, L307-L314, L322-L328` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_007.py` | `L1-L369` | Test |

---

# Forensic Verification Packet - KAN-651 (SEC-CNTWEB-007)

- **Ticket:** `KAN-651` (`SEC-CNTWEB-007` / `CWE-88`)
- **Title:** SSH Option Injection via Leading-Dash Username/Hostname and Unhardened Bare SSH Without Deploy Key
- **Branch:** `fix/KAN-651-repo-url-ssh-hardening` (branched cleanly from `main` at `22393015`)

## Implemented Defenses
1. **Strict Authority, Username, Hostname, and Port Validation (`kanban/repos/url_policy.py`):**
   - Tightened `_SCP_PATTERN` so both SCP usernames and hostnames must begin with an ASCII alphanumeric character (`[a-zA-Z0-9]`). Added `_SCP_OPTION_HOST_RE` to explicitly reject `user@-host:path` payloads with `RepoUrlRejectedError("OPTION_INJECTION", ...)`.
   - Added `_validate_parsed_authority` enforcing:
     - `parsed.username`: rejects leading `-` (`OPTION_INJECTION`) and requires `^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$` (`INVALID_USERNAME`).
     - `parsed.hostname`: rejects missing host (`MISSING_HOST`), rejects leading `-` (`OPTION_INJECTION`), and validates non-IP hostnames label-by-label (`_SAFE_HOST_LABEL_RE` up to `_MAX_HOSTNAME_LENGTH = 253`, rejecting trailing/leading label hyphens, underscores, percent escapes, and oversized labels with `INVALID_HOSTNAME`) while preserving bracketed IPv6 literal hosts.
     - `parsed.port`: wraps `parsed.port` in `try/except ValueError` and checks `1 <= parsed_port <= 65535`, returning `RepoUrlRejectedError("INVALID_PORT", ...)` (HTTP `422 REPO_URL_REJECTED`) instead of an unhandled `ValueError` (HTTP `500`).
2. **Fail-Closed SSH Hardening Guarantee (`kanban/repos/mirror.py`):**
   - Strengthened the SSH execution branch in `MirrorManager._clone_or_fetch_locked` to fail closed (`RepoUrlRejectedError("SSH_HARDENING_REQUIRED", ...)`) if `is_ssh` ever lacks a validated host or `effective_pinned_ip`, ensuring `core.sshCommand` (`-F /dev/null -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=... -o HostName=127.0.0.1 -o Port=... -o HostKeyAlias=... -o ProxyCommand=none`) is unconditionally enforced for all SSH remotes regardless of whether `credential` is present.

## Verification Summary
- **Pytest + Branch Coverage (`pytest -q -W error`, 0 warnings):**
  - `371 passed in 67.38s` across `kanban/tests/api/test_sec_cntweb_007.py`, `kanban/tests/api/test_sec_cntweb_006.py`, `kanban/tests/api/test_sec_cntweb_005.py`, `kanban/tests/repos/`, `kanban/tests/content/`, and `mcp/tests/admin/test_bind_project_repo.py`.
  - Statement+branch coverage: `kanban/repos/url_policy.py` 97%, `kanban/repos/mirror.py` 95%, `kanban/tests/api/test_sec_cntweb_007.py` 99%, total 96%.
- **Static Gates (all exited 0):**
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run mypy`
  - `uv run lint-imports`
  - `uv run python3 -m scripts.check_no_dashes --all`
