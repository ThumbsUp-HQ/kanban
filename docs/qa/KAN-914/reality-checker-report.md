# Integration Agent Reality-Based Report

**Ticket:** `KAN-914` (`[KB-AUDIT-SEC-AUTH-03]`)
**Target Commit:** `c9173c2b78b8b46dbf457a8e5ab38c1e477f33b5` (merged `main`; proof bundle captured in worktree `swarm-b-914-r2-a9f54a59` at `4da7f121`, Round 2 base `745172bf`, original pre-KAN-914 base `1f4a241c`)
**Audit Mode:** Passive forensic Clean-Room QA audit (read-only harness: `read_file` and `send_message` only; `commandExecutionPolicy: "off"`)
**Proof Bundle:** `/home/adamoutler/kanban/docs/qa/KAN-914/`
**Overall Grade:** **`A-`**
**Final Verdict:** **`READY`**

---

## Reality Check Validation

**Commands Executed (Read-Only Tool Mapping):**
- Read-only harness cannot execute shell commands (`git`, `sha256sum`, `ruff`, `mypy`, `pytest`, or `qa-playwright-capture.sh`). Per harness tool mapping, all inspections were executed directly with `read_file` against both `docs/qa/KAN-914/` artifacts and primary non-`docs/qa/` production source and test files at `/home/adamoutler/kanban/`.
- **Limitation disclosed explicitly:** I could not independently run `git rev-parse HEAD`, `git show c9173c2b78b8b46dbf457a8e5ab38c1e477f33b5`, or `sha256sum -c docs/qa/KAN-914/changed-files-manifest.txt`. Every hunk in `docs/qa/KAN-914/git-diff.patch` was manually cross-checked line-for-line against the actual files on disk and matched.

**Evidence Captured & Read Directly:**
- Proof packet (7/7 mandatory files read in full):
  - `docs/qa/KAN-914/changed-files-manifest.txt` (12 entries: 6 QA artifacts + 4 primary source files + 2 new test files)
  - `docs/qa/KAN-914/git-diff.patch` (1041 lines covering all 10 modified/added code and test files)
  - `docs/qa/KAN-914/unit-test-results.txt` (125 passed, 0 failed, `-W error`, `--branch`, `EXIT=0`)
  - `docs/qa/KAN-914/build-check.txt` (all 5 echoed commands, `EXIT=0`)
  - `docs/qa/KAN-914/api-specialist-review.md` (`APPROVED`)
  - `docs/qa/KAN-914/ui-specialist-review.md` (`N/A - Non-UI Security & Auth API Hardening Ticket`)
  - `docs/qa/KAN-914/message-to-reality-checker.md` (Round 2 handoff)
- Primary production source files verified directly:
  - `kanban/workflows/engine.py` (`L340-L500`)
  - `kanban/api/v1/auth_mfa.py` (`L1-L914`, full file)
  - `kanban/api/v1/auth_webauthn.py` (`L1-L1139`, full file)
  - `kanban/auth/setup.py` (`L1-L441`, full file)
  - `kanban/security/keys.py` (`L1-L65`, `L190-L390`, `L470-L566`)
  - `kanban/auth/mfa/webauthn.py` (`L880-L946`)
  - `kanban/auth/mfa/policy.py` (`L430-L490`)
  - `kanban/api/v1/issues.py` (`L1-L281`, full file)
  - `kanban/services/issues.py` (`L160-L260`)
- Test files and fixtures verified directly:
  - `kanban/tests/workflows/test_if_match_strong_etag.py` (`L1-L165`, full file)
  - `kanban/tests/api/test_auth_mfa_fail_closed.py` (`L1-L480`, full file)
  - `kanban/tests/api/conftest.py` (`L1-L231`, full file)
  - `kanban/tests/security/helpers.py` (`L1-L250`)
  - `kanban/tests/workflows/test_transition_engine.py` (`L1220-L1290`)
  - `kanban/tests/api/test_sec_auth_008.py` (`L350-L420`)
  - `kanban/tests/api/test_sec_auth_009.py` (`L300-L340`)
  - `kanban/tests/api/test_sec_auth_020.py` (`L525-L575`)
  - `kanban/tests/auth/test_setup.py` (`L1-L120`)

