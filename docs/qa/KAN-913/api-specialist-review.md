# API & Formal-Verification Specialist Review: KAN-913

- **Ticket:** `KAN-913` (`[KB-LEMMA-WITNESS-03]`)
- **Worktree / Commit:** `swarm-b-lemma-c3-1b5be8c3` / `976cb6a7`
- **Reviewer:** `backend-architect` (API & Formal-Verification Specialist Gate, read-only review)
- **Verdict:** **`APPROVED`**

---

## 1. AMEP Attenuation (`kanban/security/lemmas/attenuation.py`) - PASS

- **Mandatory ephemeral timing & TTL (`attenuation.py:383-396,430-445`):**
  - `_validate_single_step_core` rejects `expires_at_mono_ns <= now_ns`, future `issued_at_mono_ns > now_ns`, and `issued_at_mono_ns >= expires_at_mono_ns`.
  - `_validate_ephemeral_step` requires explicit `expires_at_mono_ns` and `issued_at_mono_ns`, and rejects `(expires_at_mono_ns - issued_at_mono_ns) > MAX_EPHEMERAL_TTL_NS` (`3_600_000_000_000` ns = 3600s).
- **Surface tool allowlists (`attenuation.py:60-116,336-364`):**
  - `SURFACE_ALLOWED_EPHEMERAL_TOOLS` restricts `agent` to `{"search_tickets", "read_ticket"}`, `docs` to `{"search_knowledge", "read_doc", "search"}`, and `admin` to `frozenset()`.
  - `SURFACE_ALLOWED_TOOLS` covers `agent`, `docs`, and `admin`; `workflow_execution` and `ephemeral_token` are forbidden on `"admin"`.
- **Unsurfaced parent escalation guard (`attenuation.py:472-479`):**
  - Rejects `parent.surface is None -> child.surface == "admin"` whenever `parent.step_kind != "session" or parent.depth != 0`, preserving root `session(depth=0) -> "admin"` while closing mid-chain escalation.
- **Credential fingerprints & workspace confinement (`attenuation.py:286-289,375-380,528-547`):**
  - `token_fingerprint_12` enforces `^[0-9a-f]{12}$` without interpolating rejected values into exceptions, and is mandatory on all `CREDENTIAL_STEP_KINDS`.
  - `_resolve_chain_workspace` validates caller `workspace_id` against `leaf.workspace_allowlist` and binds resolved attenuation metadata onto the minted `LemmaWitness`.

## 2. FastAPI Witness Guards (`kanban/security/lemmas/guards.py`) - PASS

- **`token_scopes` intersection & timing floor (`guards.py:111-115,375-419,532`):**
  - `_compute_admin_witness_capability_mask` intersects `parse_token_scope_mask(principal.token_scopes)` and `principal.credential_boundary.capability_mask`.
  - All three witness dependencies execute inside `async with timing_floor(floor_ms=25.0):`.
- **Workspace boundary check (`guards.py:97-108,128,150,407`):**
  - `_enforce_boundary_workspace` invokes `principal.credential_boundary.allows_workspace(workspace_id)` and raises `403 CREDENTIAL_SCOPE_VIOLATION` on mismatch.
- **Multi-source object ID & `fencing_token` reconciliation (`guards.py:243-270,309-343`):**
  - Rejects multiple malformed/conflicting UUIDs or `fencing_token` values with `422 VALIDATION_FAILED`.

## 3. Witness Binding & Composition (`kanban/security/lemmas/witness.py`) - PASS

- **Constant-time UTF-8 string comparison (`witness.py:214-221`):** UTF-8 encodes operands before `hmac.compare_digest` and catches `UnicodeEncodeError`.
- **Binding checks (`witness.py:511-520,629,649-651,686-712`):** `expected_lemma_id`, `expected_spec_sha256`, `require_agent_match=True`, one-shot `consume_nonce` (bounded `65_536`), and callable `session.in_transaction() is True`.
- **Canonical catalog & non-promoting composition (`witness.py:244-263,374-382,736-744,770-777,908-924`):** Validates atomic and recursive `CONJ` specs (depth `<= 16`), forbids promoting `None` to concrete values, and narrows attenuation fields monotonically.

## 4. Proof Receipts (`kanban/security/lemmas/receipts.py`) - PASS

- **Injective HMAC framing & fail-closed default (`receipts.py:611-633,1039,1147-1168`):** `length_prefixed_bytes` with `b"\x00"`/`b"\x01"` tagging; `eff_require_hmac = True` whenever `master_kek` or HMAC fields are present.
- **Freshness, constants, and scalar invariants (`receipts.py:667-725,1094-1144`):** Validates `issued_at_unix_s`, `reflected_constants_sha256`, `0 <= capability_mask <= 255`, non-empty `receipt_id`/`theorem_id`, and `(verdict == "PROVEN") == (failed_lemma is None)`.
- **Pre-scrub control chars & encoded secret scrubbing (`receipts.py:335-343,385-507,636-640,801-803`):** Rejects NUL/C0/DEL/C1/`\u2028`/`\u2029`/`Cc`/`Cf` pre-scrub and catches URL-encoded + 4-offset Base64/Base64URL secret variants.
- **CLI receipt invariant (`agent/cli_commands/validate_lemmas.py:800-819`):** Populates `failed_lemma` on DRT/AMEP failures.

## 5. Tests, Coverage, Import Boundaries & Proof Packet - PASS

- **Tests & `-W error` (`docs/qa/KAN-913/unit-test-results.txt`):** `99 passed in 28.88s` + `1 passed in 1.10s` = **`100 passed`**, plus `uv run kanban-agent validate-lemmas --drt-samples 32 --permutations 2` (`EXIT=0`, `32/32 PROVEN`, `23/23 canaries killed`, `256 DRT samples / 0 mismatches`).
- **Exact combined stmt+branch coverage:** `attenuation.py 99.42%`, `guards.py 97.01%`, `receipts.py 96.62%`, `witness.py 97.26%`, **`TOTAL 97.36%` (`2064/2120`)**.
- **Zero `database` imports** in `attenuation.py`/`receipts.py`/`witness.py`; `lint-imports` `2 kept, 0 broken`; `ruff`/`mypy`/`check_no_dashes --all`/`secret_scan_gate --staged & --full-history` all `EXIT=0`.
- **Manifest & scope:** `15/15` entries, strictly zero overlap with `KAN-911`'s 7 lemma modules (`test_admin_lemmas.py:290-335` vs `KAN-911` `L1178`).

## Non-Blocking Observations (Optional Follow-Ups)
1. `attenuation.py:79`: `"update_workpad"` remains in `SURFACE_ALLOWED_TOOLS["agent"]` (align with `KAN-911` cleanup in follow-up).
2. `attenuation.py:347-357`: tighten cross-surface read-only ephemeral tool mixing if unintended.
3. `witness.py:649`: acquire `_CONSUMED_NONCES_LOCK` unconditionally for free-threaded Python builds.

Verdict: **`APPROVED`**
