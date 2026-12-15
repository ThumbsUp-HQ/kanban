# Backend & API Specialist Security and Architecture Review - KAN-848

**Ticket:** KAN-848 (`[KB-TRUST-SONAR-BACKEND-09] Scope Sonar Sources, Normalize Cobertura XML Source Path & Remediate Python/SQL Security & Reliability Findings`)  
**Reviewer:** Backend Architect (`backend-architect`)  
**Scope Reviewed:** `sonar-project.properties`, `pyproject.toml`, `scripts/ci/run_sonar_scan.py`, `scripts/tests/test_sonar_scan.py`, `kanban/security/cli_paths.py`, `kanban/tools/export_openapi.py`, `kanban/api/v1/oauth.py`, `kanban/oauth/server.py`, `kanban/api/v1/public_shares.py`, `kanban/api/v1/system_status.py`, `kanban/ops/openapi_builder.py`, `kanban/realtime/hub.py`, `kanban/app.py`, `kanban/jobs/__init__.py`, `agent/remote_runner/daemon.py`, `kanban/attachments/pdf.py`, `mcp/app.py`, `mcp/protocol.py`, `mcp/tests/test_app.py`, `database/migrations/validator.py`, `database/tests/test_migration_consistency_static.py`, `kanban/tests/security/test_sonar_backend_hardening.py`, and refreshed QA artifacts under `docs/qa/KAN-848/`.

---

## 1. Executive Summary

All KAN-848 scope, coverage portability, security, and reliability requirements pass backend and API architectural review. The prior blocking gap in `pyproject.toml` has been remediated: `[tool.coverage.paths]` (`pyproject.toml:125-133`) now pairs with `relative_files = true` (`pyproject.toml:112`) and is enforced by `test_pyproject_coverage_paths_contract` (`kanban/tests/security/test_sonar_backend_hardening.py:197-205`). All three refreshed QA test suites (`27 passed`, `16 passed`, `17 passed`), `make check`, `run_sonar_scan --validate-config`, and static migration consistency checks (`123` migrations valid, `0` historical `.sql` edits) pass cleanly.

---

## 2. Detailed Security & Architecture Audit

### 2.1 SonarQube Scope, Coverage Portability & Multicriteria (`sonar-project.properties`, `pyproject.toml`) - PASS
- `sonar.sources=database,kanban,mcp,agent,scripts` (`sonar-project.properties:10`) keeps `kanban/reports/**` actively scanned while excluding `database/migrations/sql/**`, test roots (`database/tests/**`, `database/testing/**`, `kanban/tests/**`, `mcp/tests/**`, `agent/tests/**`, `scripts/tests/**`, `kanban/web/e2e/**`), one-off scratch scripts (`scripts/run_*.py`, `scripts/execute_*.py`, `scripts/setup_*.py`, `scripts/kan413_*.py`, `scripts/*_companion*.py`, `scripts/generate_*.py`, `scripts/slice1_*.py`, `scripts/capture_*.mjs`, `scripts/coverage_slice*.ini`), `docs/tickets/**`, and generated/build outputs (`sonar-project.properties:15`).
- `sonar.tests` (`sonar-project.properties:11`) and `sonar.test.inclusions` (`sonar-project.properties:12`) properly index `database/testing` and `kanban/web/e2e` as test code disjoint from `sonar.sources`.
- `sonar.issue.ignore.multicriteria` (`sonar-project.properties:18-40`) defines exactly 11 single-file rule exemptions (`totp_sha1`, `csv_zip_sha1`, `csv_zip_ecb`, `report_zip_sha1`, `report_zip_ecb`, `backup_tmp_denylist`, `ldap_starttls_msg`, `ldap_ui_starttls_msg`, `runner_cli_ssrf`, `runner_cli_path`, `runner_cfg_path`) with zero wildcards and zero global rule disables.
- `sonar.coverage.exclusions` (`sonar-project.properties:43`) mirrors `pyproject.toml` `[tool.coverage.run] omit` and `kanban/web/vitest.config.ts` `coverage.exclude`.
- `pyproject.toml:107-133` configures `relative_files = true` under `[tool.coverage.run]` alongside `[tool.coverage.paths]` (`source = [".", "/home/adamoutler/kanban", "/workspace", "/github/workspace", "/usr/src", "/opt/kanban"]`), ensuring `coverage combine` in `.forgejo/workflows/ci.yml` normalizes shard paths to repo-relative `.` across container and host mounts before `coverage xml` export. Verified by `kanban/tests/security/test_sonar_backend_hardening.py::test_pyproject_coverage_paths_contract`.

