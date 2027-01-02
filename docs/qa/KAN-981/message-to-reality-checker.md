# Reality Checker Verification Packet: KAN-981

**Ticket:** KAN-981 - `[SEC-RESRC-001] Remove Hardcoded Cookie, Harden Board Publisher, Gate Queue Contradictions, and Wiki Sync`
**Branch:** `fix/kan981-drift` (based on `348be2e544aee99a58ff67fe2ef41e95dd935326`)
**UI Gate:** `N/A - Non-UI Ticket` (`docs/qa/KAN-981/ui-specialist-review.md`)
**Screenshots:** `screenshots/ = N/A - Non-UI Ticket`
**QA Gate Environment:** Read-only verification packet; all 75 unit tests are pure offline Python tests with zero PostgreSQL/DB dependency (executed via `--noconftest` with `COVERAGE_CORE=ctrace` branch coverage).

> **Operator Action Required (Session Rotation):** Rotate any live `kb_session` cookie associated with the removed hardcoded fallback literal on `kanban-local-import` or any environment that reused that credential. The removed literal is masked as `<REDACTED_LEGACY_COOKIE>` in `docs/qa/KAN-981/git-diff.patch` and is never echoed in logs, code, comments, or commit messages.

> **API Specialist Review Note:** `docs/qa/KAN-981/api-specialist-review.md` is preserved intact from the prior Round-2 approval for fresh replacement against merged HEAD by the coordinator/verifier pipeline.

## First-Step Direct Read List

Exact disk line counts at packet generation time:

| File | Total Lines | Role |
| --- | ---: | --- |
| `docs/qa/KAN-981/primary-source-excerpts.md` | 217 | Verbatim 1-indexed excerpts of core security slices (`EXCERPT_MISMATCHES=0`) |
| `docs/qa/KAN-981/unit-test-results.txt` | 112 | Verbatim pytest (`-v -W error`, `ctrace` branch coverage), `node --check`, negative subprocess tests, `EXIT=0` |
| `docs/qa/KAN-981/build-check.txt` | 44 | Verbatim 7-step `make check` output (`STEP_EXIT=0` on all 7 steps, `EXIT=0`) |
| `docs/qa/KAN-981/api-specialist-review.md` | 42 | Preserved prior Round-2 API review (for fresh replacement against merged HEAD) |
| `docs/qa/KAN-981/ui-specialist-review.md` | 1 | Literal `N/A - Non-UI Ticket` |
| `scripts/capture_qa_screenshots.mjs` | 225 | Target: cookie removal, loopback HTTP guard, `--no-sandbox` restriction |
| `docs/tickets/publish_to_board.py` | 604 | Target: `validate_server_url`, `load_api_key`, `NoRedirectHandler`, `Retry-After` cap, `O_NOFOLLOW` I/O |
| `scripts/drain_cancelled_gate_queue.py` | 2540 | Target: `_RC_CONTRADICTION_RE`, `_BENIGN_ZERO_METRIC_RE`, `_STRUCTURED_READY_RE`, `_validate_contained_cli_path` |
| `scripts/sync_wiki_bundle.py` | 1690 | Target: `_validate_svg_bytes`, `sync_wiki_images`, `_resolve_allowed_cli_path` |
| `scripts/tests/test_publish_to_board.py` | 535 | Test suite (10 AST-verified test functions) |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | 2589 | Test suite (40 AST-verified test functions) |
| `scripts/tests/test_sync_wiki_bundle.py` | 766 | Test suite (17 AST-verified test functions) |
| `kanban/tests/test_wiki_bundle_sync.py` | 316 | Test suite (8 AST-verified test functions) |
| `docs/qa/KAN-981/git-diff.patch` | 2170 | Cumulative redacted diff (`<REDACTED_LEGACY_COOKIE>`) across all 8 code/test files |
| `docs/qa/KAN-981/changed-files-manifest.txt` | 15 | SHA-256 manifest verified with `sha256sum -c` (`15/15 OK, 0 FAILED`) |

## Primary Source Highlights

