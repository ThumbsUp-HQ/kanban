# KAN-913 ([KB-LEMMA-WITNESS-03]) Round 2 Verification Handoff

- **Code Commit (`CODE_SHA`):** `8c07078b658be1913353cf4c5b0f019f43bbd731` (on top of integrated `7edd9a4a220b74261b32f5a01577d0f04fa6cdd2`; R1 commit `976cb6a75169888b31174e90822f6b458e4e5e39`)
- **Ticket-Scoped Diff:** `docs/qa/KAN-913/git-diff.patch` (R1 `976cb6a75^..976cb6a75` + R2 `7edd9a4a2..8c07078b658be1913353cf4c5b0f019f43bbd731` across the 9 KAN-913 production/test files)

## Turn-1 Primary Source Files

> Call `repo_read_file` directly on the listed paths below rather than unfiltered `repo_tree`.

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/security/lemmas/attenuation.py` | `L475-L564` | Documented root `session(depth=0)` -> `"admin"` exception (`mcp_keys.py:815-846`), `workspace_id` allowlist validation, and bound witness metadata |
| `kanban/security/lemmas/guards.py` | `L121-L163` | Fail-closed `X-KB-Scope-Workspace` handling when `session_factory is None` (via `_extract_scope_workspace_header`, rejecting cross-workspace header switches with `403 INSUFFICIENT_CAPABILITY`) |
| `kanban/security/lemmas/witness.py` | `L591-L680` | Constant-time UTF-8 `_compare_str_digest` for string `rls_tx_epoch` comparison and bound witness validation |
| `kanban/security/lemmas/receipts.py` | `L397-L450` | URL-encoded Base64/Base64URL secret variants (`_add_url_encoded_variants`) and fixed `pad_len=1` slice (`start_chars = pad_len + 1`, `end_trim = 1`) |
| `docs/qa/KAN-913/unit-test-results.txt` | `L1-L102` | Verbatim pytest (`166 passed`, `12 agent CLI passed`, `case3f passed`), `validate-lemmas` (`39/39 PROVEN`), and `98.05%` branch coverage logs |
| `docs/qa/KAN-913/build-check.txt` | `L1-L48` | Verbatim `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `secret_scan_gate --full-history` (`EXIT=0`) |

### Additional Modified and Test Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/security/lemmas/attenuation.py` | `L353-L394, L435-L472, L567-L648` | Documented dual-surface ephemeral union (`ephemeral_mcp_tokens.py`) and ephemeral `issued_at_mono_ns`/TTL <= 3600s |
| `kanban/security/lemmas/guards.py` | `L99-L118, L276-L305, L348-L440` | `credential_boundary.allows_workspace`, `token_scopes` clamping, `timing_floor(floor_ms=25.0)`, object ID conflict 422, and `fencing_token` reconciliation |
| `kanban/security/lemmas/witness.py` | `L217-L224, L249-L269, L352-L365, L499-L590, L681-L775, L776-L783, L928-L1012` | Lock-guarded `_CONSUMED_WITNESS_NONCES` replay check, `expected_lemma_id`/`expected_spec_sha256`, callable `in_transaction()`, recursive `CONJ` validation, and zero `None`-promotion in `combine_witnesses` |
| `kanban/security/lemmas/receipts.py` | `L516-L548, L610-L635, L755-L820, L821-L885, L886-L945, L1196-L1254` | Scanning all views (`serialized_json`, `unquoted_1`, `unquoted_2`, `unquoted_plus`) for Base64/Base64URL caller secrets, length-prefixed HMAC, fail-closed `master_kek=None`, TTL/reflected constants, and scalar/control-char checks |
| `kanban/tests/security/lemmas/test_wave_c3_attenuation_guards_receipts_witness.py` | `L672-L730, L731-L783, L787-L875, L876-L965, L966-L1052, L1785-L1835, L1836-L1880, L1883-L1909` | Zero-`database`-import AST gate, fail-closed raw `X-KB-Scope-Workspace` regressions (`credential_boundary=None`, `global` empty allowlist, control chars, oversized header, state mismatch, `session_factory is not None`), URL-encoded Base64 (`unquoted_1`/`unquoted_2`/`unquoted_plus`) and `pad_len=1` (`"5vbmNlP"`) regressions, and string `rls_tx_epoch` constant-time/non-ASCII tests |
| `agent/cli_commands/validate_lemmas.py` | `L790-L840` | Fallback `suite_failed_lemma` attribution (`L807-L817`) when DRT or AMEP cases fail so `COUNTEREXAMPLE` receipts satisfy `(verdict == "PROVEN") == (failed_lemma is None)` |
| `kanban/tests/security/lemmas/test_amep_attenuation.py` | `L196-L240` | Credential-bearing `docs_child` `ephemeral_token` fixture supplying mandatory `token_fingerprint_12` |
| `kanban/tests/security/lemmas/test_witness_and_guards.py` | `L445-L500` | Updated legacy `combine_witnesses` assertions so `None` `rls_tx_epoch`/`fencing_token` is never promoted to concrete values |
| `kanban/tests/api/admin/test_admin_lemmas.py` | `L295-L315` | Updated signed-receipt assertion (`L306`) to expect `False` when `master_kek=None` unless `require_hmac=False` |

