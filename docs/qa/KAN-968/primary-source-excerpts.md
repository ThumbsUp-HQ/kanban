# KAN-968 Primary Source Excerpts

Ticket: `KAN-968` (`[SEC-RBACRLS-001]`) | Base `main`: `458811a16b1b07657126d91d6a87a3e24840cdae` | Single head: `p6_72_customizable_rework_breaker_bounds` (chains from `p6_71`)

## 1. ERA Trigger Hardening & Stale `allow_mask` Purge (Turn-1 Compact Slice)

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L1234-L1250`, `L1726-L1763`, `L1846-L1898`, `L2024-L2072`)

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
1246:     PERFORM pg_advisory_xact_lock(hashtextextended('era:' || p_workspace_id::text, 0));
1247:     DELETE FROM public.effective_resource_access WHERE workspace_id = p_workspace_id;
```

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
1745:     IF v_is_server_admin THEN
1746:         PERFORM public._rebuild_effective_access_for_workspace_internal(w.id)
1747:         FROM public.workspaces w;
1748:     ELSIF TG_OP = 'UPDATE' AND OLD.workspace_id IS DISTINCT FROM NEW.workspace_id THEN
1749:         PERFORM public._rebuild_effective_access_for_workspace_internal(OLD.workspace_id);
1750:         PERFORM public._rebuild_effective_access_for_workspace_internal(NEW.workspace_id);
1751:     ELSE
1752:         PERFORM public._rebuild_effective_access_for_workspace_internal(
1753:             COALESCE(NEW.workspace_id, OLD.workspace_id)
1754:         );
1755:     END IF;
1756:     RETURN NULL;
1757: END;
1758: $$;
1759: ALTER FUNCTION public.role_bindings_era_refresh_aiud() OWNER TO kanban_migrator;
1760: REVOKE ALL ON FUNCTION public.role_bindings_era_refresh_aiud()
1761:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
```

```sql
-- Remaining 5 ERA triggers + 2 sync triggers (all SECURITY DEFINER, OWNER kanban_migrator,
-- SET search_path = pg_catalog, public, kb_auth, REVOKE ALL FROM PUBLIC/runtime roles):
1808: ALTER FUNCTION public.principals_era_refresh_au() OWNER TO kanban_migrator;
1809: REVOKE ALL ON FUNCTION public.principals_era_refresh_au()
1810:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
1842: ALTER FUNCTION public.principal_group_edges_era_refresh_aiud() OWNER TO kanban_migrator;
1843: REVOKE ALL ON FUNCTION public.principal_group_edges_era_refresh_aiud()
1844:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
1860: ALTER FUNCTION public.resource_acl_era_refresh_aiud() OWNER TO kanban_migrator;
1861: REVOKE ALL ON FUNCTION public.resource_acl_era_refresh_aiud()
1862:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
1878: ALTER FUNCTION public.objects_era_refresh_aiud() OWNER TO kanban_migrator;
1879: REVOKE ALL ON FUNCTION public.objects_era_refresh_aiud()
1880:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
1896: ALTER FUNCTION public.views_era_refresh_au() OWNER TO kanban_migrator;
1897: REVOKE ALL ON FUNCTION public.views_era_refresh_au()
1898:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2024: ALTER FUNCTION public.principal_role_labels_after_sync_trg() OWNER TO kanban_migrator;
2025: REVOKE ALL ON FUNCTION public.principal_role_labels_after_sync_trg()
2026:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
2053: ALTER FUNCTION public.rbac_role_permissions_after_sync_trg() OWNER TO kanban_migrator;
2054: REVOKE ALL ON FUNCTION public.rbac_role_permissions_after_sync_trg()
2055:     FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
```

```sql
-- Pre-existing SECURITY DEFINER trigger functions revoked from PUBLIC/runtime roles:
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

Note: Live `pg_proc` rows proving `prosecdef=t`, `proconfig`, `proowner`, and empty runtime `EXECUTE` ACLs on every trigger function above are recorded in `docs/qa/KAN-968/force-rls-catalog.txt`.

## 2. Historical Migrations Untouched Proof

Pre-`p6_71` base commit: `047e3fcd91da437fafca33d56774a394000d7dde` (`edfc98135^`)

Command:
```text
git diff --stat 047e3fcd91da437fafca33d56774a394000d7dde..HEAD -- \
  database/migrations/versions/p6_38* database/migrations/versions/p6_40* \
  database/migrations/versions/p6_45* database/migrations/versions/p6_57* \
  database/migrations/versions/p6_69* database/migrations/versions/p6_70* \
  database/migrations/sql/p6_38* database/migrations/sql/p6_40* \
  database/migrations/sql/p6_45* database/migrations/sql/p6_57* \
  database/migrations/sql/p6_69* database/migrations/sql/p6_70*
```

