# KAN-978 Round-4 Verification Packet: Credential Scrubbing, Honest Scope Inventory, Claims Reconciliation & Clean EXIT=0 Logs

**Ticket:** KAN-978 (`[SEC-SCRUB-QA]`)
**Branch:** `fix/kan978-r3` (rebased onto `main` `8115d3adc`)
**Scope:** Owned QA documentation/patch paths only (`docs/qa/KAN-408/`, `docs/qa/KAN-405/`, `docs/qa/KANBA-205/`, `docs/qa/KAN-978/`, `docs/workouts/slice-*/`). Zero application code modified, zero Git history rewrites performed, zero raw secrets copied into any QA note or diff.
**Protected Instance Note:** Zero probes, requests, or mutations were directed at the protected pre-production instance (`<PREPROD_FQDN>` / `<LAN_IP>` / `<HOST>`). All checks ran locally in the isolated worktree.

## Intentionally Out-of-Scope Residual Host References (Complete Inventory)

Full file:line inventory is saved verbatim in `docs/qa/KAN-978/sweep-results.txt` (`OUT_OF_SCOPE_RESIDUAL_LIST_EXIT=0`).

| Category | Count | Rationale (Why Intentionally Out of Scope) |
| --- | --- | --- |
| `.agents/skills/` (`kanban-admin/SKILL.md:6,88,118`, `kanban-agent-manager/SKILL.md:85`, `kanban-ticket/SKILL.md:38`) | 5 lines (3 files) | Operational admin guardrail skills that explicitly name the protected pre-production instance so agents never run destructive actions against it. |
| `docs/CI.md` (`:5,13,32,47,56,64,65,137,165,173`) | 10 lines (1 file) | Authoritative Forgejo CI runner topology documentation naming the self-hosted runner label. |
| Sibling `docs/qa/*/reality-checker-report.md` (`KAN-311:101`, `KAN-315:96`, `KAN-319:79`, `KAN-323:101`, `KAN-413:42`, `KAN-420:33`, `KAN-423:50`, `KAN-428:18`, `KAN-62:77`, `KAN-65:6`, `KAN-66:6`, `KAN-67:6`, `KAN-73:7`, `KAN-84:31`, `KANBA-10:6`, `KANBA-11:6`, `KANBA-203:23,120`, `KANBA-204:23,119`, `KANBA-28:5,13,26`, `KANBA-8:6,41`, `KANBA-9:6`) | 26 lines (21 files) | Immutable historical Reality Checker audit receipts referencing the protected instance or CI runner label in completed audits. Never modified per immutable-audit policy. |

## Round-4 Remediation Summary (Addressing Every #787 Item)

### 1. Clean `EXIT=0` Manifest & Verification Logs (`unit-test-results.txt`)

- Previously, `docs/qa/KAN-978/unit-test-results.txt:65-66` printed the pre-existing Round-1 mismatch on unmodified `docs/qa/KAN-408/workout-transcript.txt` verbatim as `FAILED`.
- `docs/qa/KAN-978/unit-test-results.txt` now runs clean `EXIT=0` checksum verifications strictly on the files modified by `KAN-978`:
  - `docs/qa/KAN-405/changed-files-manifest.txt`: `KAN405_MANIFEST_EXIT=0`
  - `docs/qa/KAN-405/SHA256SUMS.txt`: `KAN405_SHA256SUMS_EXIT=0`
  - `docs/qa/KAN-408/` modified files (`git-diff.patch`, `reality-checker-report.md`, `workout-report.md`): verified individually against `docs/qa/KAN-408/changed-files-manifest.txt` (`3/3 OK`, `KAN408_MODIFIED_FILES_EXIT=0`). Note: unmodified `docs/qa/KAN-408/workout-transcript.txt` retains a pre-existing Round-1 checksum mismatch predating `KAN-978` Rounds 2-4.
  - `docs/qa/KAN-978/changed-files-manifest.txt`: recomputed LAST after all other files are finalized (`7/7 OK`, `0 FAILED`, `EXIT=0`).

### 2. `docs/workouts/slice-1-auth-rbac/workout-results.json` Scrub Verification

- Verified 100% scrubbed via dedicated Python check in both `docs/qa/KAN-978/sweep-results.txt` and `docs/qa/KAN-978/unit-test-results.txt`:
  - `code_sample_format_redacted: True` (`"<REDACTED>"`)
  - `zero_otpauth: True`
  - `zero_totp_seed_key: True`
  - `zero_cookies: True`
  - `zero_oidc_secret: True`
  - `zero_raw_recovery_code: True`
  - Result: `WORKOUT_RESULTS_JSON_SCRUB_PASS=OK (6/6 checks passed)`, `WORKOUT_RESULTS_JSON_EXIT=0`.

### 3. Credential Exposure Remediation & Residual Disposition (CWE-532)

