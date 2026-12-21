# Reality Checker QA Handoff: KAN-852

## Exact `repo_read_file(path, start_line, end_line)` Fast-Verify Index

Batch-read these exact modified line ranges (no sequential paging needed):

| File | Exact `start_line..end_line` Ranges | Feature Verified |
| :--- | :--- | :--- |
| `kanban/api/v1/auth_local.py` | `94..100`, `116..144` | `mfa_enrollment_required` in local login response |
| `kanban/api/v1/auth_mfa.py` | `379..434`, `460..493` | `had_active_totp` check before `confirm()` + 10 recovery-code rotation |
| `kanban/api/v1/auth_session.py` | `92..129`, `153..191`, `219..257` | `mfa_enrollment_required` in `/api/v1/auth/session` |
| `kanban/api/v1/user_settings.py` | `837..868`, `985..991` | Revoke `first-boot-agent-bootstrap` keys on password change |
| `kanban/api/v1/auth_mcp_keys.py` | `112..185` | Reject non-interactive/session-less key minting (`403 FORBIDDEN`) |
| `kanban/api/v1/admin/mcp_keys.py` | `129..200` | Reject non-interactive/session-less admin key minting (`403 FORBIDDEN`) |
| `kanban/cli/ops.py` | `92..125` | `check_forbidden_secret_args` rejecting secret CLI flags (`exit 2`) |
| `kanban/cli/auth.py` | `1..282`, `307..414`, `434..853` | `kanban-ctl auth bootstrap` (`--preset developer\|security`) & `revoke-bootstrap` |
| `kanban/ops/llms_txt.py` | `38..84`, `564..719`, `838..871`, `1049..1088` | `/llms-setup.txt`, `/llms.txt` Section `### 0.`, and 3 stage routes |
| `kanban/web_static.py` | `129..136` | `disallowed_prefixes` SPA 404 guard for `/llms-setup` |
| `kanban/app.py` | `725..731` | `mount_llms_routes(app)` wiring |
| `Dockerfile` | `156..161` | Stage 5 (`standalone`) `HEALTHCHECK` |
| `llms-setup.txt`, `llms.txt` | `1..40`, `1..87` | Repo-root progressive discovery sync |
| `kanban/tests/cli/test_auth_bootstrap.py` | `1..1021` | CLI bootstrap/revoke, Bearer HTTP E2E, `>=95%` coverage |
| `kanban/tests/api/test_llms_txt.py` | `812..1026` | Stage 1-4 `/llms-setup*` sync, 404 guard, `98%` coverage |
| `kanban/tests/auth/test_local_login.py` | `858..994` | `mfa_enrollment_required` + TOTP overwrite recovery-code rotation |

## Ticket Summary
- **Ticket:** `KAN-852` (`[KB-AGENT-ONBOARD-01] Add Persona-Tailored kanban-ctl auth bootstrap CLI (--preset developer|security), Progressive /llms-setup.txt & /llms.txt Stages, and Non-Interactive Key-Mint Guard`)
- **Branch:** `feat/KAN-852`
- **Scope:** CLI bootstrap/revocation, zero-trust auth/key-minting guards, progressive `/llms-setup.txt` / `/llms.txt` / `/llms-setup/{stage_slug}.txt` discovery endpoints, SPA fallback 404 guard, and standalone `Dockerfile` `HEALTHCHECK`.

## Verification Evidence Index
- **Unit & Integration Tests (`118 passed`, `-W error`, `--disable-socket --allow-unix-socket`):** `docs/qa/KAN-852/unit-test-results.txt`
- **Static Checks (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`):** `docs/qa/KAN-852/build-check.txt`
- **Progressive Discovery Samples & Byte Budgets:** `docs/qa/KAN-852/llms-progressive-samples.txt`
- **Commit-Scoped Diff & Checksums:** `docs/qa/KAN-852/git-diff.patch` and `docs/qa/KAN-852/changed-files-manifest.txt`
- **Screenshots:** `N/A - Non-UI Backend/Protocol Ticket`
- **Specialist Reviews:** Attached and APPROVED by native `backend-architect` (`api-specialist-review.md`) and `ux-architect` (`ui-specialist-review.md`) on `main`.

## Implementation Highlights Verified
1. **CLI Bootstrap & Revocation (`kanban/cli/auth.py`):**
   - `kanban-ctl auth bootstrap` enforces `check_forbidden_secret_args` (`SECRET_IN_ARGV_FORBIDDEN`, exit `2`), bounds `--ttl-minutes` to `5..60`, resolves `KANBAN_DATABASE_URL` or standalone `keyring.json` under `kanban_app` (`FORCE RLS`), fails closed if initialized or `/run/kanban/setup_token` is missing/expired, consumes the setup token atomically with a 24-char CSPRNG `temp_password` and `0` MFA factors, supports `--preset developer` (0 fields) and `--preset security` (`cve-id`, `impact`, `likelihood` editable custom fields), and mints one ephemeral `kb_adm_*` key (`label="first-boot-agent-bootstrap"`, `scopes=["admin:read", "admin:write"]`, `capability_mask=127`).
   - `kanban-ctl auth revoke-bootstrap` revokes all active `"first-boot-agent-bootstrap"` `mcp_api_keys`.
2. **Zero-Trust Auth & Key-Minting Hardening:**
   - `POST /api/v1/auth/mcp-keys` (`kanban/api/v1/auth_mcp_keys.py`) and `POST /api/v1/admin/mcp-keys` (`kanban/api/v1/admin/mcp_keys.py`) reject non-interactive MCP credentials and session-less callers (`403 FORBIDDEN`).
   - `POST /api/v1/auth/me/password` (`kanban/api/v1/user_settings.py`) revokes active `"first-boot-agent-bootstrap"` keys for the principal.
   - `POST /api/v1/auth/mfa/totp/confirm` (`kanban/api/v1/auth_mfa.py`) regenerates 10 recovery codes via `RecoveryCodeService` when overwriting an active TOTP factor.
   - `POST /api/v1/auth/local/login` (`kanban/api/v1/auth_local.py`) and `GET /api/v1/auth/session` (`kanban/api/v1/auth_session.py`) include `"mfa_enrollment_required": bool(mfa_pending and not enrolled_methods)`.
3. **Progressive Discovery & Container Health:**
   - `GET|HEAD /llms-setup.txt` (1539 / 2048 B), `/llms.txt` Section `### 0.` (7981 / 12288 B total), and `GET|HEAD /llms-setup/{stage-2-admin,stage-3-skills,stage-4-handoff}.txt` (1821 / 1723 / 1505 <= 2400 B) with `ETag`, `Cache-Control`, `X-Content-Type-Options: nosniff`, `disallowed_prefixes` SPA 404 guard in `kanban/web_static.py`, byte-for-byte root sync (`llms-setup.txt`, `llms.txt`), and standalone `Dockerfile` Stage 5 `HEALTHCHECK`.
