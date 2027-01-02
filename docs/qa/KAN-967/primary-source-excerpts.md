# Primary Source Excerpts: KAN-967 (SEC-OAUTH-002)

Programmatically extracted verbatim from disk with 1-indexed line numbers.
Re-parsed back against disk after generation to guarantee `EXCERPT_MISMATCHES=0`.

## 1. Canonical v2 Consent CSRF HMAC (`kanban/oauth/server.py`) (L220-L367)

<!-- SOURCE: kanban/oauth/server.py -->
```python
 220: def _build_consent_csrf_message(  # noqa: PLR0913, PLR0917
 221:     session_id: uuid.UUID | str | None,
 222:     client_id: str,
 223:     redirect_uri: str,
 224:     code_challenge: str,
 225:     state: str,
 226:     surface: str,
 227:     exp: int,
 228:     *,
 229:     resource: str = "",
 230:     code_challenge_method: str = "",
 231:     requested_scopes: Sequence[str] = (),
 232: ) -> bytes:
 233:     """Build delimiter-unambiguous v2 canonical JSON payload for consent CSRF HMAC."""
 234:     canonical_scopes = sorted(set(requested_scopes))
 235:     payload = {
 236:         "v": 2,
 237:         "sid": str(session_id or ""),
 238:         "cid": client_id,
 239:         "ruri": redirect_uri,
 240:         "cc": code_challenge,
 241:         "ccm": code_challenge_method,
 242:         "st": state,
 243:         "surf": surface,
 244:         "res": resource,
 245:         "scopes": canonical_scopes,
 246:         "exp": exp,
 247:     }
 248:     encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
 249:     return f"v2|{encoded}".encode()
 250: 
 251: 
 252: def parse_consent_csrf_scopes(token: str) -> list[str] | None:
 253:     """Extract canonical requested_scopes embedded inside a v2 consent CSRF token."""
 254:     if not token:
 255:         return None
 256:     parts = token.split(".")
 257:     if len(parts) != 3:  # noqa: PLR2004
 258:         return None
 259:     b64_scopes = parts[1].strip()
 260:     if not b64_scopes:
 261:         return None
 262:     try:
 263:         padded = b64_scopes + ("=" * (-len(b64_scopes) % 4))
 264:         raw = base64.urlsafe_b64decode(padded.encode("ascii"))
 265:         parsed = json.loads(raw.decode("utf-8"))
 266:     except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
 267:         return None
 268:     if not isinstance(parsed, list) or not all(isinstance(s, str) for s in parsed):
 269:         return None
 270:     return sorted(set(parsed))
 271: 
 272: 
 273: def generate_consent_csrf_token(  # noqa: PLR0913, PLR0917
 274:     session_hmac_key: bytes,
 275:     session_id: uuid.UUID | str | None,
 276:     client_id: str,
 277:     redirect_uri: str,
 278:     code_challenge: str,
 279:     state: str,
 280:     surface: str,
 281:     ttl_seconds: int = OAUTH_CONSENT_CSRF_MAX_TTL,
 282:     now: float | None = None,
 283:     *,
 284:     resource: str = "",
 285:     code_challenge_method: str = "",
 286:     requested_scopes: Sequence[str] = (),
 287: ) -> str:
 288:     """Generate short-TTL v2 HMAC-SHA256 token binding caller session and OAuth parameters."""
 289:     current_time = int(time.time() if now is None else now)
 290:     effective_ttl = min(max(ttl_seconds, 1), OAUTH_CONSENT_CSRF_MAX_TTL)
 291:     exp = current_time + effective_ttl
 292:     canonical_scopes = sorted(set(requested_scopes))
 293:     scopes_json = json.dumps(canonical_scopes, separators=(",", ":"), ensure_ascii=True).encode(
 294:         "utf-8"
 295:     )
 296:     b64_scopes = base64.urlsafe_b64encode(scopes_json).decode("ascii").rstrip("=")
 297: 
 298:     subkey = derive_subkey(session_hmac_key, OAUTH_CONSENT_CSRF_PURPOSE)
 299:     msg = _build_consent_csrf_message(
 300:         session_id=session_id,
 301:         client_id=client_id,
 302:         redirect_uri=redirect_uri,
 303:         code_challenge=code_challenge,
 304:         state=state,
 305:         surface=surface,
 306:         exp=exp,
 307:         resource=resource,
 308:         code_challenge_method=code_challenge_method,
 309:         requested_scopes=canonical_scopes,
 310:     )
 311:     raw_sig = hmac.new(subkey, msg, "sha256").digest()
 312:     sig = base64.urlsafe_b64encode(raw_sig).decode("ascii").rstrip("=")
 313:     return f"{exp}.{b64_scopes}.{sig}"
 314: 
 315: 
 316: def verify_consent_csrf_token(  # noqa: PLR0913, PLR0917
 317:     token: str,
 318:     session_hmac_key: bytes,
 319:     session_id: uuid.UUID | str | None,
 320:     client_id: str,
 321:     redirect_uri: str,
 322:     code_challenge: str,
 323:     state: str,
 324:     surface: str,
 325:     now: float | None = None,
 326:     *,
 327:     resource: str = "",
 328:     code_challenge_method: str = "",
 329:     requested_scopes: Sequence[str] | None = None,
 330: ) -> bool:
 331:     """Cryptographically verify authenticity and expiration of v2 OAuth consent CSRF token."""
 332:     parts = token.split(".") if token else []
 333:     if len(parts) != 3:  # noqa: PLR2004
 334:         return False
 335:     try:
 336:         exp = int(parts[0])
 337:     except ValueError:
 338:         return False
 339: 
 340:     current_time = int(time.time() if now is None else now)
 341:     token_scopes = parse_consent_csrf_scopes(token)
 342:     if current_time > exp or token_scopes is None:
 343:         return False
 344: 
 345:     if requested_scopes is not None:
 346:         effective_scopes = sorted(set(requested_scopes))
 347:         if effective_scopes != token_scopes:
 348:             return False
 349:     else:
 350:         effective_scopes = token_scopes
 351: 
 352:     subkey = derive_subkey(session_hmac_key, OAUTH_CONSENT_CSRF_PURPOSE)
 353:     msg = _build_consent_csrf_message(
 354:         session_id=session_id,
 355:         client_id=client_id,
 356:         redirect_uri=redirect_uri,
 357:         code_challenge=code_challenge,
 358:         state=state,
 359:         surface=surface,
 360:         exp=exp,
 361:         resource=resource,
 362:         code_challenge_method=code_challenge_method,
 363:         requested_scopes=effective_scopes,
 364:     )
 365:     raw_sig = hmac.new(subkey, msg, "sha256").digest()
 366:     expected_sig = base64.urlsafe_b64encode(raw_sig).decode("ascii").rstrip("=")
 367:     return hmac.compare_digest(expected_sig, parts[2].strip().rstrip("="))
```

