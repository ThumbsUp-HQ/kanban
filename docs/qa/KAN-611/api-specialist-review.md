# API & Security/Infrastructure Backend Specialist Review: KAN-611 (`[KB-COMPOSE-PRODUCTION-WORKERS]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API & Security/Infrastructure Specialist)
- **Reviewed Commit:** `17f603cb`
- **Scope:** Production Compose worker wiring across all 5 Compose surfaces, network-isolated internal HMAC gate-worker HTTP dispatch (`/api/v1/internal/gate-worker/*` + `kanban-agent run-gate-worker`), and hardened Tier A/B isolated sandbox IPC worker (`kanban/sandbox/worker.py`).

---

## 1. Files & Artifacts Audited

- `docker-compose.yml` and `deploy/compose/docker-compose.yml`
- `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, and `kanban/standalone/export_service.py`
- `deploy/caddy/Caddyfile`
- `kanban/api/internal/gate_worker.py`, `kanban/api/v1/__init__.py`, `kanban/auth/sessions/csrf.py`, `kanban/security/service_auth.py`
- `agent/cli_commands/run_gate_worker.py`
- `kanban/sandbox/worker.py`
- `agent/tests/cli/test_run_gate_worker.py`, `kanban/tests/sandbox/test_sandbox_worker.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, `kanban/tests/ops/test_compose_export.py`, `kanban/tests/standalone/test_compose_export.py`
- `docs/qa/KAN-611/git-diff.patch` (4,219 lines)
- `docs/qa/KAN-611/unit-test-results.txt` (93 passed, 2 deselected; 97% combined coverage across touched modules)
- `docs/qa/KAN-611/build-check.txt` (`ruff`, `mypy`, `lint-imports`, `docker compose config -q`, `check_compose_networks.py`, `check_no_dashes.py` all exit 0)
- `docs/qa/KAN-611/cli-validation-output.txt` (live fixture HTTP gate-worker + sandbox worker healthcheck runs)

---

## 2. Verification Matrix

