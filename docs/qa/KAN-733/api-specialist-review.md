# API Specialist Review - KAN-733 (`SEC-CNTWEB-001`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-733` - `[SEC-CNTWEB-001][CRITICAL] Inbound SCM Webhook Pre-Size-Check Memory DoS, Unbounded DB Amplification, and Unsanitized Artifact URLs`
- **Commit Audited:** `179f1f79` (merged on `main`)
- **Files Audited:**
  - `kanban/api/v1/webhooks_scm.py`
  - `kanban/tests/api/test_sec_cntweb_001.py`
  - `docs/qa/KAN-733/git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `contract-sample.json`
- **Verdict:** **APPROVED**

## 1. Pre-Size-Check Memory DoS & Rate-Limit Closure (`CWE-400`)
- **Streaming Body Cap (`kanban/api/v1/webhooks_scm.py:L759-L793`, `L821`):**
  - `_read_bounded_body` replaces `await request.body()`, fast-failing on oversized `Content-Length` headers (`L765-L777`) and streaming `request.stream()` incrementally (`L781-L791`), aborting immediately with RFC 7807 `413 PAYLOAD_TOO_LARGE` as soon as cumulative bytes exceed `MAX_PAYLOAD_BYTES` (`1_048_576`).
- **Spoof-Resistant IP Rate Limiting (`L52-L62`, `L796-L802`):**
  - Attaches `Depends(rate_limited(SCM_WEBHOOK_IP, key_func=_resolve_webhook_ip_key))` (`120` req / `60s`, `fail_mode="closed"`, keyed via `resolve_client_ip(request)`) to `POST /api/v1/webhooks/git/{provider}`, returning `429 RATE_LIMITED` with `Retry-After` on abuse.
- **Fail-Closed JSON Parsing (`L826-L845`):**
  - Non-object JSON payloads (lists, primitives) are rejected deterministically with `400 INVALID_JSON` instead of raising unhandled `500` errors.

## 2. DB Amplification & Cross-Project Key Collision Closure
- **Bounded Extraction (`L40-L47`, `L295-L309`, `L416-L507`):**
  - Caps commits at `MAX_COMMITS_PER_DELIVERY = 50` (`L422`), keys per artifact at `MAX_KEYS_PER_ARTIFACT = 20` (`L392`, `L430`, `L462`), and unique keys per delivery at `MAX_UNIQUE_KEYS_PER_DELIVERY = 100` (`L495-L507`).
- **Batched SQL & Full Canonical Prefix Matching (`L617-L756`):**
  - `_resolve_matching_issues` (`L617-L640`) replaces per-key sequential queries and numeric-suffix parsing with a single batched query enforcing `i.project_id = :proj_id`, `split_part(o.canonical_key, '-', 1) = p.identifier`, and `o.canonical_key = ANY(:keys)` - eliminating `CVE-1`/`OTHER-1` cross-project collisions.
  - `_fetch_existing_scm_artifacts` (`L643-L666`) batch-fetches existing `(artifact_kind, external_id)` rows in one query.
  - `_batch_insert_object_links` (`L669-L706`) performs a single `INSERT INTO object_links ... SELECT ... FROM unnest(...) ON CONFLICT (source_id, target_id, link_type) DO NOTHING RETURNING source_key_snapshot`, eliminating O(commits * keys) query amplification.

## 3. Artifact URL Sanitization, Title Normalization & `external_id` Integrity
- **HTTPS-Only URL Sanitization (`_sanitize_artifact_url`, `L312-L326`):** Rejects non-strings, control/space characters (`<= 32`, `127`), unsafe URLs (`is_safe_url`), and any scheme other than `https` with a non-empty `netloc` (neutralizing `javascript:`, `data:`, `http:`, `mailto:` to `""`).
- **Plain-Text Title Normalization (`_normalize_artifact_title`, `L329-L349`):** Bounds input and runs `normalize_plain_text` across PR (`L402`), commit (`L438-L442`), and branch (`L476`) artifacts, raising `422` on `ContentNormalizeError` (e.g., lone UTF-16 surrogates).
- **Non-Empty `external_id` Guard (`_extract_non_empty_id`, `L352-L366`, `_upsert_scm_artifact`, `L519-L527`):** Skips PRs missing `id`/`number`/`iid` and commits missing `id`/`sha`, and enforces non-empty `external_id` (`422 INVALID_ARTIFACT`) inside `_upsert_scm_artifact`, preventing empty-ID overwrites.
- **Wire Contract Preserved:** Authorized GitHub, GitLab, Forgejo, and Gitea webhook payloads return unchanged HTTP `200` JSON (`status`, `provider`, `delivery_id`, `links_created`, `issues_linked`) and `duplicate_ignored` replay semantics under `timing_floor(floor_ms=25.0)` (`L809`).

## 4. Verification Evidence
- **Unit & Regression Suite (`docs/qa/KAN-733/unit-test-results.txt`, `-W error`):**
  - `225 passed in 39.15s` (`PYTEST_EXIT=0`, `0` warnings) across `kanban/tests/api/test_sec_cntweb_001.py`, `kanban/tests/webhooks/test_inbound_scm_webhooks.py`, and `kanban/tests/content/`.
  - **Coverage (`COVERAGE_EXIT=0`):** `kanban/api/v1/webhooks_scm.py`: `422` stmts (`4` miss), `166` branches (`9` partial) -> `98%`.
- **Static & Policy Gates (`docs/qa/KAN-733/build-check.txt`, all `EXIT=0`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3621 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1541 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1352 files, 5393 dependencies`)
  - `uv run python -m scripts.check_no_dashes --all`: passed.
- **Diff Hygiene (`docs/qa/KAN-733/git-diff.patch`):** Clean 1588-line unified diff scoped strictly to `KAN-733`.

## Final Verdict
**APPROVED** - Commit `179f1f79` closes `SEC-CNTWEB-001` (`CWE-400`) fail-closed across streaming body limits, IP rate limiting, batched canonical-key SQL processing, HTTPS-only URL sanitization, and title normalization with `98%` coverage and zero wire contract regressions.