## 2. Fresh AAL2 Gate (`kanban/oauth/device.py`) (L870-L912)

<!-- SOURCE: kanban/oauth/device.py -->
```python
 870:     *,
 871:     is_pg: bool,
 872:     is_aal2: bool,
 873:     session_id: uuid.UUID | None,
 874:     aal2_verified_at: datetime | None,
 875: ) -> None:
 876:     """Verify AAL2 level and freshness via kb_auth.session_touch_aal2."""
 877:     if not is_aal2:
 878:         raise ProblemException(
 879:             code="AAL2_REQUIRED",
 880:             status=403,
 881:             title="AAL2 Step-Up Required",
 882:             detail="Device approval for privileged access requires AAL2 Passkey or TOTP.",
 883:         )
 884: 
 885:     if is_pg and session_id is not None:
 886:         touch_res = await session.execute(
 887:             text("SELECT aal2_active FROM kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)"),
 888:             {"sid": session_id, "idle": ADMIN_AAL2_MAX_AGE_SECONDS},
 889:         )
 890:         row = touch_res.mappings().first()
 891:         if not (bool(row["aal2_active"]) if row else False):
 892:             raise ProblemException(
 893:                 code="AAL2_STALE",
 894:                 status=403,
 895:                 title="AAL2 Session Expired",
 896:                 detail="Your AAL2 session has expired; please re-verify MFA to continue.",
 897:             )
 898:     elif aal2_verified_at is not None:
 899:         verified_at = aal2_verified_at
 900:         if verified_at.tzinfo is None:
 901:             verified_at = verified_at.replace(tzinfo=UTC)
 902:         if (datetime.now(UTC) - verified_at).total_seconds() > ADMIN_AAL2_MAX_AGE_SECONDS:
 903:             raise ProblemException(
 904:                 code="AAL2_STALE",
 905:                 status=403,
 906:                 title="AAL2 Session Expired",
 907:                 detail="Your AAL2 session has expired; please re-verify MFA to continue.",
 908:             )
 909: 
 910: 
 911: async def _caller_has_any_role(
 912:     session: AsyncSession,
```

