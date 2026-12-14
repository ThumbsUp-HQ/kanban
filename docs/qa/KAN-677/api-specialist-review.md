# API Specialist Gate Review: KAN-677 (SEC-MCP-007 / CWE-319)

- **Ticket:** `KAN-677` (`[SEC-MCP-007][MEDIUM] CLI Cleartext HTTP Auth Transport, Credential Symlink TOCTOU/TOML Injection, Unintended @-File Read, and JSON Redaction Bypass`)
- **Vulnerability Class:** `CWE-319` (Cleartext Transmission of Sensitive Information), plus Symlink TOCTOU (`CWE-367`), TOML Injection (`CWE-74`), Arbitrary File Read (`CWE-73`), and Credential Redaction Bypass (`CWE-200`)
- **Evaluated Commit:** `836f663fbbfe9656676f882ac8de3f9a952bbe1c` (merged on `main`)
- **Modules Under Review:** `mcp/cli/auth.py`, `mcp/cli/schema_cli.py`, `mcp/yaml_out.py`
- **Specialist Role:** `backend-architect` (API & MCP Transport Security Gate)
- **Verdict:** `APPROVED`

---

## 1. Executive Summary

Commit `836f663fbbfe9656676f882ac8de3f9a952bbe1c` closes all five sub-vectors of `SEC-MCP-007` fail-closed across the `kanban-cli` MCP client and output serializers without breaking 1:1 MCP tool parity, legitimate `@file` prose workflows, or operational token fields (`fencing_token`, `next_cursor`, `page_token`, `confirmation_token`).

All three touched production modules exceed the `>=95%` unit test coverage mandate (`mcp/cli/auth.py` at `97%`, `mcp/cli/schema_cli.py` at `96%`, `mcp/yaml_out.py` at `100%`; `97%` combined across `981` statements and `420` branches), with `47 passed` in the focused CLI/YAML security suite and `106 passed` across the non-DB MCP regression suite under `-W error`, while strictly preserving `mcp/` zero-`database/` import isolation.

---

## 2. Forensic Security & Architecture Audit

### 2.1 Fail-Closed Closure of `SEC-MCP-007`

1. **HTTPS Transport Enforcement & Redirect Downgrade Prevention (`mcp/cli/auth.py:41, 49-98, 336-350, 363-365, 493-517`):**
   - `validate_cli_url` (`mcp/cli/auth.py:49-98`) enforces `https://` for all remote hosts and permits cleartext `http://` strictly for loopback hosts (`localhost`, `127.0.0.1`, `::1`, `[::1]`, or `ipaddress.ip_address(host).is_loopback`), matching `KanbanApiClient(mode="cli_remote")` (`mcp/internal_client.py:167-190`). Empty URLs, missing schemes, unsupported schemes (`ftp://`), missing hosts, and non-loopback `http://` hosts (`http://example.com`, `http://0.0.0.0:8080`, `http://[::2]:8080`, `http://localhost.evil.com`, `http://127.0.0.1.nip.io`) raise `ValueError` fail-closed.
   - `auth_login` (`mcp/cli/auth.py:336-339`) validates both `url` and any pre-supplied `client.base_url` prior to `save_credentials` or network transmission, validates RFC 8628 `verification_uri` / `verification_uri_complete` returned by `/oauth/device/authorize` (`mcp/cli/auth.py:363-365`), and sets `follow_redirects=False` (`mcp/cli/auth.py:348`).
   - `auth_status` (`mcp/cli/auth.py:493-517`) validates both `config.url` and `client.base_url` before constructing `Authorization: Bearer ...` requests and sets `follow_redirects=False` (`mcp/cli/auth.py:516`).
   - `parse_and_execute_cli` (`mcp/cli/schema_cli.py:1065-1076`) translates `ValueError` from `auth_login` and `auth_status` into a clean `Security error: ...` message on `sys.stderr` with exit code `2`.

2. **OAuth 2.1 PKCE CSRF `state` Generation & Constant-Time Verification (`mcp/cli/auth.py:408-474`):**
   - Generates a 256-bit `oauth_state = secrets.token_urlsafe(32)` alongside PKCE `S256` `code_verifier` and includes `&state={oauth_state}` in `/oauth/authorize` (`mcp/cli/auth.py:408-417`).
   - When callback URLs or query parameter strings are supplied (`mcp/cli/auth.py:431-456`), rejects `error=` responses, missing/blank `state`, mismatched `state` (verified via `secrets.compare_digest` at `mcp/cli/auth.py:448`), and missing/blank `code` before `/oauth/token` is ever contacted.
   - Also verifies `tok_data["state"]` via `secrets.compare_digest` if echoed in the `/oauth/token` JSON response (`mcp/cli/auth.py:471-473`).

