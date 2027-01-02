# KAN-978 Round-2 Verification Packet: Scrub TOTP Seed, Session/Auth Credentials, and Internal Host Residue

**Ticket:** KAN-978 (`[SEC-SCRUB-QA]`)
**Branch:** `fix/kan978-r2` (branched from `3d2dfb6f0`)
**Scope:** Documentation and historical QA patch/report scrubbing across 9 target files (plus hash-line refreshes in 6 sibling `changed-files-manifest.txt` files) and refreshed `docs/qa/KAN-978/` verification packet. Zero application code modified, zero Git history rewrites performed, zero raw secrets copied into any QA note or diff.
**Protected Instance Note:** Zero probes, requests, or mutations were directed at the protected pre-production instance (`<KANBAN_DOMAIN>` / `<TEST_HOST>` / `<INTERNAL_RUNNER>`). All checks ran locally in the isolated worktree.

## Round-2 Remediation Summary (Reality Checker #c2 Bounce Findings)

1. **TOTP Base32 Seeds & `otpauth://` Provisioning URIs Scrubbed:**
   - Removed the flagged live Base32 TOTP seed (`PHPKTJEG...`, never reproduced here) and its `otpauth://` provisioning URI, plus a second Base32 TOTP seed (`RYSE5OJ7...`, never reproduced here) discovered in the same patch hunks.
   - Also scrubbed accompanying unredacted HTTP wire-exchange credentials (`Set-Cookie` session/csrf/oidc values, `X-Csrf-Token` headers, JSON `csrf_token`, `password`, escaped and unescaped `bind_dn_password`, OIDC `secret` / `client_secret`, `recovery_codes` arrays, and `kb_del_*` destructive confirmation tokens).
   - Files scrubbed:
     - `docs/qa/KAN-408/workout-report.md` (TOTP/otpauth at `L130`; cookies, CSRF, passwords, escaped `bind_dn_password`, OIDC `secret`, recovery codes throughout)
     - `docs/qa/KAN-408/git-diff.patch` (TOTP/otpauth at `L136`, `L873`; cookies, CSRF, passwords, `bind_dn_password`, `client_secret`/OIDC `secret`, recovery codes throughout)
     - `docs/qa/KAN-405/git-diff.patch` (TOTP/otpauth at `L2671`, `L3601`; cookies, CSRF, passwords, `bind_dn_password`, `client_secret`/OIDC `secret`, recovery codes, `kb_del_*` throughout)
     - `docs/qa/KAN-425/git-diff.patch` (TOTP/otpauth at `L317`, `L1052`, `L5454`, `L6145`; cookies, CSRF, passwords, `bind_dn_password`, `client_secret`/OIDC `secret`, recovery codes, `kb_del_*` throughout)
     - `docs/qa/KAN-429/git-diff.patch` (TOTP/otpauth at `L1744`, `L2479`, `L6881`, `L7572`; cookies, CSRF, passwords, `bind_dn_password`, `client_secret`/OIDC `secret`, recovery codes throughout)
     - `docs/qa/KAN-428/workout-report.md` (`kb_del_*` token at `L236`)
     - `docs/qa/KAN-428/git-diff.patch` (`kb_del_*` token at `L242`)
   - Note: `bind_dn_password` occurrences at `KAN-408/git-diff.patch:1300`, `KAN-405/git-diff.patch:6182`, `KAN-425/git-diff.patch:1479`, and `KAN-429/git-diff.patch:2906` are Python variable references (`json.dumps({"bind_dn_password": secret_val})`), not secret literals.
   - Global sweep across all of `docs/qa/` and `docs/workouts/` confirms `GLOBAL_TOTP_SEED_HITS=0` and `TARGET_CRED_HITS=0`.

2. **Internal Host Residue Neutralized:**
   - `docs/qa/KAN-21/live-fullstack-proof.txt` (`L45`, `L258`, `L259`): replaced private LAN IP literals with `<TEST_HOST>`.
   - `docs/qa/KAN-311/git-diff.patch` (`L33985`, `L64337`): replaced protected FQDN with `<KANBAN_DOMAIN>` and private LAN IP with `<TEST_HOST>`.
   - Audited all `docs/qa/*/workout-transcript.txt` and `docs/workouts/slice-*/workout-results.json` for private LAN IP, internal runner hostname, and protected FQDN literals: `TARGET_HOST_HITS=0`.

