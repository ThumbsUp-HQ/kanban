# KAN-973 Primary Source Excerpts (Generated from Disk)

## release.yml CI_WORKFLOW_ID (`.forgejo/workflows/release.yml:L17-L22` of 771)
```text
17: env:
18:   GITHUB_EVENT_NAME: ${{ github.event_name }}
19:   CI_RUNNER_SANDBOX_MODE: trusted-push
20:   CI_WORKFLOW_ID: release.yml
21:   GITHUB_RUN_ID: ${{ github.run_id }}
22:   GITHUB_RUN_ATTEMPT: ${{ github.run_attempt }}
```

## run_and_log.sh symlink & non-regular refusal (`scripts/ci/run_and_log.sh:L86-L100` of 190)
```text
86: 
87: if [[ -L "$log_file" ]] || [[ -L "$exit_file" ]]; then
88:   echo "run_and_log.sh: refusing symlink target for log or exit file" >&2
89:   exit 64
90: fi
91: if { [[ -e "$log_file" ]] && [[ ! -f "$log_file" ]]; } || { [[ -e "$exit_file" ]] && [[ ! -f "$exit_file" ]]; }; then
92:   echo "run_and_log.sh: refusing non-regular target for log or exit file" >&2
93:   exit 64
94: fi
95: 
96: mkdir -p -- "$log_dir"
97: if [[ -L "$log_dir" ]] || [[ ! -d "$log_dir" ]]; then
98:   echo "run_and_log.sh: log directory is invalid or symlinked: $log_dir" >&2
99:   exit 64
100: fi
```

## run_and_log.sh atomic O_NOFOLLOW 0600 log open (`scripts/ci/run_and_log.sh:L104-L134` of 190)
```text
104: "$@" 2>&1 | (
105:   umask 077
106:   exec python3 -c '
107: import errno, os, stat, sys
108: 
109: log_dir, file_name = sys.argv[1], sys.argv[2]
110: dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
111: file_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
112: try:
113:     dfd = os.open(log_dir, dir_flags)
114: except OSError as exc:
115:     sys.stderr.write(f"run_and_log.sh: refusing log dir ({exc})\n")
116:     sys.exit(64)
117: try:
118:     try:
119:         lfd = os.open(file_name, file_flags, 0o600, dir_fd=dfd)
120:     except OSError as exc:
121:         if exc.errno == errno.ELOOP:
122:             sys.stderr.write(f"run_and_log.sh: refusing symlink {file_name}\n")
123:         else:
124:             sys.stderr.write(f"run_and_log.sh: failed to open {file_name} ({exc})\n")
125:         sys.exit(64)
126:     try:
127:         if not stat.S_ISREG(os.fstat(lfd).st_mode):
128:             sys.stderr.write(f"run_and_log.sh: refusing non-regular file {file_name}\n")
129:             sys.exit(64)
130:         os.fchmod(lfd, 0o600)
131:         while True:
132:             chunk = os.read(0, 65536)
133:             if not chunk:
134:                 break
```

## upload_dash_log.sh cleanup trap (`scripts/ci/upload_dash_log.sh:L30-L59` of 556)
```text
30: _DASH_BODY_FILE=""
31: _DASH_GET_FILE=""
32: _DASH_CURL_CFG=""
33: _DASH_TMP_FIFO=""
34: _DASH_LOCK_FD_OPEN=0
35: _DASH_MAX_EXISTING_BYTES=16777216
36: 
37: _cleanup_dash_temp() {
38:   if [[ "${_DASH_LOCK_FD_OPEN}" -eq 1 ]]; then
39:     exec 8>&- 2>/dev/null || true
40:     _DASH_LOCK_FD_OPEN=0
41:   fi
42:   if [[ -n "${_DASH_BODY_FILE}" ]]; then
43:     rm -f -- "${_DASH_BODY_FILE}"
44:     _DASH_BODY_FILE=""
45:   fi
46:   if [[ -n "${_DASH_GET_FILE}" ]]; then
47:     rm -f -- "${_DASH_GET_FILE}"
48:     _DASH_GET_FILE=""
49:   fi
50:   if [[ -n "${_DASH_CURL_CFG}" ]]; then
51:     rm -f -- "${_DASH_CURL_CFG}"
52:     _DASH_CURL_CFG=""
53:   fi
54:   if [[ -n "${_DASH_TMP_FIFO}" ]]; then
55:     rm -rf -- "${_DASH_TMP_FIFO}"
56:     _DASH_TMP_FIFO=""
57:   fi
58: }
59: 
```