### 2.1 Five-Surface Compose Parity & Network/Container Hardening - PASS
Verified across all 5 Compose surfaces (`docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, `kanban/standalone/export_service.py`):
- **`agent-runtime`:**
  - Replaces `kanban.agent_placeholder` with `command: ["kanban-agent", "run-gate-worker"]` (zero residual `agent_placeholder` references).
  - Strictly attached to `{"app_net", "egress_llm_net"}` - never joins `data_net` and receives zero `POSTGRES_PASSWORD` env vars or `postgres_password` secrets.
  - Shares `STOR-03` `git_mirrors_data:/var/lib/kanban/data/git-mirrors` with `KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"`.
  - Configured with `KANBAN_API_BASE_URL` (`http://kanban-api:8000` in 4 multi-container topologies; `http://kanban:8080` in `export_service.py`) and `MASTER_KEK` source (`KANBAN_MASTER_KEK_FILE: "/run/secrets/master_kek"` + `secrets: [master_kek]`, `.env.production`, or `${MASTER_KEK}`).
- **`script-sandbox` / `sandbox`:**
  - Enforces `user: "10001:10001"`, `read_only: true`, `cap_drop: [ALL]`, `security_opt: ["no-new-privileges:true"]`, `pids_limit: 50`, `mem_limit: 256m` (and removes legacy `seccomp:unconfined` + `cap_add: [SYS_ADMIN]` from `export_service.py`).
  - Mounts isolated `/run/kanban/sandbox:uid=10001,gid=10001,mode=0700` (never shares root `/run/kanban` STOR-07 wholesale) with `KANBAN_SANDBOX_SOCK: "/run/kanban/sandbox/worker.sock"`.
  - Uses `command: ["run"]` and `healthcheck` invoking `python -m kanban.sandbox.worker --healthcheck --require-socket`.
  - Strictly isolated to `{"sandbox_net"}`.
- Validated via `docker compose ... config -q`, `scripts/check_compose_networks.py` (PASS on root and deploy Compose files), `test_storage_and_url_contracts.py`, `test_compose_export.py`, and `scripts/tests/test_check_compose_networks.py`.

### 2.2 Internal Gate-Worker HTTP API (`/api/v1/internal/gate-worker/*`) - PASS
- `kanban/api/internal/gate_worker.py` exposes 5 internal POST routes (`/claim`, `/heartbeat`, `/decision`, `/failure`, `/transcript`) mounted under `/api/v1/internal/gate-worker/*` with `include_in_schema=False` on both router and route decorators.
- OpenAPI schema parity is preserved (`kanban/tests/test_feature_comparison_parity.py`: 10/10 passed).
- Every route enforces `Depends(verify_gate_worker_internal_auth)`, which verifies CRYP-01 HKDF-HMAC (`internal-service-v2/{principal}`) via `kanban/security/service_auth.py` with `allowed_principals=("agent-runtime", "kanban-api")`.
- `kanban/security/service_auth.py` supports standalone `KANBAN_MASTER_KEK` / `KB_MASTER_KEK_B64` and `KANBAN_MASTER_KEK_FILE` (failing closed with `KeyMaterialError` on unreadable/missing files) so `agent-runtime` never needs `KB_AUTH_PEPPER` or `SESSION_HMAC_KEY`.
- Externally blocked at Caddy: `@internal_routes path /internal/* /api/v1/internal/*` -> `respond @internal_routes 404` across `deploy/caddy/Caddyfile`, `kanban/ops/compose_export.py`, and `kanban/standalone/compose_export.py` (plus upstream stripping of `X-KB-Internal-Auth`, `X-KB-Internal-Signature`, and `X-KB-Service-Principal`).
- `agent/tests/cli/test_run_gate_worker.py` verifies all 5 routes reject missing HMAC (`401`), forged HMAC (`401`), and wrong principal `mcp-gateway` (`403`), while accepting valid `agent-runtime` HMAC (`200`).
- `agent/cli_commands/run_gate_worker.py` defaults cleanly to `HttpGateWorkerRunner` when `DATABASE_URL` is unset (5-network Compose mode), supports `--once` and `--fixture` offline validation (verified in `cli-validation-output.txt`: 3 signed HMAC requests, exit 0), and installs `SIGTERM`/`SIGINT` drain handlers.

### 2.3 Hardened Isolated Sandbox Worker (`kanban/sandbox/worker.py`) - PASS
- Bounded async Unix-socket IPC server (`run`, `--once`, `--healthcheck`, `--require-socket`) with `asyncio.Semaphore(DEFAULT_MAX_CONCURRENCY=8)`, `read_timeout_s=5.0`, directory mode `0700`, and socket file mode `0600`.
- Tier A Wasm caps enforced: `MAX_TIER_A_FUEL = 50_000_000`, `MAX_TIER_A_MEMORY_BYTES = 33_554_432` (32 MiB), `MAX_TIER_A_TIMEOUT_MS = 500` (500ms); runaway loops, fuel exhaustion, forbidden WASI imports, and out-of-range limits are deterministically rejected.
- Tier B `nsjail`: `scrub_process_environ()` runs at startup and before Tier B launch, and `ScrubbingSubprocessLauncher` enforces a minimal `SCRUBBED_SUBPROCESS_ENV` (`PATH`, `LANG`, `LC_ALL` only, never inheriting `os.environ`). Fails closed with `SANDBOX_UNAVAILABLE` when `probe_nsjail_userns` is unavailable or `SandboxUnavailableError` is raised.
- Strict payload/output bounds: `MAX_REQUEST_PAYLOAD_BYTES = 262_144` (256 KiB) checked on declared frame header length before body read and on decoded `input_b64`; `MAX_RESPONSE_STDOUT_BYTES = 65_536` (64 KiB) enforced on both Tier A and Tier B outputs (`SCRIPT_OUTPUT_TOO_LARGE`).
- Volatile buffer sanitization: `zeroize_buffer()` overwrites mutable `bytearray` buffers (`wasm_buf`, `input_buf`, `frame_buf`) with NUL bytes inside `finally:` blocks.
- Clean `SIGTERM`/`SIGINT` shutdown drains all `_in_flight` tasks, closes the Unix listener, unlinks the socket, and exits `0` (verified by live subprocess `SIGTERM` test in `test_once_mode_healthcheck_and_sigterm_drain_exit_zero`).

---

## 3. Quality Gate & Test Evidence Summary

- **Pytest (`docs/qa/KAN-611/unit-test-results.txt`):** `93 passed, 2 deselected in 28.67s`
  - `kanban/tests/sandbox/test_sandbox_worker.py`: 8 passed
  - `kanban/tests/ops/test_compose_export.py`: 4 passed
  - `kanban/tests/standalone/test_compose_export.py`: 4 passed
  - `agent/tests/cli/test_run_gate_worker.py`: 9 passed
  - `kanban/tests/contracts/test_storage_and_url_contracts.py`: 9 passed
  - `kanban/tests/test_feature_comparison_parity.py`: 10 passed
  - `kanban/tests/security/test_security_model_contract.py`: 10 passed
  - `kanban/tests/security/test_caddy_and_trusted_proxies.py`: 18 passed
  - `scripts/tests/test_check_compose_networks.py`: 21 passed
- **Coverage on touched runtime modules:** **97% total** (998 stmts, 16 miss, 214 branches, 23 partial)
  - `agent/cli_commands/run_gate_worker.py`: 97%
  - `kanban/api/internal/gate_worker.py`: 95%
  - `kanban/ops/compose_export.py`: 100%
  - `kanban/sandbox/worker.py`: 97%
  - `kanban/standalone/compose_export.py`: 100%
- **Static & Architecture Checks (`docs/qa/KAN-611/build-check.txt`):**
  - `uv run ruff check`: exit 0
  - `uv run ruff format --check`: exit 0 (3,539 files formatted)
  - `uv run mypy`: exit 0 (1,516 source files, 0 issues)
  - `uv run lint-imports`: exit 0 (2/2 architectural contracts kept, 0 broken)
  - `docker compose config -q` (root + deploy, with `--profile sandbox`): exit 0
  - `scripts/check_compose_networks.py` (root + deploy): PASS, exit 0
  - `scripts/check_no_dashes.py --all`: exit 0
- **Live CLI Validation (`docs/qa/KAN-611/cli-validation-output.txt`):**
  - `KANBAN_GATE_WORKER_FIXTURE=1 uv run kanban-agent run-gate-worker --once`: 3 signed internal HMAC requests (`claim`, `transcript`, `decision`), exit 0
  - `uv run python -m kanban.sandbox.worker --healthcheck`: `ok: true`, `tier_a_available: true`, `tier_b_available: false` (no nsjail on host), exit 0

---

## 4. Non-Blocking Advisory Note

- On `/api/v1/internal/gate-worker/{heartbeat,decision,failure,transcript}`, `workspace_id` and `admin_principal_id` are supplied in the HMAC-authenticated `agent-runtime` payload to build `RLSContext`. Because `agent-runtime` is a trusted internal service principal authenticated via CRYP-01 HKDF-HMAC and blocked externally at Caddy, this is secure as designed; in a future multi-tenant hardening pass, deriving `workspace_id` directly from the `WorkflowHookInvocation` / `WorkflowTransitionExecution` row would add an extra layer of tenant-boundary defense-in-depth.

---

## 5. Final Sign-Off

Commit `17f603cb` satisfies all 5-surface Compose isolation, CRYP-01 internal HMAC dispatch, Caddy perimeter blocking, OpenAPI parity, and hardened Tier A/B sandbox worker requirements for KAN-611 with 97% combined coverage and zero lint/type/contract errors.

**Status: `APPROVED`**