3. **Credential File Symlink TOCTOU Elimination & Safe TOML Serialization (`mcp/cli/auth.py:100-138, 183-283`):**
   - `save_credentials` (`mcp/cli/auth.py:233-283`) rejects symlinked `cfg_dir` (`mcp/cli/auth.py:236-238`), enforces `0o700` on `cfg_dir`, opens `credentials.toml` atomically with `os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW` and mode `0o600` (`mcp/cli/auth.py:259-266`, rejecting live and dangling symlinks with `errno.ELOOP`), verifies `stat.S_ISREG(os.fstat(fd).st_mode)`, locks permissions on the open descriptor via `os.fchmod(fd, 0o600)` (`mcp/cli/auth.py:268-279`), and writes through `os.fdopen(fd, "w", encoding="utf-8")`.
   - `load_credentials` (`mcp/cli/auth.py:183-231`) opens `credentials.toml` with `os.O_RDONLY | os.O_NOFOLLOW` (`mcp/cli/auth.py:192-202`), validates `stat.S_ISREG` and `(st_mode & 0o077) == 0` on the open descriptor via `os.fstat(fd)` (`mcp/cli/auth.py:204-222`), and parses TOML from `os.fdopen(fd, ...)` with zero path-reopen TOCTOU window.
   - `_format_toml_basic_string` and `_format_toml_key` (`mcp/cli/auth.py:100-138`) reject UTF-16 lone surrogates (`0xD800..0xDFFF`) and empty keys, escape `\`, `"`, `\b`, `\t`, `\n`, `\f`, `\r`, and all control bytes (`0x00..0x1F`, `0x7F` -> `\uXXXX`), and `save_credentials` rejects non-finite floats (`math.isfinite`, `mcp/cli/auth.py:252-255`), neutralizing TOML section/key/value injection.

4. **Strict Scoping of `@`-Prefixed File Reads (`mcp/cli/schema_cli.py:46-80, 109-136, 500-550`):**
   - String arguments (`mcp/cli/schema_cli.py:540-549`) invoke `_read_file_or_stdin` on `-` or `@path` **only** when `prop_name in _PROSE_FIELD_NAMES` (`description`, `description_markdown`, `plan_markdown`, `comment_markdown`, `summary_markdown`, `content`, `body`, `body_markdown`, `workpad`, `script_source`, `system_instructions_md`). Non-prose string fields (`summary`, `title`, `identifier`, `query`, `handle`, `principal`) keep `@handle` and `@/etc/passwd` literal while still enforcing `assert_no_surrogates`.
   - Array arguments (`mcp/cli/schema_cli.py:501-530`) set `allow_at_file = prop_name in _STRUCTURED_FIELD_NAMES or prop_name in _AT_FILE_ARRAY_FIELD_NAMES` (`labels`, `labels_add`, `labels_remove`, `children`, `verification_proof`, `blueprint`, `settings`, `params`, `custom_fields`). Non-allowlisted array fields (`assignees`, `identifiers`, `states`, `modules`) pass `allow_at_file=False` to `_parse_structured_value` (`mcp/cli/schema_cli.py:109-115`), keeping `@alice` and `@/etc/passwd` strictly literal across both list and single-string inputs.

