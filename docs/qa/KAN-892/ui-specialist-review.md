# UI, UX & AX Specialist Gate Review - KAN-892

- **Ticket:** `KAN-892` (`[KB-GATE-60M-02] Remove 120s Ephemeral MCP Token Hard Cap for Long-Running Gates (Up to 60m with Immediate Revocation)`)
- **Commit Audited:** `b13cfd64db29fff5cd23c643242a64588be044be`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Screenshots:** `N/A - Non-UI Security Token Ticket` (pure backend security token TTL, AMEP attenuation lemma, internal renewal endpoint, linear DB constraint migration, and `GateWorkerRunner` lifecycle change; zero frontend component or CSS modifications)

## 1. Long-Gate Operator UX & Agent MCP Continuity (AX Contract)

- **Elimination of Mid-Audit `401` Dropouts Past 120s:** Raising `MAX_EPHEMERAL_TTL_SECONDS` to `3600` (`ephemeral_mcp_tokens.py:54`), `MAX_EPHEMERAL_TTL_NS` to `3_600_000_000_000` (`attenuation.py:45`), and `mcp_ephemeral_tokens_ttl_check` via linear migration `p6_66_ephemeral_mcp_token_ttl_3600s` eliminates premature 2-minute MCP read-access lockouts during thorough multi-turn `Reality Checker` transition audits (30m default / 60m ceiling).
- **Execution-Bound Minting & Non-Resetting Heartbeat Renewal (`agent/gates/runner.py:140-151, 785-846, 1527-1647`):** `GateWorkerRunner` computes execution-aligned TTLs via `resolve_ephemeral_gate_ttl_seconds(timeout_ms)`, renews active `kb_agt_eph_*` tokens alongside worker claim heartbeats via `renew_ephemeral_token()` **without** resetting `calls_used` (`<= 25` call budget preserved), and clamps expiry strictly to `min(execution_deadline, created_at + 3600s)` so token validity never outlives the UI-visible gate deadline.
- **Immediate Exit Revocation Hygiene (`agent/gates/runner.py:1582-1585`):** On gate approve, reject, cancel, error, or timeout, `finally` executes `await asyncio.shield(self._revoke_execution_ephemeral_tokens_safe(exec_id))`, invalidating all execution-bound tokens immediately so completed gates leave zero lingering active credentials.

## 2. RFC 7807 Fail-Closed Error Clarity & Zero Secret Leakage

- **Actionable, Updated Validation Messages:**
  - Out-of-bounds or boolean `ttl_seconds` (`<= 0`, `> 3600`, `True`, `False`) reject fail-closed with RFC 7807 `422 INVALID_EXPIRATION` (`detail="Ephemeral TTL must be between 1 and 3600 seconds."`).
  - Expired bound execution deadlines reject with `422 INVALID_EXPIRATION` (`detail="Bound execution deadline has already expired."`).
  - AMEP `I5` attenuation error copy (`attenuation.py:249`) is updated cleanly to `"Ephemeral token TTL exceeds maximum 3600 seconds."`.
  - Revoked or expired tokens return deterministic `401 TOKEN_EXPIRED_OR_REVOKED`, inactive principals return `401 DELEGATION_CHAIN_REVOKED`, and write tools / admin surface probes remain strictly denied (`EPHEMERAL_TOOL_FORBIDDEN`, `SURFACE_KEY_MISMATCH`).
- **Zero `kb_agt_eph_*` Token Leakage:** Delegation verification uses `fingerprint_token_12(token)` (`12`-hex digest prefix), DB lookups hash via `hash_mcp_api_key(token)`, and `_revoke_execution_ephemeral_tokens_safe` scrubs warning logs via `scrub_text(str(exc))`, ensuring raw `kb_agt_eph_*` secrets never appear in RFC 7807 problem bodies, logs, or UI error surfaces.

## 3. Test, Migration, Lemma & Build Verification

- **Unit, Migration & Security Coverage (`unit-test-results.txt`):** `134/134` tests passed (`96%` combined coverage: `100%` on `attenuation.py` and `mcp_ephemeral_token.py`, `97%` on `mcp_ephemeral.py`, `95%` on `ephemeral_mcp_tokens.py` and `runner.py`), including upgrade -> downgrade clamp -> re-upgrade lifecycle verification for `p6_66_ephemeral_mcp_token_ttl_3600s`.
- **Static, Architecture & Formal Lemma Proofs (`build-check.txt`):** Ruff, Mypy, `lint-imports` (`2 kept, 0 broken`), `check-migrations` (`132` migrations valid, single head `p6_66_ephemeral_mcp_token_ttl_3600s`), `scripts.check_no_dashes --all`, and `32/32` formal security lemmas (`23/23` canaries killed, `512` DRT samples, `0` mismatches) all passed cleanly.

Verdict: APPROVED
