# KAN-982 Primary Source Excerpts (Verbatim Implementation Bodies)

Compact, line-numbered excerpts covering all 8 KAN-982 implementation target files (plus `docker-compose.test.yml`). Full test files: `database/tests/test_p1_14_rls_catalog.py` (58 lines) and `scripts/tests/test_workout_companions_security.py` (1162 lines).

## 1. `scripts/testdb_up.sh:129-158,210-218` (CSPRNG Password, Peer Usermap, 0700 Socket Mode)

```bash
129:   cat > "${cfg_dir}/pg_hba.conf" <<EOF
130: local   all   all                 peer map=kb_test_map
131: host    all   all   127.0.0.1/32  scram-sha-256
132: host    all   all   ::1/128       scram-sha-256
133: EOF
147:   (
148:     umask 077
149:     head -c 32 /dev/urandom | base64 | tr -d '\n' > "${cfg_dir}/pg_pw"
150:   )
151:   chmod 0600 "${cfg_dir}/pg_pw"
210: if [[ "${UID_NOW}" == "0" ]]; then
211:   PG_UID="999"
212:   PG_GID="0"
213:   SOCK_MODE="770"
214: else
215:   PG_UID="${UID_NOW}"
216:   PG_GID="${GID_NOW}"
217:   SOCK_MODE="700"
218: fi
```

## 2. `scripts/testdb_down.sh:8-22` (Ancestor-Symlink Walk Before Teardown)

```bash
8: validate_abs_no_symlinks() {
9:   local path="$1"
10:   [[ -n "${path}" ]] || return 1
11:   [[ "${path}" =~ ^/[a-zA-Z0-9._/-]+$ ]] || return 1
12:   [[ "${path}" != *"/../"* && "${path}" != */.. && "${path}" != *"/./"* && "${path}" != *"//"* ]] || return 1
13:   local trimmed="${path#/}"
14:   local prefix=""
15:   local seg
16:   local IFS='/'
17:   for seg in ${trimmed}; do
18:     prefix="${prefix}/${seg}"
19:     [[ ! -L "${prefix}" ]] || return 1
20:   done
21:   return 0
22: }
```

## 3. `docker-compose.test.yml:12-37` (Hardened Non-Root Compose Test DB)

```yaml
12:     user: "${KB_TEST_PG_UID:-999}:${KB_TEST_PG_GID:-999}"
13:     cap_drop: ["ALL"]
14:     security_opt: ["no-new-privileges:true"]
15:     mem_limit: "2g"
16:     pids_limit: 256
17:     cpus: "2.0"
25:         "-c", "listen_addresses=",
26:         "-c", "unix_socket_directories=/var/run/postgresql,/run/kb-pgsock",
27:         "-c", "unix_socket_permissions=${KB_TEST_PG_SOCK_MODE:-0700}",
35:       POSTGRES_PASSWORD_FILE: /run/kb-pg-cfg/pg_pw
36:       POSTGRES_HOST_AUTH_METHOD: scram-sha-256
37:       POSTGRES_INITDB_ARGS: "--auth-local=peer --auth-host=scram-sha-256"
```

## 4. `examples/sparkle/seed_rls_demo.sql:144-187` (Workspace Isolation & REVOKE PUBLIC)

```sql
144: DROP FUNCTION IF EXISTS public.lookup_principal_by_handle(text);
146: CREATE OR REPLACE FUNCTION public.lookup_principal_by_handle(p_workspace_id uuid, p_handle text)
155:     FROM public.users u
156:     JOIN public.principals p ON u.id = p.id
157:     WHERE p_workspace_id IS NOT NULL
158:       AND u.workspace_id = p_workspace_id
159:       AND p.workspace_id = p_workspace_id
166: ALTER FUNCTION public.lookup_principal_by_handle(uuid, text) OWNER TO kanban_migrator;
167: REVOKE ALL ON FUNCTION public.lookup_principal_by_handle(uuid, text) FROM PUBLIC;
168: GRANT EXECUTE ON FUNCTION public.lookup_principal_by_handle(uuid, text) TO kanban_app;
170: CREATE OR REPLACE FUNCTION public.lookup_project_by_identifier(p_workspace_id uuid, p_ident text)
179:     FROM public.projects
180:     WHERE p_workspace_id IS NOT NULL
181:       AND workspace_id = p_workspace_id
184: ALTER FUNCTION public.lookup_project_by_identifier(uuid, text) OWNER TO kanban_migrator;
185: REVOKE ALL ON FUNCTION public.lookup_project_by_identifier(uuid, text) FROM PUBLIC;
186: GRANT EXECUTE ON FUNCTION public.lookup_project_by_identifier(uuid, text) TO kanban_app;
```

## 5. `agent/cli_commands/validate_sparkle.py:412-425` (Workspace-Scoped RPC Caller)

```python
412:             ws_id_arg = getattr(args, "workspace_id", None) or os.environ.get(
413:                 "KANBAN_DEMO_WORKSPACE_ID"
414:             )
415:             if not ws_id_arg:
416:                 ws_id_arg = (await conn.execute(text("SELECT get_default_workspace_id()"))).scalar()
417:             user_row = (
418:                 await conn.execute(
419:                     text(
420:                         "SELECT id, workspace_id, display_name "
421:                         "FROM lookup_principal_by_handle(:ws_id, :h)"
422:                     ),
423:                     {"ws_id": ws_id_arg, "h": handle_clean},
424:                 )
425:             ).first()
```

## 6. `scripts/capture_kan413_screenshots.mjs:14-33` (Zero Argv Secrets)

