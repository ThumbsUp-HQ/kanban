# KAN-973 Primary Source Excerpts (Generated from Disk)

## upload_dash_log.sh cleanup traps & child PID teardown (`scripts/ci/upload_dash_log.sh:L35-L84` of 593)
```text
35: _DASH_CURL_PID=""
36: _DASH_LOCK_PID=""
37: _DASH_LOCK_FD_OPEN=0
38: _DASH_LOCK_FD9_OPEN=0
39: _DASH_MAX_EXISTING_BYTES=16777216
40: 
41: _cleanup_dash_temp() {
42:   if [[ -n "${_DASH_CURL_PID}" ]]; then
43:     kill -TERM "${_DASH_CURL_PID}" 2>/dev/null || true
44:     wait "${_DASH_CURL_PID}" 2>/dev/null || true
45:     _DASH_CURL_PID=""
46:   fi
47:   if [[ -n "${_DASH_LOCK_PID}" ]]; then
48:     kill -TERM "${_DASH_LOCK_PID}" 2>/dev/null || true
49:     wait "${_DASH_LOCK_PID}" 2>/dev/null || true
50:     _DASH_LOCK_PID=""
51:   fi
52:   if [[ "${_DASH_LOCK_FD_OPEN}" -eq 1 ]]; then
53:     exec 8>&- 2>/dev/null || true
54:     _DASH_LOCK_FD_OPEN=0
55:   fi
56:   if [[ "${_DASH_LOCK_FD9_OPEN}" -eq 1 ]]; then
57:     exec 9>&- 2>/dev/null || true
58:     _DASH_LOCK_FD9_OPEN=0
59:   fi
60:   if [[ -n "${_DASH_BODY_FILE}" ]]; then
61:     rm -f -- "${_DASH_BODY_FILE}"
62:     _DASH_BODY_FILE=""
63:   fi
64:   if [[ -n "${_DASH_GET_FILE}" ]]; then
65:     rm -f -- "${_DASH_GET_FILE}"
66:     _DASH_GET_FILE=""
67:   fi
68:   if [[ -n "${_DASH_CURL_CFG}" ]]; then
69:     rm -f -- "${_DASH_CURL_CFG}"
70:     _DASH_CURL_CFG=""
71:   fi
72:   if [[ -n "${_DASH_HTTP_CODE_FILE}" ]]; then
73:     rm -f -- "${_DASH_HTTP_CODE_FILE}"
74:     _DASH_HTTP_CODE_FILE=""
75:   fi
76:   if [[ -n "${_DASH_TMP_FIFO}" ]]; then
77:     rm -rf -- "${_DASH_TMP_FIFO}"
78:     _DASH_TMP_FIFO=""
79:   fi
80: }
81: 
82: trap '_cleanup_dash_temp' EXIT
83: trap '_cleanup_dash_temp; exit 130' INT
84: trap '_cleanup_dash_temp; exit 143' TERM
```

## upload_dash_log.sh exact skip notice (`scripts/ci/upload_dash_log.sh:L141-L147` of 593)
```text
141: DASH_ENDPOINT="${DASH_ENDPOINT:-${DASH_URL:-https://dash.hackedyour.info}}"
142: 
143: if [[ -z "${DASH_TOKEN:-}" ]] || [[ -z "${DASH_ENDPOINT:-}" ]]; then
144:   echo "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
145:   exit 0
146: fi
147: 
```

## upload_dash_log.sh backgrounded GET curl & trap-safe wait (`scripts/ci/upload_dash_log.sh:L360-L384` of 593)
```text
360: _read_append_post() {
361:   _DASH_BODY_FILE="$(umask 077 && mktemp)"
362:   _DASH_GET_FILE="$(umask 077 && mktemp)"
363:   _DASH_CURL_CFG="$(umask 077 && mktemp)"
364:   _DASH_HTTP_CODE_FILE="$(umask 077 && mktemp)"
365:   chmod 0600 -- "${_DASH_BODY_FILE}" "${_DASH_GET_FILE}" "${_DASH_CURL_CFG}" "${_DASH_HTTP_CODE_FILE}"
366:   local escaped_token="${DASH_TOKEN//\\/\\\\}"
367:   escaped_token="${escaped_token//\"/\\\"}"
368:   printf 'header = "Authorization: Bearer %s"\n' "$escaped_token" > "${_DASH_CURL_CFG}"
369: 
370:   local http_code="" curl_rc=0
371:   curl -sS --max-time 20 --max-redirs 0 \
372:     --max-filesize "${_DASH_MAX_EXISTING_BYTES}" \
373:     -K "${_DASH_CURL_CFG}" \
374:     -o "${_DASH_GET_FILE}" \
375:     -w '%{http_code}' \
376:     "${dash_url}/api/logs?${query}" \
377:     > "${_DASH_HTTP_CODE_FILE}" 2>/dev/null &
378:   _DASH_CURL_PID=$!
379:   wait "${_DASH_CURL_PID}" || curl_rc=$?
380:   _DASH_CURL_PID=""
381:   http_code="$(cat "${_DASH_HTTP_CODE_FILE}" 2>/dev/null || true)"
382: 
383:   if [[ "$curl_rc" -ne 0 ]]; then
384:     echo "Notice: failed to fetch existing Dash log (curl exit ${curl_rc}); aborting upload to avoid overwriting" >&2
```