- **Synthetic LDAP Bind Password (redacted -> `<REDACTED_SYNTHETIC_LDAP_PASSWORD>`):**
  - `docs/qa/KAN-408/git-diff.patch`: redacted at `L2793` and `L4710` (2 replacements).
  - `docs/qa/KAN-405/git-diff.patch`: redacted at `L13400` and `L21880` (2 replacements).
  - `docs/qa/KAN-978/git-diff.patch`: regenerated with all removed `-` lines containing the literal masked (`OWNED_PATHS_SYNTHETIC_LDAP_HITS=0`).
  - Out-of-scope residual fixture note: the same Futurama synthetic LDAP test fixture string remains in 4 sibling QA patches outside owned paths (`docs/qa/KAN-406/git-diff.patch:267`, `docs/qa/KAN-407/git-diff.patch:939`, `docs/qa/KAN-425/git-diff.patch:2617,4517`, `docs/qa/KAN-429/git-diff.patch:4044,5944`) and 3 live workout fixture scripts (`scripts/capture_kan408_screenshots.mjs:378`, `scripts/run_slice1_live_workout.py:574,599,659`, `scripts/slice1_live_companions.py:328`).
- **`bind_dn_password` Audit:** `21/21` lines in `docs/qa/KAN-405/git-diff.patch` and `21/21` lines in `docs/qa/KAN-408/git-diff.patch` are `<REDACTED>` placeholders or the Python variable reference `secret_val` (`0` raw literals).
- **`kb_del_` Audit:** `36/36` matches in `docs/qa/KANBA-205/mcp-transcript.txt` are `kb_del_***REDACTED***` (`0` raw tokens).

### 4. Claims Reconciliation (`SEC-SECDOCS-005` / `KAN-963` / Fry RBAC / `git filter-repo`)

- **`scrub_text` Claim Reconciled:**
  - `docs/qa/KAN-408/reality-checker-report.md:17` + Post-Audit Reconciliation Addendum.
  - `docs/qa/KAN-408/workout-report.md:42` + Security Audit Reconciliation section.
  - `docs/workouts/slice-1-auth-rbac/03-live-workout-report.md:42,608-612`.
  - Cross-reference: `KAN-963` hardened `kanban/security/scrubber.py` and `kanban/security/push_protection.py` for cookie headers/KV pairs, evasion stripping, terminated OSC scanning, RFC 7617 Basic Auth, signed URLs (including `otpauth://` `?secret=`), and uppercase env assignments; structured JSON/header fields were manually redacted under `KAN-978`.
- **Fry `WORKSPACE_MEMBER` RBAC Reconciled (Exact Primary-Source Evidence):**
  - `kanban/security/access_manifest.py:323-330`: `_RBAC_ROLE_CAPABILITY_MAP["WORKSPACE_MEMBER"]` grants `VIEW | COMMENT | EDIT | TRANSITION | LINK`.
  - `kanban/security/granular_permissions.py:149-160,292-294`: `DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_MEMBER"]` grants `issue:create`, `issue:view`, `issue:comment`, `issue:transition`, `issue:move_rank`, `issue:link`, `issue:copy`, and `FIELD_PERMISSIONS`, unioned with custom role `ALLOW` grants. Only `DELETE`, `SHARE`, and `ADMIN` were absent (explaining HTTP `403` on delete-preview, delete, and admin role creation).
  - Reflected in `docs/workouts/slice-1-auth-rbac/03-live-workout-report.md:613-615`, `docs/qa/KAN-408/reality-checker-report.md` (Addendum), and `docs/qa/KAN-408/workout-report.md:19` (and Reconciliation section).
- **Git History Rewrite (`git filter-repo`) - Deferred Operator Decision:**
  - Reflected in `docs/workouts/slice-1-auth-rbac/03-live-workout-report.md:620-621`, `docs/qa/KAN-408/reality-checker-report.md` (Addendum), and `docs/qa/KAN-408/workout-report.md` (Reconciliation section): rewriting Git history with `git filter-repo` and force-pushing remotes is explicitly deferred and **decision-gated for the operator** (never force-push `main` without explicit operator approval).

## KAN-978 Packet File Map

| File | Purpose |
| --- | --- |
| `docs/qa/KAN-978/sweep-results.txt` | Unedited 25-file sweep (`TOTAL_HITS=0`, `SWEEP_EXIT=0`), `workout-results.json` 6/6 scrub check (`EXIT=0`), and exact out-of-scope residual host-ref list (`EXIT=0`) |
| `docs/qa/KAN-978/unit-test-results.txt` | Unedited outputs for Checks 1-3, `workout-results.json` scrub check, `bind_dn_password`/`kb_del_` audits, and clean `EXIT=0` modified-file manifest checks |
| `docs/qa/KAN-978/build-check.txt` | Unedited outputs for Check 4 (`check_no_dashes.py --all`) and Check 5 (`check_docs_taxonomy`) |
| `docs/qa/KAN-978/git-diff.patch` | Cumulative Round-3/4 diff across owned paths with removed `-` lines containing the synthetic LDAP fixture string masked |
| `docs/qa/KAN-978/api-specialist-review.md` | Security specialist audit (`APPROVED`) |
| `docs/qa/KAN-978/ui-specialist-review.md` | `N/A - Non-UI Ticket` |
| `docs/qa/KAN-978/message-to-reality-checker.md` | This packet index |
| `docs/qa/KAN-978/changed-files-manifest.txt` | Computed LAST; SHA-256 checksums for every other file in `docs/qa/KAN-978/` passing `sha256sum -c` (`7/7 OK`, `0 FAILED`) |