**QA Cross-Validation (Challenging `api-specialist-review.md` & `message-to-reality-checker.md`):**
- **Confirmed:**
  - Zero hardcoded key fallbacks (`b"k" * 32`, `b"p" * 32`, `b"s" * 32`, `b"\x00" * 32`) remain anywhere in `auth_mfa.py` (all 914 lines read) or `auth_webauthn.py` (all 1139 lines read).
  - Non-bypass `kanban_app` `FORCE RLS` execution is genuine, not a superuser mock: `kanban/tests/api/conftest.py:97-104` builds `app_engine` with `user="kanban_app"` and wraps it in `RLSSessionFactory(app_engine)`. `make_project("GRPMFA", created_by=user)` in `conftest.py:146-176` does NOT insert direct `PROJECT_ADMIN` into `role_bindings` when `roles` is omitted (`helpers.py:126-160`). `_assert_non_bypass_kanban_app_rls` (`test_auth_mfa_fail_closed.py:270-321`) explicitly verifies `current_user == "kanban_app"`, `rolsuper is False`, `rolbypassrls is False`, `relforcerowsecurity is True` on `public.role_bindings`, and transitive membership in `app_effective_principal_set()`.
  - `docs/qa/KAN-914/build-check.txt` echoes all 5 required static/security checks with `EXIT=0`, including `secret_scan_gate.py --full-history` (`0 un-allowlisted secrets detected`).
  - `kanban/auth/mfa/policy.py:454-466` still lacks `OR principal_id = ANY(app_effective_principal_set())` and is untouched, matching the disclosed out-of-scope deferral to `KAN-918`.
  - Modified-code coverage is genuinely 100% stmt+branch when cross-checking every modified line against the `Missing` column in `unit-test-results.txt` (file-level totals transparently disclosed: `auth_mfa.py` 96%, `auth_webauthn.py` 96%, `setup.py` 97%, `engine.py` 65%, combined 4-file total 86%).
- **Challenged (Minor Reviewer Note Correction):**
  - `api-specialist-review.md` Minor Note `I-1` incorrectly claims `kanban/security/keys.py:508` behaves differently from `auth_mfa.py:128` for `KANBAN_KEYRING_FILE=""` because `keys.py:508` checks `is not None`. Direct inspection of `kanban/security/keys.py:507-508` shows `env_file_target = os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH")` runs first, so `"" or None` evaluates to `None` before the `is not None` check. Both `keys.py:507-508` and `auth_mfa.py:126-128` behave identically on `""`. No production defect exists.
  - `message-to-reality-checker.md` and `api-specialist-review.md` reference pre-merge commit `4da7f121` / base `745172bf` (and `build-check.txt` shows worktree path `swarm-b-914-r2-a9f54a59`) rather than the final merged `main` commit `c9173c2b78b8b46dbf457a8e5ab38c1e477f33b5`. Not a code defect, recorded as a minor provenance hygiene item.

---

## Complete System Evidence

**Visual Documentation:**
- `N/A - Non-UI Security & Auth API Hardening Ticket` (`docs/qa/KAN-914/ui-specialist-review.md`).
- Diff inspection (`docs/qa/KAN-914/git-diff.patch`) confirms zero `.tsx`, `.ts`, `.css`, `.html`, or frontend asset changes. Screenshots are not applicable.

