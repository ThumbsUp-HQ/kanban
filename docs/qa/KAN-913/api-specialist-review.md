Status: APPROVED

# API & Security-Lemma Specialist Review (Round 2) - KAN-913

- **Ticket:** `KAN-913` (`[KB-LEMMA-WITNESS-03]`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan913-36a6d1f7`
- **Reported Worktree Commit:** `68903541ee3934ab7405bcc5e90ddcaf48cfd8f7` (code SHA in raw logs: `8c07078b658be1913353cf4c5b0f019f43bbd731`)

## 1. Round 1 Remediation Verification Against Live Source

1. **Fail-Closed `X-KB-Scope-Workspace` Without `session_factory` (`kanban/security/lemmas/guards.py:121-163`) - PASS:**
   - When `app.state.session_factory` is `None`, `_resolve_admin_witness_workspace_id` extracts `X-KB-Scope-Workspace` via `kanban.api.deps._extract_scope_workspace_header` (verified live at `kanban/api/deps.py:240-261`, rejecting ASCII control characters `< 0x20` / `0x7F` and oversized headers with `400 VALIDATION_FAILED`), parses the UUID (`400 VALIDATION_FAILED` on invalid format), enforces `_enforce_boundary_workspace(principal, header_ws)` (`403 CREDENTIAL_SCOPE_VIOLATION`), and fails closed with `403 INSUFFICIENT_CAPABILITY` whenever `header_ws != principal.workspace_id`.
   - This blocks header-based cross-workspace switching even when `credential_boundary` is `None`, `scope_tier == "global"` with an empty allowlist, or `request.state.scoped_workspace_id` is set.
   - Regression tests verified in `kanban/tests/security/lemmas/test_wave_c3_attenuation_guards_receipts_witness.py:672-783` (`_assert_scope_workspace_header_fail_closed`) covering `credential_boundary=None`, `global` empty allowlist, matching workspace `200`, oversized header `400`, CRLF header injection `400`, state/header mismatch `403`, and the `session_factory is not None` membership branch.

2. **URL-Encoded Base64 Caller-Secret Scrubbing & `pad_len=1` Slice Fix (`kanban/security/lemmas/receipts.py:397-450, 516-548`) - PASS:**
   - `_add_url_encoded_variants` (`receipts.py:397-410`) emits uppercase, lowercase, double-encoded, and `quote_plus` variants for raw secrets, `b64_std`, `b64_url`, unpadded forms, and unaligned inner slices.
   - Unaligned Base64 inner slice bounds are fixed to `start_chars = (pad_len + 1) if pad_len > 0 else 0` and `end_trim = 1 if rem != 0 else 0`. For a 6-byte secret (`"nonce?"`), `pad_len=1` produces `"5vbmNlP"` (7 chars, verified mathematically on 6-bit quantum boundaries and tested directly).
   - `_assert_no_caller_secret_leak` (`receipts.py:516-548`) checks raw, encoded variants, `unquoted_1`, `unquoted_2`, and `unquoted_plus`, and scans all unique views `(serialized_json, unquoted_1, unquoted_2, unquoted_plus)` with both `_B64URL_SPAN_RE` and `_B64STD_SPAN_RE` across all 4 alignment offsets (`_b64_token_contains_secret`), catching `< 6`-byte smuggled secrets as well.
   - Regression coverage verified in `test_receipts_urlencoded_b64_and_pad_len_1_regression` (`test_wave_c3:1785-1880`).

3. **Documented `attenuation.py` Exceptions (`kanban/security/lemmas/attenuation.py`) - PASS:**
   - Root `session(depth=0, surface=None) -> "admin"` exception (`attenuation.py:504-514`) is explicitly documented and grounded in `kanban/security/mcp_keys.py:815-846` (`kb_adm_*` introspection); non-session parents and `depth >= 1` sessions remain strictly blocked from escalating to `"admin"`.
   - Dual-surface ephemeral tool union (`attenuation.py:353-360`) is explicitly documented and grounded in `kanban/security/ephemeral_mcp_tokens.py:310-347, 926-955`, which persists dual-surface read-only tokens and narrows per surface via `_compute_surface_tools`.

4. **Lock-Guarded Replay Check & Constant-Time String Epoch Comparison (`kanban/security/lemmas/witness.py`) - PASS:**
   - `_CONSUMED_WITNESS_NONCES` membership check executes under `with _CONSUMED_NONCES_LOCK:` inside `assert_bound` (`witness.py:731-735`).
   - String `rls_tx_epoch` comparison inside `_assert_session_epoch` (`witness.py:615-619`) uses UTF-8 constant-time `_compare_str_digest`, preserving strict type equality (`type(live_epoch) is type(self.rls_tx_epoch)`).
   - Verified by `test_witness_string_epoch_constant_time_and_non_ascii_mismatch` (`test_wave_c3:1883-1909`).

## 2. QA Evidence Packet & Coverage Arithmetic (`docs/qa/KAN-913/`)

- **`unit-test-results.txt` (pinned to `8c07078b658be1913353cf4c5b0f019f43bbd731`):**
  - Core lemma & security suites (`-W error --cov-branch`): `166 passed in 36.37s`, `EXIT=0`.
  - Agent CLI suite (`agent/tests/cli/test_validate_lemmas.py --cov-branch`): `12 passed in 10.66s`, `EXIT=0` (run separately with upstream `pgvector`/`sqlalchemy` `GenericFunction` `SAWarning` cause documented).
  - Cross-check (`kanban/tests/api/test_sec_domain_015.py -k case3f -W error`): `1 passed, 6 deselected in 1.13s`, `EXIT=0`.
  - CLI self-check (`uv run kanban-agent validate-lemmas --drt-samples 32 --permutations 2`): `39/39 PROVEN | Canaries Killed: 47/47 | DRT: 256 samples (0 mismatches)`, `EXIT=0` (consistent with this branch base prior to `KAN-911` R2 expanding canaries to `50`).
- **Exact Combined Statement + Branch Coverage Verified:**
  - `agent/cli_commands/validate_lemmas.py`: `474/480 = 98.75%` (reported `99%`).
  - `kanban/security/lemmas/attenuation.py`: `342/344 = 99.42%` (reported `99%`).
  - `kanban/security/lemmas/guards.py`: `332/338 = 98.22%` (reported `98%`).
  - `kanban/security/lemmas/receipts.py`: `703/720 = 97.64%` (reported `98%`).
  - `kanban/security/lemmas/witness.py`: `719/739 = 97.29%` (reported `97%`).
  - **Combined Total (all 5 modified production modules):** **`2570/2621 = 98.05%`**.
- **`build-check.txt` (pinned to `8c07078b658be1913353cf4c5b0f019f43bbd731`):** `6/6` checks report `EXIT=0` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports` `2 kept, 0 broken`, `check_no_dashes.py --all`, `secret_scan_gate.py --full-history`).
- **`git-diff.patch`:** Clean ticket-scoped header listing R1 `976cb6a75169888b31174e90822f6b458e4e5e39` and R2 `8c07078b658be1913353cf4c5b0f019f43bbd731` across the 9 `KAN-913` files.
- **`message-to-reality-checker.md`:** Zero `"Pending"` placeholders; accurately summarizes all Round 2 fixes.
- **`ui-specialist-review.md`:** `N/A - Non-UI Security Lemma Ticket (KAN-913)`.
- **`changed-files-manifest.txt`:** 15 `sha256sum` entries covering the 9 repo files plus 6 `docs/qa/KAN-913/*` artifacts.

