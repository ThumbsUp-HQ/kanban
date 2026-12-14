## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/cli/auth.py` | `L1-L548` | Primary Source |
| `mcp/cli/schema_cli.py` | `L1-L1126` | Primary Source |
| `mcp/yaml_out.py` | `L1-L185` | Primary Source |
| `mcp/tests/test_sec_mcp_007.py` | `L1-L877` | Test |

---

# KAN-677 (SEC-MCP-007) Forensic Verification Orientation

## Summary of Hardening Changes
- **Defect Closed (`SEC-MCP-007` / `CWE-319`):** Hardened CLI remote authentication transport, credential storage atomicity and TOML serialization, `@path` argument file-read scoping, and `--json` / `--jsonl` secret redaction:
  - **HTTPS Enforcement & OAuth State Verification (`mcp/cli/auth.py:L49-L97`, `L330-L520`):** Added `validate_cli_url` enforcing `https://` for all remote hosts while allowing cleartext `http://` strictly for loopback hosts (`localhost`, `127.0.0.1`, `::1`), matching `KanbanApiClient(mode="cli_remote")`. Applied `validate_cli_url` fail-closed at entry to both `auth_login` and `auth_status` (covering both `url`/`config.url`, pre-built `client.base_url`, and device `verification_uri`) with `follow_redirects=False`. Added cryptographic `state` generation (`secrets.token_urlsafe(32)`) in `auth_login`'s PKCE authorization URL and constant-time verification (`secrets.compare_digest`) for OAuth callback parameters and token responses, while `mcp/cli/schema_cli.py:L1065-L1076` catches `ValueError` in `auth` CLI subcommands to exit cleanly with code `2`.
  - **Symlink TOCTOU Elimination & Safe TOML Escaping (`mcp/cli/auth.py:L100-L138`, `L183-L282`):** Updated `load_credentials` and `save_credentials` to use `os.open(..., os.O_NOFOLLOW)` (plus `O_WRONLY | O_CREAT | O_TRUNC` and `os.fchmod(fd, 0o600)` on `save_credentials`), `os.fstat(fd)` regular-file and permission checks, symlink rejection on `cfg_dir`, and `_format_toml_basic_string` / `_format_toml_key` escaping backslashes, quotes, `\b`/`\t`/`\n`/`\f`/`\r`, and ASCII control characters (`0x00`-`0x1f`, `0x7f`) while rejecting UTF-16 lone surrogates and non-finite floats.
  - **Restricted `@path` File Reads (`mcp/cli/schema_cli.py:L46-L74`, `L95-L119`, `L484-L557`):** Restricted `@path` file reading on string fields strictly to `_PROSE_FIELD_NAMES` (`description`, `description_markdown`, `plan_markdown`, `comment_markdown`, `summary_markdown`, `content`, `body`, `body_markdown`, `workpad`, `script_source`, `system_instructions_md`) and on array fields strictly to `_STRUCTURED_FIELD_NAMES | _AT_FILE_ARRAY_FIELD_NAMES` (`labels`, `labels_add`, `labels_remove`, `children`). Non-prose fields such as `assignees`, `identifier`, `identifiers`, `query`, `handle`, and `summary` treat `@handle` and `@/etc/passwd` strictly as literal strings without local file reads.
  - **JSON / JSONL Secret Redaction & Expanded `_SECRET_KEY_NAMES` (`mcp/yaml_out.py:L21-L52`, `mcp/cli/schema_cli.py:L925-L978`):** Expanded `_SECRET_KEY_NAMES` to include `access_token`, `refresh_token`, `id_token`, `token`, `auth_token`, `bearer_token`, `session_token`, `password`, `signing_secret`, `webhook_secret`, `private_key`, `secret_key`, `authorization`, `x-api-key`, `x-kb-subject-token`, `credential`, and `passphrase` while keeping `fencing_token`, `next_cursor`, `page_token`, `confirmation_token`, `color_token`, and `token_kind` intact. Applied `redact_secrets()` before `json.dumps()` across `--json`, `--jsonl` (including multi-page cursor loops, list results, and scalar results), and raw string output in `execute_tool_action`.
- Visual screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.

## Requirement-to-Proof Mapping
1. **Authorized Happy-Path Non-Regression:** `mcp/tests/test_sec_mcp_007.py::test_case_1_authorized_happy_path_auth_and_credentials` and `test_case_1_non_secret_fields_preserved_in_yaml_json_jsonl` verify HTTPS and loopback HTTP `auth_login`/`auth_status`, PKCE callback with matching `state`, credential roundtrip with special chars at `0o600`, prose `@file.md` + `labels` `@file.json`, and preservation of `fencing_token`, `next_cursor`, `page_token`, and `confirmation_token`.
2. **Exploit / Bypass Closure (`SEC-MCP-007`):**
   - `test_case_2_cleartext_http_and_oauth_state_rejected`: rejects `http://example.com` and non-loopback/non-HTTPS URLs in `auth_login` and `auth_status`, and rejects missing/mismatched OAuth `state` fail-closed.
   - `test_case_2_symlink_toctou_and_toml_injection_blocked`: rejects existing and dangling symlinks via `O_NOFOLLOW`, verifies `os.fchmod(fd, 0o600)`, and proves TOML newline/quote/control-char injection cannot create extra keys or sections.
   - `test_case_2_at_file_reads_blocked_on_non_prose_fields`: proves `@handle` and `@/etc/passwd` in `assignees`, `identifier`, `query`, `identifiers`, `handle`, and `summary` remain literal strings without file I/O.
   - `test_case_2_json_and_jsonl_redact_secrets`: proves `--json` and `--jsonl` (including paginated cursors) redact all expanded `_SECRET_KEY_NAMES` and scrub free-text secret patterns while keeping `fencing_token` and `page_token`.
3. **Environment & Mode Compatibility Parity:** `test_case_3_environment_and_mode_compatibility_parity` verifies CLI `auth` exit code `2` on insecure URLs, `docs.create` `@file.md` parity, and list/string `redact_secrets()` parity.
4. **Resource, Concurrency & Boundary Limits:** `test_case_4_boundary_limits_and_concurrency`, `test_case_4_concurrency_and_oauth_failure_branches`, and `test_case_4_schema_cli_pagination_and_array_list_branches` cover IPv4/IPv6 loopback boundaries, symlinked config dir, non-regular credential file, concurrent `ThreadPoolExecutor` credential writes, full control-char escaping, and OAuth/pagination edge paths.
5. **Static & Test Verification:**
   - All 5 static gates (`ruff check .`, `ruff format --check .`, `mypy` 1708 source files, `lint-imports` 2 kept/0 broken, `python -m scripts.check_no_dashes --all`) exited `0` (logs in `build-check.txt`).
   - `mcp/tests/test_sec_mcp_007.py` + `mcp/tests/cli/` + `mcp/tests/test_yaml_out.py`: 47/47 passed (`-W error`, 0 warnings); combined coverage: `mcp/cli/auth.py` 97%, `mcp/cli/schema_cli.py` 96%, `mcp/yaml_out.py` 100%, total 97%.
   - Non-DB MCP regression suite (`test_sec_mcp_007.py`, `cli/`, `test_yaml_out.py`, `test_sec_mcp_004.py`, `test_sec_mcp_005.py`, `test_internal_client.py`, `test_lod_help.py`, `test_progressive_disclosure_errors.py`, `test_registry_isolation.py`, `test_metadata.py`, `test_schema_budget.py`): 106/106 passed (`-W error`). Raw logs in `unit-test-results.txt`.