## Round 2 Fixes Addressing RC R1 Defects

1. **Raw `X-KB-Scope-Workspace` spoof regression (`kanban/security/lemmas/guards.py:121-163`):**
   - When `app.state.session_factory` is `None`, `_resolve_admin_witness_workspace_id` now extracts `X-KB-Scope-Workspace` via `kanban.api.deps._extract_scope_workspace_header` (enforcing control-character and length bounds with `400 VALIDATION_FAILED`), enforces `_enforce_boundary_workspace(principal, header_ws)` (`403 CREDENTIAL_SCOPE_VIOLATION` for out-of-scope boundaries), and **fails closed with `403 INSUFFICIENT_CAPABILITY`** whenever `header_ws != principal.workspace_id` (even when `request.state.scoped_workspace_id` is set, `credential_boundary=None`, or `scope_tier="global"` with an empty allowlist).
   - Added `_assert_scope_workspace_header_fail_closed` (`test_wave_c3:672-783`) covering `credential_boundary=None`, `global` empty allowlist, matching workspace `200`, oversized header `400`, control-char CRLF injection `400`, state/header mismatch `403`, and the `session_factory is not None` branch (`guards.py:128-130`).

2. **URL-encoded Base64 caller-secret leak & `pad_len=1` slice (`kanban/security/lemmas/receipts.py:397-450,516-548`):**
   - Extracted `_add_url_encoded_variants` and generated single-, double-, lowercase-percent-, and plus-quoted variants for `b64_std`, `b64_url`, their unpadded forms, and inner slices.
   - Fixed unaligned Base64 inner slice bounds to `start_chars = (pad_len + 1) if pad_len > 0 else 0` and `end_trim = 1 if rem != 0 else 0`. For `len(raw_bytes) == 6` (`"nonce?"`), `pad_len=1` now produces `"5vbmNlP"` (7 chars, preserving the secret prefix).
   - Updated `_assert_no_caller_secret_leak` to scan all unique views `(serialized_json, unquoted_1, unquoted_2, unquoted_plus)` with both `_B64URL_SPAN_RE` and `_B64STD_SPAN_RE`.
   - Added `test_receipts_urlencoded_b64_and_pad_len_1_regression` (`test_wave_c3:1785-1880`) covering the RC R1 counterexample `quote(b64_std("nonce?>"))`, lowercase percent-encoding, double URL-encoding, `quote_plus`, `quote(urlsafe_b64encode(...))`, short-secret smuggling across `unquoted_1`/`unquoted_2`/`unquoted_plus`, and explicit `pad_len=1` `"5vbmNlP"` detection/scrubbing.

