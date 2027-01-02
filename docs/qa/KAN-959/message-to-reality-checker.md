# Verification Packet for KAN-959 (SEC-GITSCM-001)

Ticket: `KAN-959` - Fix Attestation Gate CI Short-Circuit, Unverified Rekor `integratedTime`, and Empty `oidc_rules` Fail-Open.

## Primary Source Excerpts (Read First - Pass Exact `start_line`/`end_line` to `repo_read_file`)

Read `docs/qa/KAN-959/primary-source-excerpts.md` (`L1-L462`) with explicit `start_line`/`end_line` slices so zero compression occurs:

- **Top Priority Turn-1 Slice (`start_line=1, end_line=140`)** - anchored regexes + userinfo/port rejection + GitHub sibling fan-out:
  - `_RE_GITHUB_ACTIONS_RUN`, `_RE_GITHUB_CHECK_RUN`, `_RE_GITLAB_PIPELINE` (`\A...\Z`-anchored): `kanban/workflows/attestation_gate.py:L68-L76` (`primary-source-excerpts.md:L5-L18`)
  - `_parse_validated_port` (URL userinfo and port rejection): `kanban/workflows/attestation_gate.py:L171-L188` (`primary-source-excerpts.md:L19-L41`)
  - `_evaluate_github_check_runs` (all-sibling fan-out): `kanban/workflows/attestation_gate.py:L346-L429` (`primary-source-excerpts.md:L42-L130`)
- **Second Slice (`start_line=131, end_line=314`)** - GitHub dispatcher + Forgejo context dedup and empty-list rejection:
  - `_evaluate_github_response`: `kanban/workflows/attestation_gate.py:L432-L491` (`primary-source-excerpts.md:L131-L195`)
  - `_evaluate_forgejo_response`: `kanban/workflows/attestation_gate.py:L578-L691` (`primary-source-excerpts.md:L196-L314`)
- **Third Slice (`start_line=315, end_line=462`)** - Rekor, OIDC, and SLSA checks:
  - `_parse_rekor_integrated_time`: `kanban/workflows/attestation_gate.py:L1219-L1236` (`primary-source-excerpts.md:L315-L337`)
  - `_resolve_bundle_check_time`: `kanban/workflows/attestation_gate.py:L1239-L1251` (`primary-source-excerpts.md:L338-L355`)
  - `_matches_oidc_identities`: `kanban/workflows/attestation_gate.py:L1254-L1272` (`primary-source-excerpts.md:L356-L379`)
  - `_validate_in_toto_statement`: `kanban/workflows/attestation_gate.py:L1451-L1529` (`primary-source-excerpts.md:L380-L462`)

You can also read the direct source ranges in `kanban/workflows/attestation_gate.py` with `repo_read_file(path="kanban/workflows/attestation_gate.py", start_line=..., end_line=...)` using those exact bounds (`68-76`, `171-188`, `346-429`, `432-491`, `578-691`, `1219-1236`, `1239-1251`, `1254-1272`, `1451-1529`).

## Summary of Hardening Changes

