# API & Backend Architecture Specialist Review - KAN-959

- **Ticket:** KAN-959
- **Reviewer:** backend-architect (Native Custom Subagent)
- **Commit Audited:** `57a4435f73e7a6eae4263b7fb0681146ee2b4718`
- **Verdict: APPROVED**

## 1. Security, Protocol & Contract Audit

1. **All-Sibling CI Evaluation (`kanban/workflows/attestation_gate.py:349-479, 547-697`):**
   - `_evaluate_github_check_runs` (`L349-423`) and `_evaluate_github_response` (`L426-479`) eliminate first-passing sibling short-circuits, reject empty or non-dict `check_runs` lists, reject truncated paginated responses (`total_count > len(raw_runs)`), reject any mismatched `head_sha` sibling, and require `status == "completed"` and `conclusion == "success"` across every check run (as well as single workflow-run responses at `L455`).
   - `_parse_forgejo_status_sort_key` (`L547-576`) and `_evaluate_forgejo_response` (`L579-697`) reject empty status lists and non-dict entries, enforce exact `clean_sha` parity on every status entry, deduplicate statuses by `context` using `(timestamp, id)` ordering (failing closed on unorderable ties when any tied entry is non-`"success"` at `L661`), and require every context's latest status to equal `"success"`.
2. **Anchored URL Regexes, Fallthrough Prevention & Port Validation (`kanban/workflows/attestation_gate.py:68-86, 171-265, 804-839`, `kanban/issues/proof.py:101-155`):**
   - `_RE_GITHUB_ACTIONS_RUN`, `_RE_GITHUB_CHECK_RUN`, `_RE_GITLAB_PIPELINE`, `_RE_SCP_REMOTE`, `_RE_SAFE_SEGMENT`, `_RE_COMMIT_SHA`, `_RE_SLSA_DIGEST`, and `_RE_B64_URLSAFE` (`attestation_gate.py:68-84`) are all anchored with `\A...\Z` and matched via `.fullmatch(...)`.
   - `_resolve_ci_target` (`L225-247`) enforces `ci_port == 443` with empty query/fragment for `_SAAS_GITHUB_HOSTS` and `_SAAS_GITLAB_HOSTS` and never falls through to `_resolve_forgejo_target` when SaaS regex matching fails; `_extract_repo_identity` (`L192-222`) rejects non-empty `query` or `fragment`.
   - `_parse_validated_port` (`attestation_gate.py:171-189`) and `validate_ci_run_url` / `_validate_ci_url_chars` (`proof.py:108-155`) reject backslashes, control characters (`<= 0x20` or `0x7F`), UTF-16 surrogates, credentials (`username`, `password`, `@`, `%40`), `ValueError` from `parsed.port`, and ports outside `1..65535`, while preserving valid custom HTTPS ports (`1..65535`) on self-hosted Forgejo/Jenkins/Dash URLs and SCP SSH remotes (`git@host:org/repo.git`).
   - `_validate_target_and_binding` (`attestation_gate.py:804-839`) catches `ValueError` from `validate_ci_run_url` and returns a structured `CiCheckRunResult(verified=False, error_code="CI_CHECK_RUN_FAILED")` so `TransitionEngine` returns `409 PROVENANCE_ATTESTATION_FAILED` without unhandled exceptions.
3. **Unverified Rekor `integratedTime`, DER Bounds & X.509 KU/EKU (`kanban/workflows/attestation_gate.py:1145-1312`):**
   - `_resolve_bundle_check_time` (`L1243-1255`) defaults `rekor_proof_verified: bool = False` and never substitutes untrusted `verificationMaterial.tlogEntries[0].integratedTime` for `dt.datetime.now(dt.UTC)`.
   - `_parse_rekor_integrated_time` (`L1223-1240`) rejects `bool`, enforces `isascii() and isdigit()`, bounds `0 <= epoch <= 253_402_300_799`, and catches `(ValueError, OverflowError, OSError)`.
   - `_decode_der_utf8_payload` (`L1145-1168`) and `_extract_fulcio_issuer` (`L1171-1193`) enforce exact short-form and minimal long-form DER UTF8String length bounds, strict UTF-8 decoding, and reject all ASCII control characters (`< 0x20` or `0x7F`) in issuer strings.
   - `_ca_has_cert_sign_usage` (`L1196-1204`) requires CA `BasicConstraints(ca=True)` and `KeyUsage(key_cert_sign=True)`, while `_leaf_has_code_signing_usage` (`L1207-1220`) requires leaf `KeyUsage(digital_signature=True, key_cert_sign=False)` and `ExtendedKeyUsageOID.CODE_SIGNING`.
4. **Fail-Closed `oidc_rules` & SLSA Provenance Hardening (`kanban/workflows/attestation_gate.py:924-953, 1258-1275, 1435-1526, 1608-1635`):**
   - Both `_parse_trust_material` (`L950`) and `_matches_oidc_identities` (`L1258-1275`) fail closed (`False`) when `oidc_rules` is empty or when either `issuer` or `subject` is blank, requiring both non-empty fields to match on shared Fulcio CAs.
   - `verify_slsa_provenance` (`L1616`) enforces `_RE_SLSA_DIGEST.fullmatch(clean_sha)` (`7..64` or `128` hex chars), `_find_matching_subject` (`L1435-1458`) enforces `isinstance(algo, str)` and `isinstance(val, str)`, allowlists only `sha256` and `sha512` (rejecting `md5` and `sha1`), and requires exact 128-hex length (`_SHA512_HEX_LEN = 128`) for `sha512` (`kanban/tests/workflows/test_attestation_gate.py:570-607`).
   - `_validate_in_toto_statement` (`L1502-1523`) rejects non-dict `predicate` with `SLSA_STATEMENT_INVALID` while guarding `runDetails`, `builder`, and `buildDefinition` against non-dict values.

## 2. Test Coverage, Static Checks & Line Bounds

- **Unit Tests & Coverage (`docs/qa/KAN-959/unit-test-results.txt:1-82`):** `63 passed in 14.63s` under `-v -W error` (`0` warnings, `0` failures) with `kanban/issues/proof.py` at `97%` and `kanban/workflows/attestation_gate.py` at `96%` (`TOTAL 96%`).
- **Build & Packet Verification (`docs/qa/KAN-959/build-check.txt:1-28`, `docs/qa/KAN-959/message-to-reality-checker.md:1-54`):** `ruff check`, `ruff format --check`, `mypy` (1928 source files), `lint-imports` (2 kept, 0 broken), and `check_no_dashes --all` all exited `0`, and every `file:Lstart-Lend` citation in `message-to-reality-checker.md` falls strictly within actual file EOF bounds.

**Verdict: APPROVED**
