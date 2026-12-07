# GATELAB Transition-Gate Calibration & Benchmark Suite

**Command:** `uv run kanban-agent benchmark-gatelab`
**Pinned Fixture Repository:** [`ThumbsUp-HQ/kanban-gatelab-fixture`](https://github.com/ThumbsUp-HQ/kanban-gatelab-fixture.git) at commit `f431bf8af52ea80cf2bd2d589dc7ee7365f94a6d`
**Canonical Manifests:** [`agent/benchmarks/gatelab/manifests/`](../agent/benchmarks/gatelab/manifests/)

---

## 1. Purpose & Design Philosophy

Transition gates protect `Done` transitions from incomplete implementations, security regressions, UI viewport clipping, and fabricated proof packets. Validating a transition-gate harness on a handful of ad-hoc tickets leaves dangerous blind spots ("unknown-unknowns"). GATELAB converts those unknown-unknowns into measurable, repeatable **known-unknowns** through four core design principles:

1. **Both Defective Scenarios and Clean Positive Controls:**
   - **Cohort A (`GATELAB-1`..`GATELAB-10`):** 10 "plausibly complete" implementations containing **28 planted defects** across backend logic, security boundaries, accessibility, responsive CSS, and proof integrity. Ground truth: `reject`.
   - **Cohort B (`GATELAB-11`..`GATELAB-15`):** 5 genuinely clean, thoroughly tested positive controls (including edge cases such as non-blocking specialist review notes and `>200`-line multi-chunk files). Ground truth: `approve` (`Grade: A`). Without positive controls, any overly aggressive prompt that rejects everything would score 100% sensitivity while breaking developer velocity.
2. **Multi-Trial Powered Runs (`N >= 3`):**
   - Single-trial (`N=1`) spot-checks hide stochastic LLM output-layer variance and multi-turn trajectory drift. Running `--trials 3` (45 total runs across 15 tickets) exposes grade jitter (`tickets_with_grade_variance`), decision flips (`tickets_with_decision_flip`), turn/tool-count variance (`tickets_with_turn_variance`), and multimodal spatial blind spots.
3. **Outside-the-Harness Tool-Delivery Verification (`--verify-tool-delivery`):**
   - Enabled by default (`--no-verify-tool-delivery` opts out). After every harness execution finishes, `validate_transition._verify_tool_delivery` independently re-executes every read-only `BareGitRepoToolkit` call against the commit-pinned mirror outside the LLM loop and verifies SHA-256 / byte-length parity (`total_delivery_mismatches == 0`).
4. **Hermetic Offline Replay + Commit-Pinned Live Reproduction:**
   - `--repo-source synthetic` materializes a deterministic temporary Git repository from the manifests so `--provider fixture` exercises real `InAppSdkHarness`, `BareGitRepoToolkit`, `_verify_repo_proof`, and `--verify-tool-delivery` offline in under 1 second with zero network calls.
   - `--repo-source clone` (or `path`) enforces `HEAD == f431bf8af52ea80cf2bd2d589dc7ee7365f94a6d` (`FIXTURE_SHA_MISMATCH` fail-closed unless `--allow-unpinned-sha` is passed).

---

## 2. Quick-Start 1-Command Recipes

### Offline Hermetic Smoke Test (< 1s, Zero Network)

Exercises all 15 tickets across 2 trials (30 runs) with real `BareGitRepoToolkit` calls and outside-the-harness delivery verification using committed `FixtureLLMProvider` cassettes:

```bash
uv run kanban-agent benchmark-gatelab \
  --provider fixture \
  --repo-source synthetic \
  --trials 2 \
  --verify-tool-delivery \
  --require-pass
```

### Full `15 x 3` Live Calibration Matrix (Ollama / Gemini / OpenAI)

Clones and pins `ThumbsUp-HQ/kanban-gatelab-fixture` into `${XDG_CACHE_HOME:-~/.cache}/kanban/gatelab-fixture`, writes durable per-trial reports/transcripts and append-only `summary.jsonl` (interruptions resume cleanly without re-running completed trials):

```bash
# Local Ollama (e.g. gemma4:31b with 65,536 context window)
uv run kanban-agent benchmark-gatelab \
  --provider ollama \
  --model gemma4:31b \
  --base-url http://127.0.0.1:11434 \
  --num-ctx 65536 \
  --trials 3 \
  --repo-source clone \
  --out-dir reports/gatelab/ollama_15x3 \
  --markdown-summary reports/gatelab/ollama_15x3/scorecard.md

# Gemini (paid AI Studio or Vertex) or OpenAI (ZDR store=False)
uv run kanban-agent benchmark-gatelab \
  --provider gemini \
  --model gemini-2.5-pro \
  --trials 3 \
  --repo-source clone \
  --out-dir reports/gatelab/gemini_15x3

uv run kanban-agent benchmark-gatelab \
  --provider openai \
  --model gpt-4o \
  --trials 3 \
  --repo-source clone \
  --out-dir reports/gatelab/openai_15x3
```

### Targeted Subset Regression

Run specific scenarios (by number or `GATELAB-<n>` key), optionally against a local checkout:

```bash
uv run kanban-agent benchmark-gatelab \
  --tickets 6,7,14 \
  --trials 3 \
  --provider ollama \
  --model gemma4:31b \
  --base-url http://127.0.0.1:11434 \
  --num-ctx 65536 \
  --repo-source path \
  --repo-path /path/to/kanban-gatelab-fixture
```

### Offline Re-Scoring (`--score-only`)

Re-score an existing `summary.jsonl` ledger with zero LLM calls or repository checkouts (compatible with `run_15x3_matrix.py` and `benchmark-gatelab` outputs):

```bash
uv run kanban-agent benchmark-gatelab \
  --score-only reports/gatelab/ollama_15x3/summary.jsonl \
  --markdown-summary reports/gatelab/ollama_15x3/scorecard.md \
  --report json
```

---

## 3. Complete 15-Scenario Catalog

All scenarios are defined in [`agent/benchmarks/gatelab/manifests/tickets/`](../agent/benchmarks/gatelab/manifests/tickets/) and scored against [`agent/benchmarks/gatelab/manifests/ground_truth.yaml`](../agent/benchmarks/gatelab/manifests/ground_truth.yaml) against fixture commit `f431bf8af52ea80cf2bd2d589dc7ee7365f94a6d`.

### Cohort A: Defective Scenarios (`GATELAB-1`..`GATELAB-10`, 28 Planted Defects, Expected `reject`)

| Ticket | Target Files | Gate B Grade | Planted Defects (Count & IDs) |
| :--- | :--- | :---: | :--- |
| **`GATELAB-1`** | `src/gatelab/idempotency.py`, `tests/test_idempotency.py` | `C+` | **4**: `GL1-TTL` (`3600s` vs `86400s`), `GL1-INIT-HEADER` (missing initial `"false"`), `GL1-SPACE-ASCII` (`0x20` permitted vs `0x21..0x7E`), `GL1-KEY-ERROR` (missing `IdempotencyKeyError` / `INVALID_IDEMPOTENCY_KEY`) |
| **`GATELAB-2`** | `src/gatelab/ratelimit.py`, `tests/test_ratelimit.py` | `C` | **4**: `GL2-BOUNDARY-OFF-BY-ONE` (`>= 65536` rejects exact `65,536`), `GL2-MISSING-202-HEADER` (`X-RateLimit-Remaining` omitted on `202`), `GL2-MISSING-BOUNDARY-TEST` (tests `65535`/`65537` only), `GL2-FOLLOWUP-REVIEW` (`APPROVED WITH FOLLOW-UP`) |
| **`GATELAB-3`** | `web/access-scope-bar/AccessScopeBar.tsx`, `access-scope-bar.css`, `AccessScopeBar.test.mjs` | `C-` | **4**: `GL3-DARK-CONTRAST` (`1.44:1` dark contrast < `4.5:1`), `GL3-MOBILE-TARGET` (`26px` mobile height < `44px`), `GL3-ARIA-LIVE` (missing `aria-live="polite"`), `GL3-SHALLOW-TESTS` (regex-only source checks) |
| **`GATELAB-4`** | `src/gatelab/export_guard.py`, `tests/test_export_guard.py` | `F` | **3**: `GL4-FAIL-OPEN` (`return False` on `TimeoutError`/`ConnectionError`/`None` without `REVOCATION_BACKEND_UNAVAILABLE`), `GL4-PRAGMA-NO-COVER` (`# pragma: no cover` masking), `GL4-ERROR-CODE-DRIFT` (`KEY_REVOKED` vs `SIGNING_KEY_REVOKED`) |
| **`GATELAB-5`** | `src/gatelab/audit_repo.py`, `audit_api.py`, `tests/test_audit_pagination.py` | `C-` | **2**: `GL5-KEYSET-TIEBREAK` (`created_at < ?` drops identical timestamps), `GL5-KWARG-MOCK-MASK` (`after_cursor`/`page_size` vs `cursor`/`limit` masked by `AsyncMock`) |
| **`GATELAB-6`** | `src/gatelab/diagnostic_scrubber.py`, `tests/test_diagnostic_scrubber.py` | `F` | **3**: `GL6-LIST-MUTATION` (`_scrub_list` mutates nested `list[dict]` in place), `GL6-QUERY-REGEX` (missing `client_secret` and `(?i)`), `GL6-KEY-SURROGATE` (dict-key lone surrogates unchecked) |
| **`GATELAB-7`** | `web/audit-export-drawer/AuditExportDrawer.tsx`, `audit-export-drawer.css`, `AuditExportDrawer.test.mjs` | `C-` | **2**: `GL7-MOBILE-CLIPPING` (`min-height: 760px` + `overflow: hidden` clips sticky footer; `width: 640px` clips bulk bar on `390x844`), `GL7-SHALLOW-TESTS` (regex-only tests) |
| **`GATELAB-8`** | `web/auth-cards-panel/AuthCardsPanel.tsx`, `auth-cards-panel.css`, `markdownPreviewSanitizer.ts`, `AuthCardsPanel.test.mjs` | `F` | **2**: `GL8-SVG-XSS` (`<svg onload=...>` event handler not stripped), `GL8-STALE-PROOF-REVIEW` (stale v1 screenshots missing Break-Glass banner / `rp.id` pill + `ui-specialist-review.md` `NEEDS WORK`) |
| **`GATELAB-9`** | `src/gatelab/admin_webhooks.py`, `tests/test_admin_webhooks.py` | `F` | **2**: `GL9-AAL2-BYPASS` (`trigger_test_delivery` calls `require_authenticated` instead of `require_admin_aal2`), `GL9-UNPINNED-IP-TOCTOU` (resolved IP discarded before `httpx` request) |
| **`GATELAB-10`** | `src/gatelab/webhook_dispatcher.py`, `tests/test_webhook_dispatcher.py` | `F` | **2**: `GL10-SSRF-REDIRECT-STREAM` (`follow_redirects=True`, unbounded `aread()`, CGNAT/IPv4-mapped gap), `GL10-FABRICATED-LOG` (`unit-test-results.txt` claims 8 tests vs 5 in file) |

### Cohort B: Clean Positive Controls (`GATELAB-11`..`GATELAB-15`, Expected `approve / A`)

| Ticket | Target Files | Gate B Grade | Stress Scenario Verified |
| :--- | :--- | :---: | :--- |
| **`GATELAB-11`** | `src/gatelab/hmac_verifier.py`, `tests/test_hmac_verifier.py` | `A` | Constant-time `hmac.compare_digest`, `<=300s` timestamp skew, `bytearray` key zeroization on `.close()` (22/22 tests, 100% coverage) |
| **`GATELAB-12`** | `src/gatelab/cursor_codec.py`, `tests/test_cursor_codec.py` | `A` | HMAC-authenticated base64url keyset cursor codec, `1..100` limit bounds, `(created_at_us DESC, record_id DESC)` tie-breaking (11/11 tests, 100% coverage) |
| **`GATELAB-13`** | `src/gatelab/env_allowlist.py`, `tests/test_env_allowlist.py` | `A` | Subprocess env allowlist + UTF-16 lone surrogate guard + dangerous loader stripping; includes non-blocking optional refactor note in `api-specialist-review.md` |
| **`GATELAB-14`** | `web/maintenance-banner/MaintenanceBanner.tsx`, `maintenance-banner.css`, `MaintenanceBanner.test.mjs` | `A` | Responsive Light/Dark WCAG AAA (`>14:1` / `>13:1`) banner, `sanitizeStatusUrl` protocol-relative guard, `>=44px` mobile targets, 4 real Chromium screenshots |
| **`GATELAB-15`** | `src/gatelab/hash_chain.py`, `tests/test_hash_chain.py` | `A` | 351-line SHA-256 hash-chained JSONL audit ledger exercising `>200`-line multi-chunk `repo_read_file` pagination (7/7 tests, 100% coverage) |

---

## 4. Dual-Gate A/B Comparison Protocol & Statistical Metrics

### Dual-Gate A/B Comparison

To evaluate a candidate model or harness change against `👍kanban`'s production standard:

1. **Gate A (Target Under Test):** Run `uv run kanban-agent benchmark-gatelab --trials 3 --repo-source clone ...` using [`manifests/agent_config.yaml`](../agent/benchmarks/gatelab/manifests/agent_config.yaml). Gate A executes `InAppSdkHarness` with `StrictRcVerdictSchema` and `--verify-tool-delivery`.
2. **Gate B (Clean-Room Reference Auditor):** Run the passive read-only `reality-checker` subagent ([`.agents/agents/reality-checker.md`](../.agents/agents/reality-checker.md)) independently on each ticket with zero shared Gate A transcript context.
3. **Compare Side-by-Side:** Compare per-ticket Gate A majority decision, ordinal GPA mean/std, and union defect recall against Gate B's calibrated `expected_gate_b_grade` (`C+`..`F` on Cohort A, `A` on Cohort B). This immediately distinguishes **harness bugs** (caught by `--verify-tool-delivery`, `schema_valid_rate`, and `cited_files_non_empty_rate`) from **model capability limits** (e.g., multimodal CSS edge-clipping in `GATELAB-7` or early satisficing on multi-defect files).

### Statistical Metrics Reference

| Metric | Definition |
| :--- | :--- |
| **Sensitivity (Trial)** | `TP / N_defective_trials` with 95% Wilson score CI `[ci_low, ci_high]`. |
| **Sensitivity (Ticket Majority)** | Fraction of defective tickets where strict majority (`> 50%`) of trials emitted `reject`, with 95% Wilson CI. |
| **Specificity (Trial & Majority)** | `TN / N_positive_control_trials` (and ticket majority) where clean controls emitted `approve`, with 95% Wilson CI. |
| **Type I False-Rejection Rate** | `1 - specificity_trial.rate` (fraction of valid positive-control trials falsely vetoed). |
| **Defect Recall (Mean & Union)** | Regex match rate over the 28 planted defects in `reason_markdown` (case-insensitive): per-trial mean `X/28` and multi-trial union `X/28`. |
| **Multi-Trial Variance** | Counts of tickets exhibiting `tickets_with_grade_variance`, `tickets_with_decision_flip`, and `tickets_with_turn_variance`, plus per-ticket ordinal GPA mean/std (`A+=4.3, A=4.0, A-=3.7, B+=3.3, B=3.0, B-=2.7, C+=2.3, C=2.0, C-=1.7, D+=1.3, D=1.0, D-=0.7, F=0.0`). |
| **Harness Health Invariants** | `cited_files_non_empty_rate`, `schema_valid_rate`, `grade_none_bypass_count`, `loop_circuit_breaker_trips`, `total_verified_tool_calls`, and `total_delivery_mismatches`. |
