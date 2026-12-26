# KAN-913 ([KB-LEMMA-WITNESS-03]) Verification Handoff

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `kanban/security/lemmas/attenuation.py` | `L245-L315, L440-L530, L560-L639` | Constrained `DelegationSurface`, `ephemeral_token` `issued_at_mono_ns`/TTL <= 3600s, `token_fingerprint_12`, surface tool allowlists, `workspace_id` check, and bound witness metadata |
| `kanban/security/lemmas/guards.py` | `L100-L165, L280-L365, L380-L435` | `parse_token_scope_mask` intersection, `timing_floor(floor_ms=25.0)`, `credential_boundary.allows_workspace`, conflicting object ID rejection (422), and `fencing_token` binding |
| `kanban/security/lemmas/witness.py` | `L365-L450, L690-L780, L925-L1002` | UTF-8 `_compare_str_digest`, strict `require_agent_match=True`, `expected_lemma_id`, `expected_spec_sha256`, `consume_nonce` replay defense, callable `in_transaction()`, catalog validation, and zero `None`-promotion in `combine_witnesses` |
| `kanban/security/lemmas/receipts.py` | `L580-L630, L795-L885, L1165-L1251` | Length-prefixed HMAC, fail-closed `master_kek=None` on signed receipts, `issued_at_unix_s`/`max_age_s` and `reflected_constants_sha256` checks, `0 <= capability_mask <= 255`, `PROVEN` iff `failed_lemma is None`, NUL/control rejection, and URL/Base64 caller-secret detection |
| `kanban/tests/security/lemmas/test_wave_c3_attenuation_guards_receipts_witness.py` | `L135-L215, L1580-L1661` | Zero-`database`-import AST gate, Hypothesis multi-hop attenuation, FastAPI guard clamping/conflicts/timing floor, witness forgery/non-ASCII/`None`-promotion/replay, and receipt HMAC/NUL/secret/wire tests |
| `agent/cli_commands/validate_lemmas.py` | `L795-L830` | Fallback `suite_failed_lemma` attribution when DRT or AMEP cases fail while `proof_report.all_proven` is True |
| `kanban/tests/security/lemmas/test_amep_attenuation.py` | `L190-L235` | Credential-bearing `docs_child` `ephemeral_token` fixture updated to supply mandatory `token_fingerprint_12` |
| `kanban/tests/security/lemmas/test_witness_and_guards.py` | `L445-L500` | Updated legacy `combine_witnesses` assertions so `None` `rls_tx_epoch`/`fencing_token` is never promoted to a concrete value |
| `kanban/tests/api/admin/test_admin_lemmas.py` | `L295-L330` | Updated signed-receipt `verify_lemma_proof_receipt(r_dict)` assertion to expect `False` when `master_kek=None` unless `require_hmac=False` |

## Spec C3 Implementation Summary

1. **AMEP Attenuation (`kanban/security/lemmas/attenuation.py`, zero `database` imports):**
   - Required explicit `issued_at_mono_ns` on `ephemeral_token` steps, rejected future `issued_at_mono_ns > now_mono_ns` and `issued_at_mono_ns >= expires_at_mono_ns`, and rejected `(expires_at_mono_ns - issued_at_mono_ns) > MAX_EPHEMERAL_TTL_NS` (`3600s`).
   - Constrained `DelegationStep.surface` to `Literal["agent", "docs", "admin"] | None`, enforced `SURFACE_ALLOWED_TOOLS` and `SURFACE_ALLOWED_EPHEMERAL_TOOLS`, and forbade `parent.surface is None -> "admin"` on all non-root-`session` parents (`parent.step_kind != "session" or parent.depth != 0`, preserving root `session(depth=0) -> "admin"` for `kb_adm_*` key introspection).
   - Required 12-hex `token_fingerprint_12` on credential steps (`mcp_api_key`, `oauth_grant`, `ephemeral_token`), validated caller `workspace_id` against `leaf.workspace_allowlist`, and bound `delegation_depth`, `surface`, `project_allowlist`, `allowed_tools`, `remaining_calls`, and `token_fingerprint_12` onto minted `LemmaWitness`.

2. **FastAPI Witness Guards (`kanban/security/lemmas/guards.py`, zero direct `database` imports, unexported from `kanban.security.lemmas.__all__`):**
   - Intersected `parse_token_scope_mask(principal.token_scopes)` into `capability_mask` inside `require_admin_aal2_witness` and `require_admin_aal2_tx_witness` and wrapped both admin guards in `timing_floor(floor_ms=25.0)`.
   - Enforced `principal.credential_boundary.allows_workspace(...)` in `_resolve_admin_witness_workspace_id` and `require_admin_aal2_tx_witness` (`403 CREDENTIAL_SCOPE_VIOLATION`).
   - Reconciled multi-source target object IDs across path, query, and JSON body in `_extract_target_object_id` (`422 VALIDATION_FAILED` on conflicting IDs) and extracted/reconciled `fencing_token` across headers (`X-Kanban-Fencing-Token`, `X-KB-Fencing-Token`), query, state, and JSON body.

