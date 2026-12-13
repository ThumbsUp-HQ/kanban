## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/repo_bindings.py` | `L9-L18, L28-L39, L91-L109` | Primary Source |
| `kanban/repos/__init__.py` | `L25-L34, L48-L57` | Primary Source |
| `kanban/repos/mirror.py` | `L23-L882` | Primary Source |
| `kanban/repos/url_policy.py` | `L27-L42, L400-L447` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_006.py` | `L1-L416` | Test |
| `kanban/tests/repos/test_mirror_manager.py` | `L153-L159, L170-L185` | Test |

---

# Forensic Verification Packet - KAN-650 (SEC-CNTWEB-006)

- **Ticket:** `KAN-650` (`SEC-CNTWEB-006` / `CWE-88`)
- **Title:** Git Config Injection via Multiline Deploy Credential Leading to OS Command Execution
- **Branch:** `fix/KAN-650-git-config-injection` (stacked on `fix/KAN-649-git-mirror-ssrf`)

## Implemented Defenses
1. **Shared Single-Line Printable ASCII Credential Validation (`kanban/repos/url_policy.py`, `kanban/repos/__init__.py`):**
   - Added `is_ssh_remote_url(url)` and `validate_repo_credential(credential, *, is_ssh)`.
   - For HTTPS / non-SSH repositories, `validate_repo_credential` rejects any CR (`\r`), LF (`\n`), NUL (`\x00`), TAB (`\t`), DEL (`\x7f`), ANSI escape, or non-ASCII character (`ord(c) < 0x20 or ord(c) >= 0x7F`), as well as blank/whitespace-only values and strings exceeding `16,384` characters (`RepoUrlRejectedError("INVALID_CREDENTIAL", ...)`).
   - For SSH (`ssh://` or SCP `git@host:path`), multi-line PEM private keys remain supported while rejecting NUL and non-printable/non-ASCII control characters.
2. **API Request Boundary Validation (`kanban/api/v1/repo_bindings.py`):**
   - Added `@model_validator(mode="after")` `validate_credential_for_remote` on `RepoBindingCreateRequest` to reject poisoned HTTPS credentials with HTTP `422` prior to database writes or envelope encryption.
3. **Eliminated `include.path` INI File Interpolation (`kanban/repos/mirror.py`):**
   - Updated `MirrorManager._clone_or_fetch_locked` to decode decrypted secrets with strict UTF-8 (`UnicodeDecodeError` -> `RepoUrlRejectedError("INVALID_CREDENTIAL", ...)`), re-validate via `validate_repo_credential` before passing anything to git (defense-in-depth), and deliver HTTPS Bearer credentials strictly in-memory via `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=http.extraHeader`, and `GIT_CONFIG_VALUE_0=Authorization: Bearer <token>` environment variables instead of writing `git-cred.conf` and passing `-c include.path=...`.
   - Updated `MirrorManager._build_env` to accept optional `extra_env` so `GIT_CONFIG_VALUE_0` is passed only to the remote clone/fetch call (never `rev-parse`) and cleared in `finally`.

## Verification Summary
- **Pytest + Branch Coverage (`-W error`, 0 warnings):**
  - `345 passed in 48.53s` across `kanban/tests/api/test_sec_cntweb_006.py`, `kanban/tests/api/test_sec_cntweb_005.py`, `kanban/tests/repos/`, `kanban/tests/content/`, and `mcp/tests/admin/test_bind_project_repo.py`.
  - Statement+branch coverage: `kanban/repos/__init__.py` 100%, `kanban/tests/api/test_sec_cntweb_006.py` 100%, `kanban/repos/url_policy.py` 96%, `kanban/repos/mirror.py` 95%, `kanban/api/v1/repo_bindings.py` 95%, total 96%.
- **Static Gates (all exited 0):**
  - `uv run ruff check .` (All checks passed!)
  - `uv run ruff format --check .` (3632 files already formatted)
  - `uv run mypy` (Success: no issues found in 1545 source files)
  - `uv run lint-imports` (Contracts: 2 kept, 0 broken)
  - `uv run python -m scripts.check_no_dashes --all`
