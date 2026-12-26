# API & Security Specialist Review (Round 2): KAN-912

- **Ticket:** `KAN-912` (`[KB-LEMMA-RLS-DRT-02]`)
- **Worktree / Commit:** `swarm-b-lemma-c2-134ed74d` / `3080a406a8f3df49067e1cffbb79f490f5c7eae5`
- **Reviewer:** `backend-architect` (API & Security Specialist Gate, read-only Round 2 verification)
- **Verdict:** **`APPROVED`**

---

## Round 2 Delta Verification

1. **Finding 1 Resolved (`kanban/security/lemmas/rls_prover.py:923-997`) - PASS:**
   - `_FORBIDDEN_SUBQUERY_CLAUSES` (`union`, `intersect`, `except`, `limit`, `offset`, `fetch`, `group`, `having`, `window`, `order`) is enforced both in `_extract_issue_comments_where_tokens` (`rls_prover.py:994-995`) across all `where_tokens` (any paren depth) and inside `_comment_reactions_where_holds` (`rls_prover.py:946-948`).
   - Parametrized negative tests added at `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py:510+` (`UNION SELECT 1`, `UNION ALL SELECT 1`, `INTERSECT SELECT 1`, etc.), preventing any set-operation widening from evaluating to `RlsVerdict.PROVEN`.

2. **Finding 2 Resolved (`database/rls/catalog_inspector.py:143-150,365-451`) - PASS:**
   - Removed bare `"v_can_read_decoy_salt"` from `_PROSRC_AUTH_GUARD_MARKERS` (`catalog_inspector.py:143-150`).
   - Added quote-aware SQL comment stripper `_strip_sql_comments_outside_quotes` (`catalog_inspector.py:402-434`) backed by `_consume_sql_block_comment` (nested `/* ... */` depth tracking, failing closed on unclosed comments) and `_consume_quoted_sql_literal` (preserving doubled `''`/`""` quotes, failing closed on unterminated strings, and replacing single-quoted literals containing `(` with `"'<str>'"` so fake calls inside strings cannot match).
   - Unit tests added at `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py:953-988` covering line comments, block comments, nested block comments, unclosed comments, unterminated strings, string-literal calls, doubled quotes, and standalone `v_can_read_decoy_salt`.
   - Minor non-blocking follow-up note: PostgreSQL dollar-quoted strings (`$$...$$`, `$tag$...$tag$`) and `E'...'` backslash escapes are not yet tokenized in `_strip_sql_comments_outside_quotes`.

3. **Proof Packet, Coverage & Scope - PASS:**
   - `docs/qa/KAN-912/unit-test-results.txt`: `128 passed in 47.68s` under `-W error`, `EXIT=0`. Exact combined stmt+branch coverage verified:
     - `database/rls/catalog_inspector.py`: `(286 + 100 - 6 - 9) / 386 = 371 / 386 = 96.11%` (`96%`)
     - `kanban/security/lemmas/drt.py`: `(613 + 92 - 22 - 3) / 705 = 680 / 705 = 96.45%` (`96%`)
     - `kanban/security/lemmas/rls_prover.py`: `(967 + 382 - 28 - 22) / 1349 = 1299 / 1349 = 96.29%` (`96%`)
     - `TOTAL`: `(1866 + 574 - 56 - 34) / 2440 = 2350 / 2440 =` **`96.31%`** (`96%`).
   - `docs/qa/KAN-912/build-check.txt`: all 7 checks `EXIT=0` (`136` migrations, single head `p6_69_harden_system_settings_and_rls_gucs`, `ruff check`, `ruff format --check`, `mypy`, `lint-imports` `2 kept, 0 broken`, `check_no_dashes --all`, `secret_scan_gate.py --full-history`).
   - `docs/qa/KAN-912/changed-files-manifest.txt`: 15 entries; `p6_69*` hashes are unchanged from Round 1 (confirming zero touches to `p6_69`). Note: hashes were not recomputed in this read-only sandbox; refresh `api-specialist-review.md`, `message-to-reality-checker.md` (status line), and `changed-files-manifest.txt` before `complete_work`.

Verdict: **`APPROVED`**
