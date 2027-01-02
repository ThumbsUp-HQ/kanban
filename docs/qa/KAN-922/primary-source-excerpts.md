# KAN-922 Primary Source Excerpts

Generated programmatically from disk (`path.read_text().splitlines()`, 1-indexed) on branch `fix/kan922-r3`.

## 1. database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql (L330-L334)
```sql
330: ALTER FUNCTION public.ai_provider_secret(UUID) OWNER TO kanban_migrator;
331: REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID)
332:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay;
333: GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID)
334:     TO kanban_agent_runtime, "agent-runtime", kanban_migrator;
```

## 2. database/migrations/sql/p6_70_wire_agent_runtime_secret_role.down.sql (L101-L105)
```sql
101: ALTER FUNCTION public.ai_provider_secret(UUID) OWNER TO kanban_migrator;
102: REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID)
103:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
104: GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID)
105:     TO "agent-runtime", kanban_migrator;
```

## 3. database/session.py (L187-L238)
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

## 4. database/tests/test_sec_dbrls_006.py (L234-L265)
```python
234: async def test_02a_kanban_app_cannot_invoke_or_assume_agent_runtime(
235:     db_session: AsyncSession,
236: ) -> None:
237:     """kanban_app has no agent-runtime membership and cannot call ai_provider_secret."""
238:     ws_id = await _create_workspace(db_session, slug=f"sec006-app-{uuid.uuid4().hex[:6]}")
239:     admin_uid, _ = await _create_user(db_session, ws_id, display_name="Admin")
240:     await _seed_role(db_session, ws_id, admin_uid, "WORKSPACE_ADMIN")
241:     cfg_id = await _seed_provider_config(db_session, ws_id, with_secret=True)
242: 
243:     await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
244:     await _bind_gucs(db_session, principal_id=admin_uid, workspace_id=ws_id, aal_level=2)
245: 
246:     # 1. Direct call as kanban_app fails permission denied (SQLSTATE 42501)
247:     with pytest.raises(DBAPIError) as exc_exec:
248:         async with db_session.begin_nested():
249:             await db_session.execute(
250:                 text("SELECT * FROM ai_provider_secret(:cid)"),
251:                 {"cid": cfg_id},
252:             )
253:     _assert_insufficient_privilege(exc_exec.value)
254: 
255:     # 2. SET ROLE "agent-runtime" as kanban_app fails permission denied (SQLSTATE 42501)
256:     with pytest.raises(DBAPIError) as exc_role:
257:         async with db_session.begin_nested():
258:             await db_session.execute(text('SET LOCAL ROLE "agent-runtime"'))
259:     _assert_insufficient_privilege(exc_role.value)
260: 
261:     # 3. SET ROLE kanban_agent_runtime as kanban_app fails permission denied (SQLSTATE 42501)
262:     with pytest.raises(DBAPIError) as exc_login_role:
263:         async with db_session.begin_nested():
264:             await db_session.execute(text("SET LOCAL ROLE kanban_agent_runtime"))
265:     _assert_insufficient_privilege(exc_login_role.value)
```

## 5. database/tests/test_sec_dbrls_006.py (L489-L546)
```python
489: async def test_05_agent_runtime_session_factory_read_only_and_secret_unwrap(
490:     committed_db_session: AsyncSession,
491:     pg_worker_db: AsyncEngine,
492:     agent_runtime_session_factory: RLSSessionFactory,
493: ) -> None:
494:     """Dedicated kanban_agent_runtime engine enforces non-bypass, read-only, and scoped unwrap."""
495:     ws_id = await _create_workspace(
496:         committed_db_session, slug=f"sec006-pool-{uuid.uuid4().hex[:6]}"
497:     )
498:     other_ws = await _create_workspace(
499:         committed_db_session, slug=f"sec006-other-{uuid.uuid4().hex[:6]}"
500:     )
501:     rt_pid = await _seed_agent_runtime_principal(committed_db_session, ws_id)
502:     cfg_id = await _seed_provider_config(
503:         committed_db_session, ws_id, is_enabled=True, with_secret=True
504:     )
505:     await committed_db_session.commit()
506: 
507:     # Verify non-bypass role check passes for kanban_agent_runtime
508:     await agent_runtime_session_factory.verify_non_bypass_role()
509: 
510:     assert pg_worker_db is not None
511:     rt_ctx = RLSContext(
512:         principal_id=rt_pid,
513:         workspace_id=ws_id,
514:         read_only=True,
515:         credential_workspaces=frozenset({ws_id}),
516:     )
517:     async with agent_runtime_session_factory.session(rt_ctx) as rt_sess:
518:         assert await rt_sess.scalar(text("SELECT current_user")) == "kanban_agent_runtime"
519:         assert await rt_sess.scalar(text("SHOW transaction_read_only")) == "on"
520:         rows = (
521:             await rt_sess.execute(
522:                 text("SELECT * FROM public.ai_provider_secret(:cid)"), {"cid": cfg_id}
523:             )
524:         ).all()
525:         assert len(rows) == 1
526: 
527:         with pytest.raises(DBAPIError) as exc_sel:
528:             await rt_sess.execute(text("SELECT id FROM public.ai_provider_configs LIMIT 1"))
529:         assert "permission denied" in str(exc_sel.value).lower()
530: 
531:     # Narrowing via empty credential_projects / cross-workspace returns 0 rows
532:     narrowed_ctx = RLSContext(
533:         principal_id=rt_pid,
534:         workspace_id=other_ws,
535:         read_only=True,
536:         credential_workspaces=frozenset({other_ws}),
537:         credential_projects=frozenset(),
538:         credential_capability_mask=0,
539:     )
540:     async with agent_runtime_session_factory.session(narrowed_ctx) as rt_sess_narrow:
541:         rows_narrow = (
542:             await rt_sess_narrow.execute(
543:                 text("SELECT * FROM public.ai_provider_secret(:cid)"), {"cid": cfg_id}
544:             )
545:         ).all()
546:         assert rows_narrow == []
```

## 6. database/tests/test_p1_17_rls_session.py (L328-L337)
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

## 7. database/tests/test_sec_dbrls_011.py (L170-L195)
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

## 8. kanban/tests/agents/test_agent_definitions_api.py (L2186-L2233)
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
