# API Specialist Review - KAN-650 (`[SEC-CNTWEB-006][HIGH]`)

- **Ticket:** `KAN-650` - Git Config Injection via Multiline Deploy Credential Leading to OS Command Execution
- **Commit Reviewed:** `e29d55ea` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `e29d55ea` eliminates the `CWE-88` Git config injection and OS command execution vector across `kanban/repos/url_policy.py`, `kanban/api/v1/repo_bindings.py`, and `kanban/repos/mirror.py` while preserving single-line HTTPS Bearer tokens, multiline PEM SSH deploy keys, and local `file://` mirror modes:

1. **Centralized Credential Validation (`kanban/repos/url_policy.py`):**
   - Adds `is_ssh_remote_url(url)` (`ssh://` or SCP `git@host:path`) and `validate_repo_credential(credential, *, is_ssh)` enforcing `_MAX_CREDENTIAL_LENGTH = 16384`.
   - HTTPS bearer tokens must be non-empty single-line printable ASCII (`32 <= ord(c) < 127`), rejecting CR, LF, NUL, TAB, DEL, ANSI escapes, and Unicode line separators (`\u2028`) with `RepoUrlRejectedError("INVALID_CREDENTIAL", ...)`.
   - SSH private keys permit `\n`/`\r` while rejecting NUL, other control characters, non-ASCII, and blank strings.
2. **API Boundary Enforcement (`kanban/api/v1/repo_bindings.py`):**
   - `RepoBindingCreateRequest.validate_credential_for_remote` (`@model_validator(mode="after")`) validates `self.credential` against `is_ssh_remote_url(self.remote_url)`, returning `422` with zero DB rows created and zero secret reflection on hostile input.
3. **Defense-in-Depth & `GIT_CONFIG_*` Env Transport (`kanban/repos/mirror.py`):**
   - `_clone_or_fetch_locked` decodes decrypted credentials with `errors="strict"` and re-validates via `validate_repo_credential(raw_cred, is_ssh=is_ssh)` before invoking `git`.
   - Removes `git-cred.conf` INI file interpolation and `-c include.path=...` completely for HTTPS tokens, passing the Bearer header strictly via `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=http.extraHeader`, `GIT_CONFIG_VALUE_0=Authorization: Bearer <clean_cred>` in `clone_env` (cleared in `finally` and excluded from `base_env` used by `rev-parse`).

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** `422` Pydantic validation error at `POST /api/v1/projects/{project}/repo-bindings` and `RepoUrlRejectedError("INVALID_CREDENTIAL", ...)` in `MirrorManager`. Response DTOs (`RepoBindingResponse`) remain unchanged and never expose credentials.
- **Tests & Coverage (`docs/qa/KAN-650/unit-test-results.txt`, `-W error`):**
  - **345 passed in 48.53s** across `test_sec_cntweb_006.py`, `test_sec_cntweb_005.py`, `kanban/tests/repos/`, `kanban/tests/content/`, and `mcp/tests/admin/test_bind_project_repo.py`.
  - Coverage (`TOTAL: 950 stmts, 224 branches -> 96%`): `kanban/api/v1/repo_bindings.py` **95%**, `kanban/repos/__init__.py` **100%**, `kanban/repos/mirror.py` **95%**, `kanban/repos/url_policy.py` **96%**, `kanban/tests/api/test_sec_cntweb_006.py` **100%**.
- **Static Gates (`docs/qa/KAN-650/build-check.txt`, all passed):** `ruff check`, `ruff format --check` (`3632 files`), `mypy` (`1545 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `check_no_dashes`.

## Final Verdict

**APPROVED** - Commit `e29d55ea` completely closes `SEC-CNTWEB-006` at both API and `MirrorManager` layers, eliminates INI config interpolation in favor of `GIT_CONFIG_*` env vars, and maintains `95%-96%` coverage across all touched modules.
