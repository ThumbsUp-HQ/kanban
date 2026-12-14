# UI/UX Specialist Gate Review - KAN-677 (SEC-MCP-007 / CWE-319)

- **Ticket:** `KAN-677` (`[SEC-MCP-007][MEDIUM] CLI Cleartext HTTP Auth Transport, Credential Symlink TOCTOU/TOML Injection, Unintended @-File Read, and JSON Redaction Bypass`, CWE-319)
- **Evaluated Commit:** `836f663fbbfe9656676f882ac8de3f9a952bbe1c` (`main`)
- **Specialist Role:** `ux-architect` (Native Read-Only Custom Subagent - API + UI Dual Specialist Gate)
- **UI Asset / Layout Mutation Scope:** None (MCP CLI and YAML/JSON output sanitizer hardening only; zero `kanban/web/` files modified)
- **Verdict:** **APPROVED**

---

## 1. Artifacts Inspected Directly From Disk

1. `mcp/cli/auth.py` (lines 1-548; specifically `validate_cli_url` at lines 49-98, `_format_toml_basic_string` and `_format_toml_key` at lines 100-138, `O_NOFOLLOW` + `fstat`/`fchmod` hardening in `load_credentials` and `save_credentials` at lines 183-283, and HTTPS + OAuth PKCE `state` verification in `auth_login` and `auth_status` at lines 328-534)
2. `mcp/cli/schema_cli.py` (lines 1-1126; specifically `_PROSE_FIELD_NAMES`, `_AT_FILE_ARRAY_FIELD_NAMES`, and `_STRUCTURED_FIELD_NAMES` at lines 46-80, `_parse_structured_value` at lines 109-136, `_normalize_parsed_arguments` at lines 458-558, pre-serialization `redact_secrets` in `execute_tool_action` at lines 939-979, and clean `Security error:` stderr handling in `parse_and_execute_cli` at lines 1055-1081)
3. `mcp/yaml_out.py` (lines 1-185; specifically `_SECRET_KEY_NAMES` and `redact_secrets` at lines 21-70)
4. `mcp/tests/test_sec_mcp_007.py` (lines 1-877)
5. `docs/qa/KAN-677/git-diff.patch` (lines 1-1497)
6. `docs/qa/KAN-677/contract-sample.json` (lines 1-64)

---

## 2. CLI / Agent UX & Output Contract Compatibility

### 2.1 Ergonomic `@handle` Mentions vs. `@file.md` Prose Expansion
- **Elimination of False `File not found` Errors on `@handle` Arguments:** Previously (`docs/qa/KAN-677/git-diff.patch` lines 483-521), `_normalize_parsed_arguments` treated every `@`-prefixed string or array item as a local file path. Passing `--assignees @alice`, `--query @bob`, `--handle @sec_admin`, or `--summary "@alice review"` triggered confusing `File not found` errors (or unintended local file disclosure if a matching path existed).
- **Scoped Prose & Structured `@file` Support Preserved 100%:**
  - `mcp/cli/schema_cli.py` lines 46-80 and 500-550 now scope `@path` and `-` stdin reads strictly to `_PROSE_FIELD_NAMES` (`description`, `description_markdown`, `plan_markdown`, `comment_markdown`, `summary_markdown`, `content`, `body`, `body_markdown`, `workpad`, `script_source`, `system_instructions_md`), `_STRUCTURED_FIELD_NAMES` (`verification_proof`, `children`, `blueprint`, `settings`, `params`, `custom_fields`), and `_AT_FILE_ARRAY_FIELD_NAMES` (`labels`, `labels_add`, `labels_remove`, `children`), alongside explicit `--<field>-file` flags (lines 220-224, 243-247, 266-294, 478-488).
  - Operator and agent workflows such as `--description-markdown @prose.md`, `--plan-markdown @plan.md`, `docs create --content @guide.md`, and `--labels @labels.json` work identically, while `--assignees @alice`, `--query @bob`, `--identifier`, `--summary`, and `--handle` remain literal strings (`docs/qa/KAN-677/contract-sample.json` lines 21-41; `mcp/tests/test_sec_mcp_007.py` lines 161-191, 437-504, 649-661).