```javascript
14: const rawArgs = process.argv.slice(2);
15: const FORBIDDEN_ARGV_PATTERN =
16:   /(^--?(?:[a-z0-9_-]*?(?:cookie|csrf|session|token|secret|password|auth)|c$)|\b(?:kb_session|kb_csrf|cookie|csrf|session|token|secret|password|authorization)\s*=|\bbearer\s+)/i;
18: function isSafeOutputDir(value) {
19:   return typeof value === 'string' && value.length > 0 && !value.startsWith('-') && !value.includes('=');
20: }
22: if (
23:   rawArgs.length !== 3 ||
24:   rawArgs.some((arg) => arg.startsWith('-') || FORBIDDEN_ARGV_PATTERN.test(arg)) ||
25:   !isSafeOutputDir(rawArgs[1]) ||
26:   !isSafeOutputDir(rawArgs[2])
27: ) {
28:   console.error(
29:     'Usage: node capture_kan413_screenshots.mjs <SERVER_URL> <OUT_DIR1> <OUT_DIR2>\n' +
30:       'Refusing secrets or flags in argv; pass KB_ADMIN_COOKIE/KB_ADMIN_CSRF env vars or JSON on stdin.'
31:   );
32:   process.exit(2);
33: }
```

## 7. `scripts/kan413_workout_runner.py:39-55,70-85,1012-1024` (CSPRNG Keys, 0700/0600, Finally Cleanup)

```python
39: os.environ.setdefault("KANBAN_MASTER_KEK", base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"))
40: os.environ.setdefault("KANBAN_AUTH_PEPPER", base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"))
41: os.environ.setdefault("KANBAN_SESSION_HMAC_KEY", base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"))
44: def create_private_temp_dir(prefix: str) -> Path:
46:     path = Path(tempfile.mkdtemp(prefix=prefix))
47:     os.chmod(path, 0o700)
48:     return path
51: def open_private_log_file(log_path: Path) -> io.TextIOWrapper:
53:     flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
54:     fd = os.open(str(log_path), flags, 0o600)
55:     return os.fdopen(fd, "w", encoding="utf-8")
70: def build_screenshot_command(server_url: str, out_dir_1: str, out_dir_2: str) -> list[str]:
76:     return ["node", "scripts/capture_kan413_screenshots.mjs", server_url, out_dir_1, out_dir_2]
83: def build_screenshot_stdin_payload(admin_cookie: str, admin_csrf: str) -> str:
85:     return json.dumps({"admin_cookie": admin_cookie, "admin_csrf": admin_csrf})
1012:     finally:
1013:         if client is not None:
1014:             client.close()
1015:         terminate_process(server_proc, timeout=5.0)
1016:         terminate_process(companion_proc, timeout=5.0)
1017:         if server_log is not None:
1018:             server_log.close()
1019:         for d in (state_dir, replay_state_dir, log_dir, owned_pg_socket_dir):
1020:             if d is not None:
1021:                 shutil.rmtree(d, ignore_errors=True)
1022:         if "engine" in db_ctx:
1023:             await db_ctx["engine"].dispose()
```

## 8. `scripts/oidc_jwks_companion.py:243-251,327-345` (Unauthenticated /mint-token Rejection & Body Bounds)

```python
243:     def verify_mint_auth(self, auth_header: str | None, token_header: str | None) -> bool:
245:         provided = ""
246:         if auth_header and auth_header.startswith("Bearer "):
247:             provided = auth_header[7:].strip()
248:         elif token_header:
249:             provided = token_header.strip()
250:         if not provided:
251:             return False
252:         return hmac.compare_digest(provided, self.mint_auth_token)
327:         if not state.verify_mint_auth(
328:             self.headers.get("Authorization"),
329:             self.headers.get("X-Mint-Token"),
330:         ):
331:             self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
332:             return
334:         raw_length = self.headers.get("Content-Length", "0")
335:         try:
336:             length = int(raw_length)
337:         except ValueError:
338:             self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_request"})
339:             return
340:         if length < 0:
341:             self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_request"})
342:             return
343:         if length > MAX_MINT_BODY_BYTES:
344:             self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "payload_too_large"})
345:             return
```

## 9. `scripts/slice1_live_companions.py:640-650,706-718,735-759,791-801` (PKCE S256, Replay Rejection, /set_verified Auth)

```python
640:             if not _is_valid_loopback_redirect_uri(redirect_uri, self.allowed_redirect_uris):
641:                 return JSONResponse({"error": "invalid_request", "error_description": "invalid redirect_uri"}, status_code=400)
645:             if not code_challenge or code_challenge_method != "S256":
646:                 return JSONResponse({"error": "invalid_request", "error_description": "PKCE S256 required"}, status_code=400)
714:             meta = self.issued_codes.pop(code, None)
715:             if meta is None:
716:                 return JSONResponse({"error": "invalid_grant", "error_description": "invalid authorization code"}, status_code=400)
739:             if meta.get("code_challenge_method") != "S256" or not expected_challenge or not code_verifier:
745:                 return JSONResponse({"error": "invalid_grant", "error_description": "PKCE verification failed"}, status_code=400)
754:             calc_challenge = hashlib.sha256(verifier_bytes).digest()
755:             calc_b64 = base64.urlsafe_b64encode(calc_challenge).rstrip(b"=").decode("ascii")
756:             if not hmac.compare_digest(calc_b64, expected_challenge):
757:                 return JSONResponse({"error": "invalid_grant", "error_description": "PKCE verification failed"}, status_code=400)
791:         @app.post("/set_verified")
798:             if not provided or not hmac.compare_digest(provided, self.admin_token):
799:                 return JSONResponse({"error": "unauthorized"}, status_code=401)
```
