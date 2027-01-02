# KAN-958 Primary Source Excerpts

Programmatically extracted verbatim 1-indexed excerpts from disk (HEAD `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`) to prevent full-file reads of large modules.

## 1. Unified `SECRET_PATH_PATTERNS` & Pathspec Magic (`repo_path_guard.py`, `repo_tools.py`)
`kanban/ops/qa_packet_verifier.py:L117, L120-L122, L124-L126` (imported at `agent/tools/repo_path_guard.py:L10`):
```python
L117: SECRET_PATH_PATTERNS: Final[tuple[str, ...]] = (
L120:     ".env_*",
L121:     ".env-*",
L122:     ".envrc",
L124:     ".direnv",
L125:     ".direnv/*",
L126:     "*/.direnv/*",
```
`agent/tools/repo_path_guard.py:L10, L86-L87, L121-L125, L141-L143` (prefix/norm pathspec magic guard):
```python
L10: from kanban.ops.qa_packet_verifier import SECRET_PATH_PATTERNS
L86:     if raw.startswith((":", "^")):
L87:         msg = "Path begins with ':' or '^' which could be interpreted as Git pathspec magic"
L121:     _validate_raw_path(raw)
L122:     stripped = _strip_benign_prefix(raw)
L123:     if stripped.startswith((":", "^")):
L124:         msg = "Path begins with ':' or '^' after prefix stripping (Git pathspec magic forbidden)"
L125:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L141:     if norm.startswith((":", "^")):
L142:         msg = "Path begins with ':' or '^' after normalization (Git pathspec magic forbidden)"
L143:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
```
`agent/tools/repo_tools.py:L139, L142, L145-L146, L900, L903, L957, L960, L1008, L1014` (GIT_LITERAL_PATHSPECS & `:(literal)`):
```python
L139: _CLEAN_GIT_ENV: Final[dict[str, str]] = {
L142:     "GIT_LITERAL_PATHSPECS": "1",
L145: _EXCLUDE_GIT_ENV: Final[dict[str, str]] = {
L146:     k: v for k, v in _CLEAN_GIT_ENV.items() if k != "GIT_LITERAL_PATHSPECS"
L900:         cmd_args.append(f":(literal){norm_path}" if norm_path else ".")
L903:         rc, stdout, stderr = await self._exec_git(*cmd_args, literal_pathspecs=False)
L957:         cmd_args.append(f":(literal){norm_path}" if norm_path else ".")
L960:         rc, stdout, stderr = await self._exec_git(*cmd_args, literal_pathspecs=False)
L1008:             cmd_args.extend(["--", f":(literal){norm_path}"])
L1014:         rc, stdout, stderr = await self._exec_git(*cmd_args, literal_pathspecs=False)
```

## 2. Whiteout Parity & `STOR-03` Containment (`repo_snapshot.py`, `cli_pipe.py`, `in_app_sdk.py`)
`agent/runners/repo_snapshot.py:L226-L230, L255, L529-L530, L538-L539` (mirror containment & whiteouts):
```python
L226:     effective_root = (
L227:         Path(allowed_mirror_root)
L228:         if allowed_mirror_root is not None and str(allowed_mirror_root).strip()
L229:         else resolve_git_mirrors_dir()
L230:     )
L255:     if not resolved_mirror.is_relative_to(resolved_root):
L529:             if is_secret_repo_path(rel_file) or filename.lower().startswith(".env"):
L530:                 discovered.add(rel_file)
L538:             if is_secret_repo_path(rel_dir) or dirname.lower().startswith(".env"):
L539:                 discovered.add(rel_dir)
```
`agent/runners/cli_pipe.py:L651-L655` (fail-closed `resolve_git_mirrors_dir()`):
```python
L651:         allowed_mirror_root: Path | str = (
L652:             raw_allowed_root
L653:             if raw_allowed_root is not None and str(raw_allowed_root).strip()
L654:             else resolve_git_mirrors_dir()
L655:         )
```
`agent/harnesses/in_app_sdk.py:L2698-L2707` (dict & ORM `allowed_mirror_root`):
```python
L2698:             raw_allowed_root = (
L2699:                 agent_dict.get("allowed_mirror_root")
L2700:                 if isinstance(agent_def, dict)
L2701:                 else getattr(agent_def, "allowed_mirror_root", None)
L2702:             )
L2703:             allowed_mirror_root: Path | str = (
L2704:                 raw_allowed_root
L2705:                 if raw_allowed_root is not None and str(raw_allowed_root).strip()
L2706:                 else resolve_git_mirrors_dir()
L2707:             )
```

## 3. Decode-Before-Scrub Base64 & Runner Guards (`hub.py`, `remote_runners.py`, `executor.py`)
`kanban/runners/hub.py:L289-L290, L295-L297, L300, L708-L709, L712, L715, L724, L859` (strict b64 decode-before-scrub):
```python
L289:     max_encoded_len = ((max_bytes + 2) // 3) * 4
L290:     if len(raw_ascii) > max_encoded_len:
L295:         decoded = base64.b64decode(raw_ascii, validate=True)
L296:     except (binascii.Error, ValueError) as exc:
L297:         err_code = "INVALID_RUNNER_BASE64"
L300:     if len(decoded) > max_bytes:
L708:             raw_stdout_b64 = dumped.pop("stdout_b64", None)
L709:             raw_stderr_b64 = dumped.pop("stderr_b64", None)
L712:                 scrubbed_stdout_b64 = _decode_validate_and_scrub_b64(
L715:                 scrubbed_stderr_b64 = _decode_validate_and_scrub_b64(
L724:             scrubbed_payload = scrub_transcript_payload(dumped)
L859:                 stdout_b64, field_name="stdout_b64", max_bytes=MAX_POST_SCRUB_STREAM_BYTES
```
`kanban/api/v1/remote_runners.py:L986-L993` (WS 4401 on `RemoteRunnerExecutionError`):
```python
L986:             except RemoteRunnerExecutionError as exc:
L987:                 logger.warning(
L988:                     "Closing runner %s WebSocket after invalid job frame: %s",
L989:                     sanitize_log_arg(runner_id),
L990:                     sanitize_log_arg(exc.code),
L991:                 )
L992:                 await websocket.close(code=4401, reason="invalid frame payload")
L993:                 break
```
`agent/remote_runner/executor.py:L195-L198` (strip untrusted WSS `allowed_mirror_root`):
```python
L195:             # Strip any untrusted allowed_mirror_root arriving over WSS in dispatch.agent_spec.
L196:             sanitized_spec = {k: v for k, v in agent_spec.items() if k != "allowed_mirror_root"}
L197:             if resolved_repo_path is not None and mount_root is not None:
L198:                 sanitized_spec["allowed_mirror_root"] = str(mount_root)
```
