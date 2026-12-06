# Verification Proof Packet: KAN-611

## Ticket Summary
**KAN-611**: `[KB-COMPOSE-PRODUCTION-WORKERS] Wire 5-Network Docker Compose agent-runtime & script-sandbox Services to Hardened Production Worker Loops`

## Architecture & Security Changes

### 1. Replaced Non-Existent `kanban.agent_placeholder` Across All 5 Compose Surfaces (Strict 5-Network Isolation)
- Updated `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, and `kanban/standalone/export_service.py` (dropping `["uv", "run", ...]` since `uv` is absent in `runtime-slim`) so `agent-runtime` executes `["kanban-agent", "run-gate-worker"]`.
- Preserved strict 5-network isolation across all 5 surfaces:
  - `agent-runtime`: strictly `networks == {"app_net", "egress_llm_net"}` (never joins `data_net`), zero `env_file` (never mounts `.env.production` into internet-egressing `agent-runtime`), zero `POSTGRES_PASSWORD`, `KANBAN_APP_PASSWORD`, `KANBAN_MIGRATOR_PASSWORD`, `VALKEY_PASSWORD`, `KB_AUTH_PEPPER_B64`, or `KB_SESSION_HMAC_KEY_B64`, mounts shared `git_mirrors_data:/var/lib/kanban/data/git-mirrors` (`STOR-03`), sets `KANBAN_API_BASE_URL` (`http://kanban-api:8000` / `http://kanban:8080`), and authenticates strictly with least-privilege `MASTER_KEK` (`secrets: [master_kek]` + `KANBAN_MASTER_KEK_FILE=/run/secrets/master_kek` in repo Compose files, `KB_MASTER_KEK_B64: "${KB_MASTER_KEK_B64}"` in ops/standalone compose exporters, and `KANBAN_MASTER_KEK: "${MASTER_KEK}"` in `export_service.py`).
  - `kanban-api`: strictly `networks == {"app_net", "data_net"}`.
  - `script-sandbox` / `sandbox`: strictly `networks == {"sandbox_net"}` with explicit `user: "10001:10001"` and dedicated isolated tmpfs `/run/kanban/sandbox:uid=10001,gid=10001,mode=0700` (never shares root `/run/kanban` `STOR-07` wholesale).
- Added `@internal_routes path /internal/* /api/v1/internal/*` -> `respond @internal_routes 404` and stripped spoofable `X-KB-Internal-Auth` / `X-KB-Internal-Signature` / `X-KB-Service-Principal` / `X-Client-Cert-*` headers across all `reverse_proxy` blocks in `kanban/ops/compose_export.py` Caddyfile template for full parity with `deploy/caddy/Caddyfile` and `kanban/standalone/compose_export.py`.

### 2. HTTP Internal Service Dispatch for `run-gate-worker` (Zero `DATABASE_URL` Required)
- Added `kanban/api/internal/gate_worker.py` mounted under `/api/v1/internal/gate-worker/{claim,heartbeat,decision,failure,transcript}` with `include_in_schema=False` on every route and router (preserving OpenAPI schema counts `309 paths / 414 ops / 417 schemas` and zero `/internal` schema paths in `test_feature_comparison_parity.py` and `test_internal_route_isolation.py`).
- Every internal gate-worker route enforces `verify_internal_service_auth(request, allowed_principals=("agent-runtime", "kanban-api"), body_bytes=body_bytes)` (`CRYP-01` HKDF `internal-service-v2/agent-runtime`). Missing or forged HMAC returns HTTP `401`, wrong service principal (`mcp-gateway`) returns HTTP `403`.
- Added the 5 headless HMAC-only `/api/v1/internal/gate-worker/*` routes to `CSRF_EXEMPT_PATHS` in `kanban/auth/sessions/csrf.py`.
- Enhanced `kanban/security/service_auth.py` `_resolve_root_kek` to resolve standalone `KANBAN_MASTER_KEK`/`KB_MASTER_KEK_B64` and `KANBAN_MASTER_KEK_FILE` (`/run/secrets/master_kek`) fail-closed without requiring `KANBAN_AUTH_PEPPER` or `KANBAN_SESSION_HMAC_KEY` on `agent-runtime`.
- Implemented `HttpGateWorkerRunner` in `agent/cli_commands/run_gate_worker.py` so `kanban-agent run-gate-worker` defaults to signed HTTP internal service dispatch when `DATABASE_URL` is unset, supports deterministic offline `--once` fixture mode (`--fixture` or `KANBAN_GATE_WORKER_FIXTURE=1`) with `FixtureLLMProvider`, preserves direct-DB mode when `DATABASE_URL` is explicitly set, and drains cleanly on `SIGTERM`/`SIGINT`.

### 3. Hardened `kanban/sandbox/worker.py` IPC Loop (`UID 10001:10001`)
- Replaced the 16-line `return 0` stub with an async bounded length-prefixed Unix-socket IPC worker (`python -m kanban.sandbox.worker run`, `--once`, and `--healthcheck`) listening on `/run/kanban/sandbox/worker.sock` (mode `0600` inside `0700` dir).
- Enforces hard security limits:
  - Frame and input payload `<= 262,144` bytes (`PAYLOAD_TOO_LARGE` rejected immediately before body allocation).
  - Stdout `<= 65,536` bytes (`SCRIPT_OUTPUT_TOO_LARGE`).
  - Tier A `TierAWasmRunner`: `max_fuel <= 50,000,000`, `max_memory_bytes <= 33,554,432` (32 MiB), `timeout_ms <= 500` ms.
  - Tier B `TierBNsjailRunner`: wraps launcher in `ScrubbingSubprocessLauncher` (passing strictly allowlisted minimal `SCRUBBED_SUBPROCESS_ENV`, never inheriting `os.environ`), scrubs worker `os.environ` at startup/before launch, and fails closed with `SANDBOX_UNAVAILABLE` when `probe_nsjail_userns` is false.
  - Zeroizes mutable `bytearray` request, Wasm, and input buffers in `finally`.
  - Clean `SIGTERM`/`SIGINT` drain and socket unlink exiting `0`.

## Verification Evidence Index
- `docs/qa/KAN-611/git-diff.patch` - Full unified diff against `main` across all modified and added source/test files.
- `docs/qa/KAN-611/unit-test-results.txt` - Raw Pytest + branch coverage output: 93 passed, 0 failed; `kanban/sandbox/worker.py` 97%, `agent/cli_commands/run_gate_worker.py` 97%, `kanban/api/internal/gate_worker.py` 95%, `kanban/ops/compose_export.py` 100%, `kanban/standalone/compose_export.py` 100%, 97% total.
- `docs/qa/KAN-611/build-check.txt` - Raw output of `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run lint-imports`, `docker compose -f docker-compose.yml config -q`, `docker compose --profile sandbox config -q`, `check_compose_networks.py`, and `check_no_dashes.py --all` (all exit code 0).
- `docs/qa/KAN-611/cli-validation-output.txt` - Raw CLI validation output for `KANBAN_GATE_WORKER_FIXTURE=1 uv run kanban-agent run-gate-worker --once` (exit 0, 1 dispatch / 3 signed HMAC requests) and `uv run python -m kanban.sandbox.worker --healthcheck` (exit 0).
- `docs/qa/KAN-611/changed-files-manifest.txt` - `sha256sum -c` verified manifest of all changed code, test, and QA proof files.