3. **Witness Binding & Composition (`kanban/security/lemmas/witness.py`, zero `database` imports):**
   - UTF-8 encoded string digests before `hmac.compare_digest` (`_compare_str_digest`) so non-ASCII `request_id` or `rls_tx_epoch` mismatches fail closed with `WitnessBindingError` instead of `TypeError`.
   - Added `expected_lemma_id`, `expected_spec_sha256`, one-shot `consume_nonce` replay rejection (`_CONSUMED_WITNESS_NONCES` over 16-byte sealed `_nonce`), strict `require_agent_match: bool = True` default, and mandatory callable `session.in_transaction()` returning `True` when `rls_tx_epoch` is asserted.
   - Rejected unregistered `lemma_id` values and non-canonical `spec_sha256` digests in `_mint_witness` and `combine_witnesses` (supporting recursive `CONJ(...)` verification), and forbade `combine_witnesses` from promoting `None` (`workspace_id`, `object_id`, `rls_tx_epoch`, `fencing_token`) to concrete values.

4. **Proof Receipts (`kanban/security/lemmas/receipts.py`, zero `database` imports):**
   - Switched `_compute_receipt_hmac` to injective `length_prefixed_bytes` with `b"\x00"`/`b"\x01"` `None`-vs-empty tagging and defaulted `require_hmac=True` whenever `receipt_hmac_sha256` or `receipt_key_id` is present so `master_kek=None` fails closed on signed receipts.
   - Added optional `issued_at_unix_s` / `max_age_s` freshness and `reflected_constants_sha256` / `verify_reflected_constants` verification (preserving deterministic wire serialization parity across `LemmaProofReceipt.to_dict()` and `LemmaProofReceiptOut.model_dump()`).
   - Enforced `0 <= capability_mask <= 255`, non-empty `receipt_id`/`theorem_id`, `(verdict == "PROVEN") == (failed_lemma is None)`, pre-scrub NUL/C0/C1/Cf control-character rejection on `workspace_id`/`receipt_key_id`/`receipt_id`, expanded `_SENSITIVE_KEY_NAMES` + suffix matching, and URL-encoded + 4-offset Base64/Base64URL caller-secret scrubbing and residual detection.

5. **Intentional Soundness Updates to Existing CLI/Tests:**
   - `agent/cli_commands/validate_lemmas.py`: populated `suite_failed_lemma = first_failed or first_failed_drt or amep_failed_lemma` when `not all_suite_ok` so `COUNTEREXAMPLE` CLI receipts satisfy `(verdict == "PROVEN") == (failed_lemma is None)`.
   - `test_amep_attenuation.py`, `test_witness_and_guards.py`, and `test_admin_lemmas.py`: updated 3 legacy assertions that previously relied on `token_fingerprint_12=None` on an `ephemeral_token`, `None`-promotion in `combine_witnesses`, and `verify_lemma_proof_receipt(signed_dict)` passing without `master_kek`.

## Verification Evidence

- **Unit & Integration Suites (`docs/qa/KAN-913/unit-test-results.txt`):**
  - `99 passed in 28.88s` (`EXIT=0`) under `-W error --cov-branch` across `kanban/tests/security/lemmas/`, `agent/tests/cli/test_validate_lemmas.py`, `kanban/tests/api/admin/test_admin_lemmas.py`, `kanban/tests/security/test_ephemeral_gate_token_ttl.py`, `kanban/tests/security/test_ephemeral_mcp_tokens.py`, `kanban/tests/security/test_mcp_keys.py`, and `mcp/tests/test_ephemeral_auth.py`.
  - `1 passed in 1.10s` (`EXIT=0`) on `kanban/tests/api/test_sec_domain_015.py -k case3f` under `-W error`.
  - `uv run kanban-agent validate-lemmas --drt-samples 32 --permutations 2` (`EXIT=0`, `32/32 PROVEN`, `23/23 canaries killed`, `256 DRT samples / 0 mismatches`).
- **Combined Statement + Branch Coverage (`>= 95.0%` target):**
  - `kanban/security/lemmas/attenuation.py`: **99%** (`230` stmts / `1` miss, `114` branches / `1` partial; `342/344 = 99.42%`)
  - `kanban/security/lemmas/guards.py`: **97%** (`230` stmts / `5` miss, `104` branches / `5` partial; `324/334 = 97.01%`)
  - `kanban/security/lemmas/receipts.py`: **97%** (`505` stmts / `14` miss, `206` branches / `10` partial; `687/711 = 96.62%`)
  - `kanban/security/lemmas/witness.py`: **97%** (`529` stmts / `13` miss, `202` branches / `7` partial; `711/731 = 97.26%`)
  - **Combined Total:** **97%** (`1494` stmts / `33` miss, `626` branches / `23` partial; `2064/2120 = 97.36%`)
- **Static Analysis, Boundaries & Hygiene (`docs/qa/KAN-913/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy` (11 source/test files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes.py --all`, and `secret_scan_gate.py` (`--staged` and `--full-history`) all `EXIT=0`.
- **Specialist Reviews:** `docs/qa/KAN-913/ui-specialist-review.md` (`N/A - Non-UI`) and `docs/qa/KAN-913/api-specialist-review.md`.
