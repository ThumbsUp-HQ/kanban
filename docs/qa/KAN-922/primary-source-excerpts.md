# KAN-922 Primary Source Excerpts

## 1. database/session.py (L187-L238)
```python
    _FORBIDDEN_INHERITED_ROLES: frozenset[str] = frozenset(
        {
            "agent-runtime",
            "kanban_agent_runtime",
            "kb_auth_owner",
            "kb_infra_owner",
            "kanban_migrator",
            "kanban_relay",
        }
    )

    async def verify_non_bypass_role(self) -> None:
        # Recursive pg_auth_members check enforces:
        # - Direct kanban_agent_runtime (non-super, non-bypassrls, non-createrole) PASSES
        # - Any other role inheriting kanban_agent_runtime FAILS closed (RLSRoleViolationError)
        # - kanban_agent_runtime with super/bypassrls/createrole or forbidden inheritance FAILS closed
```
Lines checked: `is_forbidden_inherited = str(rolname) != current_role_name and str(rolname) in self._FORBIDDEN_INHERITED_ROLES`.

## 2. database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql (L331-L333)
```sql
REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID)
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID)
```
Line 334 grants `EXECUTE` strictly `TO kanban_agent_runtime, "agent-runtime", kanban_migrator;`.

## 3. kanban/tests/agents/test_agent_definitions_api.py (KAN-922 R2 E2E test)
`test_kan922_saved_provider_probe_test_connection_and_gate_worker_unwrap` + `_assert_gate_worker_unwrap_and_app_rejection`:
- Asserts `app.state.agent_runtime_session_factory` connects as `SELECT current_user == 'kanban_agent_runtime'`.
- Creates a real OpenAI provider config with encrypted API key via `POST /api/v1/workspaces/{wid}/ai-providers`.
- Stubs only DNS (`resolve_and_pin`) and `httpx.MockTransport` inside `kanban.ai_config.service`; zero `_patch_fixture_unwrap` stubs.
- Exercises `POST /api/v1/workspaces/{wid}/ai-providers/{provider_id}/probe-models` (200, `ok=True`, model listed, secret scrubbed from response).
- Exercises `POST /api/v1/workspaces/{wid}/ai-providers/{provider_id}/test-connection` (200, `ok=True`, secret scrubbed from response).
- Asserts outbound `Authorization: Bearer <raw_secret>` was sent on both calls (real `public.ai_provider_secret(UUID)` unwrap on `kanban_agent_runtime`).
- Instantiates `GateWorkerRunner(..., secret_session_factory=secret_sf)` and unwraps real secret via `AIProviderConfigService.unwrap_api_key` returning exact plaintext bytes, then zeroizes `bytearray`.
- Negative check: `AIProviderConfigService(app_sess, secret_session_factory=None).unwrap_api_key(...)` as `kanban_app` raises `ProgrammingError` matching `permission denied for function`.
