# API Specialist Review - KAN-650 (SEC-CNTWEB-006)

Status: Internal Builder Verification Packet (coordinator-level native `backend-architect` / `api-tester` subagent review required prior to Dual-Gate ticket closure).

## Summary of Changes
- `kanban/repos/url_policy.py` & `kanban/repos/__init__.py`:
  - Added `is_ssh_remote_url(url)` and `validate_repo_credential(credential, *, is_ssh)`.
  - HTTPS bearer credentials strictly enforce single-line printable ASCII (`0x20 <= ord(c) < 0x7F`, max 16,384 chars, non-empty after `.strip()`), deterministically rejecting CR, LF, NUL, TAB, DEL, ANSI escapes, and non-ASCII characters (`RepoUrlRejectedError("INVALID_CREDENTIAL", ...)`).
  - SSH deploy keys continue permitting LF/CR newlines for PEM keys while rejecting NUL and non-printable/non-ASCII control characters.
- `kanban/api/v1/repo_bindings.py`:
  - Added `@model_validator(mode="after")` `validate_credential_for_remote` on `RepoBindingCreateRequest` invoking `validate_repo_credential` against `is_ssh_remote_url(self.remote_url)`. Invalid multiline/control HTTPS tokens return HTTP `422` deterministically before DB insert or envelope encryption; authorized single-line HTTPS tokens and multiline SSH keys preserve exact `201 Created` wire DTO (`RepoBindingResponse`, credentials omitted).
- `kanban/repos/mirror.py`:
  - Updated `MirrorManager._build_env` to accept optional `extra_env`.
  - Updated `MirrorManager._clone_or_fetch_locked` to re-validate decrypted HTTPS/SSH credentials with strict UTF-8 decoding + `validate_repo_credential` before running git, and to pass HTTPS Bearer tokens via `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=http.extraHeader`, `GIT_CONFIG_VALUE_0=Authorization: Bearer <token>` environment variables instead of interpolating into an INI `git-cred.conf` file loaded via `-c include.path=...`. Cleared `GIT_CONFIG_VALUE_0` after the clone/fetch command and excluded it from `rev-parse`.