**What System Actually Delivers:**
1. **Strict Strong ETag Enforcement (`kanban/workflows/engine.py:386-407`):**
   - Replaced `W/` prefix stripping with hard rejection for `raw_etag.startswith(("W/", "w/"))`, returning `ProblemException(code="PRECONDITION_FAILED", status=412, title="Precondition Failed", detail="Weak ETags are not permitted in If-Match headers", current_etag=current_etag)`.
   - Added `not client_hex` check (`L397`) so empty headers (`""`, `'""'`), whitespace-only quoted strings (`'"   "'`), wildcard `"*"`, and comma-separated mixed headers (`'"{etag}", W/"{etag}"'`) all fail closed with `412 PRECONDITION_FAILED` even when `description_sha256` is null/empty.
   - Strong composite ETag, case-insensitive strong `description_sha256` ETag, and omitted `If-Match` continue to return `200`.
   - Checked sibling `GET /issues/{issue_key}` (`kanban/api/v1/issues.py:179-189`): `If-None-Match` still allows `W/` per RFC 9110 Section 13.1.2 (correct, read precondition).
2. **Fail-Closed Key Custody (`kanban/api/v1/auth_mfa.py:75-188`, `kanban/api/v1/auth_webauthn.py:24-30,177-179`):**
   - `_get_kek_provider` (`auth_mfa.py:75-105`) re-raises `KeyMaterialError` and wraps `(OSError, ValueError, KeyError)` into `KeyMaterialError("Platform KEK material is not configured")`. No `b"k" * 32` fallback.
   - `_decode_env_key_b64` (`auth_mfa.py:108-123`) normalizes padding, picks strict `altchars` (`b"-_"` or `b"+/"`), decodes with `validate=True`, and rejects secrets `< 16` bytes with `KeyMaterialError`.
   - `_explicit_keyring_configured` (`auth_mfa.py:126-128`) checks `KANBAN_KEYRING_FILE` / `KB_KEYRING_PATH`, matching `kanban/security/keys.py:507`.
   - `_get_auth_pepper` (`auth_mfa.py:131-155`) and `_get_session_hmac_key` (`auth_mfa.py:158-188`) immediately re-raise `KeyMaterialError` when `_explicit_keyring_configured()` is `True`, preventing silent env fallback on corrupt/permissive keyring files while preserving standalone PID-1 `PermissionError` handling inside `kanban/security/keys.py:512-522`. When no keyring file is configured, env fallback validates via `_decode_env_key_b64` and otherwise raises `KeyMaterialError`. No `b"p" * 32` or `b"s" * 32` fallback.
   - `auth_webauthn._get_session_hmac_key` (`auth_webauthn.py:177-179`) delegates directly to `auth_mfa._get_session_hmac_key`, eliminating `b"\x00" * 32`.
3. **Group-Admin `LAST_FACTOR` Alignment (`kanban/api/v1/auth_mfa.py:191-207,699`, `kanban/api/v1/auth_webauthn.py:1129`):**
   - Shared helper `_has_admin_role_binding` (`auth_mfa.py:191-207`) returns `True` if `principal.is_server_admin` is truthy or if `role_bindings` has `('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN')` matching `(principal_id = :p_id OR principal_id = ANY(app_effective_principal_set()))`.
   - Called by both `delete_totp` (`auth_mfa.py:699`, before `kb_auth.mfa_status(:p_id)` check at `L702-L716`) and `delete_credential` (`auth_webauthn.py:1129`, passed into `WebauthnService.delete_credential` at `kanban/auth/mfa/webauthn.py:891-922`).
   - Verified `auth_webauthn._is_admin_principal` already includes `OR principal_id = ANY(app_effective_principal_set())` plus `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`.
4. **Anchored Setup Token Regex (`kanban/auth/setup.py:42,152`):**
   - `SETUP_TOKEN_REGEX` changed from `^...$` to `r"\Akb_setup_[A-Za-z0-9_-]{43}\Z"` (`L42`), used by `SetupBootstrapService.claim_initial_admin` (`SETUP_TOKEN_REGEX.match(token)`).
   - `generate_setup_token` docstring (`L152`) aligned to raw `r"""Generate a single-use 256-bit setup claim token matching \Akb_setup_[A-Za-z0-9_-]{43}\Z."""`.

---

## Integration Testing Results

