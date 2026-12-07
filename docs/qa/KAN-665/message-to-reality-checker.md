# Forensic Audit Guide for Reality-Checker: KAN-665 (`SEC-AGENT-003`)

## Summary
Closes `SEC-AGENT-003` (`CWE-863`, `A01:2021-Broken Access Control`) across `agent/sparkle/router.py` and `agent/sparkle/retrieval.py` via additive, fail-closed hardening while preserving 100% of authorized Sparkle FIM completion flows, SSE wire contracts, and offline `FixtureLLMProvider` test parity.

## Requirement-to-Proof Mapping

1. **Cross-Project Authorization Bypass & Object-to-Project Ownership (`agent/sparkle/router.py`)**
   - `verify_sparkle_access` now unconditionally resolves `object_proj_id` whenever `req.object_id is not None` (including `pages` joined through `docs.project_id`) and rejects with `404 Not Found` (`not_found()`) if `target_proj_id is not None and object_proj_id != target_proj_id`.
   - Replaced `elif target_proj_id is not None:` with independent `if req.object_id is not None:` (requiring EDIT bit 4 + `app_has_object_capability(:obj_id, 4)`) AND `if target_proj_id is not None:` (requiring VIEW bit 1 + `app_has_object_capability(:proj_id, 1)`), plus `not_found()` if both are `None`.

2. **Canonical `bind_rls_context` & Scoped Credential Boundaries (`agent/sparkle/router.py`, `agent/sparkle/retrieval.py`)**
   - Added `_to_rls_context` in both `router.py` and `retrieval.py` preserving `principal_id`, `workspace_id`, `token_scopes`, `aal_level`, `user_access_hash` (SHA-256 fallback if unset), `agent_principal_id`, `ephemeral_project_id`, `read_only`, `scoped_project_id`, and `credential_boundary`.
   - Both `verify_sparkle_access` and `retrieve_context` bind RLS context via canonical `bind_rls_context` (with mock-safe GUC fallback when `in_transaction` is absent on test doubles) and enforce `credential_workspaces`, `credential_projects`, `ephemeral_project_id`, and `credential_capability_mask` fail-closed.
   - `retrieve_context` additionally adds `AND app_has_object_capability(object_id, 1)` to `object_embeddings` KNN retrieval under `app_rls_reader` + `SET LOCAL TRANSACTION READ ONLY` + `18ms` `statement_timeout`.

3. **Fail-Closed Session Guard, Streaming 16 KiB Body Cap, and Legacy CSRF Removal (`agent/sparkle/router.py`)**
   - `verify_sparkle_access` raises `ProblemException(code="SERVICE_UNAVAILABLE", status=503)` whenever `session_factory is None`.
   - `_read_bounded_body` enforces `Content-Length` pre-check and streams `request.stream()` chunks up to `16384` bytes (`_MAX_BODY_BYTES`), aborting immediately with `413 PAYLOAD_TOO_LARGE` without buffering oversized chunked payloads.
   - `verify_csrf` drops `legacy_cookie_token` (`kb_csrf`) and accepts only `__Host-kb_csrf` (or explicit `request.state.csrf_token` string).
   - `agent/tests/sparkle/test_router_endpoint.py` updated to supply `_AuthorizedMockSessionFactory` and `.stream()` in endpoint SSE/disconnect unit tests so they exercise the fail-closed path rather than relying on `session_factory=None`.

4. **Tests & Verification Evidence**
   - `agent/tests/test_sec_agent_003.py`: Implements all 4 mandatory test categories (Positive authorized object+project/key/page + RAG, Negative cross-project bypass + scoped credentials + `session_factory=None` 503 + legacy `kb_csrf` 403, Environment/mode `RLSContext` + mock fallback parity, and Streaming 16 KiB boundary tests).
   - `docs/qa/KAN-665/unit-test-results.txt`: Raw unedited pytest + branch coverage output (`agent/sparkle/retrieval.py` 99%, `agent/sparkle/router.py` 96%, `agent/tests/test_sec_agent_003.py` 98%; 7/7 passed with `-W error` and 0 warnings; full regression run passed).
   - `docs/qa/KAN-665/build-check.txt`: Raw unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` (all exit 0).
   - `docs/qa/KAN-665/git-diff.patch`: Complete unified diff against `fix/KAN-664-sparkle-budget-router` scoped strictly to KAN-665.
   - `docs/qa/KAN-665/changed-files-manifest.txt`: SHA-256 checksums verified via `sha256sum -c`.