## 3. Strict Scope Intersection & Empty Rejection (`kanban/oauth/device.py`) (L926-L968)

<!-- SOURCE: kanban/oauth/device.py -->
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

## 4. Project Workspace Ownership (`kanban/oauth/device.py`) (L971-L995)

<!-- SOURCE: kanban/oauth/device.py -->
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

## 5. Admin & Destructive Role Dominance (`kanban/oauth/device.py`) (L998-L1047)

<!-- SOURCE: kanban/oauth/device.py -->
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

## 6. Empty allowed_projects Rejection & Tier Opt-In (`kanban/oauth/device.py`) (L1050-L1260)

<!-- SOURCE: kanban/oauth/device.py -->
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
1257:                 detail=(
1258:                     "Workspace-tier all-project device grants require WORKSPACE_MEMBER, "
1259:                     "WORKSPACE_ADMIN, or SERVER_ADMIN."
1260:                 ),
```

## 7. Atomic Pending Lock, AAL2 & Conditional Update (`kanban/oauth/device.py`) (L1315-L1515)

<!-- SOURCE: kanban/oauth/device.py -->
```python
1315:     if is_pg:
1316:         # Serialize concurrent activation attempts across pending codes (including NULL workspace).
1317:         await session.execute(
1318:             text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
1319:             {"lock_key": f"oauth_device_code:{code_record.id}"},
1320:         )
1321:         refetched = await _fetch_device_code_for_activation(
1322:             session, is_pg=True, norm_code=norm_code
1323:         )
1324:         if refetched is None:
1325:             raise ProblemException(
1326:                 code="NOT_FOUND",
1327:                 status=404,
1328:                 title="Device Code Not Found",
1329:                 detail="No device authorization request found for this code.",
1330:             )
1331:         code_record, client_record = refetched
1332: 
1333:     if (
1334:         code_record.workspace_id is not None
1335:         and not _is_mock_attr(code_record.workspace_id)
1336:         and code_record.workspace_id != workspace_id
1337:     ):
1338:         raise ProblemException(
1339:             code="FORBIDDEN",
1340:             status=403,
1341:             title="Workspace Mismatch",
1342:             detail="Device code does not belong to the active workspace.",
1343:         )
1344: 
1345:     if code_record.expires_at <= now or code_record.status == "expired":
1346:         if code_record.status != "expired":
1347:             code_record.status = "expired"
1348:             if is_pg:
1349:                 await _update_device_state_rpc(session, device_id=code_record.id, status="expired")
1350:             await session.commit()
1351:         msg = "This device code has expired. Please initiate a new login from the CLI."
1352:         raise ProblemException(
1353:             code="EXPIRED_CODE",
1354:             status=410,
1355:             title="Device Code Expired",
1356:             detail=msg,
1357:         )
1358: 
1359:     if code_record.status != "pending":
1360:         msg = f"This device code has already been {code_record.status}."
1361:         raise ProblemException(
1362:             code="ALREADY_PROCESSED",
1363:             status=409,
1364:             title="Device Code Already Processed",
1365:             detail=msg,
1366:         )
1367: 
1368:     if is_pg:
1369:         await session.execute(
1370:             text(
1371:                 "SELECT set_config('app.workspace_id', :ws, true), "
1372:                 "set_config('app.principal_id', :pid, true)"
1373:             ),
1374:             {"ws": str(workspace_id), "pid": str(principal_id)},
1375:         )
1376:         if code_record.workspace_id == workspace_id:
1377:             locked_status = (
1378:                 await session.execute(
1379:                     text(
1380:                         "SELECT status FROM oauth_device_codes "
1381:                         "WHERE id = :id AND status = 'pending' FOR UPDATE"
1382:                     ),
1383:                     {"id": code_record.id},
1384:                 )
1385:             ).scalar_one_or_none()
1386:             if locked_status != "pending":
1387:                 raise ProblemException(
1388:                     code="ALREADY_PROCESSED",
1389:                     status=409,
1390:                     title="Device Code Already Processed",
1391:                     detail="This device code has already been processed.",
1392:                 )
1393: 
1394:     # Do NOT reset the IP rate-limit bucket on valid code lookup/submission.
1395: 
1396:     if not approved:
1397:         code_record.status = "denied"
1398:         if is_pg:
1399:             updated = await _update_device_state_rpc(
1400:                 session, device_id=code_record.id, status="denied"
1401:             )
1402:             if not updated:
1403:                 await session.rollback()
1404:                 raise ProblemException(
1405:                     code="ALREADY_PROCESSED",
1406:                     status=409,
1407:                     title="Device Code Already Processed",
1408:                     detail="This device code has already been processed.",
1409:                 )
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
1451:         client_id=client_record.id,
1452:         surface=code_record.surface,
1453:         scopes=final_scopes,
1454:         allowed_projects=final_projects,
1455:         scope_tier=grant_scope_tier,
1456:         resource=code_record.resource,
1457:     )
1458:     session.add(grant)
1459:     await session.flush()
1460: 
1461:     code_record.status = "approved"
1462:     code_record.approved_grant_id = grant.id
1463:     code_record.approved_by_user_id = principal_id
1464:     code_record.approved_scopes = final_scopes
1465:     if final_projects is not None:
1466:         code_record.allowed_projects = final_projects
1467: 
1468:     if is_pg:
1469:         if code_record.workspace_id == workspace_id:
1470:             upd_res = await session.execute(
1471:                 text(
1472:                     "UPDATE oauth_device_codes "
1473:                     "SET status = 'approved', approved_grant_id = :gid, "
1474:                     "approved_by_user_id = :pid, approved_scopes = :scopes, "
1475:                     "allowed_projects = :projects "
1476:                     "WHERE id = :id AND status = 'pending'"
1477:                 ),
1478:                 {
1479:                     "id": code_record.id,
1480:                     "gid": grant.id,
1481:                     "pid": principal_id,
1482:                     "scopes": final_scopes,
1483:                     "projects": final_projects,
1484:                 },
1485:             )
1486:             if not getattr(upd_res, "rowcount", 0):
1487:                 await session.rollback()
1488:                 raise ProblemException(
1489:                     code="ALREADY_PROCESSED",
1490:                     status=409,
1491:                     title="Device Code Already Processed",
1492:                     detail="This device code has already been processed.",
1493:                 )
1494:         else:
1495:             updated = await _update_device_state_rpc(
1496:                 session,
1497:                 device_id=code_record.id,
1498:                 status="approved",
1499:                 approved_grant_id=grant.id,
1500:                 approved_by_user_id=principal_id,
1501:                 approved_scopes=final_scopes,
1502:                 allowed_projects=final_projects,
1503:                 workspace_id=workspace_id,
1504:             )
1505:             if not updated:
1506:                 await session.rollback()
1507:                 raise ProblemException(
1508:                     code="ALREADY_PROCESSED",
1509:                     status=409,
1510:                     title="Device Code Already Processed",
1511:                     detail="This device code has already been processed.",
1512:                 )
1513: 
1514:     await session.commit()
1515:     return grant
```

## 8. oauth_authorize_decision Parity (`kanban/api/v1/oauth.py`) (L1310-L1460)

<!-- SOURCE: kanban/api/v1/oauth.py -->
```python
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
1457:         )
1458:         if not is_srv_admin:
1459:             eff_scope_tier = "workspace"
1460: 
```

## 9. activate_device Handler (`kanban/api/v1/oauth.py`) (L3220-L3330)

<!-- SOURCE: kanban/api/v1/oauth.py -->
```python
3220:             status=403,
3221:             title="Interactive Session Required",
3222:             detail=(
3223:                 "RFC 8628 device activation requires an interactive browser session "
3224:                 "(RFC 8628 Section 3.3 / 5.4)."
3225:             ),
3226:         )
3227:     if body.approved:
3228:         code_row = await lookup_device_code_for_activation(session, body.user_code)
3229:         has_destructive_scope = code_row is not None and (
3230:             (body.scopes is not None and "admin:destructive" in body.scopes)
3231:             or (body.scopes is None and "admin:destructive" in (code_row.requested_scopes or ()))
3232:         )
3233:         if (
3234:             code_row is not None
3235:             and code_row.status == "pending"
3236:             and code_row.expires_at > datetime.now(UTC)
3237:             and (
3238:                 code_row.surface == "admin"
3239:                 or "/mcp/admin" in (code_row.resource or "")
3240:                 or has_destructive_scope
3241:             )
3242:         ):
3243:             _t_surf, _t_ws, t_proj_key = parse_resource_target(code_row.resource or "")
3244:             eff_projs = (
3245:                 body.allowed_projects
3246:                 if body.allowed_projects is not None
3247:                 else code_row.allowed_projects
3248:             )
3249:             target_proj_id: uuid.UUID | None = None
3250:             missing_target_proj = False
3251:             if t_proj_key is not None:
3252:                 raw_proj_id = (
3253:                     await session.execute(
3254:                         text("SELECT resolve_project_id_by_key_or_id(:ws_id, :ident)"),
3255:                         {"ws_id": caller.workspace_id, "ident": t_proj_key},
3256:                     )
3257:                 ).scalar_one_or_none()
3258:                 if raw_proj_id is None:
3259:                     missing_target_proj = True
3260:                 else:
3261:                     target_proj_id = (
3262:                         raw_proj_id
3263:                         if isinstance(raw_proj_id, uuid.UUID)
3264:                         else uuid.UUID(str(raw_proj_id))
3265:                     )
3266:             per_project_admin_check = (
3267:                 not has_destructive_scope
3268:                 and target_proj_id is None
3269:                 and body.scope_tier_opt_in is None
3270:                 and bool(eff_projs)
3271:                 and _is_real_pg_session(session)
3272:             )
3273:             admin_err = await _check_admin_oauth_access(
3274:                 session,
3275:                 caller,
3276:                 project_id=None if has_destructive_scope else target_proj_id,
3277:                 check_role=not missing_target_proj and not per_project_admin_check,
3278:             )
3279:             if admin_err is not None:
3280:                 err_code, err_detail = admin_err
3281:                 raise ProblemException(
3282:                     code=err_code,
3283:                     status=403,
3284:                     title="Admin Authorization Denied",
3285:                     detail=err_detail,
3286:                 )
3287:             if missing_target_proj:
3288:                 raise ProblemException(
3289:                     code="FORBIDDEN",
3290:                     status=403,
3291:                     title="Admin Authorization Denied",
3292:                     detail="Target project in device authorization resource was not found.",
3293:                 )
3294:             if per_project_admin_check and eff_projs:
3295:                 for pid in eff_projs:
3296:                     proj_admin_err = await _check_admin_oauth_access(
3297:                         session,
3298:                         caller,
3299:                         project_id=pid,
3300:                         check_role=True,
3301:                     )
3302:                     if proj_admin_err is not None:
3303:                         raise ProblemException(
3304:                             code=proj_admin_err[0],
3305:                             status=403,
3306:                             title="Admin Authorization Denied",
3307:                             detail=(
3308:                                 "Admin device approval requires ADMIN dominance on every "
3309:                                 "requested project."
3310:                             ),
3311:                         )
3312:             if (
3313:                 target_proj_id is not None
3314:                 and eff_projs is not None
3315:                 and (len(eff_projs) != 1 or eff_projs[0] != target_proj_id)
3316:             ):
3317:                 raise ProblemException(
3318:                     code="FORBIDDEN",
3319:                     status=403,
3320:                     title="Admin Authorization Denied",
3321:                     detail=(
3322:                         "Allowed projects must match the project targeted by the "
3323:                         "admin device authorization resource."
3324:                     ),
3325:                 )
3326: 
3327:     is_aal2 = caller.aal_level == _REQUIRED_AAL_LEVEL
3328:     grant = await activate_device_code(
3329:         session,
3330:         raw_user_code=body.user_code,
```