**End-to-End API & RLS Journeys:** **PASS** (backed by `docs/qa/KAN-914/unit-test-results.txt`, `125 passed in 124.28s (0:02:04)`, `-W error`, `EXIT=0`)
- **Journey 1 - Transition `If-Match` over HTTP (`test_if_match_strong_etag.py` + `test_transition_engine.py:1254-1270`):**
  - Weak `W/"{etag}"`, `w/"{etag}"`, padded weak headers, bare `W/`/`w/` on both composite and `description_sha256` ETags return `412 PRECONDITION_FAILED` with `"Weak ETags"` detail and `current_etag`.
  - Empty `""`, `'""'`, `'"   "'`, wildcard `"*"`, and mixed `'"{etag}", W/"{etag}"'` return `412 PRECONDITION_FAILED` even with null/empty `description_markdown`.
  - Mismatched strong ETag returns `412`; matching strong composite, uppercase `description_sha256`, and omitted `If-Match` return `200`.
- **Journey 2 - Key Custody Fail-Closed (`test_auth_mfa_fail_closed.py:61-250` + `test_sec_auth_008/009/020.py`):**
  - Unconfigured `_get_kek_provider`, `_get_auth_pepper`, `auth_mfa._get_session_hmac_key`, and `auth_webauthn._get_session_hmac_key` raise `KeyMaterialError`.
  - Non-`KeyMaterialError` (`OSError`) load failures wrap or fail closed when env vars are absent.
  - Malformed base64url and `< 16`-byte env vars raise `KeyMaterialError`; valid env/keyring/`app.state` precedence works.
  - Explicit corrupt JSON (`0o600`) and permissive (`0o644`) keyring files under both `KANBAN_KEYRING_FILE` and `KB_KEYRING_PATH` re-raise `KeyMaterialError` even with env vars populated.
- **Journey 3 - Group-Granted Admin `LAST_FACTOR` under Non-Bypass `kanban_app` `FORCE RLS` (`test_auth_mfa_fail_closed.py:270-480`):**
  - Both direct-group `WORKSPACE_ADMIN` (downgraded to `WORKSPACE_MEMBER`) and nested-group `PROJECT_ADMIN` (`user -> child_group -> parent_group`, downgraded to `MEMBER`) verified over HTTP:
    1. Sole TOTP delete -> `409 LAST_FACTOR`
    2. Add WebAuthn credential -> TOTP delete -> `200 {"revoked": true}`
    3. Sole remaining WebAuthn delete -> `409 LAST_FACTOR`
    4. Downgrade group role -> WebAuthn delete -> `200 {"deleted": true}`
- **Journey 4 - Setup Token Anchoring (`test_auth_mfa_fail_closed.py:253-267` + `test_setup.py`):**
  - Valid generated token matches; trailing `\n`, `\r\n`, leading `\n`, truncated with `\n`, length 42, length 44, and wrong prefix all return `None`.

**Cross-Device Consistency:** `N/A` (backend API/auth hardening ticket; zero UI changes).

**Performance Validation:** Test suite runtime `124.28s` for 125 integration/unit tests against PostgreSQL (`EXIT=0`, zero warnings under `-W error`). No runtime regression introduced (one shared SQL predicate replaces duplicated identical queries; ETag check remains O(1) string operations).

