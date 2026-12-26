## Turn-1 Primary Source Files

| File | Verified Range | Purpose |
| :--- | :--- | :--- |
| `tests/test_workspace_layout.py` | `L85-L150` | Enforces 5 new `AGENTS.md` manifests, `CLAUDE.md -> AGENTS.md` symlinks, 7 headings, and 24,000-byte cap |
| `scripts/tests/test_custom_agent_manifests.py` | `L255-L286` | Enforces zero `"call_mcp_tool"` and zero Unicode dashes across all 10 `AGENTS.md` files |
| `mcp/AGENTS.md` | `L1-L72` | Refreshed MCP manifest (24 tools, `internal_hmac` + JWKS, Query DSL, 45s gate waits) |
| `kanban/web/AGENTS.md` | `L1-L35` | New React 19 + Vite 8 + TypeScript 5.9 SPA manifest |
| `deploy/AGENTS.md` | `L1-L31` | New 5-network Compose, Caddy, standalone, and seccomp manifest |

# Verification Packet - KAN-907 (`[KB-AUDIT-AGENTS-01]`)

| Check | Outcome | Evidence |
| :--- | :--- | :--- |
| Manifest Refresh (5 existing `AGENTS.md`) | PASS (`< 24,000` bytes each) | `build-check.txt`, `git-diff.patch` |
| New Manifests + `CLAUDE.md` Symlinks (5 dirs) | PASS (`-> AGENTS.md`, 7 headings) | `build-check.txt`, `tests/test_workspace_layout.py` |
| Targeted Pytest Suite (`-W error`) | PASS (`57 passed in 6.44s`) | `unit-test-results.txt` |
| Dash & Secret Scan Gates | PASS (0 Unicode dashes, 0 leaks) | `build-check.txt` |
| Specialist Reviews (Docs/Manifests) | Attached and APPROVED | `api-specialist-review.md`, `ui-specialist-review.md` |
| Integrity Manifest (`sha256sum`) | PASS (computed last) | `changed-files-manifest.txt` |