## upload_dash_log.sh backgrounded POST curl & trap-safe wait (`scripts/ci/upload_dash_log.sh:L439-L453` of 593)
```text
439: 
440:   echo "Uploading $job logs to Dash..."
441:   local post_rc=0
442:   curl -s --max-time 60 --max-redirs 0 -X POST "${dash_url}/api/logs?${query}" \
443:     -K "${_DASH_CURL_CFG}" \
444:     -H "Content-Type: text/plain" \
445:     --data-binary @"${_DASH_BODY_FILE}" >/dev/null &
446:   _DASH_CURL_PID=$!
447:   wait "${_DASH_CURL_PID}" || post_rc=$?
448:   _DASH_CURL_PID=""
449:   if [[ "$post_rc" -ne 0 ]]; then
450:     echo "Notice: Dash upload failed"
451:   fi
452:   _cleanup_dash_temp
453: }
```

## upload_dash_log.sh subshell-free _run_with_local_flock (`scripts/ci/upload_dash_log.sh:L517-L545` of 593)
```text
517: _run_with_local_flock() {
518:   local lock_dir="$1"
519:   local strict_mode="$2"
520:   if ! _verify_lock_dir "$lock_dir" "$strict_mode"; then
521:     return 0
522:   fi
523:   if ! command -v flock >/dev/null 2>&1; then
524:     echo "Notice: flock unavailable; aborting Dash upload to avoid overwriting" >&2
525:     return 0
526:   fi
527:   local lock_file="${lock_dir}/${lock_name}"
528:   if [[ -L "$lock_file" ]] || { [[ -e "$lock_file" ]] && [[ ! -f "$lock_file" ]]; }; then
529:     echo "Notice: refusing symlink or non-regular lock file: $lock_file" >&2
530:     return 0
531:   fi
532:   umask 077
533:   exec 9>"$lock_file"
534:   _DASH_LOCK_FD9_OPEN=1
535:   if ! flock -w "$lock_timeout" 9; then
536:     echo "Notice: Dash upload lock timed out; aborting upload to avoid overwriting" >&2
537:     exec 9>&- 2>/dev/null || true
538:     _DASH_LOCK_FD9_OPEN=0
539:     return 0
540:   fi
541:   _read_append_post
542:   exec 9>&- 2>/dev/null || true
543:   _DASH_LOCK_FD9_OPEN=0
544: }
545: 
```

## test_github_workflows.py DASH_NOTICE (`kanban/tests/ci/test_github_workflows.py:L62-L65` of 348)
```text
62: )
63: DASH_NOTICE = "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
64: 
65: 
```

## test_github_workflows.py exact notice assertion (`kanban/tests/ci/test_github_workflows.py:L235-L243` of 348)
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

## test_github_workflows.py single-PID SIGTERM cleanup (`kanban/tests/ci/test_github_workflows.py:L300-L330` of 348)
```text
300:                     f"stdout={stdout!r} stderr={stderr!r}"
301:                 )
302:             if time.monotonic() > deadline:
303:                 pytest.fail("Timed out waiting for stubbed curl ready marker")
304:             time.sleep(0.05)
305: 
306:         inflight_entries = list(iso_tmp.iterdir())
307:         assert len(inflight_entries) >= 4, (
308:             f"Expected body, get, curl_cfg, and http_code temp files in TMPDIR while curl blocked, "
309:             f"found: {inflight_entries}"
310:         )
311:         bearer_cfg_files = [
312:             p
313:             for p in inflight_entries
314:             if p.is_file() and f"Authorization: Bearer {runtime_token}" in p.read_text("utf-8")
315:         ]
316:         assert len(bearer_cfg_files) == 1, (
317:             f"Expected curl_cfg containing Bearer token in TMPDIR, found: {bearer_cfg_files}"
318:         )
319: 
320:         # Send SIGTERM solely to the shell PID (not killpg) to verify immediate trap delivery.
321:         proc.terminate()
322:         proc.communicate(timeout=10)
323:     finally:
324:         if proc.poll() is None:
325:             os.killpg(proc.pid, signal.SIGKILL)
326:             proc.communicate(timeout=5)
327: 
328:     assert proc.returncode == 143, f"Expected exit 143 from TERM trap, got {proc.returncode}"
329:     residual = list(iso_tmp.iterdir())
330:     assert residual == [], f"Residual temp files left in TMPDIR after SIGTERM: {residual}"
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
