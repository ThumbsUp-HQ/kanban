# Primary Source Excerpts: KAN-967 (Parity Proof)

Verbatim line-numbered excerpts extracted directly from the repository at `fix/kan967-r2`
showing parity between `oauth_authorize_decision` (`kanban/api/v1/oauth.py`) and
`activate_device_code` (`kanban/oauth/device.py`) across:
1. Strict `requested_scopes` intersection (no empty fallback, no scope widening).
2. `allowed_project_id` / `allowed_projects` workspace ownership and resource-project binding.
3. Admin / destructive / workspace / server tier-dominance rules.

## Parity Matrix

| Invariant | `oauth_authorize_decision` (`kanban/api/v1/oauth.py`) | `activate_device_code` (`kanban/oauth/device.py`) |
| :--- | :--- | :--- |
| Strict `requested_scopes` intersection | L1331-L1347: intersects `selected_scopes` with `SURFACE_SCOPES[surface]` and `bound_requested_scopes`; rejects empty or out-of-bounds (`invalid_scope`). | L926-L968 (`_validate_and_narrow_device_scopes`), called at L1412-L1416: rejects `allowed_scopes=[]` (`422 INVALID_SCOPE`), rejects out-of-bounds or non-requested scopes (`422 INVALID_SCOPE`). |
| Project ownership & resource-bound check | L1373-L1424: blocks foreign/swapped `allowed_project_id` against `req_projects` (`project_out_of_bounds`), then verifies `SELECT id FROM projects WHERE workspace_id = :ws_id AND id = :pid` (`project_not_found`). | L971-L995 (`_validate_projects_belong_to_workspace`) & L1111-L1185: checks `code_projects` subset, `target_proj_id` exact match, and `SELECT id FROM projects WHERE workspace_id = :ws_id AND id = ANY(...)` (`403 FORBIDDEN`). |
| Admin & destructive tier dominance | L1426-L1443: checks `_check_admin_oauth_access(..., project_id=None if has_destructive_scope else target_proj_id, check_role=True)` requiring `WORKSPACE_ADMIN`/`SERVER_ADMIN` for `admin:destructive` and project/workspace admin for `/mcp/admin`. | L998-L1047 (`_enforce_admin_project_roles`) & L1199-L1256 (`_validate_device_projects_and_tier`): blocks `PROJECT_ADMIN` on `admin:destructive`, requires `ADMIN` dominance per project for `/mcp/admin`, requires `SERVER_ADMIN` for `server` tier, `WORKSPACE_ADMIN`/`SERVER_ADMIN` for workspace admin/destructive, and `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` for non-admin workspace tier. |
| Non-`SERVER_ADMIN` `server` tier guard | L1445-L1455: downgrades `eff_scope_tier` from `server` to `workspace` when caller lacks `SERVER_ADMIN`. | L1199-L1213: rejects `scope_tier_opt_in == 'server'` with `403 FORBIDDEN` when caller lacks `SERVER_ADMIN`. |
| Fresh AAL2 gate | L1310-L1320 & L1426-L1443: `_check_admin_oauth_access` enforces fresh AAL2 for `/mcp/admin` and `admin:destructive`. | L1419-L1432: `_enforce_fresh_aal2` verifies `kb_auth.session_touch_aal2` for `/mcp/admin` and `admin:destructive`. |

---

## 1. `oauth_authorize_decision` (`kanban/api/v1/oauth.py`, L1194-L1456)