- `scripts/capture_qa_screenshots.mjs:10-48`: `validateConfig` removes hardcoded fallback cookie, fails fast when `SESSION_COOKIE` is unset or contains control/whitespace chars, restricts plaintext HTTP to loopback hosts (`127.0.0.1`, `localhost`, `::1`), derives `domain`/`secure`, and scopes `--no-sandbox` behind `ALLOW_CHROME_NO_SANDBOX=1` on loopback targets (`lines 125-138`).
- `docs/tickets/publish_to_board.py:154-184`: `validate_server_url` requires HTTPS or loopback HTTP, rejects embedded credentials, rejects query/fragment components, and catches invalid ports via `parsed.port` (`ValueError`).
- `docs/tickets/publish_to_board.py:319-334`: `NoRedirectHandler` blocks HTTP redirects to prevent cross-origin `x-api-key` leaks.
- `scripts/drain_cancelled_gate_queue.py:139-158, 173-179`: `_RC_CONTRADICTION_RE`, `_BENIGN_ZERO_METRIC_RE`, and tightened `_STRUCTURED_READY_RE` reject conditional/negated `READY` claims.
- `scripts/drain_cancelled_gate_queue.py:412-439`: `_validate_contained_cli_path` rejects `..` traversal in `path_obj.parts`, rejects symlinks, and enforces allowed-root containment.
- `scripts/sync_wiki_bundle.py:151-209`: stdlib `xml.etree.ElementTree` SVG validator rejecting NUL bytes, UTF-16/UTF-32 BOMs, invalid UTF-8, `<!DOCTYPE`/`<!ENTITY`, unsafe tags, `on*` handlers, non-fragment URIs, and unsafe CSS styles.
- `scripts/sync_wiki_bundle.py:1196-1226`: `sync_wiki_images` rejects symlinks on `wiki_path`/`public_dir`/`images_src`/`docs-images`/individual assets, validates `.svg` bytes, and uses `O_NOFOLLOW` atomic copy.
- `scripts/sync_wiki_bundle.py:1598-1616`: `_resolve_allowed_cli_path` drops `tempfile.gettempdir()` and unsafe `gitdir:` widening, rejects `..` in `parts`, and rejects symlinks before `realpath`.

## AST-Verified Case-Level Test Mapping

