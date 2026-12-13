## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/mcp_keys.py` | `L18-L41, L123-L178, L412-L435` | Primary Source |
| `kanban/security/mcp_keys.py` | `L324-L339` | Primary Source |
| `kanban/tests/api/test_sec_auth_002.py` | `L1-L954` | Test |
| `kanban/tests/api/test_unified_mcp_keys_api.py` | `L19-L846` | Test |

---

# Verification Proof Packet: KAN-656 (SEC-AUTH-002)

## Summary of Fix
- **Ticket:** `KAN-656` (`[SEC-AUTH-002][CRITICAL] Bearer Tokens Can Mint Unrestricted Long-Lived MCP API Keys via POST /api/v1/mcp-keys (Plus Fail-Open AAL2 Default)`)
- **Branch:** `fix/KAN-656-mcp-keys-bearer-aal2` (branched from `fix/KAN-655-auth-admin-bypass`)
- **Root Causes Closed:**
  1. `POST /api/v1/mcp-keys` (`mint_unified_mcp_key`) previously accepted non-interactive Bearer credentials (`kb_agt_*`, `kb_adm_*`, OAuth 2.1 JWT, Workload OIDC JWT) and did not enforce `require_aal2(max_age_seconds=900)`.
  2. `mint_mcp_api_key(..., caller_aal_level=None)` previously defaulted `effective_aal = 2` (fail-open) when `app.aal_level` GUC was unset or `SQLAlchemyError` occurred.

## Requirement-to-Proof Traceability Matrix

| Requirement | Implementation Location | Automated Verification |
| :--- | :--- | :--- |
| Interactive browser session required on `POST /api/v1/mcp-keys` (reject MCP API keys, OAuth/Workload JWTs, and `session_id=None` / boundary callers with `403 FORBIDDEN`) | [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L419-L429) | `test_sec_auth_002_exploit_and_bypass_closure` (Attacks A, B, C) and `test_sec_auth_002_environment_and_mode_compatibility` (Bearer + ambient AAL2 cookie rejected at both CSRF `403 CSRF_REJECTED` and route guard `403 FORBIDDEN`) |
| Fresh AAL2 (`<= 900s`) unconditionally enforced via `require_aal2(max_age_seconds=900)` | [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L34), [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L431) | `test_sec_auth_002_exploit_and_bypass_closure` (Attacks D `AAL2_REQUIRED`, E `AAL2_STALE`) and `test_sec_auth_002_resource_and_boundary_limits` (`890s` pass, `905s` `AAL2_STALE`) |
| Bounded request list sizes (`MAX_KEY_SCOPES=16`, `MAX_KEY_CIDRS=64`, `MAX_KEY_PROJECTS=256`, `MAX_KEY_TOOLS=256`) preserving `openapi.json` parity | [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L35-L38), [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L121-L174) | `test_sec_auth_002_resource_and_boundary_limits` (oversized scopes/cidrs/projects/tools return deterministic `422`; exact `64` CIDRs succeed `201`) |
| Fail-closed `effective_aal = 1` in `mint_mcp_api_key` when `caller_aal_level is None` and `app.aal_level` is unset, non-int, or raises `SQLAlchemyError` | [`kanban/security/mcp_keys.py`](../../kanban/security/mcp_keys.py#L327-L338) | `test_sec_auth_002_authorized_happy_path_non_regression` (`app.aal_level='2'` succeeds), `test_sec_auth_002_exploit_and_bypass_closure` (Attacks F unset GUC -> `403 AAL2_REQUIRED`, G `SQLAlchemyError` -> `403 AAL2_REQUIRED`) |
| Coordinator ruling (#54): update `test_unified_mcp_keys_api.py` positive mint tests to seed real AAL2 `sessions` rows while leaving `kanban/api/v1/auth_mcp_keys.py` unchanged | [`kanban/tests/api/test_unified_mcp_keys_api.py`](../../kanban/tests/api/test_unified_mcp_keys_api.py#L77-L108) | `kanban/tests/api/test_unified_mcp_keys_api.py` (9/9 passed); `test_sec_auth_002_environment_and_mode_compatibility` verifies `POST /api/v1/auth/mcp-keys` continuity |
| Strict non-regression, `>=95%` coverage on every touched source file, and 0 warnings | [`kanban/tests/api/test_sec_auth_002.py`](../../kanban/tests/api/test_sec_auth_002.py) | `docs/qa/KAN-656/unit-test-results.txt` (`5/5` in `test_sec_auth_002.py` `-W error`, 0 warnings; `mcp_keys.py` API at `97%`, `security/mcp_keys.py` at `96%`) |

## Verification Evidence Index
- [`git-diff.patch`](git-diff.patch): Complete unified diff scoped strictly against `fix/KAN-655-auth-admin-bypass`.
- [`unit-test-results.txt`](unit-test-results.txt): Unedited stdout/stderr for `test_sec_auth_002.py` (`-W error`, 0 warnings), regression suites, and branch+statement coverage.
- [`build-or-typecheck.txt`](build-or-typecheck.txt) and [`build-check.txt`](build-check.txt): Unedited static gate runs (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`, `EXIT_CODE=0`).
- [`contract-sample.json`](contract-sample.json): Frozen request/response contract samples for positive AAL2 session, Bearer token `403 FORBIDDEN`, AAL1/stale `403`, and fail-closed service default.
- [`api-specialist-review.md`](api-specialist-review.md) and [`ui-specialist-review.md`](ui-specialist-review.md): Dual Specialist Gate approvals (`APPROVED`).
- [`changed-files-manifest.txt`](changed-files-manifest.txt): `sha256sum` integrity manifest verified with `sha256sum -c`.
