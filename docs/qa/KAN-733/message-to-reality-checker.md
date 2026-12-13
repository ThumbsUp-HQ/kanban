## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/webhooks_scm.py` | `L10-L914` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_001.py` | `L1-L858` | Test |

---

# Message to Reality-Checker - KAN-733 (`SEC-CNTWEB-001`)

## Summary of Hardening (Additive, Non-Disruptive)
`KAN-733` (`SEC-CNTWEB-001`, `CWE-400` / `A04:2021 Insecure Design`) has been closed additively in `kanban/api/v1/webhooks_scm.py` while preserving 100% of existing authorized webhook processing, wire DTOs (`status`, `provider`, `delivery_id`, `links_created`, `issues_linked`), and replay deduplication:

1. **Streaming Pre-Size-Check Body Cap (`_read_bounded_body`):**
   - Replaced `await request.body()` with incremental `request.stream()` consumption inside `_read_bounded_body(request, max_bytes=MAX_PAYLOAD_BYTES)`.
   - Checks `Content-Length` upfront (ignoring invalid non-integer values) and aborts immediately with `413 PAYLOAD_TOO_LARGE` (`ProblemException`) as soon as cumulative streamed bytes exceed `MAX_PAYLOAD_BYTES` (1,048,576 bytes), preventing unauthenticated chunked memory exhaustion.
   - Enforces JSON object root validation (`isinstance(parsed, dict)`) to reject arrays/primitives with deterministic `400 INVALID_JSON` instead of unhandled `AttributeError`.

2. **IP-Based Rate Limiting (`SCM_WEBHOOK_IP` + `_resolve_webhook_ip_key`):**
   - Attached `Depends(rate_limited(SCM_WEBHOOK_IP, key_func=_resolve_webhook_ip_key))` (`120` hits per `60s`, `fail_mode="closed"`, keyed via spoof-resistant `resolve_client_ip(request)`) to `POST /webhooks/git/{provider}`.

3. **Bounded Extraction & Constant-Query Batch Linking:**
   - Added delivery bounds: `MAX_COMMITS_PER_DELIVERY = 50`, `MAX_KEYS_PER_ARTIFACT = 20`, and `MAX_UNIQUE_KEYS_PER_DELIVERY = 100`.
   - Replaced `KEY_RE.findall` allocations with streaming `_extract_issue_keys` (`KEY_RE.finditer` stopping at `limit`).
   - Replaced O(commits * keys) sequential SQL loops with:
     - `_resolve_matching_issues`: single `ANY(:keys)` batch query matching `i.project_id = :proj_id AND split_part(o.canonical_key, '-', 1) = p.identifier AND o.canonical_key = ANY(:keys)` (preventing `CVE-1` / `OTHER-1` numeric-suffix cross-project collisions).
     - `_fetch_existing_scm_artifacts`: single batch lookup per delivery for `(artifact_kind, external_id)`.
     - `_upsert_scm_artifact`: invoked at most once per matched artifact (never per `(artifact, key)` pair).
     - `_batch_insert_object_links`: single `INSERT INTO object_links ... SELECT ... FROM unnest(...) ON CONFLICT (source_id, target_id, link_type) DO NOTHING RETURNING source_key_snapshot`.

4. **Strict External ID, HTTPS-Only URL, and Plain-Text Title Sanitization:**
   - `_extract_non_empty_id` requires non-empty `id`/`number`/`iid` (PRs) and `id`/`sha` (commits); `_extract_branch_artifacts` requires non-empty branch names; `_upsert_scm_artifact` fails closed with `422 INVALID_ARTIFACT` if `external_id` is empty.
   - `_sanitize_artifact_url` validates URLs via `kanban.content.html_to_gfm.is_safe_url`, rejects control/whitespace characters, and enforces strictly `https://` with non-empty `netloc` (storing `""` on `javascript:`, `data:`, `http://`, `mailto:`, relative, or malformed URLs).
   - `_normalize_artifact_title` normalizes all PR, commit, and branch titles via `kanban.content.normalize.normalize_plain_text` (stripping HTML, zero-width chars, and control chars; failing closed with `422 INVALID_UTF8_SURROGATE` on lone surrogates).

## Verification Artifacts in `docs/qa/KAN-733/`
- `git-diff.patch` - Unified diff scoped strictly to `KAN-733`.
- `unit-test-results.txt` - Raw console output from `uv run coverage run -m pytest kanban/tests/api/test_sec_cntweb_001.py kanban/tests/webhooks/test_inbound_scm_webhooks.py kanban/tests/content/ -W error -q` and `uv run coverage report --include='kanban/api/v1/webhooks_scm.py' --show-missing` (`98%` branch+statement coverage, `0` warnings).
- `build-check.txt` (and `build-or-typecheck.txt`) - Raw console output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized and fail-closed request/response payloads.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