1. **All-Sibling CI Evaluation & Anchored URL Parsing (`kanban/workflows/attestation_gate.py`, `kanban/issues/proof.py`):**
   - `_evaluate_github_response` / `_evaluate_github_check_runs` require non-empty `check_runs` dict entries, reject truncated pagination (`total_count > len(raw_runs)`), reject any mismatched `head_sha` sibling, and require `status == "completed"` and `conclusion == "success"` for every check run (and for single workflow-run JSON).
   - `_evaluate_forgejo_response` / `_parse_forgejo_status_sort_key` reject empty lists and malformed entries, enforce exact `clean_sha` match on every status entry, deduplicate statuses by `context` (latest by parsed ISO/numeric timestamp and integer/ASCII-digit `id`, failing closed on unorderable ties with non-success state), and require every latest context to equal `"success"`.
   - `_RE_GITHUB_ACTIONS_RUN`, `_RE_GITHUB_CHECK_RUN`, and `_RE_GITLAB_PIPELINE` are anchored with `\A...\Z`.
   - `_resolve_ci_target` rejects SaaS GitHub/GitLab fallthrough to `_resolve_forgejo_target` when ports differ from `443`, query/fragment are present, or regexes fail to fullmatch.
   - `_parse_validated_port` rejects passwords, `%40` in `netloc`, non-SSH usernames, `ValueError` from `parsed.port`, and ports outside `1..65535` (preserving legitimate `git@host:org/repo.git` SCP SSH remotes).
   - `_validate_target_and_binding` catches `ValueError` from `validate_ci_run_url` and returns a structured `CiCheckRunResult(verified=False, error_code="CI_CHECK_RUN_FAILED")` so `TransitionEngine` returns `409` instead of `500`.
   - `validate_ci_run_url` / `_validate_ci_url_chars` (`proof.py`) reject backslashes, control characters (`<= 0x20` or `0x7F`), UTF-16 surrogates, credentials (`username`/`password`/`@`/`%40`), invalid ports (`ValueError`), and ports outside `1..65535` while keeping valid Forgejo/GitHub/Jenkins HTTPS URLs (including custom HTTPS ports `1..65535`).
2. **Unverified Rekor `integratedTime`, Strict DER Bounds, and X.509 KeyUsage/EKU (`kanban/workflows/attestation_gate.py`):**
   - `_resolve_bundle_check_time` ignores untrusted `verificationMaterial.tlogEntries[0].integratedTime` unless `rekor_proof_verified=True` is cryptographically established, always falling back to current UTC time.
   - `_parse_rekor_integrated_time` rejects `bool`, Unicode digits (enforces `isascii() and isdigit()`), negative/overflowing epochs, and catches `(ValueError, OverflowError, OSError)`.
   - `_decode_der_utf8_payload` / `_extract_fulcio_issuer` enforce strict DER UTF8String tag/length bounds (rejecting indefinite length, `>4` length octets, leading `0x00`, non-minimal long form, truncation, and trailing bytes), strict UTF-8 decoding, and reject all ASCII control characters (`< 0x20` or `0x7F`) in issuer strings.
   - `_ca_has_cert_sign_usage` requires CA `BasicConstraints ca=True` and `KeyUsage.key_cert_sign=True`; `_leaf_has_code_signing_usage` requires leaf `KeyUsage.digital_signature=True`, `key_cert_sign=False`, and `ExtendedKeyUsageOID.CODE_SIGNING`.
3. **Fail-Closed `oidc_rules` & SLSA Provenance Binding (`kanban/workflows/attestation_gate.py`):**
   - `_parse_trust_material` and `_matches_oidc_identities` both require non-empty `issuer` AND non-empty `subject`; empty `oidc_rules` or blank rule fields return `False`.
   - `verify_slsa_provenance` enforces `_RE_SLSA_DIGEST.fullmatch(clean_sha)` (`7..64` or `128` hex chars) while `_RE_COMMIT_SHA` (`\A[0-9a-f]{7,64}\Z`) remains enforced for `verify_live_ci_check_run`. `_RE_SCP_REMOTE`, `_RE_SAFE_SEGMENT`, `_RE_COMMIT_SHA`, and `_RE_B64_URLSAFE` use `\A...\Z`, and `_extract_repo_identity` rejects non-empty `query` or `fragment`.
   - `_find_matching_subject` requires `isinstance(algo, str)` and `isinstance(val, str)`, allowlists `sha256` and `sha512` only (rejects `md5` and `sha1`), and requires exact 128-hex length for `sha512`.
   - `_validate_in_toto_statement` rejects non-dict `predicate` with `SLSA_STATEMENT_INVALID` and guards `runDetails` / `builder` / `buildDefinition` types to prevent `AttributeError`.
