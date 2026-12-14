# API Specialist Gate Review - KAN-774 (`SEC-AUTH-014`)

- **Ticket:** `KAN-774` (`[SEC-AUTH-014][MEDIUM] First-Boot Setup Token File Created World-Readable Before chmod 0600 and Falls Back to /tmp`, `CWE-377`, `A05:2021-Security Misconfiguration`)
- **Reviewer Role:** `backend-architect` (Native Custom Sub-Agent, Read-Only Sandbox)
- **Merged `main` Commit Reviewed:** `e14d8a9590cbb10b621c1914ea07a4e1513622fb` (merge of `fix/KAN-774-sec`, builder commit `b83acf288ea4c775b54c18605862a987fc9361d3`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

`SEC-AUTH-014` (`CWE-377`) is closed fail-closed with zero regression to existing first-boot bootstrap or setup claim API contracts:

1. **Zero World-Readable TOCTOU Window (`0o600` From Birth in `0o700` Newly Created Parent Directories):** Plaintext `Path.write_text()` followed by post-hoc `Path.chmod(0o600)` has been completely replaced by `_write_secret_atomic()`, creating a randomized sibling temp file via `os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)`, `os.fsync(fd)`, non-symlink re-check, and atomic `tmp_path.replace(target)`.
2. **Complete Elimination of `/tmp` and `tempfile.gettempdir()` Fallbacks:** `import tempfile` is removed from `kanban/auth/setup.py`, and `_build_fallback_paths()` restricts `PermissionError` fallbacks exclusively to private `STOR-01`/`STOR-06`/`STOR-07` runtime and data paths.
3. **Fail-Closed Symlink & Error Semantics:** Pre-created symlinked targets, dangling symlinks, symlinked ancestor directories, and TOCTOU symlinks raise `_SymlinkTargetError(errno.ELOOP, ...)` and fail closed (`return None`) immediately without fallback writes.
4. **100% API Wire Contract & Bootstrap Compatibility:** `GET /api/v1/setup/status`, `POST /api/v1/setup/claim`, `CRYP-02` HKDF subkey derivation, cookie gating, and Argon2 `DUMMY_HASH` timing-equalized `401 SETUP_TOKEN_INVALID` RFC 7807 responses remain 100% unchanged.

---

## 2. Test Coverage & Quality Gate Verification

- **Tests:** **`49 passed in 28.86s`**, `0` failures, `0` warnings (`PYTEST_EXIT=0`).
- **Coverage:** `kanban/auth/setup.py` **`97%`** (`212` stmts, `6` missed, `54` branches, `3` partial) - exceeds `>=95%`.
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `check_no_dashes --all` all exited `0`.

---

## 3. Final Specialist Gate Decision

**Status:** **APPROVED** at commit `e14d8a9590cbb10b621c1914ea07a4e1513622fb`.