```python
1194: async def oauth_authorize_decision(  # noqa: C901, PLR0911, PLR0912, PLR0915
1195:     request: Request,
1196:     caller: Caller,
1197:     session: Session,
1198: ) -> RedirectResponse:
1199:     """Process user consent decision, minting authorization code or returning access_denied."""
1200:     _check_no_token_in_query(request)
1201:     form = await _parse_request_payload(request)
1202:     client_id = str(form.get("client_id", ""))
1203:     redirect_uri = str(form.get("redirect_uri", ""))
1204:     resource = str(form.get("resource", ""))
1205:     code_challenge = str(form.get("code_challenge", ""))
1206:     code_challenge_method = str(form.get("code_challenge_method", ""))
1207:     state = str(form.get("state", ""))
1208:     action = str(form.get("action", ""))
1209:     csrf_token = str(form.get("csrf_token", ""))
1210:     scopes_val = form.get("scopes")
1211:     if isinstance(scopes_val, list):
1212:         selected_scopes = [str(s) for s in scopes_val]
1213:     elif isinstance(scopes_val, str) and scopes_val:
1214:         selected_scopes = [scopes_val]
1215:     else:
1216:         selected_scopes = []
1217:     has_requested_scopes_field = "requested_scopes" in form
1218:     req_scopes_val = form.get("requested_scopes")
1219:     if isinstance(req_scopes_val, list):
1220:         form_requested_scopes: list[str] | None = [
1221:             part for item in req_scopes_val for part in str(item).split()
1222:         ]
1223:     elif isinstance(req_scopes_val, str):
1224:         form_requested_scopes = req_scopes_val.split()
1225:     else:
1226:         form_requested_scopes = [] if has_requested_scopes_field else None
1227:     allowed_project_id = str(form.get("allowed_project_id", "__ALL__"))
1228: 
1229:     # 1. Same-origin Sec-Fetch-Site and Origin verification (403 CSRF_INVALID on mismatch)
1230:     if not verify_same_origin_request(request):
1231:         raise ProblemException(
1232:             code="CSRF_INVALID",
1233:             status=403,
1234:             title="CSRF Validation Failed",
1235:             detail="Cross-origin OAuth consent submission rejected.",
1236:         )
1237: 
1238:     # 2. Surface resolution
1239:     base_url = resolve_public_base_url(request)
1240:     surface = parse_surface_from_resource(resource, base_url)
1241: 
1242:     # 3. HMAC-SHA256 CSRF verification bound to caller session and OAuth parameters
1243:     key_material = getattr(request.app.state, "key_material", None)
1244:     session_service = getattr(request.app.state, "session_service", None)
1245:     session_hmac_key: bytes | None = (
1246:         key_material.session_hmac_key
1247:         if key_material is not None and getattr(key_material, "session_hmac_key", None)
1248:         else (
1249:             session_service.session_hmac_key
1250:             if session_service is not None and getattr(session_service, "session_hmac_key", None)
1251:             else None
1252:         )
1253:     )
1254:     if session_hmac_key is None:
1255:         try:
1256:             session_hmac_key = load_key_material().session_hmac_key
1257:         except (KeyMaterialError, OSError):
1258:             session_hmac_key = None
1259:     if not session_hmac_key:
1260:         msg = "Session HMAC key material is not configured."
1261:         raise RuntimeError(msg)
1262: 
1263:     if not verify_consent_csrf_token(
1264:         token=csrf_token,
1265:         session_hmac_key=session_hmac_key,
1266:         session_id=caller.session_id,
1267:         client_id=client_id,
1268:         redirect_uri=redirect_uri,
1269:         code_challenge=code_challenge,
1270:         state=state,
1271:         surface=surface,
1272:         resource=resource,
1273:         code_challenge_method=code_challenge_method,
1274:         requested_scopes=form_requested_scopes,
1275:     ):
1276:         raise ProblemException(
1277:             code="CSRF_INVALID",
1278:             status=403,
1279:             title="CSRF Validation Failed",
1280:             detail="OAuth consent CSRF token is invalid, expired, or tampered.",
1281:         )
1282: 
1283:     bound_requested_scopes = (
1284:         form_requested_scopes
1285:         if form_requested_scopes is not None
1286:         else (parse_consent_csrf_scopes(csrf_token) or [])
1287:     )
1288: 
1289:     # 4. Lookup client cross-workspace and validate redirect URI exact string match
1290:     client_record = await _lookup_oauth_client_by_client_id_rpc(session, client_id)
1291:     registered_redirect_uri = (
1292:         resolve_registered_redirect_uri(redirect_uri, client_record.redirect_uris)
1293:         if client_record is not None
1294:         else None
1295:     )
1296:     if client_record is None or registered_redirect_uri is None:
1297:         err = "invalid_request"
1298:         desc = "Invalid client or redirect URI"
1299:         raise OAuth2Error(err, desc, 400)
1300: 
1301:     # 5. Re-verify client approval status (client must be active)
1302:     if client_record.status != "active":
1303:         params = {
1304:             "error": "unauthorized_client",
1305:             "error_description": f"client_{client_record.status}",
1306:             "state": state,
1307:         }
1308:         return _redirect_with_params(registered_redirect_uri, params)
1309: 
1310:     # 6. Admin surface requires interactive session with fresh AAL2
1311:     if surface == "admin":
1312:         pre_err = await _check_admin_oauth_access(session, caller, check_role=False)
1313:         if pre_err is not None:
1314:             params = {
1315:                 "error": "access_denied",
1316:                 "error_description": _oauth_admin_error_description(pre_err[0]),
1317:                 "state": state,
1318:             }
1319:             return _redirect_with_params(registered_redirect_uri, params)
1320: 
1321:     # 7. Handle User Deny
1322:     if action.lower() != "approve":
1323:         params = {
1324:             "error": "access_denied",
1325:             "error_description": "User denied consent",
1326:             "state": state,
1327:         }
1328:         return _redirect_with_params(registered_redirect_uri, params)
1329: 
1330:     # 8. Scope validation and strict intersection with requested_scopes bounds
1331:     allowed_surface_scopes = set(SURFACE_SCOPES[surface])
1332:     requested_scope_set = set(bound_requested_scopes)
1333:     deduped_selected = list(dict.fromkeys(selected_scopes))
1334:     approved_scopes = [
1335:         s for s in deduped_selected if s in allowed_surface_scopes and s in requested_scope_set
1336:     ]
1337:     if (
1338:         not approved_scopes
1339:         or len(approved_scopes) != len(deduped_selected)
1340:         or not requested_scope_set
1341:     ):
1342:         params = {
1343:             "error": "invalid_scope",
1344:             "error_description": "Approved scopes must be a non-empty subset of requested scopes",
1345:             "state": state,
1346:         }
1347:         return _redirect_with_params(registered_redirect_uri, params)
1348: 
1349:     # 8. Target scope & workspace resolution (bind caller principal GUC first for SEC-DBRLS-003)
1350:     await session.execute(
1351:         text(
1352:             "SELECT set_config('app.principal_id', :p_id, true), "
1353:             "set_config('app.workspace_id', :w_id, true), "
1354:             "set_config('app.aal_level', :aal, true)"
1355:         ),
1356:         {
1357:             "p_id": str(caller.principal_id),
1358:             "w_id": str(caller.workspace_id),
1359:             "aal": str(caller.aal_level),
1360:         },
1361:     )
1362:     try:
1363:         surface, eff_ws_id, eff_p_id, req_projects, _scope_tier = await _resolve_target_scope(
1364:             session=session,
1365:             resource=resource,
1366:             base_url=base_url,
1367:             caller_principal_id=caller.principal_id,
1368:             caller_workspace_id=caller.workspace_id,
1369:         )
1370:     except OAuth2Error as exc:
1371:         params = {
1372:             "error": exc.error,
1373:             "error_description": exc.description,
1374:             "state": state,
1375:         }
1376:         return _redirect_with_params(registered_redirect_uri, params)
1377: 
1378:     # 9. Project narrowing (fail closed on malformed UUID or foreign project ownership)
1379:     parsed_form_project = (
1380:         _parse_uuid_param(allowed_project_id, param_name="allowed_project_id")
1381:         if allowed_project_id and allowed_project_id != "__ALL__"
1382:         else None
1383:     )
1384:     if req_projects:
1385:         if parsed_form_project is not None and parsed_form_project not in req_projects:
1386:             params = {
1387:                 "error": "access_denied",
1388:                 "error_description": "project_out_of_bounds",
1389:                 "state": state,
1390:             }
1391:             return _redirect_with_params(registered_redirect_uri, params)
1392:         allowed_projects = req_projects
1393:         eff_scope_tier = "project"
1394:     elif parsed_form_project is not None:
1395:         allowed_projects = [parsed_form_project]
1396:         eff_scope_tier = "project"
1397:     else:
1398:         allowed_projects = None
1399:         eff_scope_tier = _scope_tier
1400: 
1401:     # 10. Bind effective target workspace & principal RLS context on session
1402:     await session.execute(
1403:         text(
1404:             "SELECT set_config('app.principal_id', :p_id, true), "
1405:             "set_config('app.workspace_id', :w_id, true), "
1406:             "set_config('app.aal_level', :aal, true)"
1407:         ),
1408:         {
1409:             "p_id": str(eff_p_id),
1410:             "w_id": str(eff_ws_id),
1411:             "aal": str(caller.aal_level),
1412:         },
1413:     )
1414: 
1415:     if parsed_form_project is not None and _is_real_pg_session(session):
1416:         proj_owner_row = (
1417:             await session.execute(
1418:                 text("SELECT id FROM projects WHERE workspace_id = :ws_id AND id = :pid"),
1419:                 {"ws_id": eff_ws_id, "pid": parsed_form_project},
1420:             )
1421:         ).first()
1422:         if proj_owner_row is None:
1423:             params = {
1424:                 "error": "access_denied",
1425:                 "error_description": "project_not_found",
1426:                 "state": state,
1427:             }
1428:             return _redirect_with_params(registered_redirect_uri, params)
1429: 
1430:     has_destructive_scope = "admin:destructive" in approved_scopes
1431:     if surface == "admin" or has_destructive_scope:
1432:         target_proj_id = (
1433:             allowed_projects[0] if eff_scope_tier == "project" and allowed_projects else None
1434:         )
1435:         admin_err = await _check_admin_oauth_access(
1436:             session,
1437:             caller,
1438:             project_id=None if has_destructive_scope else target_proj_id,
1439:             check_role=True,
1440:         )
1441:         if admin_err is not None:
1442:             params = {
1443:                 "error": "access_denied",
1444:                 "error_description": _oauth_admin_error_description(admin_err[0]),
1445:                 "state": state,
1446:             }
1447:             return _redirect_with_params(registered_redirect_uri, params)
1448: 
1449:     if eff_scope_tier == "server" and _is_real_pg_session(session):
1450:         is_srv_admin = bool(
1451:             (
1452:                 await session.execute(
1453:                     text("SELECT app_principal_has_role(NULL, CAST(:roles AS text[]))"),
1454:                     {"roles": ["SERVER_ADMIN"]},
1455:                 )
1456:             ).scalar_one()
```

