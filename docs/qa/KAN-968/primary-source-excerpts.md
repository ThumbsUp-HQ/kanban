# KAN-968 Primary Source Excerpts

Ticket: `KAN-968` (`[SEC-RBACRLS-001]`) | Base: `348be2e544aee99a58ff67fe2ef41e95dd935326` | Single head: `p6_72_customizable_rework_breaker_bounds` (chains from `p6_71`)
Generated programmatically from disk (`read_text().splitlines()`, 1-indexed). Verified `EXCERPT_MISMATCHES=0`.
See also `docs/qa/KAN-968/historical-migrations-unchanged.txt` and `docs/qa/KAN-968/force-rls-catalog.txt`.

## 1. Primary Test File: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (874 lines)

Source: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`L308-L336`)
```python
308: async def _verify_guc_and_scope_helpers(conn: asyncpg.Connection, ids: _Ids) -> None:
309:     """Verify app_try_parse_uuid, token scope normalization, and zero 22P02 cast failures."""
310:     async with conn.transaction():
311:         await conn.execute("SET LOCAL ROLE kanban_app")
312:         # 1. app_try_parse_uuid
313:         assert await conn.fetchval("SELECT public.app_try_parse_uuid(NULL)") is None
314:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('')") is None
315:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('   ')") is None
316:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('NONE')") is None
317:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('none')") is None
318:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('not-a-uuid')") is None
319:         assert (
320:             await conn.fetchval("SELECT public.app_try_parse_uuid($1)", str(ids.ws_a)) == ids.ws_a
321:         )
322: 
323:         # 2. app_current_token_scopes normalization & NONE dominance
324:         for empty_raw in ("", "   ", "NONE", "none", "read, NONE", " , , "):
325:             await conn.execute("SELECT set_config('app.token_scopes', $1, true)", empty_raw)
326:             assert await conn.fetchval("SELECT public.app_current_token_scopes()") == []
327:             assert (
328:                 await conn.fetchval("SELECT public.app_parse_token_scope_mask($1)", empty_raw) == 0
329:             )
330: 
331:         await conn.execute("SELECT set_config('app.token_scopes', ' read , , write ', true)")
332:         assert await conn.fetchval("SELECT public.app_current_token_scopes()") == ["read", "write"]
333: 
334:         # 3. Malformed principal/workspace/cred/aal/mask GUCs fail closed without 22P02
335:         await conn.execute(
336:             "SELECT set_config('app.principal_id', 'NONE', true), "
```

Source: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`L686-L727`)
```python
686:             "set_config('app.token_scopes', 'session', true)",
687:             str(ids.member_a_id),
688:             str(ids.ws_a),
689:         )
690:         with pytest.raises(asyncpg.InsufficientPrivilegeError, match="CROSS_WORKSPACE"):
691:             async with conn.transaction():
692:                 await conn.execute(
693:                     f"DO $$ BEGIN "
694:                     f"PERFORM public.rebuild_effective_access_for_workspace('{ids.ws_b}'::uuid); "
695:                     f"END $$;"
696:                 )
697:         with pytest.raises(asyncpg.InsufficientPrivilegeError):
698:             async with conn.transaction():
699:                 await conn.execute(
700:                     "SELECT public._rebuild_effective_access_for_workspace_internal($1)",
701:                     ids.ws_a,
702:                 )
703: 
704:     # 4. Revoking SERVER_ADMIN purges stale cross-workspace allow_mask via SECDEF trigger
705:     before_mask = await conn.fetchval(
706:         "SELECT allow_mask FROM public.effective_resource_access "
707:         "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
708:         ids.ws_b,
709:         ids.issue_b1_id,
710:         ids.sa_id,
711:     )
712:     assert before_mask == 255
713:     await conn.execute(
714:         "DELETE FROM public.role_bindings "
715:         "WHERE workspace_id = $1 AND principal_id = $2 "
716:         "AND role = 'SERVER_ADMIN' AND scope_type = 'server'",
717:         ids.ws_a,
718:         ids.sa_id,
719:     )
720:     after_mask = await conn.fetchval(
721:         "SELECT allow_mask FROM public.effective_resource_access "
722:         "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
723:         ids.ws_b,
724:         ids.issue_b1_id,
725:         ids.sa_id,
726:     )
727:     assert (after_mask or 0) == 0
```

