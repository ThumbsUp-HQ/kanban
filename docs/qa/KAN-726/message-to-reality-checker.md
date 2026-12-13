## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/scrubber.py` | `L540-L596, L610-L626` | Primary Source |
| `kanban/tests/security/test_sec_perim_003.py` | `L1-L215` | Test |

---

# Verification Proof Packet: KAN-726 (SEC-PERIM-003)

- **Ticket:** KAN-726 (`SEC-PERIM-003`, High, `CWE-532`)
- **Branch:** `fix/KAN-726-scrubber-image-meta-keys` (branched directly from `fix/KAN-724-log-secret-scrubber` at `55f2327c`)
- **UI / API Scope:** Internal transcript payload scrubber hardening (`ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`)

## Requirement-to-Implementation Mapping

1. **Image Payload Metadata Scrubbing (`kanban/security/scrubber.py`):**
   - Extracted shared helper `_scrub_image_payload_dict` used by both base64 image branches (`data_base64`, `image_base64`, `base64`) and the `data:image/` `data_url` branch inside `_scrub_recursive`.
   - Scrubs `mime` via `scrub_transcript_text(raw_mime, extra_secrets=extra_secrets)` and `path` via `scrub_transcript_text(..., extra_secrets=extra_secrets)` (handling both `str` and `bytes` `path` inputs cleanly) before constructing `_image_metadata_from_base64()`, so `cleaned_dict.update(meta)` never overwrites scrubbed `path` or `mime_type` values with raw unscrubbed strings.
   - Rejects boolean `width` / `height` values masquerading as integers (`not isinstance(..., bool)` and pops invalid bool entries from `cleaned_dict`).

2. **Image Dictionary Key Scrubbing (`kanban/security/scrubber.py`):**
   - Replaced raw `str(k)` key insertion in both image branches (`data_base64`/`image_base64`/`base64` and `data_url`) with `_scrub_recursive(str(k), extra_secrets)` matching non-image dictionaries so secrets, `kb_*` tokens, `ephemeral_token`, `verdict_nonce`, Bearer tokens, UTF-16 lone surrogates, ANSI escapes, BiDi overrides, and NUL bytes embedded in dictionary keys are always scrubbed.

3. **Feature & Boundary Verification (`kanban/tests/security/test_sec_perim_003.py`):**
   - Verified authorized clean `data_base64` and `data_url` payloads preserve `bytes`, `sha256`, `mime_type`, `path`, `width`, `height`, and nested notes intact.
   - Verified hostile secrets, `kb_*` API keys, Bearer tokens, `ephemeral_token`, `verdict_nonce`, UTF-16 lone surrogates, ANSI escapes, BiDi overrides, and NUL bytes in `path`, `mime_type`, `media_type`, `data:image/<secret>;base64,...`, and dict keys are completely redacted/stripped (`contains_lone_surrogates(scrubbed) is False`).
   - Verified `media_type` fallback, `bytes` path decoding, boolean `width`/`height` sanitization, invalid base64 resilience, and payload idempotence.

## Verification Evidence Summary

- **Feature Gate (`test_sec_perim_003.py -q -W error`):** 7 passed in 0.06s, 0 warnings.
- **Storage & URL Contracts (`test_storage_and_url_contracts.py -q`):** 11 passed in 4.54s.
- **Combined Scrubber & Transcript Regression + Branch Coverage (`-q -W error`):** 28 passed in 5.60s (`kanban/security/scrubber.py` 97%, `kanban/tests/security/test_sec_perim_003.py` 100%, 98% combined).
- **Static Gates (`docs/qa/KAN-726/build-check.txt` and `build-or-typecheck.txt`):** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` all exited 0 with zero errors or warnings.