---

## 2. `activate_device_code` Scope Validation (`kanban/oauth/device.py`, L926-L968)

```python
 926: 
 927: def _validate_and_narrow_device_scopes(
 928:     *,
 929:     surface: str,
 930:     requested_scopes: list[str],
 931:     allowed_scopes: list[str] | None,
 932: ) -> list[str]:
 933:     """Validate and strictly intersect approved scopes with surface and requested bounds."""
 934:     valid_surface_scopes = set(SURFACE_SCOPES[surface])
 935:     requested_set = set(requested_scopes)
 936: 
 937:     if allowed_scopes is None:
 938:         final_scopes = list(dict.fromkeys(s for s in requested_scopes if s in valid_surface_scopes))
 939:         if not final_scopes:
 940:             raise ProblemException(
 941:                 code="INVALID_SCOPE",
 942:                 status=422,
 943:                 title="Invalid Scope",
 944:                 detail="Device authorization request contains no valid scopes.",
 945:             )
 946:         return final_scopes
 947: 
 948:     if len(allowed_scopes) == 0:
 949:         raise ProblemException(
 950:             code="INVALID_SCOPE",
 951:             status=422,
 952:             title="Invalid Scope",
 953:             detail="At least one valid scope must be selected when approving a device code.",
 954:         )
 955: 
 956:     deduped = list(dict.fromkeys(allowed_scopes))
 957:     out_of_bounds = [s for s in deduped if s not in valid_surface_scopes or s not in requested_set]
 958:     if out_of_bounds:
 959:         raise ProblemException(
 960:             code="INVALID_SCOPE",
 961:             status=422,
 962:             title="Invalid Scope",
 963:             detail="Approved scopes must be a non-empty subset of requested surface scopes.",
 964:         )
 965:     return deduped
 966: 
 967: 
 968: async def _validate_projects_belong_to_workspace(
```