### 2.2 Non-Secret Concurrency, Pagination & Confirmation Tokens Preserved Across YAML, `--json`, and `--jsonl`
- `mcp/cli/schema_cli.py` lines 939-976 applies `redact_secrets(...)` prior to `json.dumps(...)` in `--json`, `--jsonl` (including multi-page cursor streaming loops at lines 943 and 961), and raw string output (line 973), achieving 100% redaction parity with default `dump_yaml(res)`.
- Because `_SECRET_KEY_NAMES` (`mcp/yaml_out.py` lines 21-49) matches exact normalized credential field names (`secret`, `client_secret`, `api_key`, `access_token`, `refresh_token`, `id_token`, `token`, `auth_token`, `bearer_token`, `session_token`, `password`, `signing_secret`, `webhook_secret`, `private_key`, `secret_key`, `authorization`, `x-api-key`, `x-kb-subject-token`, `credential`, `passphrase`, etc.) rather than broad suffix wildcards, non-secret operational tokens required by CLI pipelines and MCP consumers remain 100% intact across YAML, `--json`, and `--jsonl`:
  - `fencing_token` (optimistic concurrency control)
  - `next_cursor` and `page_token` (pagination)
  - `confirmation_token` (2-stage Admin destructive confirmation)
  - `color_token` (Sticky color token) and `token_kind` (`docs/qa/KAN-677/contract-sample.json` lines 42-63; `mcp/tests/test_sec_mcp_007.py` lines 194-242, 505-625).

### 2.3 Actionable Transport Error Diagnostics, OAuth PKCE Callback UX & Lossless Credential Storage
- **Clear Remote Cleartext HTTP Rejection Without Traceback Noise:**
  - `validate_cli_url` (`mcp/cli/auth.py` lines 49-98) allows `https://` for all hosts and `http://` strictly for loopback hosts (`localhost`, `127.0.0.1`, `127.0.0.0/8`, `::1`, `[::1]`), preserving zero-friction local `http://localhost:8080` defaults (`resolve_config`, line 306).
  - Remote `http://` URLs emit a direct, actionable message explaining that `https://` is required for remote hosts while `http://` is permitted on loopback (`mcp/cli/auth.py` lines 80-84), and `parse_and_execute_cli` (`mcp/cli/schema_cli.py` lines 1074-1076) formats `"Security error: <reason>"` to `sys.stderr` and returns exit code `2` (`mcp/tests/test_sec_mcp_007.py` lines 249-292, 638-648).
- **Improved OAuth 2.1 PKCE Callback Prompt & CSRF `state` Verification:**
  - `auth_login` (`mcp/cli/auth.py` lines 407-481) generates a 256-bit `oauth_state`, accepts either a bare authorization code or a pasted full callback URL (`"After approving, enter the authorization code (or full callback URL) below:"`, line 420), validates `state` via `secrets.compare_digest` (lines 448, 471), and prints clear human-readable failure messages on missing/mismatched `state` or OAuth `error=` callbacks (`mcp/tests/test_sec_mcp_007.py` lines 97-116, 293-362).
- **Atomic `0600` Credential Persistence:**
  - `load_credentials` and `save_credentials` (`mcp/cli/auth.py` lines 100-138, 183-283) enforce `O_NOFOLLOW`, regular-file `S_ISREG`, `0o700` config dir / `0o600` credential file permissions, and lossless single-line TOML string/key escaping, preventing symlink clobbering or TOML corruption when tokens contain quotes, backslashes, or control characters (`mcp/tests/test_sec_mcp_007.py` lines 148-160, 364-435, 756-775).

---

## 3. UI Component, Styling & Accessibility Non-Regression Check

- Inspection of `docs/qa/KAN-677/git-diff.patch` (lines 1-1497) confirms commit `836f663fbbfe9656676f882ac8de3f9a952bbe1c` touches only `mcp/cli/auth.py`, `mcp/cli/schema_cli.py`, `mcp/yaml_out.py`, and `mcp/tests/test_sec_mcp_007.py`.
- Zero web frontend React/TypeScript components, CSS stylesheets, design tokens, theme variables, ARIA attributes, or static SPA assets under `kanban/web/` were modified (`visual_screenshots`: N/A).

---

## 4. Gate Verdict

**APPROVED** - Commit `836f663fbbfe9656676f882ac8de3f9a952bbe1c` closes `SEC-MCP-007` (`CWE-319`) cleanly, improves CLI ergonomics by keeping `@handle` mentions literal on non-prose arguments while preserving `@file.md` prose inputs, redacts credentials across `--json` and `--jsonl` without disturbing `fencing_token`/`next_cursor`/`page_token`/`confirmation_token`, enforces HTTPS with clear exit-code-2 diagnostics on non-loopback hosts, hardens `credentials.toml` against symlink TOCTOU and TOML injection, and introduces zero UI regressions.