3. **Slice-1 Live Workout Report Line 42 Verified:**
   - `docs/workouts/slice-1-auth-rbac/03-live-workout-report.md:42` contains only prose documenting `kanban.security.scrubber.scrub_text` capabilities (mentioning the literal prefix `otpauth://` `?secret=` as documentation of a parameter name). Zero unredacted sensitive data is present.

4. **Sibling QA Manifest Hash Lines Refreshed:**
   - Updated strictly the modified file SHA-256 line(s) in:
     - `docs/qa/KAN-311/changed-files-manifest.txt` (1 line)
     - `docs/qa/KAN-405/changed-files-manifest.txt` (1 line)
     - `docs/qa/KAN-408/changed-files-manifest.txt` (2 lines)
     - `docs/qa/KAN-425/changed-files-manifest.txt` (1 line)
     - `docs/qa/KAN-428/changed-files-manifest.txt` (2 lines)
     - `docs/qa/KAN-429/changed-files-manifest.txt` (1 line)
   - `docs/qa/KAN-21/changed-files-manifest.txt` is a plain path list (no SHA-256 column), so it was left untouched.
   - Note: `docs/qa/KAN-408/changed-files-manifest.txt` reports `./workout-transcript.txt: FAILED` due to a pre-existing mismatch from Round 1 (our Round-2 changes did not modify `docs/qa/KAN-408/workout-transcript.txt`, and both files we modified in `KAN-408` — `workout-report.md` and `git-diff.patch` — pass `OK`).

5. **Full Verification Proof (Unedited Stdout/Stderr):**
   - `docs/qa/KAN-978/unit-test-results.txt`: full unedited output of `uv run python -m scripts.ci.secret_scan_gate --staged` (`EXIT_CODE=0`), `python3 -m json.tool` across `docs/workouts/slice-*/workout-results.json` (`JSON_TOOL_EXIT=0`), post-scrub Python secret/host sweep (`TARGET_CRED_HITS=0`, `GLOBAL_TOTP_SEED_HITS=0`, `TARGET_HOST_HITS=0`), and `sha256sum -c` on all updated sibling QA manifests (`MANIFEST_LINE_EXIT=0` / `MANIFEST_EXIT=0`).
   - `docs/qa/KAN-978/build-check.txt`: full unedited output of `uv run python -m scripts.check_no_dashes --all` (`CHECK_NO_DASHES_EXIT=0`) and `uv run python -m scripts.check_docs_taxonomy` (`CHECK_DOCS_TAXONOMY_EXIT=0`).

## KAN-978 Packet File Map

| File | Purpose |
| --- | --- |
| `docs/qa/KAN-978/unit-test-results.txt` | Full unedited stdout/stderr for secret scan gate, `json.tool`, post-scrub sweep, and sibling manifest checks |
| `docs/qa/KAN-978/build-check.txt` | Full unedited stdout/stderr for `check_no_dashes --all` and `check_docs_taxonomy` |
| `docs/qa/KAN-978/git-diff.patch` | Scrubbed Round-2 diff stat/patch (`main`/base `3d2dfb6f0` to staged changes; removed `-` lines masked so zero raw secrets appear in the patch itself) |
| `docs/qa/KAN-978/api-specialist-review.md` | Security specialist audit (`APPROVED`) |
| `docs/qa/KAN-978/ui-specialist-review.md` | `N/A - Non-UI Ticket` |
| `docs/qa/KAN-978/message-to-reality-checker.md` | This packet index |
| `docs/qa/KAN-978/changed-files-manifest.txt` | Computed LAST; SHA-256 checksums for every file in `docs/qa/KAN-978/` passing `sha256sum -c` |

## Zero-Raw-Secret Guarantee

No raw TOTP seed, `otpauth://` URI, `Set-Cookie` value, `X-Csrf-Token`, JSON `csrf_token`, `bind_dn_password`, `client_secret`, OIDC `secret`, recovery code, or `kb_del_*` confirmation token was copied into `docs/qa/KAN-978/message-to-reality-checker.md` or `docs/qa/KAN-978/git-diff.patch`. Removed `-` lines in `docs/qa/KAN-978/git-diff.patch` are masked to `<REDACTED_OLD>` so the QA patch itself cannot re-leak scrubbed credentials.