---

## 3. Project Ownership Check (`kanban/oauth/device.py`, L971-L995)

```python
 971:     is_pg: bool,
 972:     workspace_id: uuid.UUID,
 973:     project_ids: list[uuid.UUID],
 974: ) -> None:
 975:     """Verify every approved project UUID belongs to the caller workspace."""
 976:     if not is_pg:
 977:         return
 978:     rows = (
 979:         await session.execute(
 980:             text(
 981:                 "SELECT id FROM projects "
 982:                 "WHERE workspace_id = :ws_id AND id = ANY(CAST(:pids AS uuid[]))"
 983:             ),
 984:             {"ws_id": workspace_id, "pids": project_ids},
 985:         )
 986:     ).all()
 987:     found_ids = {r[0] if isinstance(r[0], uuid.UUID) else uuid.UUID(str(r[0])) for r in rows}
 988:     if any(pid not in found_ids for pid in project_ids):
 989:         raise ProblemException(
 990:             code="FORBIDDEN",
 991:             status=403,
 992:             title="Invalid Project Scope",
 993:             detail="One or more requested projects do not belong to the active workspace.",
 994:         )
 995: 
```

---

## 4. Admin Role Dominance (`kanban/oauth/device.py`, L998-L1047)

```python
 998:     session: AsyncSession,
 999:     *,
1000:     is_pg: bool,
1001:     project_ids: list[uuid.UUID],
1002:     is_admin_target: bool,
1003:     final_scopes: list[str],
1004:     is_workspace_admin: bool | None = None,
1005: ) -> None:
1006:     """Enforce admin role dominance for project-tier admin or destructive device approvals."""
1007:     has_destructive = "admin:destructive" in final_scopes
1008:     if has_destructive:
1009:         has_ws_admin = (
1010:             is_workspace_admin
1011:             if is_workspace_admin is not None
1012:             else await _caller_has_any_role(
1013:                 session,
1014:                 is_pg=is_pg,
1015:                 roles=["SERVER_ADMIN", "WORKSPACE_ADMIN"],
1016:             )
1017:         )
1018:         if not has_ws_admin:
1019:             raise ProblemException(
1020:                 code="FORBIDDEN",
1021:                 status=403,
1022:                 title="Workspace Admin Required",
1023:                 detail=(
1024:                     "Approving admin:destructive requires WORKSPACE_ADMIN or SERVER_ADMIN "
1025:                     "(never PROJECT_ADMIN)."
1026:                 ),
1027:             )
1028:         return
1029: 
1030:     if is_admin_target and is_pg:
1031:         for pid in project_ids:
1032:             has_proj_admin = await _caller_has_any_role(
1033:                 session,
1034:                 is_pg=True,
1035:                 roles=["SERVER_ADMIN", "WORKSPACE_ADMIN", "PROJECT_ADMIN"],
1036:                 project_id=pid,
1037:             )
1038:             if not has_proj_admin:
1039:                 raise ProblemException(
1040:                     code="FORBIDDEN",
1041:                     status=403,
1042:                     title="Project Admin Required",
1043:                     detail=(
1044:                         "Approving /mcp/admin for a project requires ADMIN dominance on every "
1045:                         "requested project."
1046:                     ),
1047:                 )
```

