# API & Backend Specialist Review - KAN-852

- **Ticket:** `KAN-852` (`[KB-AGENT-ONBOARD-01] Add Persona-Tailored kanban-ctl auth bootstrap CLI (--preset developer|security), Progressive /llms-setup.txt & /llms.txt Stages, and Non-Interactive Key-Mint Guard`)
- **Reviewer:** `backend-architect` (Native Read-Only Subagent Audit)
- **Evaluated Commit:** `7348a833a48cd24a726e6c627805ef28744eeb02`
- **Status:** `APPROVED`

## 1. CLI Bootstrap, Persona Seeding & FORCE RLS Audit (`kanban/cli/auth.py`, `kanban/cli/ops.py`)

1. **Secret-in-Argv Process-List Hygiene (`kanban/cli/ops.py:93-128`, `kanban/cli/auth.py:66-98`):**
   - `check_forbidden_secret_args()` directly blocks `--key`, `--passphrase`, `--password`, `--temp-password`, `--token`, `--setup-token`, `--secret`, and `--api-key` (both exact flags and `--flag=...` prefixes) as well as inline DB URL passwords prior to `argparse` parsing, returning exit code `2` with `SECRET_IN_ARGV_FORBIDDEN`. `_add_forbidden_secret_flags()` adds defense-in-depth subparser enforcement.
2. **Non-Bypass `kanban_app` FORCE RLS & Standalone Keyring Resolution (`kanban/cli/auth.py:124-152, 668-680, 777-796`):**
   - `_resolve_app_dsn_and_key_material()` resolves `KANBAN_DATABASE_URL` / `DATABASE_URL` with `load_key_material()` or standalone `/var/lib/kanban/data/secrets/keyring.json` (`deploy.standalone.keyring.load_or_create_keyring` after symlink/regular-file verification) to construct a Unix-socket `kanban_app` asyncpg DSN.
   - Both `kanban-ctl auth bootstrap` and `kanban-ctl auth revoke-bootstrap` execute `await session_factory.verify_non_bypass_role()`, failing closed (`exit 1`) if invoked under a `BYPASSRLS` or `SUPERUSER` role.
3. **Atomic Setup Token Claim, Zero-Factor Temp Password & Ephemeral Key (`kanban/cli/auth.py:155-186, 528-654`):**
   - Checks `await setup_service.is_initialized(session)` (`kb_auth.setup_is_initialized()`) and fails closed (`exit 1`) if already initialized.
   - Reads `/run/kanban/setup_token` via `O_NOFOLLOW` with symlink, regular-file, byte-bound, and `SETUP_TOKEN_REGEX` checks; fails closed (`exit 1`) on missing, symlinked, malformed, or expired tokens.
   - Claims the initial `SERVER_ADMIN` with a 24-character CSPRNG `temp_password` (`secrets.token_urlsafe(18)`), `0` enrolled MFA factors (`mfa_factors_enrolled: 0`), re-binds `RLSContext(..., aal_level=2)`, mints one ephemeral `kb_adm_*` key (`label="first-boot-agent-bootstrap"`, `scopes=["admin:read", "admin:write"]`, `capability_mask=127` excluding `DELETE=128`, `--ttl-minutes` bounded `5..60` default `30`), unlinks the consumed setup token file, and writes `--json-out` (`"-"` stdout or `0o600` atomic file).
4. **Persona Custom-Field Presets (`kanban/cli/auth.py:189-243, 591-609`):**
   - `--preset developer` (default) creates `0` custom fields (`applied_preset: "developer"`, `custom_fields: []`).
   - `--preset security` seeds `cve-id` (`editable` / `text`, `max_length: 64`, `monospace: True`, `sort_order: 10`), `impact` (`editable` / `select`, `Critical..Informational` with `danger`/`warning`/`accent`/`info`/`neutral` tokens, `sort_order: 20`), and `likelihood` (`editable` / `select`, `High..Low` with `danger`/`warning`/`info` tokens, `sort_order: 30`) via `CustomFieldDefinitionService.create_definition`, all `show_in_create_modal=True` and verified readable over `GET /api/v1/projects/<KEY>/custom-fields`.
5. **Explicit Bootstrap Key Revocation (`kanban/cli/auth.py:710-839`):**
   - `kanban-ctl auth revoke-bootstrap` resolves target `(principal_id, workspace_id)` contexts under `kanban_app` RLS, revokes all active `label == "first-boot-agent-bootstrap"` keys via `revoke_mcp_api_key()` (emitting `MCP_KEY_REVOKED` audit events and cache invalidation notifications), and cleans up `bootstrap_context.json`.

## 2. REST API Auth & Key-Minting Hardening Audit