### 2.2 Sonar Runner, XML/LCOV Normalization & Path Guards (`scripts/ci/run_sonar_scan.py`, `scripts/tests/test_sonar_scan.py`) - PASS
- `normalize_coverage_xml` (`scripts/ci/run_sonar_scan.py:266-295`) and its alias `normalize_cobertura_sources` (`:297-299`) enforce repo-root containment via `_resolve_within_repo`, reject `<!DOCTYPE` / `<!ENTITY` declarations via `_XML_UNSAFE_DECL_RE` (`:56`, `:271-273`), rewrite `<source>...</source>` to `<source>.</source>`, strip `repo_root` prefixes and leading `./` from `filename="..."`, and reject `..` traversal components via `PurePosixPath(fn_val).parts`.
- `normalize_lcov_report` (`:302-339`) strips `repo_root` prefixes and `./`, rejects `..` traversal, and prepends `kanban/web/` for Vite/Vitest `src/` and `build/` entries.
- `_validate_multicriteria` (`:195-219`) requires both `ruleKey` and `resourceKey`, forbids `*`, `?`, `{`, `}`, rejects absolute and `..` paths, and verifies `target.is_relative_to(resolved_root) and target.is_file()`.
- `scripts/tests/test_sonar_scan.py` verifies scope rules, wildcard/traversal multicriteria rejections, Cobertura `<source>.</source>` rewriting, LCOV normalization, and `<!DOCTYPE` rejection. `docs/qa/KAN-848/unit-test-results.txt` records 97% branch coverage for `scripts/ci/run_sonar_scan.py` (346 statements, 4 missed, 118 branches, 8 partial).
- **Minor Non-Blocking Observation:** `normalize_coverage_xml` uses bounded regex substitution (no XML entity expansion can occur, and `<!DOCTYPE`/`<!ENTITY` is rejected fail-closed), though multi-line `<source>\n...\n</source>` tags would not match `_COBERTURA_SOURCE_RE = re.compile(r"<source>[^<\r\n]*</source>")`. Additionally, `_resolve_within_repo` (`:139-146`) checks `os.path.realpath` containment without an explicit `.is_symlink()` refusal for intra-repo symlinks.

### 2.3 CLI Path Containment & OpenAPI Exporter (`kanban/security/cli_paths.py`, `kanban/tools/export_openapi.py`) - PASS (With Recommendation)
- `kanban/security/cli_paths.py` (`:15-83`) enforces `check_raw_path_text` (rejecting empty/whitespace strings, ASCII control chars `< 32`, and DEL `127`), `_reject_symlink_segments` (checking both candidate and intermediate ancestors beneath `real_root`), `resolve_within_root`, and `resolve_safe_cli_path`.
- `docs/qa/KAN-848/unit-test-results.txt` records 100% statement and branch coverage on `kanban/security/cli_paths.py` (51 statements, 0 missed, 26 branches, 0 partial), verified by `kanban/tests/security/test_sonar_backend_hardening.py::test_cli_paths_containment_and_symlink_guards`.
- **Minor Non-Blocking Observation (`kanban/tools/export_openapi.py`):** `export_openapi.py:13-35` imports `check_raw_path_text` and manually re-implements the three-root containment check (`_REPO_ROOT_ANCHOR`, `Path.cwd()`, `tempfile.gettempdir()`) instead of calling `resolve_safe_cli_path`. While `os.path.realpath(candidate)` prevents symlinks from escaping allowed roots and `candidate.is_symlink()` rejects a symlink leaf, `_resolve_output_path` does not check intermediate directory symlinks inside allowed roots (unlike `resolve_safe_cli_path`), and `kanban/tests/test_export_openapi.py` does not currently include negative tests for `_resolve_output_path` traversal/symlink/control-char rejections.

