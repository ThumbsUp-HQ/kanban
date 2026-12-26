# Reality Checker Forensic Verification Packet - KAN-892

**Scope:** `N/A - Non-UI Security Token Ticket` (`[KB-GATE-60M-02] Remove 120s Ephemeral MCP Token Hard Cap for Long-Running Gates (Up to 60m with Immediate Revocation)`).

**Screenshots:** `N/A - Non-UI Security Token Ticket`

## 1. Core Non-QA Source & Test Files (`read_file(Path, StartLine, EndLine)`)

| File Path | Start Line | End Line | What to Verify |
| :--- | :---: | :---: | :--- |
| `kanban/security/ephemeral_mcp_tokens.py` | 40 | 845 | `MAX_EPHEMERAL_TTL_SECONDS = 3600`; `bool`/bounds rejection (`422 INVALID_EXPIRATION`); `_verify_active_execution_binding` resolves bound invocation `deadline_at`; `mint_ephemeral_token` and `renew_ephemeral_token` cap `expires_at <= min(execution_deadline, created_at + 3600s)` and enforce AMEP I1..I6 (`min(parent_expiry, execution_deadline, created_at + 3600s)`); `renew_ephemeral_token` re-verifies active execution + active principals (`populate_existing=True`) without resetting `calls_used` |
| `kanban/security/lemmas/attenuation.py` | 40 | 255 | `MAX_EPHEMERAL_TTL_NS = 3_600_000_000_000` and AMEP_I5 error detail `"Ephemeral token TTL exceeds maximum 3600 seconds."` |
| `kanban/api/internal/mcp_ephemeral.py` | 30 | 180 | `MintEphemeralTokenRequest.ttl_seconds: int = 120` and `RenewEphemeralTokenRequest.ttl_seconds: int = 120` without Pydantic `Field(le=3600)` so RFC 7807 `INVALID_EXPIRATION` (`422`) is preserved; `/internal/v1/mcp/ephemeral-tokens/renew` protected by `verify_mint_service_principal` (`allowed_principals=("agent-runtime", "kanban-api")`) |
| `agent/gates/runner.py` | 140 | 155 | `resolve_ephemeral_gate_ttl_seconds(timeout_ms)` aligns ephemeral token TTL with `min(MAX_EPHEMERAL_TTL_SECONDS, max(1, math.ceil(timeout_ms / 1000)))` |
| `agent/gates/runner.py` | 785 | 875 | `_mint_execution_ephemeral_token`, `_renew_execution_ephemeral_token`, `_revoke_execution_ephemeral_tokens`, and `_revoke_execution_ephemeral_tokens_safe` |
| `agent/gates/runner.py` | 1525 | 1645 | `GateWorkerRunner.poll_once()` mints execution-bound token, renews in `_heartbeat_lease`, and guarantees `try ... finally` revocation via `asyncio.shield` across approve, timeout, `CancelledError`, and unexpected harness exception |
| `database/models/mcp_ephemeral_token.py` | 45 | 55 | `mcp_ephemeral_tokens_ttl_check` updated to `expires_at > created_at AND expires_at <= created_at + interval '3600 seconds'` |
| `database/migrations/versions/p6_66_ephemeral_mcp_token_ttl_3600s.py` | 1 | 28 | Migration `p6_66_ephemeral_mcp_token_ttl_3600s` (local `down_revision = "p6_64_harden_manifest_role_bindings_rpc"`, ready for `merge-ci` to repoint onto `p6_65_raise_gate_timeout_ceiling_60m`) |
| `database/migrations/sql/p6_66_ephemeral_mcp_token_ttl_3600s.up.sql` | 1 | 10 | Drops `mcp_ephemeral_tokens_check1` and `mcp_ephemeral_tokens_ttl_check` and adds `mcp_ephemeral_tokens_ttl_check` (`3600 seconds`) without transaction control |
| `database/migrations/sql/p6_66_ephemeral_mcp_token_ttl_3600s.down.sql` | 1 | 14 | Clamps `expires_at > created_at + interval '120 seconds'` rows to `created_at + interval '120 seconds'` before restoring the `120 seconds` constraint |
| `kanban/tests/security/test_ephemeral_gate_token_ttl.py` | 1 | 620 | Positive 1800s/3600s mint & AMEP verification past 120s, negative `3601`/`0`/`-1`/`bool` rejection, write-tool & `/mcp/admin` denial, Trap B deadline/parent expiry confinement, `renew_ephemeral_token` & `/internal/v1/mcp/ephemeral-tokens/renew` RBAC + `kanban_app` RLS tests |
| `agent/tests/gates/test_ephemeral_gate_runner_ttl.py` | 1 | 265 | `resolve_ephemeral_gate_ttl_seconds`, 30m/60m AMEP attestation, and live DB `GateWorkerRunner.poll_once()` `try ... finally` revocation on approve, timeout, `CancelledError`, and unexpected exception |
| `kanban/tests/security/test_ephemeral_mcp_tokens.py` | 190 | 310 | Updated `121` -> `3601` and `interval '125 seconds'` -> `interval '3605 seconds'` |
| `database/tests/migrations/test_p6_66_ephemeral_mcp_token_ttl_3600s_migration.py` | 1 | 135 | Full `upgrade -> 3600s row / 3601s check -> downgrade clamp to 120s / 125s check -> re-upgrade` migration lifecycle test |

## 2. Summary of Proof & Specialist Reviews

- **Specialist Reviews:** Approved in api-specialist-review.md and ui-specialist-review.md.
- **Screenshots:** `N/A - Non-UI Security Token Ticket`
- **Tests & Coverage (`docs/qa/KAN-892/unit-test-results.txt`):** `134 passed in 27.85s` under `pytest -W error` (`0` warnings, `0` failures) across `test_ephemeral_gate_token_ttl.py`, `test_ephemeral_mcp_tokens.py`, `test_amep_attenuation.py`, `test_internal_route_isolation.py`, `test_sec_sndbx_012.py`, `agent/tests/gates/`, `test_validate_lemmas.py`, `test_p1_17_models.py`, `test_p6_66_ephemeral_mcp_token_ttl_3600s_migration.py`, and `mcp/tests/test_ephemeral_auth.py`. Coverage: `agent/gates/runner.py` `95%`, `database/models/mcp_ephemeral_token.py` `100%`, `kanban/api/internal/mcp_ephemeral.py` `97%`, `kanban/security/ephemeral_mcp_tokens.py` `95%`, `kanban/security/lemmas/attenuation.py` `100%` (`96%` total).
- **Static Checks & Lemma CLI (`docs/qa/KAN-892/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), `python -m scripts.check_no_dashes --all`, `kanban-ctl db check-migrations --static-only` (`132 migrations valid`), and `kanban-agent validate-lemmas` (`32/32 PROVEN`, `23/23` canaries killed, `512` DRT samples, `0` mismatches) all exited `0`.