1. **Non-Interactive Key Self-Replication Guard (`403 FORBIDDEN`):**
   - `POST /api/v1/auth/mcp-keys` (`kanban/api/v1/auth_mcp_keys.py:115-126, 169`) and `POST /api/v1/admin/mcp-keys` (`kanban/api/v1/admin/mcp_keys.py:132-143, 186`) reject `caller.is_mcp_credential or caller.session_id is None or caller.credential_boundary is not None` with RFC 7807 `ProblemException(code="FORBIDDEN", status=403)`, matching `POST /api/v1/mcp-keys`. End-to-end `Authorization: Bearer <kb_adm_*>` HTTP tests verify `403` across all three mint endpoints while permitting `200` on `/api/v1/admin/*` configuration endpoints.
2. **Password-Change Bootstrap Key Kill-Switch (`kanban/api/v1/user_settings.py:840-862, 976`):**
   - `POST /api/v1/auth/me/password` invokes `_revoke_bootstrap_keys_for_principal()` alongside `kb_auth.session_revoke_all_except`, immediately revoking any active `"first-boot-agent-bootstrap"` keys via `revoke_mcp_api_key()` so subsequent `Bearer kb_adm_*` requests return `401`.
3. **TOTP Overwrite Recovery Code Rotation (`kanban/api/v1/auth_mfa.py:385-492`):**
   - `POST /api/v1/auth/mfa/totp/confirm` evaluates `had_active_totp = await service.has_active_factor(...)` prior to `service.confirm(...)` and regenerates all 10 recovery codes via `RecoveryCodeService` whenever an active TOTP factor is overwritten, returning `{"confirmed": True, "ok": True, "recovery_codes": [...]}` and invalidating prior recovery codes.
4. **Zero-Factor `mfa_enrollment_required` Login & Session Signal (`kanban/api/v1/auth_local.py:97-143`, `kanban/api/v1/auth_session.py:98-125, 232-265`):**
   - Both `POST /api/v1/auth/local/login` and `GET /api/v1/auth/session` preserve existing `status`, `methods`, and `preferred_method` contracts untouched while adding `"mfa_enrollment_required": bool(mfa_pending and not enrolled_methods)` (`False` when unauthenticated or once any factor is enrolled).

## 3. Progressive Discovery Endpoints, SPA Exclusion & Container Health Audit

1. **Byte Budgets, Headers & Root Sync (`kanban/ops/llms_txt.py`, `llms-setup.txt`, `llms.txt`):**
   - `/llms-setup.txt`: `1,539 / 2,048` B (`MAX_LLMS_SETUP_BYTES = 2048`), loopback `-p 127.0.0.1:8080:8080` default, `-e KB_PUBLIC_ORIGIN=http://localhost:8080`, `-v kanban_data:/var/lib/kanban/data`, `--tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m`, `adamoutler/thumbs-up-kanban:latest`, `/api/v1/healthz` HTTP `200` poll, `kanban-ctl verify-install --strict-storage`, and pointer to `http://localhost:8080/llms.txt`.
   - `/llms.txt`: `7,981 / 12,288` B (`MAX_LLMS_TXT_BYTES = 12288`), inserting `### 0. First-Time Local Setup (Progressive Discovery)` under `## Agents` before `### 1.` while preserving all existing `### 1.`..`### 4.` sections and Ed25519 skill catalog invariants.
   - `/llms-setup/stage-2-admin.txt` (`1,821 / 2,400` B), `/llms-setup/stage-3-skills.txt` (`1,723 / 2,400` B), and `/llms-setup/stage-4-handoff.txt` (`1,505 / 2,400` B): all served with `text/plain; charset=utf-8`, SHA-256 `ETag` (`304` + `HEAD` support), `Cache-Control: public, max-age=300, must-revalidate`, `X-Content-Type-Options: nosniff`, Host CRLF rejection (`400`), zero secrets in Stage 4 URLs, and byte-for-byte sync with repo-root `llms-setup.txt` and `llms.txt`.
2. **SPA 404 Exclusion & Standalone `HEALTHCHECK` (`kanban/web_static.py:131-132`, `Dockerfile:159-160`):**
   - `"/llms-setup.txt"` and `"/llms-setup"` are registered in `PrecompressedSPAStaticApp._resolve_spa_fallback` `disallowed_prefixes`, ensuring unknown `/llms-setup/*` paths return `404` `application/problem+json` rather than SPA `index.html`.
   - `Dockerfile` Stage 5 (`standalone`) declares an exec-form stdlib Python `urllib.request` `HEALTHCHECK` polling `http://127.0.0.1:8080/api/v1/healthz` for HTTP `200`.

## 4. Test Coverage & Quality Gate Verification

- **Unit & Integration Suite (`docs/qa/KAN-852/unit-test-results.txt`):** `34 passed in 41.83s` under `-W error` with `--cov-branch`:
  - `kanban/cli/auth.py`: **`95%`** branch coverage (`>=95%` requirement met)
  - `kanban/ops/llms_txt.py`: **`98%`** branch coverage (`>=95%` requirement met)
  - `TOTAL`: **`96%`** branch coverage
- **Static & Hygiene Gates (`docs/qa/KAN-852/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy` (`0` issues across `1,821` files), `lint-imports` (`2` contracts kept, `0` broken), and `scripts.check_no_dashes --all` (`0` Unicode em/en-dashes) all exited `0`.

Verdict: APPROVED