### 2.4 OAuth2 Exact Redirect URI Resolution (`kanban/api/v1/oauth.py`, `kanban/oauth/server.py`) - PASS
- `resolve_registered_redirect_uri` (`kanban/oauth/server.py:361-371`) compares candidate URIs with `hmac.compare_digest`, validates `_is_valid_registered_redirect_candidate` (rejecting control characters/DEL, fragments, userinfo, and non-loopback `http://`), and returns the server-stored `candidate` element from `registered_uris`.
- Both `oauth_authorize` (`kanban/api/v1/oauth.py:913-918`) and `oauth_authorize_decision` (`:1210-1218`) bind `registered_redirect_uri` and use it exclusively for error/success redirects, consent screen rendering, CSRF token signing, and authorization code persistence.
- `_redirect_with_params` (`kanban/api/v1/oauth.py:752-769`) rejects `\r`/`\n`, validates `https` or loopback `http`, preserves existing query parameters cleanly via `urlsplit`/`parse_qsl`/`urlencode`, and strips fragments (`""`) via `urlunsplit`.
- **Minor Non-Blocking Observation:** In `kanban/oauth/server.py:354-357` and `kanban/api/v1/oauth.py:761-764`, accessing `parsed.hostname` on malformed IPv6 authority strings (such as `http://[::1].evil.com/cb`) can raise `ValueError` instead of `OAuth2Error` (400), and `.netloc.startswith(("::1", "[::1]"))` is redundant because Python's `urllib.parse` already normalizes `[::1]:8080` to `.hostname == "::1"`.

