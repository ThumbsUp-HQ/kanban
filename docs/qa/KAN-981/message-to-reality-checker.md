# Reality Checker Verification Packet: KAN-981

**Ticket:** KAN-981 - `[SEC-RESRC-001] Remove Hardcoded Cookie, Harden Board Publisher, Gate Queue Contradictions, and Wiki Sync`
**Branch:** `feat/KAN-981`
**UI Gate:** `N/A - Non-UI Ticket` (`docs/qa/KAN-981/ui-specialist-review.md`)

> **Operator Action Required (Session Rotation):** Rotate any live `kb_session` cookie associated with the removed hardcoded fallback literal on `kanban-local-import` or any environment that reused that credential. The removed literal is masked as `<REDACTED_LEGACY_COOKIE>` in `docs/qa/KAN-981/git-diff.patch` and is never echoed in logs, code, comments, or commit messages.

## Turn-1 Primary Source Files

Summed line count across primary source slices: **284 lines** (<= 360).

- `scripts/capture_qa_screenshots.mjs` (lines 1-60): removes hardcoded fallback cookie, fails fast when `SESSION_COOKIE` is unset or has control/whitespace chars, restricts plaintext HTTP to loopback hosts (`127.0.0.1`, `localhost`, `::1`), derives `domain` and `secure`, and scopes `--no-sandbox` behind `ALLOW_CHROME_NO_SANDBOX=1` on loopback targets.
- `docs/tickets/publish_to_board.py` (lines 154-224): `validate_server_url`, `validate_workspace_slug`, `load_api_key` (strictly `KANBAN_API_KEY_FILE` or `KANBAN_API_KEY`), and `load_mcp_defaults` (repo-local `.gemini/settings.json` removed; no API key auto-load).
- `docs/tickets/publish_to_board.py` (lines 305-334): `NoRedirectHandler` blocking cross-origin `x-api-key` leaks and `_parse_retry_after_seconds` strict ASCII integer parsing capped at `60.0s`.
- `scripts/drain_cancelled_gate_queue.py` (lines 139-180): broadened `_RC_CONTRADICTION_RE`, `_BENIGN_ZERO_METRIC_RE`, and tightened `_STRUCTURED_READY_RE` rejecting conditional/negated `READY` lines.
- `scripts/drain_cancelled_gate_queue.py` (lines 412-437): `_validate_contained_cli_path` checking `path_obj.parts` for `..` and enforcing allowed-root containment on both relative and absolute paths.
- `scripts/sync_wiki_bundle.py` (lines 1105-1135): `sync_wiki_images` removing silent repo-root fallback, rejecting symlinks on `wiki_path`/`public_dir`/`images_src`/`docs-images`/individual images, enforcing `.svg` active-content validation, and using `O_NOFOLLOW` atomic copy.
- `scripts/sync_wiki_bundle.py` (lines 1507-1530): `_resolve_allowed_cli_path` dropping `tempfile.gettempdir()` and unsafe `gitdir:` widening, checking `..` in `parts`, and rejecting symlinks before `realpath`.

## Verification Evidence Artifacts

- `docs/qa/KAN-981/unit-test-results.txt`: verbatim pytest (`-W error --cov-branch`), `node --check`, negative subprocess checks, and `secret_scan_gate.py --staged` output.
- `docs/qa/KAN-981/build-check.txt`: verbatim `ruff check .`, `ruff format --check .`, `mypy`, and `check_no_dashes --all` output.
- `docs/qa/KAN-981/ui-specialist-review.md`: literal `N/A - Non-UI Ticket`.
- `docs/qa/KAN-981/git-diff.patch`: cumulative diff with the removed legacy cookie masked as `<REDACTED_LEGACY_COOKIE>`.
- `docs/qa/KAN-981/changed-files-manifest.txt`: SHA-256 digests of all changed and evidence files.

## Requirement Verification Matrix

| Requirement | Implementation Reference | Verified By |
| --- | --- | --- |
| Remove hardcoded `kb_session` fallback; require HTTPS or loopback HTTP; derive `domain`/`secure`; scope `--no-sandbox` | `scripts/capture_qa_screenshots.mjs:10-60, 125-145, 155-169` | `node --check` exit `0`; unset-cookie rc `1`; non-loopback HTTP rc `1`; non-loopback `--no-sandbox` rc `1` |
| Redact removed legacy cookie in `git-diff.patch` | `docs/qa/KAN-981/git-diff.patch` (`<REDACTED_LEGACY_COOKIE>`) | `secret_scan_gate.py --staged` exit `0`; `SECRET_TOKEN_DETECTED` passes |
| Remove `.gemini/settings.json` auto-load and `--api-key` flag; env/`*_FILE` only; HTTPS/loopback + `NoRedirectHandler` + bounded reads + ASCII `Retry-After` cap + secret redaction + pandoc `--sandbox` + symlink rejection + canonical `NETALERTXN` guard | `docs/tickets/publish_to_board.py:60-240, 305-412, 427-516` | `scripts/tests/test_publish_to_board.py` (**96%** branch coverage) |
| Absolute-path containment (`path_obj.parts`), broadened `_RC_CONTRADICTION_RE` across H2 sections 1-6, tightened `_STRUCTURED_READY_RE`, no raw `rc_body` forwarded as `complete_work` summary | `scripts/drain_cancelled_gate_queue.py:139-180, 412-437, 615-626, 2150-2162` | `scripts/tests/test_drain_cancelled_gate_queue.py` (**98%** branch coverage) |
| Drop `tempfile.gettempdir()` and `gitdir:` widening; reject symlinks on `wiki_path`, `*.md`, `_Sidebar.md`, `images_src`, images, `docs-images`, `out_path` (`O_NOFOLLOW` atomic write); remove silent fallback; validate `.svg` copied to `public/docs-images/` | `scripts/sync_wiki_bundle.py:38-118, 1105-1155, 1230-1240, 1507-1565` | `scripts/tests/test_sync_wiki_bundle.py` (**96%** branch coverage) + `kanban/tests/test_wiki_bundle_sync.py` (coordinator-approved `monkeypatch.chdir(tmp_path)` at line 185) |

## Check Results Summary

- **Unit tests & branch coverage (`-W error --cov-branch`):** `75 passed`, `0` warnings (`docs/tickets/publish_to_board.py`: **96%**, `scripts/drain_cancelled_gate_queue.py`: **98%**, `scripts/sync_wiki_bundle.py`: **96%**, `TOTAL`: **97%**).
- **Static checks:** `ruff check .` passed, `ruff format --check .` passed (`4952` files), `mypy` passed (`1949` files), `check_no_dashes --all` exit `0`.
- **Secret scan:** `python3 scripts/ci/secret_scan_gate.py --staged` passed (`0` un-allowlisted secrets).
- **Exact CI/CD build note:** Local worktree verification only; remote CI runs after coordinator merge/push.
