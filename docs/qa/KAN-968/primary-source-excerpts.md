# KAN-968 Primary Source Excerpts (Round 5)

Ticket: `KAN-968` (`[SEC-RBACRLS-001]`) | Single head: `p6_72_customizable_rework_breaker_bounds` (chains from `p6_71`)
Generated programmatically from disk (`read_text().splitlines()`, 1-indexed). Verified `EXCERPT_MISMATCHES=0`.
See also `docs/qa/KAN-968/historical-migrations-unchanged.txt` and `docs/qa/KAN-968/force-rls-catalog.txt`.

## 1. Primary Test File: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (947 lines)

Source: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`L308-L336`)
```python
308: 
309: async def _verify_guc_and_scope_helpers(conn: asyncpg.Connection, ids: _Ids) -> None:
310:     """Verify app_try_parse_uuid, token scope normalization, and zero 22P02 cast failures."""
311:     async with conn.transaction():
312:         await conn.execute("SET LOCAL ROLE kanban_app")
313:         # 1. app_try_parse_uuid
314:         assert await conn.fetchval("SELECT public.app_try_parse_uuid(NULL)") is None
315:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('')") is None
316:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('   ')") is None
317:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('NONE')") is None
318:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('none')") is None
319:         assert await conn.fetchval("SELECT public.app_try_parse_uuid('not-a-uuid')") is None
320:         assert (
321:             await conn.fetchval("SELECT public.app_try_parse_uuid($1)", str(ids.ws_a)) == ids.ws_a
322:         )
323: 
324:         # 2. app_current_token_scopes normalization & NONE dominance
325:         for empty_raw in ("", "   ", "NONE", "none", "read, NONE", " , , "):
326:             await conn.execute("SELECT set_config('app.token_scopes', $1, true)", empty_raw)
327:             assert await conn.fetchval("SELECT public.app_current_token_scopes()") == []
328:             assert (
329:                 await conn.fetchval("SELECT public.app_parse_token_scope_mask($1)", empty_raw) == 0
330:             )
331: 
332:         await conn.execute("SELECT set_config('app.token_scopes', ' read , , write ', true)")
333:         assert await conn.fetchval("SELECT public.app_current_token_scopes()") == ["read", "write"]
334: 
335:         # 3. Malformed principal/workspace/cred/aal/mask GUCs fail closed without 22P02
336:         await conn.execute(
```

Source: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`L686-L740`)
```python
686:             "set_config('app.workspace_id', $2, true), "
687:             "set_config('app.token_scopes', 'session', true)",
688:             str(ids.member_a_id),
689:             str(ids.ws_a),
690:         )
691:         with pytest.raises(asyncpg.InsufficientPrivilegeError, match="CROSS_WORKSPACE"):
692:             async with conn.transaction():
693:                 await conn.execute(
694:                     f"DO $$ BEGIN "
695:                     f"PERFORM public.rebuild_effective_access_for_workspace('{ids.ws_b}'::uuid); "
696:                     f"END $$;"
697:                 )
698:         with pytest.raises(asyncpg.InsufficientPrivilegeError):
699:             async with conn.transaction():
700:                 await conn.execute(
701:                     "SELECT public._rebuild_effective_access_for_workspace_internal($1)",
702:                     ids.ws_a,
703:                 )
704: 
705:     # 4. Revoking SERVER_ADMIN purges stale cross-workspace allow_mask via SECDEF trigger
706:     before_mask = await conn.fetchval(
707:         "SELECT allow_mask FROM public.effective_resource_access "
708:         "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
709:         ids.ws_b,
710:         ids.issue_b1_id,
711:         ids.sa_id,
712:     )
713:     assert before_mask == 255
714:     async with conn.transaction():
715:         await conn.execute("SET LOCAL ROLE kanban_app")
716:         await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(ids.sa_id))
717:         await conn.execute("SELECT set_config('app.workspace_id', $1, true)", str(ids.ws_a))
718:         await conn.execute("SELECT set_config('app.aal_level', '2', true)")
719:         await conn.execute("SELECT set_config('app.token_scopes', 'session', true)")
720:         await conn.execute(
721:             "DELETE FROM public.role_bindings "
722:             "WHERE workspace_id = $1 AND principal_id = $2 "
723:             "AND role = 'SERVER_ADMIN' AND scope_type = 'server'",
724:             ids.ws_a,
725:             ids.sa_id,
726:         )
727:     after_mask = await conn.fetchval(
728:         "SELECT allow_mask FROM public.effective_resource_access "
729:         "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
730:         ids.ws_b,
731:         ids.issue_b1_id,
732:         ids.sa_id,
733:     )
734:     assert (after_mask or 0) == 0
735: 
736: 
737: _ACL_PARITY_FUNCS = (
738:     "app_current_principal_id",
739:     "app_credential_workspaces",
740:     "app_credential_projects",
```

Source: `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`L789-L827`)
```python
789:         pre_p671_acls = await _fetch_func_acls(harness)
790: 
791:         await harness.upgrade(_REV)
792:         ids = await _seed_fixtures(harness)
793: 
794:         conn = await asyncpg.connect(
795:             user=harness.user, database=harness.db_name, host=harness.socket_dir
796:         )
797:         try:
798:             await _verify_guc_and_scope_helpers(conn, ids)
799:             await _verify_scopes_obo_and_system_settings(conn, ids)
800:             await _verify_workspace_switch(conn, ids)
801:             await _verify_scope_dominance_and_era_triggers(conn, ids)
802:         finally:
803:             await conn.close()
804: 
805:         # Downgrade cleanly back to p6_70 and verify exact pg_proc.proacl parity
806:         await harness.downgrade(_PREV_REV)
807:         gone_fn = await harness.fetchval(
808:             "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
809:             "WHERE n.nspname = 'public' AND p.proname = 'app_try_parse_uuid'"
810:         )
811:         assert gone_fn is None
812:         post_down_acls = await _fetch_func_acls(harness)
813:         assert post_down_acls == pre_p671_acls
814: 
815:         # Re-upgrade cleanly back to p6_71
816:         await harness.upgrade(_REV)
817:         back_fn = await harness.fetchval(
818:             "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
819:             "WHERE n.nspname = 'public' AND p.proname = 'app_try_parse_uuid'"
820:         )
821:         assert back_fn == "app_try_parse_uuid"
822: 
823: 
824: async def test_rls_session_forbids_agent_runtime_inheritance_and_guards_snapshots() -> None:
825:     """Verify kanban_agent_runtime inheritance rejection and defensive session snapshot guards."""
826:     assert "kanban_agent_runtime" in RLSSessionFactory._FORBIDDEN_INHERITED_ROLES  # noqa: SLF001
827: 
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