### 2.5 Public Share Media Type Allowlisting (`kanban/api/v1/public_shares.py`) - PASS
- `_SAFE_MEDIA_TYPES` (`kanban/api/v1/public_shares.py:775-783`), `_build_raster_blob_response` (`:786-799`), and `_build_blob_response` (`:802-814`) map stored MIME types to compile-time string literals (`image/png`, `image/jpeg`, `image/webp`, `image/avif`, `image/gif`, `image/svg+xml`, `application/pdf`), falling back to `"application/octet-stream"` for unrecognized or active types such as `text/html`.
- Both `get_public_share_attachment` (`:817-862`) and `get_public_share_icon` (`:865-905`) sanitize `Content-Disposition`, force `attachment` disposition for SVG/PDF/`application/octet-stream`/`?download=1`, and stamp `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, and `PUBLIC_SHARE_HEADERS`.

### 2.6 Backup Traversal Defense & Async Staging I/O (`kanban/api/v1/system_status.py`) - PASS (With Recommendation)
- `_resolve_server_backup_file` (`kanban/api/v1/system_status.py:549-594`) enforces `BACKUP_FILENAME_RE.fullmatch(filename)` (`^[a-zA-Z0-9._-]+$`) and `".." not in filename`, resolves target entries solely by enumerating `backup_dir.iterdir()` and comparing `entry.name == filename`, rejects symlinks and non-regular files, and verifies `resolved.parent == backup_root and resolved.is_relative_to(backup_root)`.
- `download_backup_file_endpoint` (`:1309-1329`) reads via `await asyncio.to_thread(target_file.read_bytes)` and stamps `Content-Disposition: attachment; filename="{target_file.name}"` using the resolved filesystem basename rather than raw request input.
- `_create_private_temp_dir` (`:758-765`) and `_private_temp_archive` (`:781-791`) create `0o700` staging directories and `0o600` temp archive files (`mkstemp` + `os.fchmod`) offloaded via `asyncio.to_thread`.
- **Non-Blocking Reliability Recommendation:** While the S7493 tempfile/file-open findings in `verify_backup_endpoint`, `restore_backup_endpoint`, `portable_bundle.py`, and `plane_db_exporter.py` are properly offloaded, `run_backup_now_endpoint` (`:1279` `run_scheduled_backup_pass`), `verify_backup_endpoint` (`:1384` `verify_backup`), and `_execute_direct_restore` (`:1506` `restore_backup`) still execute synchronous blocking backup/restore helpers (which invoke `pg_dump`/`pg_restore` subprocesses, tar extraction, and encryption) directly on the event loop without `await asyncio.to_thread(...)`.

### 2.7 OpenAPI Summary, Task Cancellation & PDF Linear Parsing (`kanban/ops/openapi_builder.py`, `kanban/realtime/hub.py`, `kanban/app.py`, `kanban/jobs/__init__.py`, `agent/remote_runner/daemon.py`, `kanban/attachments/pdf.py`) - PASS
- `build_custom_openapi` (`kanban/ops/openapi_builder.py:233-268`) removes the invalid `summary=app.summary` argument from `get_openapi(...)` and sets `info["summary"] = app.summary` when truthy.
- `RealtimeHub` (`kanban/realtime/hub.py:1665-1797`) explicitly catches `asyncio.CancelledError` and re-raises (`raise`) in `_broker_listener_loop`, `_heartbeat_loop`, `_recheck_single_connection`, and `_session_recheck_loop`. `RunnerDaemon._job_wrapper` (`agent/remote_runner/daemon.py:347-370`) sends `RUNNER_JOB_CANCELLED` and re-raises `asyncio.CancelledError`. `kanban/app.py:266-270` (`_run_relay_safely`) and `kanban/jobs/__init__.py:145-155` (`_run_job_loop`) removed swallowing `except asyncio.CancelledError` handlers so task cancellation propagates cleanly.
- `kanban/attachments/pdf.py:277-351` replaces `_INDIRECT_REF_RE` with deterministic linear-time byte scanning (`_skip_ws_and_comments`, `_match_indirect_ref`, `_fullmatch_indirect_ref`). Tested against 100 KB `%comment` inputs in `test_pdf_indirect_ref_adversarial_percent_payload_linear_time` (note: test docstring mentions `<50ms` while the assertion checks `elapsed < 0.5`).

### 2.8 MCP Sliding-Window Rate Limiter & Test File Verification (`mcp/app.py`, `mcp/tests/test_app.py`) - PASS
- `InMemorySlidingWindowRateLimiter.hit` (`mcp/app.py:43-70`) guards `if bucket:` before indexing `bucket[0]` inside `if len(bucket) >= policy.limit:` (`:60-66`), preventing `IndexError` when `policy.limit <= 0` and `bucket` is empty, returning `retry_after = max(1, int(policy.window_seconds))`.
- **Transparent Test-Path Verification:** `mcp/tests/test_http_transport.py` **does not exist in this repository**. The zero-limit empty-bucket guard is implemented and verified in `mcp/tests/test_app.py::test_rate_limiter_zero_limit_empty_bucket` (`mcp/tests/test_app.py:454-462`), which passed in `docs/qa/KAN-848/unit-test-results.txt` (17 passed; 1 unrelated `pytest_socket` warning in `test_kanban_app_lifespan_and_runtime_bootstrap`).

### 2.9 SQL Migration Static Safety & Historical Migration Immutability (`database/migrations/validator.py`, `database/tests/test_migration_consistency_static.py`) - PASS
- `_check_migration_sql_safety` (`database/migrations/validator.py:274-341`) detects `!= NULL`, `<> NULL`, and `= NULL` via `_NULL_COMPARISON_RE` (`:68`) after stripping comments/literals, rejecting literal NULL comparisons in SQL/PLpgSQL predicate contexts (`_PREDICATE_CONTEXT_KEYWORDS`, `:70-89`) while permitting `UPDATE ... SET col = NULL`.
- `database/tests/test_migration_consistency_static.py::test_migration_sql_safety_rejects_literal_null_comparisons` (`:186-217`) verifies rejection of `WHERE parent_id = NULL`, `IF v_val != NULL`, and `CHECK (a <> NULL)`, and acceptance of `UPDATE items SET last_error = NULL WHERE parent_id IS NULL AND active IS NOT NULL`.
- **Minor Non-Blocking Observation:** The lookback slice `cleaned[max(0, null_match.start() - 300) : null_match.start()]` (`database/migrations/validator.py:319`) paired with `or last_pred_idx == -1` (`:328`) could miss a predicate `= NULL` if more than 300 characters with no predicate keywords separate `WHERE` from `= NULL`; slicing from the preceding `;` across the full statement (`cleaned[:null_match.start()].rsplit(";", 1)[-1]`) would remove that fixed 300-char boundary.
- **Historical SQL Immutability Check:** Because this review subagent operates in a read-only sandbox without shell execution, `git diff --stat 995d2034^ -- database/migrations/sql/` was not executed directly; inspection of the refreshed 5,956-line `docs/qa/KAN-848/git-diff.patch` confirms `0` files under `database/migrations/sql/` were modified, and `docs/qa/KAN-848/build-check.txt:36-37` confirms `uv run python -m database.migrations.cli check-migrations --static-only` validated all 123 migrations (`Single head: p6_56_oauth_client_token_auth_lookup`).

---

## 3. Verification Artifacts Audited (`docs/qa/KAN-848/`)

- `docs/qa/KAN-848/unit-test-results.txt` (refreshed):
  - `[1/3]` Core KAN-848 Sonar & hardening tests: `27 passed in 1.35s` (including `test_pyproject_coverage_paths_contract`); `kanban/security/cli_paths.py` 100% branch coverage (51 stmts, 0 miss, 26 branches, 0 brpart); `scripts/ci/run_sonar_scan.py` 97% branch coverage (346 stmts, 4 miss, 118 branches, 8 partial); combined 98%.
  - `[2/3]` `kanban/tests/test_export_openapi.py`: `16 passed in 27.53s`.
  - `[3/3]` `mcp/tests/test_app.py`: `17 passed, 1 warning in 0.34s` (unrelated `pytest_socket` warning in `test_kanban_app_lifespan_and_runtime_bootstrap`).
  - Note: KAN-848 passive audit bundle notes should reference `mcp/tests/test_app.py` rather than nonexistent `mcp/tests/test_http_transport.py`.
- `docs/qa/KAN-848/build-check.txt` (refreshed):
  - `make check` (`ruff check .`, `ruff format --check .` on 4,486 files, `mypy` across 1,816 source files, `lint-imports` across 1,586 files / 6,988 dependencies with 2 contracts kept and 0 broken, `check_no_dashes --all`, `check_docs_taxonomy` with 0 violations, and `database.migrations.cli check-migrations --static-only` across 123 migrations) + `run_sonar_scan --validate-config` passed.
  - Live SonarQube Cloud Measures API check reports `alert_status=OK`, `coverage=97.0`, `bugs=0`, `vulnerabilities=0`, `security_hotspots=0`, `reliability_rating=1.0`, `security_rating=1.0`, `sqale_rating=1.0`.
- `docs/qa/KAN-848/git-diff.patch` (refreshed, 5,956 lines):
  - Includes `[tool.coverage.paths]` in `pyproject.toml:4142-4150` and `test_pyproject_coverage_paths_contract` in `kanban/tests/security/test_sonar_backend_hardening.py:3383-3391`, with `0` edits to `database/migrations/sql/*.sql`.
- `docs/qa/KAN-848/normalized-coverage-sample.xml`:
  - Synthetic Cobertura sample confirming `<source>.</source>` and repo-relative `filename="kanban/app.py"`.

---

## 4. Non-Blocking Hardening Recommendations (Post-Merge / Follow-Up)

1. Delegate `kanban/tools/export_openapi.py::_resolve_output_path` to `kanban.security.cli_paths.resolve_safe_cli_path` (or reject intermediate symlink segments) and add negative path-rejection unit tests in `kanban/tests/test_export_openapi.py`.
2. Offload blocking `run_scheduled_backup_pass`, `verify_backup`, and `restore_backup` calls in `kanban/api/v1/system_status.py:1279,1384,1506` via `await asyncio.to_thread(...)` so long-running backup/restore subprocesses do not stall the FastAPI event loop.
3. Wrap `parsed.hostname` reads in `kanban/oauth/server.py:354-357` and `kanban/api/v1/oauth.py:761-764` in `try/except ValueError` and drop the redundant `.netloc.startswith(("::1", "[::1]"))` fallback.
4. Scan from the statement `;` boundary rather than a 300-character slice in `database/migrations/validator.py:319`.
5. Align `test_pdf_indirect_ref_adversarial_percent_payload_linear_time` docstring (`<50ms`) with its `elapsed < 0.5` assertion or tighten the threshold.

---

**Verdict: APPROVED**
