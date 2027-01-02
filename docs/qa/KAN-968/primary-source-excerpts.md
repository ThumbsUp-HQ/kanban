# KAN-968 Primary Source Excerpts

Ticket: `KAN-968` (`[SEC-RBACRLS-001] Harden RLS GUC Helpers, Drop Email Auto-Merge on Workspace Switch, and Fix ERA Triggers`)
Branch: `fix/kan968-r2` (rebased/branched from `main` at `f1a72b80c18203154e604fb7ac6e5ad353c8574b`)
Pre-`p6_71` base commit: `047e3fcd91da437fafca33d56774a394000d7dde` (`edfc98135^`)
Current single migration head: `p6_72_customizable_rework_breaker_bounds` (chaining from `p6_71_harden_rls_gucs_switch_and_era`)

## 1. Historical Migrations Untouched Proof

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

## 2. `public.app_try_parse_uuid` (`IMMUTABLE PARALLEL SAFE`)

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

## 3. Rollback Path (`down.sql`)

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.down.sql` (`L1-L55`)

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
13: 
14: CREATE OR REPLACE FUNCTION public.app_credential_workspaces()
15: RETURNS UUID[]
16: LANGUAGE sql
17: STABLE PARALLEL SAFE
18: AS $$
19:     SELECT CASE
20:         WHEN NULLIF(current_setting('app.credential_workspaces', true), '') IS NULL THEN NULL
21:         WHEN NULLIF(current_setting('app.credential_workspaces', true), '') = 'NONE' THEN ARRAY[]::uuid[]
22:         ELSE string_to_array(current_setting('app.credential_workspaces', true), ',')::uuid[]
23:     END;
24: $$;
25: 
26: CREATE OR REPLACE FUNCTION public.app_credential_projects()
27: RETURNS UUID[]
28: LANGUAGE sql
29: STABLE PARALLEL SAFE
30: AS $$
31:     SELECT CASE
32:         WHEN NULLIF(current_setting('app.credential_projects', true), '') IS NULL THEN NULL
33:         WHEN NULLIF(current_setting('app.credential_projects', true), '') = 'NONE' THEN ARRAY[]::uuid[]
34:         ELSE string_to_array(current_setting('app.credential_projects', true), ',')::uuid[]
35:     END;
36: $$;
37: 
38: CREATE OR REPLACE FUNCTION public.app_current_workspace_id()
39: RETURNS UUID
40: LANGUAGE sql
41: STABLE PARALLEL SAFE
42: AS $$
43:     SELECT CASE
44:         WHEN NULLIF(current_setting('app.workspace_id', true), '') IS NULL THEN NULL
45:         WHEN NULLIF(current_setting('app.credential_workspaces', true), '') = 'NONE' THEN NULL
46:         WHEN NULLIF(current_setting('app.credential_workspaces', true), '') IS NOT NULL
47:              AND NOT (
48:                  NULLIF(current_setting('app.workspace_id', true), '')::uuid
49:                  = ANY(string_to_array(current_setting('app.credential_workspaces', true), ',')::uuid[])
50:              )
51:              THEN NULL
52:         ELSE NULLIF(current_setting('app.workspace_id', true), '')::uuid
53:     END;
54: $$;
```

Source: `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.down.sql` (`L1610-L1632`)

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

## 4. `rls_prover.py` Changes

Source: `kanban/security/lemmas/rls_prover.py` (`L1815-L1832`)

```python
1815:     if "kanban_agent_runtime" in exec_roles and (fn.schema_name, fn.func_name) != (
1816:         "public",
1817:         "ai_provider_secret",
1818:     ):
1819:         violations.append(
1820:             f"{sig}: secret-unwrap role kanban_agent_runtime granted unexpected EXECUTE"
1821:         )
1822:         verdict = _worst_verdict(verdict, RlsVerdict.LEAK)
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

Source: `kanban/security/lemmas/rls_prover.py` (`L2426-L2468`)

```python
2426:     # 13. app_try_parse_uuid & app_current_token_scopes fail-closed + narrowed SA scope redaction
2427:     await bind_rls_context(
2428:         session,
2429:         RLSContext(
2430:             principal_id=ids["server_admin_b"],
2431:             workspace_id=ids["ws_b"],
2432:             token_scopes=("read",),
2433:             aal_level=2,
2434:         ),
2435:     )
2436:     uuid_none = await session.scalar(text("SELECT public.app_try_parse_uuid('NONE')"))
2437:     uuid_bad = await session.scalar(text("SELECT public.app_try_parse_uuid('not-a-uuid')"))
2438:     sa_read_role = bool(
2439:         await session.scalar(
2440:             text("SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
2441:         )
2442:     )
2443:     sa_read_salt = str(
2444:         await session.scalar(text("SELECT fake_env_decoy_salt FROM kb_auth.system_settings_get()"))
2445:     )
2446:     await session.execute(text("SELECT set_config('app.token_scopes', 'NONE', true)"))
2447:     norm_scopes = list(await session.scalar(text("SELECT public.app_current_token_scopes()")) or [])
2448:     p671_ok = (
2449:         uuid_none is None
2450:         and uuid_bad is None
2451:         and not sa_read_role
2452:         and sa_read_salt == ""
2453:         and norm_scopes == []
2454:     )
2455:     extra.append(
2456:         RlsEquivalenceProbeResult(
2457:             probe_name="p6_71_try_parse_uuid_scopes_and_sa_redaction",
2458:             passed=p671_ok,
2459:             sql_visible=not p671_ok,
2460:             python_has_view=False,
2461:             detail=(
2462:                 f"uuid_none={uuid_none} uuid_bad={uuid_bad} "
2463:                 f"sa_read_role={sa_read_role} sa_read_salt_len={len(sa_read_salt)} "
2464:                 f"norm_scopes={norm_scopes}"
2465:             ),
2466:         )
2467:     )
2468:     return extra
```

## 5. `database/session.py` Forbidden Inherited Roles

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