## 3. Non-Blocking Coordinator Follow-Ups

1. **Refresh Packet Metadata After Writing This Review:** After saving this Round 2 review to `docs/qa/KAN-913/api-specialist-review.md`, update the specialist review bullet at the bottom of `docs/qa/KAN-913/message-to-reality-checker.md` and regenerate `docs/qa/KAN-913/changed-files-manifest.txt`.
2. **Commit Parity Check:** Verify `git diff 8c07078b658be1913353cf4c5b0f019f43bbd731..68903541ee3934ab7405bcc5e90ddcaf48cfd8f7` touches only `docs/qa/KAN-913/` artifacts.
3. **Optional Future Hardening (`guards.py:132-162`):** When `session_factory is None` and `X-KB-Scope-Workspace` equals `principal.workspace_id` while `request.state.scoped_workspace_id` differs, `resolved_ws` currently returns `scoped_ws`.
4. **Optional Future Hardening (`receipts.py:521-523`):** Consider adding `urllib.parse.unquote_plus(unquoted_1)` if double-URL-encoded `+` smuggling ever needs explicit coverage beyond single `unquote_plus` and double `unquote`.
5. **Turn-1 Range Conciseness:** Split any `>95`-line ranges in `message-to-reality-checker.md` (`receipts.py` `L755-L945`, `test_wave_c3` `L787-L1052`) if regenerating the handoff.

Verdict: APPROVED
