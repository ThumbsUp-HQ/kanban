# KAN-973 Primary Source Excerpts (Generated from Disk)

## upload_dash_log.sh cleanup traps (`scripts/ci/upload_dash_log.sh:L37-L62` of 556)
```text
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
60: trap '_cleanup_dash_temp' EXIT
61: trap '_cleanup_dash_temp; exit 130' INT
62: trap '_cleanup_dash_temp; exit 143' TERM
```

## upload_dash_log.sh exact skip notice (`scripts/ci/upload_dash_log.sh:L119-L125` of 556)
```text
119: DASH_ENDPOINT="${DASH_ENDPOINT:-${DASH_URL:-https://dash.hackedyour.info}}"
120: 
121: if [[ -z "${DASH_TOKEN:-}" ]] || [[ -z "${DASH_ENDPOINT:-}" ]]; then
122:   echo "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
123:   exit 0
124: fi
125: 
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

## upload_dash_log.sh secret_vars (`scripts/ci/upload_dash_log.sh:L253-L269` of 556)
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

## test_upload_dash_log.py exact notice assertion (`scripts/tests/test_upload_dash_log.py:L139-L147` of 513)
```text
139: def test_missing_token_skips_without_failing(tmp_path: Path, dash: _State) -> None:
140:     """Negative: no token means no network call and exit 0."""
141:     _write_log(tmp_path, "x", "log\n", "0\n")
142:     result = _run(tmp_path, "lint-type", token=None, url=dash.url)
143:     assert result.returncode == 0
144:     assert (
145:         result.stdout.strip() == "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
146:     )
147:     assert dash.posts == []
```

## test_github_workflows.py exact notice assertion (`kanban/tests/ci/test_github_workflows.py:L235-L243` of 339)
```text
235:     )
236: 
237:     assert result.returncode == 0, (
238:         f"upload_dash_log.sh must exit 0 on missing/empty tokens, got {result.returncode}.\n"
239:         f"stdout: {result.stdout}\nstderr: {result.stderr}"
240:     )
241:     assert result.stdout.strip() == expected_notice, (
242:         f"Expected exact notice '{expected_notice}' in stdout, got:\n{result.stdout!r}"
243:     )
```

## test_github_workflows.py SIGTERM TMPDIR cleanup (`kanban/tests/ci/test_github_workflows.py:L246-L321` of 339)
```text
246: def test_dash_upload_sigterm_cleans_up_tmpdir(tmp_path: Path) -> None:
247:     """Behavioral: SIGTERM during an in-flight curl removes all temp files from TMPDIR."""
248:     assert UPLOAD_DASH_SCRIPT.is_file(), f"Script not found at {UPLOAD_DASH_SCRIPT}"
249: 
250:     iso_tmp = tmp_path / "tmpdir"
251:     iso_tmp.mkdir(mode=0o700)
252:     marker_dir = tmp_path / "marker"
253:     marker_dir.mkdir(mode=0o700)
254:     ready_file = marker_dir / "curl-ready"
255:     log_dir = tmp_path / "logs"
256:     log_dir.mkdir(mode=0o700)
257:     (log_dir / "step.log").write_text("sample log line\n", encoding="utf-8")
258:     (log_dir / "step.exit").write_text("0\n", encoding="utf-8")
259:     lock_dir = tmp_path / "locks"
260:     lock_dir.mkdir(mode=0o700)
261:     bin_dir = tmp_path / "bin"
262:     bin_dir.mkdir(mode=0o700)
263: 
264:     stub_curl = bin_dir / "curl"
265:     stub_curl.write_text(
266:         "#!/usr/bin/env bash\n"
267:         "trap 'exit 143' TERM\n"
268:         f": > {str(ready_file)!r}\n"
269:         "while true; do sleep 0.2; done\n",
270:         encoding="utf-8",
271:     )
272:     stub_curl.chmod(stub_curl.stat().st_mode | stat.S_IXUSR)
273: 
274:     runtime_token = "tok-" + "sigterm-test-value"
275:     env = {
276:         "PATH": f"{bin_dir}:/usr/bin:/bin:/usr/local/bin",
277:         "TMPDIR": str(iso_tmp),
278:         "CI_LOG_DIR": str(log_dir),
279:         "CI_LOCK_DIR": str(lock_dir),
280:         "CI_IGNORE_DEFAULT_LOCKS": "1",
281:         "DASH_TOKEN": runtime_token,
282:         "DASH_ENDPOINT": "http://127.0.0.1:19999",
283:     }
284: 
285:     proc = subprocess.Popen(
286:         ["bash", str(UPLOAD_DASH_SCRIPT), "lint-type"],
287:         env=env,
288:         stdout=subprocess.PIPE,
289:         stderr=subprocess.PIPE,
290:         text=True,
291:         start_new_session=True,
292:     )
293:     try:
294:         deadline = time.monotonic() + 10.0
295:         while not ready_file.exists():
296:             if proc.poll() is not None:
297:                 stdout, stderr = proc.communicate(timeout=2)
298:                 pytest.fail(
299:                     f"upload_dash_log.sh exited early ({proc.returncode}): "
300:                     f"stdout={stdout!r} stderr={stderr!r}"
301:                 )
302:             if time.monotonic() > deadline:
303:                 pytest.fail("Timed out waiting for stubbed curl ready marker")
304:             time.sleep(0.05)
305: 
306:         inflight_entries = list(iso_tmp.iterdir())
307:         assert len(inflight_entries) >= 3, (
308:             f"Expected body, get, and curl_cfg temp files in TMPDIR while curl blocked, "
309:             f"found: {inflight_entries}"
310:         )
311: 
312:         os.killpg(proc.pid, signal.SIGTERM)
313:         proc.communicate(timeout=10)
314:     finally:
315:         if proc.poll() is None:
316:             os.killpg(proc.pid, signal.SIGKILL)
317:             proc.communicate(timeout=5)
318: 
319:     assert proc.returncode != 0, "Expected non-zero exit after SIGTERM"
320:     residual = list(iso_tmp.iterdir())
321:     assert residual == [], f"Residual temp files left in TMPDIR after SIGTERM: {residual}"
```