| Requirement / Security Invariant | Implementation Reference | Test File & AST-Verified Test Function (`name:line`) |
| --- | --- | --- |
| Hardcoded `kb_session` removed; HTTPS/loopback HTTP; `--no-sandbox` loopback guard | `scripts/capture_qa_screenshots.mjs:10-48, 125-138` | `node --check` exit `0`; negative subprocess rc `1` for unset cookie, non-loopback HTTP, non-loopback `--no-sandbox` (`unit-test-results.txt`) |
| Redact removed legacy cookie in `git-diff.patch` | `docs/qa/KAN-981/git-diff.patch:627` (`<REDACTED_LEGACY_COOKIE>`) | `python3 scripts/ci/secret_scan_gate.py --staged` exit `0` |
| `validate_server_url` HTTPS/loopback, no query/fragment/bad port; `validate_workspace_slug` | `docs/tickets/publish_to_board.py:154-192` | `scripts/tests/test_publish_to_board.py`: `test_validate_server_url_and_workspace_slug:56` |
| Strict `KANBAN_API_KEY_FILE` / `KANBAN_API_KEY` loading; ignore repo-local `.gemini/settings.json` | `docs/tickets/publish_to_board.py:195-240` | `scripts/tests/test_publish_to_board.py`: `test_load_api_key_strict_sources:88`, `test_load_mcp_defaults_ignores_repo_local_settings_and_api_key:123` |
| `O_NOFOLLOW` helpers, symlink rejection, `pandoc --sandbox` | `docs/tickets/publish_to_board.py:94-152, 240-255` | `scripts/tests/test_publish_to_board.py`: `test_nofollow_helpers_and_symlink_rejection:167`, `test_markdown_to_html_passes_sandbox:214` |
| Strict ASCII `Retry-After` cap, `NoRedirectHandler`, secret redaction, CLI `--api-key` rejection | `docs/tickets/publish_to_board.py:319-550` | `scripts/tests/test_publish_to_board.py`: `test_retry_after_strict_ascii_and_cap:227`, `test_no_redirect_and_project_resolution_guards:238`, `test_plane_client_bounds_retries_and_secret_redaction:286`, `test_load_tickets_render_and_update_index:349`, `test_main_rejects_api_key_flag_and_runs_hardened_publish:416` |
| Stdlib-only import guard, RC contradiction/grade-A parity, C1/URL/CLI scalar validation | `scripts/drain_cancelled_gate_queue.py:139-179, 250-410` | `scripts/tests/test_drain_cancelled_gate_queue.py`: `test_script_imports_strictly_python_stdlib:149`, `test_rc_report_validation_parity_with_kanban_proof:165`, `test_nested_rc_ignored_and_ci_url_hardening:378`, `test_validate_base_url_tokens_c1_controls_and_regex_anchors:456`, `test_validate_cli_scalars_and_poll_bounds:506` |
| Path traversal/symlink/surrogate containment (`_validate_contained_cli_path`) and `O_NOFOLLOW` state I/O | `scripts/drain_cancelled_gate_queue.py:412-520` | `scripts/tests/test_drain_cancelled_gate_queue.py`: `test_state_file_and_qa_root_reject_traversal_symlinks_and_surrogates:534`, `test_state_file_project_mismatch_entry_schemas_and_nofollow:578`, `test_discover_qa_artifacts_and_rc_validation:689` |
| Fail-closed gate queue transport, YAML parsing, verdict allowlist, error redaction | `scripts/drain_cancelled_gate_queue.py:600-2540` | `scripts/tests/test_drain_cancelled_gate_queue.py`: `test_live_noncanonical_rc_omits_smuggled_report_and_redacts_error:943`, `test_http_transport_fail_closed_on_unparsed_raw_text:1084`, `test_r5_verdict_allowlist_and_post_transition_read_isolation:2417`, `test_r5_m3_m4_parity_and_artifact_priority:2469` (plus 28 additional cases in the same file, 40 total) |
| SVG active-content XML validation, symlink/`O_NOFOLLOW` image sync, `_resolve_allowed_cli_path` | `scripts/sync_wiki_bundle.py:151-209, 1196-1226, 1598-1616` | `scripts/tests/test_sync_wiki_bundle.py`: `test_path_safety_and_missing_images_branches:341`, `test_symlink_nofollow_and_svg_safety:382`, `test_svg_and_nofollow_edge_cases:438`, `test_nofollow_and_gitdir_edge_cases:495`, `test_sync_wiki_end_to_end_and_cli_main:613` (17 total) |
| Wiki/public image SHA-256 parity and `sync_wiki_bundle` integration | `scripts/sync_wiki_bundle.py:1196-1226` | `kanban/tests/test_wiki_bundle_sync.py`: `test_wiki_and_public_images_sha256_parity:37`, `test_sync_wiki_bundle_execution:165` (8 total) |

## Check Results Summary

- **Unit tests & branch coverage (`-v -W error`, `COVERAGE_CORE=ctrace`, `--branch`, `--noconftest`):** `75 passed in 10.23s`, `0` warnings, `EXIT=0` (`docs/tickets/publish_to_board.py`: **96%**, `scripts/drain_cancelled_gate_queue.py`: **98%**, `scripts/sync_wiki_bundle.py`: **97%**, `TOTAL`: **98%**).
- **Static checks (`make check`, 7/7):** `ruff check .`, `ruff format --check .` (`5109` files), `mypy` (`1963` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `check_docs_taxonomy`, and `check-migrations --static-only` (`139` migrations valid) all returned `STEP_EXIT=0`, `EXIT=0`.
- **Excerpt verification:** `primary-source-excerpts.md` generated programmatically from disk (`217` lines, `182` checked lines, `EXCERPT_MISMATCHES=0`).
- **Node syntax & negative checks:** `node_check_exit=0`, `unset_cookie_rc=1`, `non_loopback_http_rc=1`, `non_loopback_nosandbox_rc=1`.
- **Secret scan:** `python3 scripts/ci/secret_scan_gate.py --staged` verified prior to commit (`exit 0`).
- **CI/CD note:** Local worktree verification only; remote CI runs after coordinator merge/push.