Verbatim output:
```text
(empty output - 0 files modified, EXIT=0)
```

## 3. `public.app_try_parse_uuid` (`IMMUTABLE PARALLEL SAFE`)

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L24-L65`)

```sql
24: -- 1. Safe UUID & GUC Parsing Helpers (Zero 22P02, Fail-Closed)
25: -- =============================================================================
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
52: 
53: CREATE OR REPLACE FUNCTION public.app_current_principal_id()
54: RETURNS UUID
55: LANGUAGE sql
56: STABLE PARALLEL SAFE
57: AS $$
58:     SELECT public.app_try_parse_uuid(current_setting('app.principal_id', true));
59: $$;
60: 
61: ALTER FUNCTION public.app_current_principal_id() OWNER TO kanban_migrator;
62: REVOKE ALL ON FUNCTION public.app_current_principal_id() FROM PUBLIC;
63: GRANT EXECUTE ON FUNCTION public.app_current_principal_id()
64:     TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;
```

## 4. Rollback Path (`down.sql`)

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.down.sql` (`L1-L54`, `L1610-L1630`)

```sql
1: -- Copyright 2026 Kanban Platform Contributors
2: -- Apache-2.0 License. See LICENSE for details.
3: -- Revert p6_71_harden_rls_gucs_switch_and_era cleanly back to p6_70_wire_agent_runtime_secret_role.
4: 
5: -- 1. Restore pre-p6_71 GUC helpers
6: CREATE OR REPLACE FUNCTION public.app_current_principal_id()
7: RETURNS UUID
8: LANGUAGE sql
9: STABLE PARALLEL SAFE
10: AS $$
11:     SELECT NULLIF(current_setting('app.principal_id', true), '')::uuid;
12: $$;
```

```sql
1610: ALTER FUNCTION public.rbac_role_permissions_after_sync_trg() OWNER TO kanban_migrator;
1611: 
1612: DROP FUNCTION IF EXISTS public._rebuild_effective_access_for_workspace_internal(UUID);
1613: DROP FUNCTION IF EXISTS public.app_try_parse_uuid(TEXT);
1614: 
1615: -- Restore pre-p6_71 EXECUTE grants on reverted SECURITY INVOKER ERA triggers
1616: GRANT EXECUTE ON FUNCTION public.role_bindings_era_refresh_aiud() TO PUBLIC;
1617: GRANT EXECUTE ON FUNCTION public.principals_era_refresh_au() TO PUBLIC;
1618: GRANT EXECUTE ON FUNCTION public.principal_group_edges_era_refresh_aiud() TO PUBLIC;
1619: GRANT EXECUTE ON FUNCTION public.resource_acl_era_refresh_aiud() TO PUBLIC;
1620: GRANT EXECUTE ON FUNCTION public.objects_era_refresh_aiud() TO PUBLIC;
1621: GRANT EXECUTE ON FUNCTION public.views_era_refresh_au() TO PUBLIC;
1622: 
1623: -- Restore pre-p6_71 EXECUTE grants on existing SECURITY DEFINER trigger functions
1624: GRANT EXECUTE ON FUNCTION public.attachments_workspace_biu() TO kanban_app;
1625: GRANT EXECUTE ON FUNCTION public.docs_spine_match_biu() TO kanban_app;
1626: GRANT EXECUTE ON FUNCTION public.issues_creator_provenance_bu() TO kanban_app;
1627: GRANT EXECUTE ON FUNCTION public.issues_validate_biu() TO kanban_app;
1628: GRANT EXECUTE ON FUNCTION public.projects_seed_defaults_ai() TO kanban_app;
1629: GRANT EXECUTE ON FUNCTION public.projects_sync_modules_feature_biu() TO kanban_app;
1630: GRANT EXECUTE ON FUNCTION public.workspace_settings_sync_modules_au() TO kanban_app;
```

## 5. `rls_prover.py` & `database/session.py` Changes

Source: `kanban/security/lemmas/rls_prover.py` (`L1815-L1831`, `L2426-L2468`)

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

```python
2426:     # 13. app_try_parse_uuid & app_current_token_scopes fail-closed + narrowed SA scope redaction
2436:     uuid_none = await session.scalar(text("SELECT public.app_try_parse_uuid('NONE')"))
2437:     uuid_bad = await session.scalar(text("SELECT public.app_try_parse_uuid('not-a-uuid')"))
2446:     await session.execute(text("SELECT set_config('app.token_scopes', 'NONE', true)"))
2447:     norm_scopes = list(await session.scalar(text("SELECT public.app_current_token_scopes()")) or [])
2448:     p671_ok = (
2449:         uuid_none is None
2450:         and uuid_bad is None
2451:         and not sa_read_role
2452:         and sa_read_salt == ""
2453:         and norm_scopes == []
2454:     )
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