---

## 5. Project Narrowing & Tier Dominance (`kanban/oauth/device.py`, L1050-L1256)

```python
1050: async def _validate_device_projects_and_tier(  # noqa: C901, PLR0912, PLR0913
1051:     session: AsyncSession,
1052:     *,
1053:     is_pg: bool,
1054:     workspace_id: uuid.UUID,
1055:     code_record: Any,  # noqa: ANN401
1056:     final_scopes: list[str],
1057:     allowed_projects: list[uuid.UUID] | None,
1058:     scope_tier_opt_in: str | None,
1059:     is_admin_target: bool,
1060:     is_workspace_admin: bool | None = None,
1061:     is_server_admin: bool | None = None,
1062: ) -> tuple[list[uuid.UUID] | None, str]:
1063:     """Enforce non-empty project narrowing or authorized explicit workspace/server tier opt-in."""
1064:     if scope_tier_opt_in is not None and scope_tier_opt_in not in _VALID_SCOPE_TIER_OPT_INS:
1065:         raise ProblemException(
1066:             code="INVALID_SCOPE_TIER",
1067:             status=422,
1068:             title="Invalid Scope Tier",
1069:             detail="scope_tier_opt_in must be either 'workspace' or 'server'.",
1070:         )
1071: 
1072:     if allowed_projects is not None and len(allowed_projects) == 0:
1073:         raise ProblemException(
1074:             code="INVALID_PROJECT_SCOPE",
1075:             status=422,
1076:             title="Project Selection Required",
1077:             detail=(
1078:                 "allowed_projects cannot be empty; select at least one project or explicitly "
1079:                 "provide scope_tier_opt_in."
1080:             ),
1081:         )
1082: 
1083:     if allowed_projects is not None and scope_tier_opt_in is not None:
1084:         raise ProblemException(
1085:             code="INVALID_SCOPE_TIER",
1086:             status=422,
1087:             title="Conflicting Scope Selection",
1088:             detail="Cannot combine allowed_projects with workspace or server scope_tier_opt_in.",
1089:         )
1090: 
1091:     _t_surface, _t_ws_slug, t_proj_key = parse_resource_target(code_record.resource or "")
1092:     target_proj_id: uuid.UUID | None = None
1093:     if t_proj_key is not None and is_pg:
1094:         raw_proj_id = (
1095:             await session.execute(
1096:                 text("SELECT resolve_project_id_by_key_or_id(:ws_id, :ident)"),
1097:                 {"ws_id": workspace_id, "ident": t_proj_key},
1098:             )
1099:         ).scalar_one_or_none()
1100:         if raw_proj_id is None:
1101:             raise ProblemException(
1102:                 code="FORBIDDEN",
1103:                 status=403,
1104:                 title="Invalid Project Scope",
1105:                 detail="Target project in device authorization resource was not found.",
1106:             )
1107:         target_proj_id = (
1108:             raw_proj_id if isinstance(raw_proj_id, uuid.UUID) else uuid.UUID(str(raw_proj_id))
1109:         )
1110: 
1111:     code_projects: list[uuid.UUID] | None = (
1112:         list(dict.fromkeys(code_record.allowed_projects)) if code_record.allowed_projects else None
1113:     )
1114: 
1115:     if allowed_projects is not None:
1116:         deduped_projects = list(dict.fromkeys(allowed_projects))
1117:         if code_projects is not None and any(p not in code_projects for p in deduped_projects):
1118:             raise ProblemException(
1119:                 code="FORBIDDEN",
1120:                 status=403,
1121:                 title="Project Out of Bounds",
1122:                 detail="Approved projects must be a subset of the device request project bounds.",
1123:             )
1124:         if target_proj_id is not None and deduped_projects != [target_proj_id]:
1125:             raise ProblemException(
1126:                 code="FORBIDDEN",
1127:                 status=403,
1128:                 title="Project Out of Bounds",
1129:                 detail=(
1130:                     "Allowed projects must match the project targeted by the device authorization "
1131:                     "resource."
1132:                 ),
1133:             )
1134:         await _validate_projects_belong_to_workspace(
1135:             session,
1136:             is_pg=is_pg,
1137:             workspace_id=workspace_id,
1138:             project_ids=deduped_projects,
1139:         )
1140:         await _enforce_admin_project_roles(
1141:             session,
1142:             is_pg=is_pg,
1143:             project_ids=deduped_projects,
1144:             is_admin_target=is_admin_target,
1145:             final_scopes=final_scopes,
1146:             is_workspace_admin=is_workspace_admin,
1147:         )
1148:         return deduped_projects, "project"
1149: 
1150:     if code_projects is not None:
1151:         if scope_tier_opt_in is not None:
1152:             raise ProblemException(
1153:                 code="INVALID_SCOPE_TIER",
1154:                 status=422,
1155:                 title="Conflicting Scope Selection",
1156:                 detail="Project-bound device codes cannot be widened via scope_tier_opt_in.",
1157:             )
1158:         if target_proj_id is not None and code_projects != [target_proj_id]:
1159:             raise ProblemException(
1160:                 code="FORBIDDEN",
1161:                 status=403,
1162:                 title="Project Out of Bounds",
1163:                 detail="Device code project bounds do not match the requested resource project.",
1164:             )
1165:         await _validate_projects_belong_to_workspace(
1166:             session,
1167:             is_pg=is_pg,
1168:             workspace_id=workspace_id,
1169:             project_ids=code_projects,
1170:         )
1171:         await _enforce_admin_project_roles(
1172:             session,
1173:             is_pg=is_pg,
1174:             project_ids=code_projects,
1175:             is_admin_target=is_admin_target,
1176:             final_scopes=final_scopes,
1177:             is_workspace_admin=is_workspace_admin,
1178:         )
1179:         return code_projects, "project"
1180: 
1181:     if target_proj_id is not None:
1182:         if scope_tier_opt_in is not None:
1183:             raise ProblemException(
1184:                 code="INVALID_SCOPE_TIER",
1185:                 status=422,
1186:                 title="Conflicting Scope Selection",
1187:                 detail="Project-targeted device codes cannot be widened via scope_tier_opt_in.",
1188:             )
1189:         await _enforce_admin_project_roles(
1190:             session,
1191:             is_pg=is_pg,
1192:             project_ids=[target_proj_id],
1193:             is_admin_target=is_admin_target,
1194:             final_scopes=final_scopes,
1195:             is_workspace_admin=is_workspace_admin,
1196:         )
1197:         return [target_proj_id], "project"
1198: 
1199:     if scope_tier_opt_in is None:
1200:         raise ProblemException(
1201:             code="SCOPE_TIER_OPT_IN_REQUIRED",
1202:             status=422,
1203:             title="Scope Tier Opt-In Required",
1204:             detail=(
1205:                 "Select at least one project or explicitly opt into workspace or server tier "
1206:                 "via scope_tier_opt_in."
1207:             ),
1208:         )
1209: 
1210:     if scope_tier_opt_in == "server":
1211:         has_server_admin = (
1212:             is_server_admin
1213:             if is_server_admin is not None
1214:             else await _caller_has_any_role(session, is_pg=is_pg, roles=["SERVER_ADMIN"])
1215:         )
1216:         if not has_server_admin:
1217:             raise ProblemException(
1218:                 code="FORBIDDEN",
1219:                 status=403,
1220:                 title="Server Admin Required",
1221:                 detail="Approving server-tier all-project device grants requires SERVER_ADMIN.",
1222:             )
1223:         return None, "server"
1224: 
1225:     has_destructive = "admin:destructive" in final_scopes
1226:     if is_admin_target or has_destructive:
1227:         has_ws_admin = (
1228:             is_workspace_admin
1229:             if is_workspace_admin is not None
1230:             else await _caller_has_any_role(
1231:                 session,
1232:                 is_pg=is_pg,
1233:                 roles=["SERVER_ADMIN", "WORKSPACE_ADMIN"],
1234:             )
1235:         )
1236:         if not has_ws_admin:
1237:             raise ProblemException(
1238:                 code="FORBIDDEN",
1239:                 status=403,
1240:                 title="Workspace Admin Required",
1241:                 detail=(
1242:                     "Workspace-tier /mcp/admin and admin:destructive grants require "
1243:                     "WORKSPACE_ADMIN or SERVER_ADMIN."
1244:                 ),
1245:             )
1246:     elif is_pg:
1247:         has_ws_member = await _caller_has_any_role(
1248:             session,
1249:             is_pg=True,
1250:             roles=["SERVER_ADMIN", "WORKSPACE_ADMIN", "WORKSPACE_MEMBER"],
1251:         )
1252:         if not has_ws_member:
1253:             raise ProblemException(
1254:                 code="FORBIDDEN",
1255:                 status=403,
1256:                 title="Workspace Member Required",
```