**Static & Supply-Chain Checks (`docs/qa/KAN-914/build-check.txt`):** **PASS**
- `ruff check` (10 files): `All checks passed!`, `EXIT=0`.
- `mypy` (10 files): `Success: no issues found in 10 source files`, `EXIT=0`.
- `lint-imports`: `Contracts: 2 kept, 0 broken.`, `EXIT=0`.
- `python3 scripts/check_no_dashes.py --all`: `EXIT=0` (skips 6.5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`).
- `python3 scripts/ci/secret_scan_gate.py --full-history`: `SECRET GATE PASSED (full git history): 0 un-allowlisted secrets detected.`, `EXIT=0`.

**Coverage Breakdown (`docs/qa/KAN-914/unit-test-results.txt`):**
- `kanban/api/v1/auth_mfa.py`: `377 stmts, 9 miss, 122 branches, 7 brpart` -> `96%` (Missing: `293->295, 333, 451-452, 512->514, 619-620, 650, 653-656, 800->802`; 0 modified lines missed)
- `kanban/api/v1/auth_webauthn.py`: `395 stmts, 14 miss, 112 branches, 8 brpart` -> `96%` (Missing: `160-167, 245->247, 263, 270, 272, 366, 532-533, 653->660, 669->671, 933->935`; 0 modified lines missed)
- `kanban/auth/setup.py`: `212 stmts, 6 miss, 54 branches, 3 brpart` -> `97%` (Missing: `87-88, 98-99, 102-103`; 0 modified lines missed)
- `kanban/workflows/engine.py`: `496 stmts, 159 miss, 136 branches, 22 brpart` -> `65%` (Missing near change: `351, 434`; bulk `1221-1687` unexercised by this targeted subset; 0 modified lines missed)
- **Modified code (stmt+branch across all 4 files):** **`100%`** (meets `>=95%` DoD requirement).
- **Combined 4-file total:** `1480 stmts, 188 miss, 424 branches, 40 brpart` -> **`86%`**.

**Specification Compliance:** **PASS**

| DoD Clause | Status | Primary Source Proof |
| :--- | :--- | :--- |
| Reject weak `W/` and `w/` `If-Match` with `412 PRECONDITION_FAILED` on `execute_transition` | PASS | `kanban/workflows/engine.py:386-407`; `kanban/tests/workflows/test_if_match_strong_etag.py:23-165` |
| Remove hardcoded fallback key literals and fail closed (`KeyMaterialError`) in `auth_mfa.py` and `auth_webauthn.py` | PASS | `kanban/api/v1/auth_mfa.py:75-188`; `kanban/api/v1/auth_webauthn.py:24-30,177-179`; `kanban/tests/api/test_auth_mfa_fail_closed.py:61-250` |
| Align `role_bindings` admin check in `delete_totp` and `delete_credential` with `OR principal_id = ANY(app_effective_principal_set())` | PASS | `kanban/api/v1/auth_mfa.py:191-207,699`; `kanban/api/v1/auth_webauthn.py:1129`; `kanban/tests/api/test_auth_mfa_fail_closed.py:270-480` |
| Anchor `SETUP_TOKEN_REGEX` with `\A...\Z` so trailing newlines never match | PASS | `kanban/auth/setup.py:42,152`; `kanban/tests/api/test_auth_mfa_fail_closed.py:253-267` |
| Required unit tests (`0` failures, `>=95%` modified stmt+branch coverage) + updated legacy tests | PASS | `docs/qa/KAN-914/unit-test-results.txt` (125 passed, 0 failed, 100% modified lines/branches); `test_transition_engine.py:1254-1270`, `test_sec_auth_008.py:401-406`, `test_sec_auth_009.py:317-322`, `test_sec_auth_020.py:538-555` |
| Static & secret-scan checks (`ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, `secret_scan_gate.py`) | PASS | `docs/qa/KAN-914/build-check.txt` (all 5 echoed, `EXIT=0`) |
| Mandatory proof packet (7 files) | PASS | All 7 files present and read directly under `docs/qa/KAN-914/` |

**Adversarial Checks Performed:**
- Checked `auth_mfa.py` (all 914 lines) and `auth_webauthn.py` (all 1139 lines) for any lingering fallback key literals (`b"k"`, `b"p"`, `b"s"`, `b"\x00"`): **none found**.
- Checked `auth_mfa.py:140-145,170-175` against `kanban/security/keys.py:194,274,288,325,507-522`: keyring `OSError`/parse/perm errors wrap to `KeyMaterialError` and are re-raised when `_explicit_keyring_configured()` is `True`; standalone PID-1 `PermissionError` fallback remains intact inside `keys.py:512-522`.
- Checked `conftest.py:97-104,146-176` and `helpers.py:126-160` to confirm `test_group_granted_admin_enforces_last_factor_on_totp_and_webauthn_delete` cannot pass via accidental direct `PROJECT_ADMIN` or superuser RLS bypass. Confirmed neither occurs.
- Checked `kanban/workflows/engine.py:386-407` with null/empty `description_sha256`, empty `'""'`, `'"   "'`, `""`, wildcard `"*"`, and mixed `'"{etag}", W/"{etag}"'`: all fail closed with `412`.
- Checked `kanban/api/v1/issues.py:179-189`: `GET` `If-None-Match` correctly keeps weak comparison (RFC 9110 Section 13.1.2).
- Checked `kanban/auth/mfa/policy.py:454-466`: sibling `require_admin_aal2` still lacks group-principal check; confirmed out of scope and tracked in `KAN-918`.