## upload_dash_log.sh strict .exit validation (`scripts/ci/upload_dash_log.sh:L232-L246` of 556)
```text
232:     efd = _open_regular_nofollow(exit_path)
233: except OSError:
234:     efd = None
235: if efd is not None:
236:     try:
237:         raw_exit = os.read(efd, 16)
238:     except OSError:
239:         raw_exit = b""
240:     finally:
241:         os.close(efd)
242:     try:
243:         candidate = raw_exit.decode("ascii").strip(" \t\r\n")
244:     except UnicodeDecodeError:
245:         candidate = ""
246:     if re.fullmatch(r"(?:[0-9]{1,3}|\?)", candidate):
```

## upload_dash_log.sh secret_vars & kb_* redaction (`scripts/ci/upload_dash_log.sh:L253-L269` of 556)
```text
253: pem_re = re.compile(
254:     pem_begin + r"[A-Z0-9 ]*" + pem_suffix + r"[\s\S]*?" + pem_end + r"[A-Z0-9 ]*" + pem_suffix
255: )
256: text = pem_re.sub("[REDACTED]", text)
257: # DOCKERHUB_USERNAME is intentionally excluded so public repo slugs are not mangled.
258: secret_vars = (
259:     "COSIGN_PRIVATE_KEY",
260:     "COSIGN_PASSWORD",
261:     "DOCKERHUB_README_TOKEN",
262:     "DOCKERHUB_TOKEN",
263:     "SONAR_TOKEN",
264:     "GITHUB_RELEASE_TOKEN",
265:     "GITHUB_TOKEN",
266:     "DASH_TOKEN",
267:     "MASTER_KEK",
268:     "KB_AUTH_PEPPER",
269:     "KB_OPS_TOKEN",
```

## upload_dash_log.sh token regex redaction (`scripts/ci/upload_dash_log.sh:L316-L330` of 556)
```text
316: for secret in sorted(secrets, key=len, reverse=True):
317:     text = text.replace(secret, "[REDACTED]")
318: text = re.sub(r"(?i)((?:authorization:\s*)?bearer(?:\s+|%20))[^\s\"\x27]+", r"\1[REDACTED]", text)
319: text = re.sub(r"(?i)(authorization:\s*basic(?:\s+|%20))[A-Za-z0-9+/=_-]+", r"\1[REDACTED]", text)
320: text = re.sub(
321:     r"\b(?:ghp|gho|ghu|ghs|ghr|glpat|xoxb|xoxp|AKIA)[A-Za-z0-9_=-]{8,}\b"
322:     r"|\bgithub_pat_[A-Za-z0-9_]{8,}\b"
323:     r"|\bdckr_pat_[A-Za-z0-9_-]{8,}\b"
324:     r"|\bsqu_[A-Za-z0-9_-]{8,}\b"
325:     r"|\bkb_(?:pat|eat|agt|runner|adm|doc|setup|del|rnr_enroll)_[A-Za-z0-9_-]{8,}\b",
326:     "[REDACTED]",
327:     text,
328: )
329: sys.stdout.write(f"=== {log_path} (exit {exit_code}) ===\n")
330: sys.stdout.write(text)
```