4. **Updated Pre-Audit Test Fixtures (Coordinator Option A):**
   - Updated stale pre-audit fixtures in `test_ci_and_slsa_attestation_gates.py`, `test_sec_sndbx_002.py`, and `test_sec_sndbx_003.py` (`sha256` digests, CA/leaf `KeyUsage` + leaf `ExtendedKeyUsage.CODE_SIGNING`, and `4f` asserting fail-closed `verified is False` on empty `oidc_rules`).
   - Added dedicated unit test suite `kanban/tests/workflows/test_attestation_gate.py` and expanded `kanban/tests/issues/test_proof.py`.

## Environment & Safety Note

- All tests ran hermetically against local fixtures (`KB_TEST_DB_PREFIX=kb_k959`). Zero destructive or administrative probes were performed against `k.hackedyour.info` or `192.168.1.101`.
- Zero modifications were made to Reality Checker instructions.

## Turn-1 Primary Source Files

| File | Exact Line Range | Purpose |
| :--- | :--- | :--- |
| `kanban/workflows/attestation_gate.py` | `L195-L245` | `_extract_repo_identity`, `_resolve_ci_target` (blocks query/fragment & fallthrough) |
| `kanban/workflows/attestation_gate.py` | `L385-L445` | `_evaluate_github_check_runs`, `_evaluate_github_response` (all-sibling evaluation) |
| `kanban/workflows/attestation_gate.py` | `L615-L670` | `_evaluate_forgejo_response` (latest-per-context, exact SHA) |
| `kanban/workflows/attestation_gate.py` | `L800-L835` | `_validate_target_and_binding` structured `ValueError` handling |
| `kanban/workflows/attestation_gate.py` | `L1155-L1200` | `_decode_der_utf8_payload`, `_extract_fulcio_issuer` (strict DER + ASCII ctrl reject) |
| `kanban/workflows/attestation_gate.py` | `L1265-L1325` | Rekor time + fail-closed `_matches_oidc_identities` |
| `kanban/workflows/attestation_gate.py` | `L1425-L1475` | `_find_matching_subject` (allowlisted `sha256`/`sha512`, exact 128-hex check) |
| `kanban/issues/proof.py` | `L101-L140` | `_validate_ci_url_chars`, `validate_ci_run_url` hardening |
| `docs/qa/KAN-959/primary-source-excerpts.md` | `L1-L462` | Verbatim line-numbered excerpts (anchored regexes, URL port/userinfo guard, GitHub/Forgejo evaluators, Rekor, OIDC, SLSA) |
| `docs/qa/KAN-959/unit-test-results.txt` | full log | `-W error` pytest output (63 passed) and branch coverage (`proof.py` >=95%, `attestation_gate.py` >=95%) with literal `EXIT_CODE=0` |
| `docs/qa/KAN-959/build-check.txt` | full log | `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes` with literal `EXIT_CODE=0` per command |
| `docs/qa/KAN-959/changed-files-manifest.txt` | full list | SHA-256 manifest covering source files, BOTH test files (`test_attestation_gate.py`, `test_proof.py`), and all QA artifacts |
| `docs/qa/KAN-959/ui-specialist-review.md` | `L1-L1` | `N/A - Non-UI Ticket` |

## Additional Proof Artifacts

- `docs/qa/KAN-959/git-diff.patch` (`L1-L1655`): Full commit-scoped diff excluding `docs/qa/`.
- `kanban/workflows/attestation_gate.py`: `_parse_validated_port` (`L167-L194`), `_parse_forgejo_status_sort_key` (`L543-L614`), CA/leaf KU/EKU (`L1201-L1264`), `verify_slsa_provenance` (`L1570-L1635`).
- `kanban/tests/workflows/test_attestation_gate.py` (`L1-L635`): KAN-959 dedicated security regression tests.
- `kanban/tests/issues/test_proof.py` (`L1-L154`): `validate_ci_run_url` positive/negative/boundary tests.
- `kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py`, `kanban/tests/workflows/test_sec_sndbx_002.py`, `kanban/tests/workflows/test_sec_sndbx_003.py`: updated pre-audit fixtures.
