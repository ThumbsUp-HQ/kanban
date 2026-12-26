# KAN-906 ([KB-AUDIT-SEC-MCP-02]) Verification Handoff

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `mcp/scoping.py` | `L790-L880` | Boundary allowlists, nested targets, and prefix extraction |
| `mcp/surfaces/agent/update_ticket.py` | `L720-L805` | CAS delta recomputation and caller ETag enforcement |
| `kanban/issues/proof.py` | `L317-L405, L475-L565` | Proof hydration hardening and report sanitization |
| `mcp/jwks_cache.py` | `L100-L195` | Empty-JWKS guard, duplicate kid rejection, rotation cooldown |
| `database/dsn.py` | `L55-L145` | Secret file mode/UID/ancestor O_NOFOLLOW verification |
| `kanban/sandbox/remote_client.py` | `L101-L135, L240-L286` | Unix socket lstat/owner/mode and production TCP guard |

## Summary of Changes

- Hardened [scoping.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/mcp/scoping.py) against workspace UUID/slug bypasses and enforced `CredentialBoundary` project allowlists on `source`, `target`, `issue`, `issue_key`, `links[].target`, `children[]`, and `issue:`/`project:` prefixes.
- Hardened [query_dsl.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/mcp/query_dsl.py) and [lod.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/mcp/lod.py) with bounded `assert_no_surrogates` recursion depth (`MAX_SURROGATE_DEPTH = 32`), conflicting `workspace` + `project="ws-b/KEY"` rejection, repeated `parent:` rejection, and ASCII/C1 control-char checks.
- Hardened [update_ticket.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/mcp/surfaces/agent/update_ticket.py) to enforce caller-supplied `etag` on patch/append, recompute non-description deltas on CAS retry, and scan `assignees_add` for secrets and surrogates.
- Hardened [proof.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/kanban/issues/proof.py) to strip Unicode `Cf` chars, parse fenced code blocks before HTML comments, reject `NOT READY`/`REJECT`/grades `B`-`F` via structured matching, and strictly validate `canonical_ticket_key`, `%`, `qa_dir`, and `report_path`.
- Hardened [jwks_cache.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/mcp/jwks_cache.py), [dsn.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/database/dsn.py), and [remote_client.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/kanban/sandbox/remote_client.py) against empty JWKS wipes, duplicate `kid`s, forged-kid rotation starvation, permissive secret files/symlinked ancestors, Valkey/DSN injection, production plaintext TCP, unsafe Unix sockets, and unbounded `timeout_ms`.
- Added [test_audit_sec_mcp_hardening.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/mcp/tests/test_audit_sec_mcp_hardening.py), [test_proof_hardening.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/kanban/tests/issues/test_proof_hardening.py), and [test_dsn_hardening.py](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0/database/tests/test_dsn_hardening.py): 396 tests passed (`-W error`), 96% combined branch+statement coverage across all 8 modules (`unit-test-results.txt`, `build-check.txt`).
