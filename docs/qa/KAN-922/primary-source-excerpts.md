# KAN-922 Primary Source Excerpts

Generated programmatically from disk (`path.read_text().splitlines()`, 1-indexed) on branch `fix/kan922-drift`.

## 1. database/session.py (L187-L238)
```python
187:     _FORBIDDEN_INHERITED_ROLES: frozenset[str] = frozenset(
188:         {
189:             "agent-runtime",
190:             "kanban_agent_runtime",
191:             "kb_auth_owner",
192:             "kb_infra_owner",
193:             "kanban_migrator",
194:             "kanban_relay",
195:         }
196:     )
197: 
198:     async def verify_non_bypass_role(self) -> None:
199:         """Verify connection role (and inherited roles) lacks SUPERUSER/BYPASSRLS/CREATEROLE."""
200:         async with self._engine.connect() as conn:
201:             result = await conn.execute(
202:                 text(
203:                     "WITH RECURSIVE role_memberships AS ("
204:                     "    SELECT r.oid, r.rolname, r.rolsuper, r.rolbypassrls, r.rolcreaterole"
205:                     "    FROM pg_roles r"
206:                     "    WHERE r.rolname = current_user"
207:                     "    UNION"
208:                     "    SELECT p.oid, p.rolname, p.rolsuper, p.rolbypassrls, p.rolcreaterole"
209:                     "    FROM pg_roles p"
210:                     "    JOIN pg_auth_members am ON am.roleid = p.oid"
211:                     "    JOIN role_memberships rm ON rm.oid = am.member"
212:                     ") "
213:                     "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole "
214:                     "FROM role_memberships "
215:                     "ORDER BY (rolname = current_user) DESC, rolname"
216:                 )
217:             )
218:             rows = result.all()
219:             if not rows:
220:                 msg = "Could not verify current_user privileges in pg_roles; failing closed."
221:                 raise RLSRoleViolationError(msg)
222:             current_role_name = str(rows[0][0])
223:             for rolname, rolsuper, rolbypassrls, rolcreaterole in rows:
224:                 is_super = bool(rolsuper)
225:                 is_bypass = bool(rolbypassrls)
226:                 is_createrole = bool(rolcreaterole)
227:                 is_forbidden_inherited = (
228:                     str(rolname) != current_role_name
229:                     and str(rolname) in self._FORBIDDEN_INHERITED_ROLES
230:                 )
231:                 if is_super or is_bypass or is_createrole or is_forbidden_inherited:
232:                     msg = (
233:                         f"Database role has bypass privileges via {str(rolname)!r} "
234:                         f"(rolsuper={is_super}, rolbypassrls={is_bypass}, "
235:                         f"rolcreaterole={is_createrole}). Production queries must run under "
236:                         "a non-bypass role such as kanban_app."
237:                     )
238:                     raise RLSRoleViolationError(msg)
```

## 2. database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql (L330-L334)
```sql
330: ALTER FUNCTION public.ai_provider_secret(UUID) OWNER TO kanban_migrator;
331: REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID)
332:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay;
333: GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID)
334:     TO kanban_agent_runtime, "agent-runtime", kanban_migrator;
```

## 3. database/tests/test_p1_17_rls_session.py (L328-L337)
```python
328:         await reader_engine.dispose()
329: 
330:     # Dedicated read-only secret-unwrap role (kanban_agent_runtime) must pass
331:     agent_rt_dsn = build_dsn(database=db_name, host=socket_dir, user="kanban_agent_runtime")
332:     agent_rt_engine = create_rls_engine(agent_rt_dsn, pool_size=1, max_overflow=0)
333:     agent_rt_factory = RLSSessionFactory(agent_rt_engine)
334:     try:
335:         await agent_rt_factory.verify_non_bypass_role()
336:     finally:
337:         await agent_rt_engine.dispose()
```

## 4. database/tests/test_sec_dbrls_011.py (L170-L195)
```python
170:         # Exploit 2d: verify_non_bypass_role fails closed on empty pg_roles, rolcreaterole,
171:         # and inherited pg_auth_members roles (e.g., agent-runtime, kanban_agent_runtime)
172:         for rows in (
173:             [],
174:             [("ghost_role", False, False, True)],
175:             [("kanban_app", False, False, False), ("agent-runtime", False, False, False)],
176:             [("kanban_app", False, False, False), ("kanban_agent_runtime", False, False, False)],
177:             [("kanban_agent_runtime", True, False, False)],
178:             [("kanban_agent_runtime", False, True, False)],
179:             [("kanban_agent_runtime", False, False, True)],
180:             [
181:                 ("kanban_agent_runtime", False, False, False),
182:                 ("kanban_migrator", False, False, False),
183:             ],
184:             [("kanban_app", False, False, False), ("admin_parent", False, True, False)],
185:         ):
186:             bad_factory = _mock_role_factory(rows)
187:             with pytest.raises(RLSRoleViolationError):
188:                 await bad_factory.verify_non_bypass_role()
189:         # Non-bypass kanban_agent_runtime direct role passes verify_non_bypass_role
190:         rt_ok_factory = _mock_role_factory([("kanban_agent_runtime", False, False, False)])
191:         await rt_ok_factory.verify_non_bypass_role()
192:         # Exploit 2e: If after_begin receives conn=None or fails, session() raises fail-closed
193:         await _assert_session_conn_none_fails_closed(factory, ro_ctx)
194:     finally:
195:         await engine.dispose()
```