---

## Comprehensive Issue Assessment

**Issues from Prior QA (`KAN-914-rc-r1.md`) Still Present:** None. Every Round 1 blocking and actionable item is resolved directly in code and tests.

**Critical Issues:** None.

**Medium Issues:** None.

**Low / Informational Notes (Non-Blocking):**
1. **Proof provenance SHA mismatch (`docs/qa/KAN-914/api-specialist-review.md`, `message-to-reality-checker.md`, `build-check.txt`):** QA docs record pre-merge commit `4da7f121` / base `745172bf` and worktree path `swarm-b-914-r2-a9f54a59` instead of merged `main` commit `c9173c2b78b8b46dbf457a8e5ab38c1e477f33b5`.
2. **Minor factual error in `api-specialist-review.md` Note `I-1`:** `keys.py:507-508` applies `or` before `is not None`, so `KANBAN_KEYRING_FILE=""` behaves identically to `bool(...)` in `auth_mfa.py:128` (no production bug).
3. **Manifest scope (`docs/qa/KAN-914/changed-files-manifest.txt`):** Lists 12 entries (6 QA files + 4 primary sources + 2 new tests) and omits the 4 existing test files updated in Round 1 (`test_transition_engine.py`, `test_sec_auth_008.py`, `test_sec_auth_009.py`, `test_sec_auth_020.py`), though all 4 appear in `git-diff.patch`, `build-check.txt`, and `message-to-reality-checker.md`.
4. **Defensive hardening opportunities (optional follow-ups):**
   - `auth_mfa.py:108-123` (`_decode_env_key_b64`) accepts `>= 16` bytes (`MIN_ROOT_KEY_BYTES`), whereas `KeyMaterial.__post_init__` (`keys.py:45-53`) requires `32` bytes.
   - `auth_mfa.py:144-145,174-175` could also check `if _explicit_keyring_configured(): raise` on `(OSError, ValueError, KeyError)` for defense in depth.
   - `auth_mfa.py:191-207` (`_has_admin_role_binding`) omits `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` (relies on `principal.is_server_admin`).
   - `test_explicit_corrupt_keyring_reraises_instead_of_env_fallback` (`test_auth_mfa_fail_closed.py:223-250`) does not explicitly cover `_get_kek_provider`, though `auth_mfa.py:94-95` unconditionally re-raises `KeyMaterialError` with no env fallback.
   - `kanban/workflows/engine.py:396` leaves whitespace inside `'"   "'` unstripped (`client_hex = "   "`), still returning `412` (`detail` says mismatch rather than empty header).
   - `kanban/workflows/engine.py` file-level coverage is `65%` in this targeted subset (lines `1221-1687` unexercised); modified lines are `100%`.
   - `kanban/auth/mfa/policy.py:454-466` remains tracked separately in `KAN-918`.

---

## Realistic Quality Certification

- **Overall Quality Rating:** **`A-`**
- **Design Implementation Level:** Good (minimal, cohesive, fail-closed security hardening aligned with repository contracts)
- **System Completeness:** `100%` of `KAN-914` specification implemented and verified (sibling `policy.py` gap tracked in `KAN-918`)
- **Production Readiness:** **`READY`**

---

## Deployment Readiness Assessment

**Status:** **`READY`** (Grade **`A-`**)