## upload_dash_log.sh fail-closed GET & curl cfg (`scripts/ci/upload_dash_log.sh:L340-L368` of 556)
```text
340:   _DASH_GET_FILE="$(umask 077 && mktemp)"
341:   _DASH_CURL_CFG="$(umask 077 && mktemp)"
342:   chmod 0600 -- "${_DASH_BODY_FILE}" "${_DASH_GET_FILE}" "${_DASH_CURL_CFG}"
343:   local escaped_token="${DASH_TOKEN//\\/\\\\}"
344:   escaped_token="${escaped_token//\"/\\\"}"
345:   printf 'header = "Authorization: Bearer %s"\n' "$escaped_token" > "${_DASH_CURL_CFG}"
346: 
347:   local http_code="" curl_rc=0
348:   http_code="$(curl -sS --max-time 20 --max-redirs 0 \
349:     --max-filesize "${_DASH_MAX_EXISTING_BYTES}" \
350:     -K "${_DASH_CURL_CFG}" \
351:     -o "${_DASH_GET_FILE}" \
352:     -w '%{http_code}' \
353:     "${dash_url}/api/logs?${query}" 2>/dev/null)" || curl_rc=$?
354: 
355:   if [[ "$curl_rc" -ne 0 ]]; then
356:     echo "Notice: failed to fetch existing Dash log (curl exit ${curl_rc}); aborting upload to avoid overwriting" >&2
357:     _cleanup_dash_temp
358:     return 0
359:   fi
360: 
361:   case "$http_code" in
362:     404)
363:       : > "${_DASH_BODY_FILE}"
364:       ;;
365:     200)
366:       if ! python3 -c '
367: import json, sys
368: 
```

## upload_dash_log.sh JSON schema & size cap (`scripts/ci/upload_dash_log.sh:L374-L396` of 556)
```text
374: if len(raw) > max_bytes:
375:     sys.stderr.write("Notice: existing Dash log exceeded size cap; aborting upload\n")
376:     sys.exit(1)
377: try:
378:     payload = json.loads(raw.decode("utf-8"))
379: except (UnicodeDecodeError, json.JSONDecodeError):
380:     sys.stderr.write("Notice: invalid JSON from Dash GET /api/logs; aborting upload\n")
381:     sys.exit(1)
382: if not isinstance(payload, dict) or not isinstance(payload.get("log"), str):
383:     sys.stderr.write("Notice: unexpected Dash GET /api/logs schema; aborting upload\n")
384:     sys.exit(1)
385: existing = payload["log"]
386: with open(body_path, "wb") as out:
387:     if existing:
388:         encoded = existing.encode("utf-8")
389:         out.write(encoded)
390:         if not existing.endswith("\n"):
391:             out.write(b"\n")
392: ' "${_DASH_MAX_EXISTING_BYTES}" "${_DASH_GET_FILE}" "${_DASH_BODY_FILE}"; then
393:         echo "Notice: aborting Dash upload to avoid overwriting existing log" >&2
394:         _cleanup_dash_temp
395:         return 0
396:       fi
```

## upload_dash_log.sh docker lock hardening (`scripts/ci/upload_dash_log.sh:L514-L526` of 556)
```text
514:   mkfifo "${_DASH_TMP_FIFO}/in" "${_DASH_TMP_FIFO}/out"
515:   docker run --rm -i \
516:     --security-opt=no-new-privileges:true \
517:     --cap-drop=ALL \
518:     -v kanban-ci-locks:/locks \
519:     "$lock_img" \
520:     bash -c '[[ ! -L "/locks/$1" ]] && exec 9>"/locks/$1" && flock -w "$2" 9 && printf "READY\n" && read -r _' \
521:     _ "${lock_name}" "${lock_timeout}" \
522:     < "${_DASH_TMP_FIFO}/in" > "${_DASH_TMP_FIFO}/out" 2>/dev/null &
523:   local lock_pid=$!
524:   exec 8>"${_DASH_TMP_FIFO}/in"
525:   _DASH_LOCK_FD_OPEN=1
526:   local ready_line=""
```