## 5. kanban/tests/agents/test_agent_definitions_api.py (L2088-L2135)
```python
2088: async def test_kan922_saved_provider_probe_test_connection_and_gate_worker_unwrap(
2089:     api_env: ApiEnv,
2090:     make_user: Callable[..., Awaitable[SeededUser]],
2091:     monkeypatch: pytest.MonkeyPatch,
2092:     validation_kek_env: None,
2093: ) -> None:
2094:     """E2E: saved probe-models, test-connection, and GateWorkerRunner unwrap via real role."""
2095:     del validation_kek_env
2096:     ws_admin = await make_user("kan922_e2e_admin", workspace_role="WORKSPACE_ADMIN")
2097:     await _as_aal2(api_env, ws_admin)
2098: 
2099:     wid = api_env.workspace_id
2100:     asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
2101:     secret_sf = asgi_app.state.agent_runtime_session_factory
2102:     assert secret_sf is not None
2103: 
2104:     # Confirm the isolated runtime pool genuinely connects as kanban_agent_runtime
2105:     async with secret_sf.engine.connect() as rt_conn:
2106:         rt_user = (await rt_conn.execute(text("SELECT current_user"))).scalar_one()
2107:     assert rt_user == "kanban_agent_runtime"
2108: 
2109:     raw_secret = "sk-kan922-live-unwrap-test-token-987654"
2110:     prov_resp = await api_env.client.post(
2111:         f"/api/v1/workspaces/{wid}/ai-providers",
2112:         json={
2113:             "provider_kind": "openai",
2114:             "display_name": "KAN-922 Live Unwrap OpenAI",
2115:             "base_url": "http://10.0.0.9:8000/v1",
2116:             "model_allowlist": ["kan922-test-model"],
2117:             "api_key": raw_secret,
2118:             "is_enabled": True,
2119:         },
2120:     )
2121:     assert prov_resp.status_code == 201, prov_resp.text
2122:     provider_id = uuid.UUID(prov_resp.json()["id"])
2123: 
2124:     ai_cfg_mod = importlib.import_module("kanban.ai_config.service")
2125:     import httpx as real_httpx  # noqa: PLC0415
2126: 
2127:     real_async_client = real_httpx.AsyncClient
2128:     captured_auth_headers: list[str] = []
2129: 
2130:     def _mock_handler(request: real_httpx.Request) -> real_httpx.Response:
2131:         captured_auth_headers.append(request.headers.get("authorization", ""))
2132:         return real_httpx.Response(
2133:             200,
2134:             json={"data": [{"id": "kan922-test-model"}]},
2135:         )
```

## 6. kanban/tests/agents/test_agent_definitions_api.py (L2186-L2233)
```python
2186: async def _assert_gate_worker_unwrap_and_app_rejection(
2187:     *,
2188:     asgi_app: Any,  # noqa: ANN401
2189:     ws_admin_id: uuid.UUID,
2190:     wid: uuid.UUID,
2191:     provider_id: uuid.UUID,
2192:     raw_secret: str,
2193: ) -> None:
2194:     """Assert GateWorkerRunner unwraps via kanban_agent_runtime and kanban_app is denied."""
2195:     from sqlalchemy.exc import ProgrammingError  # noqa: PLC0415
2196: 
2197:     secret_sf = asgi_app.state.agent_runtime_session_factory
2198: 
2199:     ai_cfg_mod = importlib.import_module("kanban.ai_config.service")
2200:     rls_ctx_mod = importlib.import_module("database.session")
2201:     gate_runner_mod = importlib.import_module("agent.gates.runner")
2202: 
2203:     runner = gate_runner_mod.GateWorkerRunner(
2204:         session_factory=asgi_app.state.session_factory,
2205:         workspace_id=wid,
2206:         admin_principal_id=ws_admin_id,
2207:         secret_session_factory=secret_sf,
2208:     )
2209:     assert runner.secret_session_factory is secret_sf
2210: 
2211:     admin_rls_ctx = rls_ctx_mod.RLSContext(
2212:         principal_id=ws_admin_id,
2213:         workspace_id=wid,
2214:         token_scopes=("session",),
2215:         aal_level=2,
2216:         read_only=True,
2217:     )
2218:     async with asgi_app.state.session_factory.session(admin_rls_ctx) as app_sess:
2219:         cfg_svc = ai_cfg_mod.AIProviderConfigService(
2220:             app_sess,
2221:             secret_session_factory=runner.secret_session_factory,
2222:         )
2223:         unwrapped = await cfg_svc.unwrap_api_key(provider_id, rls_context=admin_rls_ctx)
2224:         try:
2225:             assert bytes(unwrapped) == raw_secret.encode("utf-8")
2226:         finally:
2227:             for idx in range(len(unwrapped)):
2228:                 unwrapped[idx] = 0
2229: 
2230:         # Negative check: kanban_app alone must be denied EXECUTE on ai_provider_secret
2231:         app_only_svc = ai_cfg_mod.AIProviderConfigService(app_sess, secret_session_factory=None)
2232:         with pytest.raises(ProgrammingError, match="permission denied for function"):
2233:             await app_only_svc.unwrap_api_key(provider_id, rls_context=admin_rls_ctx)
```