No blocking fixes are required before keeping `KAN-914` closed at `Done`.

**Optional Non-Blocking Follow-Ups:**
1. Record merged `main` commit SHA `c9173c2b78b8b46dbf457a8e5ab38c1e477f33b5` on the ticket closure note if strict post-merge audit traceability is desired.
2. Complete `KAN-918` to align `kanban/auth/mfa/policy.py:454-466` with `OR principal_id = ANY(app_effective_principal_set())`.
3. Consider `auth_mfa.py` / `engine.py` minor hygiene items listed in Low / Informational Notes during adjacent refactors.

**Revision Cycle Required:** **NO**

---

## Success Metrics for Next Iteration

- Maintain `100%` modified-line coverage with full file-level `>=95%` coverage in CI runs across `kanban/workflows/engine.py`.
- Keep proof packet commit SHA notes synced with merged `main` SHAs after final squash/merge.
- Verify `KAN-918` with equivalent `kanban_app` `FORCE RLS` direct- and nested-group HTTP tests.

---

## Cited Files

- `/home/adamoutler/kanban/docs/qa/KAN-914/changed-files-manifest.txt`
- `/home/adamoutler/kanban/docs/qa/KAN-914/git-diff.patch`
- `/home/adamoutler/kanban/docs/qa/KAN-914/unit-test-results.txt`
- `/home/adamoutler/kanban/docs/qa/KAN-914/build-check.txt`
- `/home/adamoutler/kanban/docs/qa/KAN-914/api-specialist-review.md`
- `/home/adamoutler/kanban/docs/qa/KAN-914/ui-specialist-review.md`
- `/home/adamoutler/kanban/docs/qa/KAN-914/message-to-reality-checker.md`
- `/home/adamoutler/kanban/kanban/workflows/engine.py` (`L340-L500`)
- `/home/adamoutler/kanban/kanban/api/v1/auth_mfa.py` (`L1-L914`)
- `/home/adamoutler/kanban/kanban/api/v1/auth_webauthn.py` (`L1-L1139`)
- `/home/adamoutler/kanban/kanban/auth/setup.py` (`L1-L441`)
- `/home/adamoutler/kanban/kanban/security/keys.py` (`L1-L65`, `L190-L390`, `L470-L566`)
- `/home/adamoutler/kanban/kanban/auth/mfa/webauthn.py` (`L880-L946`)
- `/home/adamoutler/kanban/kanban/auth/mfa/policy.py` (`L430-L490`)
- `/home/adamoutler/kanban/kanban/api/v1/issues.py` (`L1-L281`)
- `/home/adamoutler/kanban/kanban/services/issues.py` (`L160-L260`)
- `/home/adamoutler/kanban/kanban/tests/workflows/test_if_match_strong_etag.py` (`L1-L165`)
- `/home/adamoutler/kanban/kanban/tests/api/test_auth_mfa_fail_closed.py` (`L1-L480`)
- `/home/adamoutler/kanban/kanban/tests/api/conftest.py` (`L1-L231`)
- `/home/adamoutler/kanban/kanban/tests/security/helpers.py` (`L1-L250`)
- `/home/adamoutler/kanban/kanban/tests/workflows/test_transition_engine.py` (`L1220-L1290`)
- `/home/adamoutler/kanban/kanban/tests/api/test_sec_auth_008.py` (`L350-L420`)
- `/home/adamoutler/kanban/kanban/tests/api/test_sec_auth_009.py` (`L300-L340`)
- `/home/adamoutler/kanban/kanban/tests/api/test_sec_auth_020.py` (`L525-L575`)
- `/home/adamoutler/kanban/kanban/tests/auth/test_setup.py` (`L1-L120`)

---
**Integration Agent:** RealityIntegration (TestingRealityChecker Clean-Room Audit)
**Evidence Location:** `docs/qa/KAN-914/`
**Re-assessment Required:** No (approved at Grade `A-`, Verdict `READY`; proceed to `KAN-918` separately)