3. **Documented `attenuation.py` exceptions & low-severity `witness.py` hardening:**
   - Explicitly documented in `kanban/security/lemmas/attenuation.py:495-505` why root `session(depth=0, surface=None) -> "admin"` is permitted (`kanban/security/mcp_keys.py:815-846` for `kb_adm_*` introspection) while all non-session or `depth >= 1` parents are strictly blocked.
   - Explicitly documented in `kanban/security/lemmas/attenuation.py:353-360` why `ephemeral_token` and `workflow_execution` permit the read-only `ALLOWED_EPHEMERAL_TOOLS` union (`kanban/security/ephemeral_mcp_tokens.py:315-355,920-955` narrows per surface at introspection via `_compute_surface_tools`). `update_workpad` stays in `SURFACE_ALLOWED_TOOLS["agent"]` (legacy CLI shim parity noted in `mcp/AGENTS.md:4`).
   - Guarded `_CONSUMED_WITNESS_NONCES` membership check inside `with _CONSUMED_NONCES_LOCK:` (`witness.py:725-730`) and switched string `rls_tx_epoch` comparison to constant-time UTF-8 `_compare_str_digest` (`witness.py:611-621`), verified by `test_witness_string_epoch_constant_time_and_non_ascii_mismatch` (`test_wave_c3:1883-1909`).

## Verification Evidence (Pinned to `8c07078b658be1913353cf4c5b0f019f43bbd731`)

- **Unit & Integration Suites (`docs/qa/KAN-913/unit-test-results.txt`, all `EXIT=0`):**
  - `166 passed in 36.37s` (`-W error`, `--cov-branch`, `EXIT=0`) across `kanban/tests/security/lemmas/`, `kanban/tests/api/admin/test_admin_lemmas.py`, `kanban/tests/security/test_ephemeral_gate_token_ttl.py`, `kanban/tests/security/test_ephemeral_mcp_tokens.py`, `kanban/tests/security/test_mcp_keys.py`, and `mcp/tests/test_ephemeral_auth.py`.
  - `12 passed in 10.66s` (`--cov=agent.cli_commands.validate_lemmas --cov-branch`, `EXIT=0`) on `agent/tests/cli/test_validate_lemmas.py` (run separately because combining `--cov=agent.cli_commands.validate_lemmas` with DB tests under `pytest-cov 7.1.0` bypasses SQLAlchemy `asyncpg` error translation; upstream `pgvector` `avg` `SAWarning` noted).
  - `1 passed in 1.13s` (`-W error`, `EXIT=0`) on `kanban/tests/api/test_sec_domain_015.py -k case3f`.
  - `uv run kanban-agent validate-lemmas --drt-samples 32 --permutations 2` (`EXIT=0`, **`39/39 PROVEN | Canaries Killed: 47/47 | DRT: 256 samples (0 mismatches)`**, `spec_tree_sha256: 781194c7e305e562bbf9da9f31c169cd4457b33293274755eca29bb9435e54c3`).
- **Exact Combined Statement + Branch Coverage (`>= 95.0%` target on every modified module):**
  - `agent/cli_commands/validate_lemmas.py`: **99%** (`374` stmts / `2` miss, `106` branches / `4` partial; `474/480 = 98.75%`)
  - `kanban/security/lemmas/attenuation.py`: **99%** (`230` stmts / `1` miss, `114` branches / `1` partial; `342/344 = 99.42%`)
  - `kanban/security/lemmas/guards.py`: **98%** (`232` stmts / `2` miss, `106` branches / `4` partial; `332/338 = 98.22%`)
  - `kanban/security/lemmas/receipts.py`: **98%** (`510` stmts / `9` miss, `210` branches / `8` partial; `703/720 = 97.64%`)
  - `kanban/security/lemmas/witness.py`: **97%** (`535` stmts / `13` miss, `204` branches / `7` partial; `719/739 = 97.29%`)
  - **Combined Total (all 5 modified production modules):** **`2570/2621 = 98.05%`**
- **Static Checks, Import Boundaries & Hygiene (`docs/qa/KAN-913/build-check.txt`, all `EXIT=0`):**
  - `ruff check`, `ruff format --check` (9 files), `mypy` (11 files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes.py --all`, and `secret_scan_gate.py --full-history` all passed with `EXIT=0`.
- **Specialist Reviews:**
  - `docs/qa/KAN-913/ui-specialist-review.md`: `N/A - Non-UI Security Lemma Ticket (KAN-913)`.
  - `docs/qa/KAN-913/api-specialist-review.md`: Refreshed Round 2 `backend-architect` `Status: APPROVED` review attached covering `CODE_SHA` `8c07078b658be1913353cf4c5b0f019f43bbd731` and all R2 remediations (`guards.py`, `receipts.py`, `attenuation.py`, `witness.py`, and regression tests).
