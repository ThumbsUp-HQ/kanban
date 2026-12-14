## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `deploy/compose/docker-compose.yml` | `L21-L29, L65-L82, L136-L151` | Primary Source |
| `docker-compose.yml` | `L20-L28, L58-L64, L78-L84, L135-L150, L299-L307` | Primary Source |
| `kanban/tests/security/test_caddy_and_trusted_proxies.py` | `L125-L136` | Test |
| `tests/deploy/test_sec_infra_013.py` | `L1-L386` | Primary Source |

---
# Verification Proof Packet: KAN-785 (SEC-INFRA-013)

## Summary of Changes

Closed `SEC-INFRA-013` (`CWE-348`: Uvicorn `--forwarded-allow-ips=*` in Docker Compose breaks `client_ip.py` trust model and enables `app_net` IP/scheme spoofing):

1. **Pinned `app_net` IPAM and `reverse-proxy` static IP (`docker-compose.yml`, `deploy/compose/docker-compose.yml`):**
   - Synchronized `networks.app_net.ipam.config` (`subnet: 172.28.0.0/16`) into root `docker-compose.yml` to match `deploy/compose/docker-compose.yml`.
   - Assigned `reverse-proxy` (Caddy) a deterministic static IPv4 address (`ipv4_address: 172.28.0.10`) on `app_net`, avoiding `.0` network and `.1` bridge gateway.
2. **Disabled Uvicorn `ProxyHeadersMiddleware` and pinned `KB_TRUSTED_PROXIES` (`docker-compose.yml`, `deploy/compose/docker-compose.yml`):**
   - Replaced `--proxy-headers` and `--forwarded-allow-ips=*` on both `kanban-api` and `mcp-server` with `--no-proxy-headers` so Uvicorn never pre-overwrites `scope['client']` or `scope['scheme']` before `kanban.security.client_ip.resolve_client_ip`, `kanban.security.headers._is_https_request`, `mcp.metadata`, or `mcp.auth`.
   - Pinned `KB_TRUSTED_PROXIES` default on both `kanban-api` and `mcp-server` to `${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}` (strictly `reverse-proxy` + loopback, rather than `172.28.0.0/16` where sibling `agent-runtime` resides).
3. **Regression & Security Tests (`tests/deploy/test_sec_infra_013.py`, `kanban/tests/security/test_caddy_and_trusted_proxies.py`):**
   - Added 4-category security regression suite in `tests/deploy/test_sec_infra_013.py` covering positive single/multi-hop forwarding from `172.28.0.10`, negative `app_net` sibling (`172.28.0.50`) IP/scheme spoofing closure and zero `--forwarded-allow-ips=*` / `--proxy-headers` / `172.28.0.0/16` invariants, Compose/standalone parity, and static IP/concurrent isolation bounds.
   - Updated approved (`#166`) assertion in `kanban/tests/security/test_caddy_and_trusted_proxies.py:132` from `"172.28.0.0/16"` to assert `"172.28.0.10/32" in trusted_proxies_cfg` and `"172.28.0.0/16" not in trusted_proxies_cfg`.

## Verification Artifacts

- `docs/qa/KAN-785/unit-test-results.txt`: 195/195 tests passed (`-W error`, `PYTEST_EXIT=0`), `kanban/security/client_ip.py` at `100%` coverage (110 Stmts, 0 Miss, 52 Branch, 0 BrPart).
- `docs/qa/KAN-785/build-check.txt`: `ruff check` (0), `ruff format --check` (4283 files, 0), scoped `mypy` (`tests/deploy/test_sec_infra_013.py`, `kanban/tests/security/test_caddy_and_trusted_proxies.py`, `kanban/security/client_ip.py` -> 0 issues), `lint-imports` (2 kept, 0 broken), `scripts.check_no_dashes --all` (0), and `scripts.check_compose_networks` on both `docker-compose.yml` and `deploy/compose/docker-compose.yml` (PASS, 0). Repo-wide `uv run mypy` reported 4 pre-existing errors solely in untouched `kanban/tests/ops/test_sec_opsio_007.py` on `main`.
- `docs/qa/KAN-785/git-diff.patch`: Diff of `docker-compose.yml`, `deploy/`, `kanban/`, and `tests/` from `HEAD`.
- `docs/qa/KAN-785/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