Source: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`L776-L814`)
```python
776: async def test_p6_71_harden_rls_gucs_switch_and_era_migration_lifecycle() -> None:
777:     """Verify p6_71 upgrade from p6_70, security invariants, downgrade ACL parity, re-upgrade."""
778:     async with MigrationHarness() as harness:
779:         assert harness.previous_of(_REV) == _PREV_REV
780: 
781:         await harness.upgrade(_PREV_REV)
782:         pre_p671_acls = await _fetch_func_acls(harness)
783: 
784:         await harness.upgrade(_REV)
785:         ids = await _seed_fixtures(harness)
786: 
787:         conn = await asyncpg.connect(
788:             user=harness.user, database=harness.db_name, host=harness.socket_dir
789:         )
790:         try:
791:             await _verify_guc_and_scope_helpers(conn, ids)
792:             await _verify_scopes_obo_and_system_settings(conn, ids)
793:             await _verify_workspace_switch(conn, ids)
794:             await _verify_scope_dominance_and_era_triggers(conn, ids)
795:         finally:
796:             await conn.close()
797: 
798:         # Downgrade cleanly back to p6_70 and verify exact pg_proc.proacl parity
799:         await harness.downgrade(_PREV_REV)
800:         gone_fn = await harness.fetchval(
801:             "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
802:             "WHERE n.nspname = 'public' AND p.proname = 'app_try_parse_uuid'"
803:         )
804:         assert gone_fn is None
805:         post_down_acls = await _fetch_func_acls(harness)
806:         assert post_down_acls == pre_p671_acls
807: 
808:         # Re-upgrade cleanly back to p6_71
809:         await harness.upgrade(_REV)
810:         back_fn = await harness.fetchval(
811:             "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
812:             "WHERE n.nspname = 'public' AND p.proname = 'app_try_parse_uuid'"
813:         )
814:         assert back_fn == "app_try_parse_uuid"
```

## 2. ERA Trigger Hardening & Stale `allow_mask` Purge (`p6_71_harden_rls_gucs_switch_and_era.up.sql`)

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L1234-L1250`)
```sql
1234: CREATE OR REPLACE FUNCTION public._rebuild_effective_access_for_workspace_internal(
1235:     p_workspace_id UUID
1236: )
1237: RETURNS VOID
1238: LANGUAGE plpgsql
1239: SECURITY DEFINER
1240: SET search_path = pg_catalog, public, kb_auth
1241: AS $$
1242: BEGIN
1243:     IF p_workspace_id IS NULL THEN
1244:         RETURN;
1245:     END IF;
1246: 
1247:     PERFORM pg_advisory_xact_lock(hashtextextended('era:' || p_workspace_id::text, 0));
1248: 
1249:     DELETE FROM public.effective_resource_access WHERE workspace_id = p_workspace_id;
1250: 
```

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L1726-L1763`)
```sql
1726: CREATE OR REPLACE FUNCTION public.role_bindings_era_refresh_aiud()
1727: RETURNS TRIGGER
1728: LANGUAGE plpgsql
1729: SECURITY DEFINER
1730: SET search_path = pg_catalog, public, kb_auth
1731: AS $$
1732: DECLARE
1733:     v_is_server_admin BOOLEAN := FALSE;
1734: BEGIN
1735:     IF TG_OP = 'DELETE' THEN
1736:         v_is_server_admin := (OLD.scope_type = 'server' AND OLD.role::text = 'SERVER_ADMIN');
1737:     ELSIF TG_OP = 'INSERT' THEN
1738:         v_is_server_admin := (NEW.scope_type = 'server' AND NEW.role::text = 'SERVER_ADMIN');
1739:     ELSE
1740:         v_is_server_admin := (
1741:             (OLD.scope_type = 'server' AND OLD.role::text = 'SERVER_ADMIN')
1742:             OR (NEW.scope_type = 'server' AND NEW.role::text = 'SERVER_ADMIN')
1743:         );
1744:     END IF;
1745: 
1746:     IF v_is_server_admin THEN
1747:         PERFORM public._rebuild_effective_access_for_workspace_internal(w.id)
1748:         FROM public.workspaces w;
1749:     ELSIF TG_OP = 'UPDATE' AND OLD.workspace_id IS DISTINCT FROM NEW.workspace_id THEN
1750:         PERFORM public._rebuild_effective_access_for_workspace_internal(OLD.workspace_id);
1751:         PERFORM public._rebuild_effective_access_for_workspace_internal(NEW.workspace_id);
1752:     ELSE
1753:         PERFORM public._rebuild_effective_access_for_workspace_internal(
1754:             COALESCE(NEW.workspace_id, OLD.workspace_id)
1755:         );
1756:     END IF;
1757:     RETURN NULL;
1758: END;
1759: $$;
1760: 
1761: ALTER FUNCTION public.role_bindings_era_refresh_aiud() OWNER TO kanban_migrator;
1762: REVOKE ALL ON FUNCTION public.role_bindings_era_refresh_aiud()
1763:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
```

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L2059-L2072`)
```sql
2059: REVOKE ALL ON FUNCTION public.attachments_workspace_biu()
2060:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2061: REVOKE ALL ON FUNCTION public.docs_spine_match_biu()
2062:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2063: REVOKE ALL ON FUNCTION public.issues_creator_provenance_bu()
2064:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2065: REVOKE ALL ON FUNCTION public.issues_validate_biu()
2066:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2067: REVOKE ALL ON FUNCTION public.projects_seed_defaults_ai()
2068:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2069: REVOKE ALL ON FUNCTION public.projects_sync_modules_feature_biu()
2070:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2071: REVOKE ALL ON FUNCTION public.workspace_settings_sync_modules_au()
2072:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
```

## 3. `public.app_try_parse_uuid` (`IMMUTABLE PARALLEL SAFE`)

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L26-L51`)
```sql
26: CREATE OR REPLACE FUNCTION public.app_try_parse_uuid(p_raw TEXT)
27: RETURNS UUID
28: LANGUAGE plpgsql
29: IMMUTABLE PARALLEL SAFE
30: AS $$
31: DECLARE
32:     v_trimmed TEXT;
33: BEGIN
34:     IF p_raw IS NULL THEN
35:         RETURN NULL;
36:     END IF;
37:     v_trimmed := btrim(p_raw);
38:     IF v_trimmed = '' OR upper(v_trimmed) = 'NONE' THEN
39:         RETURN NULL;
40:     END IF;
41:     RETURN v_trimmed::uuid;
42: EXCEPTION
43:     WHEN invalid_text_representation THEN
44:         RETURN NULL;
45: END;
46: $$;
47: 
48: ALTER FUNCTION public.app_try_parse_uuid(TEXT) OWNER TO kanban_migrator;
49: REVOKE ALL ON FUNCTION public.app_try_parse_uuid(TEXT) FROM PUBLIC;
50: GRANT EXECUTE ON FUNCTION public.app_try_parse_uuid(TEXT)
51:     TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;
```

