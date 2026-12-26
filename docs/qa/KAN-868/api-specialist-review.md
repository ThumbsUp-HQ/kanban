# API, Security & Infrastructure Specialist Review (Round 2) - KAN-868

- **Ticket:** `KAN-868` (`[KB-COMPOSE-MULTICONTAINER-COMPLETE] Wire 5-Network On-Prem Multi-Container Stack (mcp-server internal_hmac/JWKS, RemoteSandboxTierBRunner, *_FILE Secret DSNs & Caddy SPA) and Promote Matrix Row to ✅`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit)
- **Reviewed Worktree Commit:** `0b87ec53c48821e0b56ceb383cef8f34c6347e1f` (`swarm-b-868-fix-0c4512e0`, Round 2 Remediation)

## 1. Round-2 Security, Relay, Exporter & Startup Remediation Verification

1. **Bounded, Symlink-Refusing `*_FILE` Key Reads & Internal Service Auth Hardening (`kanban/security/service_auth.py:67-126`, `L134-269`, `L372-383`, `kanban/security/keys.py:394-456`):**
   - `derive_internal_service_key()` and `_resolve_root_kek()` route `KANBAN_SERVICE_KEY_FILE` and `KANBAN_MASTER_KEK_FILE` through `_read_and_decode_secret_key_file()` -> `_read_secret_key_file()` / `_decode_key_file_value()`.
   - Descriptor opens enforce `O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK`, `stat.S_ISREG`, bounded size `<= 4096` bytes (`MAX_SECRET_FILE_BYTES`), permission mask `not (mode & 0o133)` (rejecting execute and group/other write bits while permitting `0600`/`0400` and `0440`/`0444` Docker secret mounts), and `_validate_posix_uid(st)` (`st_uid == 0` for root; `st_uid in (current_uid, 0)` for `65532:65532` containers).
   - Every failure raises `KeyMaterialError(...) from None` naming only the environment variable pointer with zero filesystem path, secret fragment, or `__cause__` leakage.
   - `_normalize_path()` and `verify_internal_service_auth()` bind query strings into the canonical HMAC envelope (`?limit=10` tampering rejected with `401`), and `_extract_principal_from_client_cert()` enforces strict CN/SAN domain and SPIFFE boundaries while rejecting multi-principal ambiguity (`kanban/tests/security/test_internal_route_isolation.py:920-1012`).

2. **OutboxRelay Valkey ACL Wiring & Zero-Dependency RESP2 Stream Client (`database/outbox/relay.py:65-75`, `L322-360`, `database/outbox/valkey_broker.py:465-618`):**
   - `relay.main()` calls `resolve_relay_valkey_url()` (preferring `KANBAN_VALKEY_URL`, falling back to `resolve_valkey_url_from_acl_file()`), instantiates `RespValkeyStreamClient` (supporting `valkey://` and `valkeys://` with credential-redacting `__repr__`), selects `"production"` broker mode when Valkey is configured, and closes `broker`, `valkey_client`, and `engine` cleanly in `finally:`.
   - `docker-compose.yml:249-263`, `deploy/compose/docker-compose.yml:250-264`, `kanban/ops/compose_export.py:345-360`, and `kanban/standalone/compose_export.py:300-318` all configure `KANBAN_VALKEY_ACL_FILE: "/run/secrets/valkey_acl"`, `secrets: [kanban_relay_password, valkey_acl]`, and `depends_on: valkey: condition: service_healthy` on `outbox-relay`, with aligned `valkey://` scheme resolution across `kanban-api` and `outbox-relay`.

3. **5-Surface Compose & Exporter Parity (`kanban/standalone/export_service.py`, `kanban/standalone/compose_export.py`, `kanban/ops/compose_export.py`):**
   - `kanban/standalone/export_service.py` (`L515-768`): configures `KB_PUBLIC_ORIGIN` on `mcp-server`, `profiles: ["sandbox"]` and private `/run/kanban/sandbox` tmpfs on `sandbox`, scoped `KANBAN_SERVICE_KEY_FILE` on `agent-runtime` and `mcp-server` (zero `MASTER_KEK`), and `*_FILE` secret pointers across all services.
   - `kanban/standalone/compose_export.py` (`L140-425`, `L625-770`): enforces `_MIN_ROOT_KEY_BYTES = 32` via `_decode_root_key()`, removes `KB_MASTER_KEK_B64` from `agent-runtime` (mounting only `agent_runtime_key`), mounts `./init-db-roles.sh` (`0750`), configures Valkey `--aclfile /run/secrets/valkey_acl` (no `nopass`), keeps `.env.production` free of secret values, and writes all 10 `./secrets/*.txt` files atomically with `0600` permissions.
   - `kanban/ops/compose_export.py` (`L135-455`, `L850-927`): mirrors the full `*_FILE` secret architecture (`10` `0600` `./secrets/*.txt` files, non-secret `.env.production`, `100%` test coverage).

4. **Fail-Closed Startup & Reachability-Gated Tier B Sandbox Status (`kanban/app.py:224-280`, `L782-823`):**
   - `_bootstrap_runtime_state()` catches `(KeyMaterialError, SecretFileError)`, logs a `CRITICAL` diagnostic documenting `UID 65532:65532` / `UID 0` secret ownership rules, and re-raises fail-closed rather than falling through silently.
   - `_wire_remote_tier_b_runner()` probes actual Unix/TCP endpoint reachability via `_probe_remote_sandbox_reachable(remote_runner.endpoint, timeout_s=0.25)` and sets `app.state.tier_b_sandbox_available = reachable`, ensuring default Compose stacks launched without `--profile sandbox` accurately report `tier_b_sandbox_available = False` while runtime calls fail closed with `503 SANDBOX_UNAVAILABLE`.

5. **OpenAPI Invariance, Wiki Parity, Compose Validation & Proof Packet (`docs/qa/KAN-868/`):**
   - `POST /api/v1/internal/mcp/introspect` remains `include_in_schema=False` (OpenAPI counts `332` paths, `439` operations, `469` schemas untouched) and Caddy blocks external `/api/v1/internal/*` with `404`.
   - `docs/qa/KAN-868/wiki-diff.patch` and `wiki-sync-proof.txt` record pushed wiki commit `2f0692a923835b25596d7ffca818c579785466f6` with exact SHA-256 parity (`c847e977c50521cf6422174742b8d15367a89b929e943d0abd6da4557c79beb5`) on `On-Prem Multi-Container -> ✅`.
   - `docs/qa/KAN-868/unit-test-results.txt` proves `358` Python tests passed (`-W error`, `0` failed, `0` skipped; `98%-100%` coverage across `service_auth.py`, `valkey_broker.py`, `ops/compose_export.py`, `standalone/compose_export.py`, `standalone/export_service.py`, plus full coverage of `KAN-868` hunks in `relay.py` and `app.py`), `75` Vitest tests passed, and `6` Playwright viewport/theme E2E tests passed.
   - `docs/qa/KAN-868/build-check.txt` proves `ruff`, `mypy` (`1,921` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`, `check_docs_taxonomy`, `make compose-check` (`PASS`), `pnpm lint`, `pnpm build`, and `docker compose config -q` (`exit 0`), while honestly recording the host Docker daemon bridge-subnet pool exhaustion error (`all predefined address pools have been fully subnetted`) during live `docker compose up`.
   - `docs/qa/KAN-868/message-to-reality-checker.md` provides 6 verified `< 95`-line Turn-1 source slices within actual file bounds and literal paths for all 6 viewport/theme PNG screenshots.

Verdict: APPROVED
