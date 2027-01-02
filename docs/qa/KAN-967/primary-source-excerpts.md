# Primary Source Excerpts: KAN-967 (SEC-OAUTH-002)

Compact verbatim excerpts extracted programmatically from disk (1-indexed, `EXCERPT_MISMATCHES=0`).

## Source Index (Full Surrounding Context)

| Surface | File & Line Range | Key Enforcement |
| :--- | :--- | :--- |
| Device flow validation & activation | `kanban/oauth/device.py:968-1515` | `_validate_projects_belong_to_workspace`, `_enforce_admin_project_roles`, `_validate_device_projects_and_tier`, `activate_device_code` |
| `oauth_authorize_decision` parity | `kanban/api/v1/oauth.py:1310-1460` | `requested_scopes` intersection, `allowed_project_id` ownership (`L1415-L1428`), admin/destructive dominance (`L1430-L1447`), `server -> workspace` downgrade (`L1449-L1459`) |
| `activate_device` endpoint | `kanban/api/v1/oauth.py:3184-3342` | Same-origin CSRF check, `has_destructive_scope`, `per_project_admin_check`, per-project `ADMIN` verification |
| Canonical `v2|` CSRF token | `kanban/oauth/server.py:220-367` | `CRYP-03` domain separation, canonical JSON HMAC, base64url `requested_scopes` binding |

## 1. `_build_consent_csrf_message` (`kanban/oauth/server.py`) (L220-L249)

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
```

## 2. `verify_consent_csrf_token` (`kanban/oauth/server.py`) (L316-L367)

<!-- SOURCE: kanban/oauth/server.py -->
```python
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

## 3. `_enforce_fresh_aal2` (`kanban/oauth/device.py`) (L868-L908)

<!-- SOURCE: kanban/oauth/device.py -->
```python
 868: async def _enforce_fresh_aal2(
 869:     session: AsyncSession,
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
```

## 4. `_validate_and_narrow_device_scopes` (`kanban/oauth/device.py`) (L927-L966)

<!-- SOURCE: kanban/oauth/device.py -->
```python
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
```

## 5. Empty `allowed_projects` & Conflicting Tier Guard (`kanban/oauth/device.py`) (L1072-L1089)

<!-- SOURCE: kanban/oauth/device.py -->
```python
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
```

## 6. Atomic Advisory Lock & Cross-Workspace Guard (`kanban/oauth/device.py`) (L1316-L1342)

<!-- SOURCE: kanban/oauth/device.py -->
```python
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
```

## 7. Pending Row `FOR UPDATE` Lock (`kanban/oauth/device.py`) (L1376-L1391)

<!-- SOURCE: kanban/oauth/device.py -->
```python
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
```