## 4. Rollback Path (`down.sql`)

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.down.sql` (`L1612-L1630`)
```sql
1612: ALTER FUNCTION public.rbac_role_permissions_after_sync_trg() OWNER TO kanban_migrator;
1613: 
1614: DROP FUNCTION IF EXISTS public._rebuild_effective_access_for_workspace_internal(UUID);
1615: DROP FUNCTION IF EXISTS public.app_try_parse_uuid(TEXT);
1616: 
1617: -- Restore pre-p6_71 EXECUTE grants on reverted SECURITY INVOKER ERA triggers
1618: GRANT EXECUTE ON FUNCTION public.role_bindings_era_refresh_aiud() TO PUBLIC;
1619: GRANT EXECUTE ON FUNCTION public.principals_era_refresh_au() TO PUBLIC;
1620: GRANT EXECUTE ON FUNCTION public.principal_group_edges_era_refresh_aiud() TO PUBLIC;
1621: GRANT EXECUTE ON FUNCTION public.resource_acl_era_refresh_aiud() TO PUBLIC;
1622: GRANT EXECUTE ON FUNCTION public.objects_era_refresh_aiud() TO PUBLIC;
1623: GRANT EXECUTE ON FUNCTION public.views_era_refresh_au() TO PUBLIC;
1624: 
1625: -- Restore pre-p6_71 EXECUTE grants on existing SECURITY DEFINER trigger functions
1626: GRANT EXECUTE ON FUNCTION public.attachments_workspace_biu() TO kanban_app;
1627: GRANT EXECUTE ON FUNCTION public.docs_spine_match_biu() TO kanban_app;
1628: GRANT EXECUTE ON FUNCTION public.issues_creator_provenance_bu() TO kanban_app;
1629: GRANT EXECUTE ON FUNCTION public.issues_validate_biu() TO kanban_app;
1630: GRANT EXECUTE ON FUNCTION public.projects_seed_defaults_ai() TO kanban_app;
```

## 5. `rls_prover.py` & `database/session.py`

Source: `kanban/security/lemmas/rls_prover.py` (`L1823-L1831`)
```python
1823:     if bool(getattr(fn, "is_trigger", False)):
1824:         runtime_trg_roles = sorted(exec_roles & _APP_TARGET_ROLES)
1825:         if runtime_trg_roles:
1826:             violations.append(
1827:                 f"{sig}: SECURITY DEFINER trigger grants EXECUTE to runtime roles "
1828:                 f"{runtime_trg_roles}"
1829:             )
1830:             verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
1831:     return verdict, violations
```

Source: `database/session.py` (`L187-L196`)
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
```