5. **Pre-Serialization Secret Redaction in `--json`, `--jsonl`, and `str` Modes (`mcp/yaml_out.py:21-69`, `mcp/cli/schema_cli.py:939-978`):**
   - `_SECRET_KEY_NAMES` (`mcp/yaml_out.py:21-49`) covers `25` exact lowercase credential field names (`secret`, `client_secret`, `bind_dn_password`, `encrypted_secret_blob`, `wrapped_dek`, `api_key`, `wrapped_api_key`, `api_key_nonce`, `access_token`, `refresh_token`, `id_token`, `token`, `auth_token`, `bearer_token`, `session_token`, `password`, `signing_secret`, `webhook_secret`, `private_key`, `secret_key`, `authorization`, `x-api-key`, `x-kb-subject-token`, `credential`, `passphrase`), while `redact_secrets` (`mcp/yaml_out.py:52-69`) applies `scrub_text` recursively to all free-text string values.
   - `execute_tool_action` (`mcp/cli/schema_cli.py:939-976`) applies `redact_secrets(...)` prior to `json.dumps(...)` on initial `--jsonl` page items (`line 943`), paginated cursor `--jsonl` items (`line 961`), list `--jsonl` items (`line 967`), scalar/object `--jsonl` outputs (`line 969`), `--json` outputs (`line 971`), and raw `str` outputs (`line 973`), matching `dump_yaml` (`line 975`).
   - Because dictionary key matching is exact (`k.lower() in _SECRET_KEY_NAMES`), non-secret operational tokens (`fencing_token`, `next_cursor`, `page_token`, `confirmation_token`, `color_token`, `token_kind`) are preserved verbatim (`mcp/tests/test_sec_mcp_007.py:194-242, 582-624`).

---

## 3. MCP CLI / YAML Wire Contract & Import Isolation Audit

1. **Zero `database/` Import Invariant (`PASS`):** Verified all imports across `mcp/cli/auth.py`, `mcp/cli/schema_cli.py`, `mcp/yaml_out.py`, and `mcp/tests/test_sec_mcp_007.py`. Zero direct or indirect `database.*` imports exist in `mcp/`, preserving strict `mcp` -> `kanban` -> `database` module layering (`mcp/AGENTS.md`).
2. **1:1 MCP Tool & CLI Surface Stability (`PASS`):** All `24` MCP tools across `/mcp/agent`, `/mcp/docs`, and `/mcp/admin`, standalone binaries (`kanban-cli`, `kanban-cli-agent`, `kanban-cli-docs`, `kanban-cli-admin`), `kebab-case` and `snake_case` flag aliases, `--<field>-file` sibling flags, `--filter` predicate compilation, `--lod`, `InlineSafeDumper` compact YAML formatting, and cursor-paginated `--jsonl` streaming retain 100% backward-compatible wire behavior (`mcp/tests/cli/test_kanban_cli_parity.py`, `docs/qa/KAN-677/contract-sample.json:1-64`).

---

## 4. Test Evidence & Coverage Verification

Verified directly from `mcp/tests/test_sec_mcp_007.py` (`877` lines) and `docs/qa/KAN-677/unit-test-results.txt` (`70` lines):

- **Focused Security + CLI + YAML Run (`-W error`):** `47 passed in 7.87s` (`0` failures, `0` warnings):
  - `mcp/tests/test_sec_mcp_007.py`: `10 passed` (covering HTTPS/loopback URL validation, PKCE state generation and mismatch/missing/error rejection, live and dangling symlink `O_NOFOLLOW` + `fchmod(0o600)` enforcement, symlinked config dir rejection, TOML control-char/quote/newline/section injection neutralization, concurrent `save_credentials` thread pool safety, `@file` blocking on `assignees`/`identifier`/`identifiers`/`query`/`handle`/`summary`/`title`, and `--json`/`--jsonl` secret redaction + non-secret token preservation)
  - `mcp/tests/cli/test_kanban_cli_auth_and_io.py`: `18 passed`
  - `mcp/tests/cli/test_kanban_cli_parity.py`: `11 passed`
  - `mcp/tests/test_yaml_out.py`: `8 passed`
- **Non-DB MCP Full Regression Suite (`-W error`):** `106 passed in 3.11s`
- **Module Coverage:**
  - `mcp/cli/auth.py`: **`97%`** (`344` statements, `7` missed, `114` branches, `5` partial)
  - `mcp/cli/schema_cli.py`: **`96%`** (`555` statements, `14` missed, `266` branches, `19` partial)
  - `mcp/yaml_out.py`: **`100%`** (`82` statements, `0` missed, `40` branches, `0` partial)
  - **Total:** **`97%`** (`981` statements, `21` missed, `420` branches, `24` partial)

---

## 5. Gate Decision

- **Status:** `APPROVED`
- **Blocking Findings:** None (`0` open issues).
- **Sign-Off:** Commit `836f663fbbfe9656676f882ac8de3f9a952bbe1c` closes `SEC-MCP-007` (`CWE-319`) fail-closed with `97%` combined statement/branch coverage, strict zero-`database/` MCP layering, and 100% CLI/YAML wire-contract non-regression.