---

## 6. `activate_device_code` Invocation (`kanban/oauth/device.py`, L1410-L1450)

```python
1410:         await session.commit()
1411:         return None
1412: 
1413:     # Validate and strictly intersect approved scopes with requested surface bounds.
1414:     final_scopes = _validate_and_narrow_device_scopes(
1415:         surface=code_record.surface,
1416:         requested_scopes=list(code_record.requested_scopes),
1417:         allowed_scopes=allowed_scopes,
1418:     )
1419: 
1420:     # Enforce fresh AAL2 Gate if resource targets /mcp/admin or admin:destructive scope.
1421:     is_admin_target = (
1422:         code_record.surface == "admin"
1423:         or "/mcp/admin" in (code_record.resource or "")
1424:         or "admin:destructive" in final_scopes
1425:     )
1426:     if is_admin_target:
1427:         await _enforce_fresh_aal2(
1428:             session,
1429:             is_pg=is_pg,
1430:             is_aal2=is_aal2,
1431:             session_id=session_id,
1432:             aal2_verified_at=aal2_verified_at,
1433:         )
1434: 
1435:     final_projects, grant_scope_tier = await _validate_device_projects_and_tier(
1436:         session,
1437:         is_pg=is_pg,
1438:         workspace_id=workspace_id,
1439:         code_record=code_record,
1440:         final_scopes=final_scopes,
1441:         allowed_projects=allowed_projects,
1442:         scope_tier_opt_in=scope_tier_opt_in,
1443:         is_admin_target=is_admin_target,
1444:         is_workspace_admin=is_workspace_admin,
1445:         is_server_admin=is_server_admin,
1446:     )
1447: 
1448:     grant = OAuthGrant(
1449:         workspace_id=workspace_id,
1450:         principal_id=principal_id,
```
