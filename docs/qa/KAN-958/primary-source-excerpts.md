# KAN-958 Primary Source Excerpts

Programmatically extracted verbatim 1-indexed excerpts from disk (base `dc2af21eb0113e0df62b5039006bd247cb7df520` + KAN-958-r3 hardening).

## 1. Unified `SECRET_PATH_PATTERNS` & `repo_path_guard.py` (full L59-L177 verbatim)
`kanban/ops/qa_packet_verifier.py:L117, L120-L122, L124-L126` (single source of truth imported at repo_path_guard.py:L10):
```python
L117: SECRET_PATH_PATTERNS: Final[tuple[str, ...]] = (
L120:     ".env_*",
L121:     ".env-*",
L122:     ".envrc",
L124:     ".direnv",
L125:     ".direnv/*",
L126:     "*/.direnv/*",
```
`agent/tools/repo_path_guard.py:L10, L59-L177` (_validate_raw_path, _strip_benign_prefix, normalize_repo_relpath, is_secret_repo_path):
```python
L10: from kanban.ops.qa_packet_verifier import SECRET_PATH_PATTERNS
L59: def _validate_raw_path(raw: str) -> None:
L60:     """Validate raw input BEFORE any prefix stripping (fail-closed, strict order)."""
L61:     try:
L62:         raw_len = len(raw.encode("utf-8"))
L63:     except UnicodeEncodeError as exc:
L64:         msg = "Path contains UTF-16 lone surrogate characters"
L65:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg) from exc
L66:     if raw_len > MAX_REPO_PATH_BYTES:
L67:         msg = f"Path exceeds maximum allowed length of {MAX_REPO_PATH_BYTES} bytes"
L68:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L69:     if raw != raw.strip():
L70:         msg = "Path has leading or trailing whitespace"
L71:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L72:     for ch in raw:
L73:         code = ord(ch)
L74:         if code < _ASCII_CTRL_LIMIT or code == _ASCII_DEL:
L75:             msg = "Path contains NUL, newline, or ASCII control characters"
L76:             raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L77:         if _SURROGATE_LO <= code <= _SURROGATE_HI:
L78:             msg = "Path contains UTF-16 lone surrogate characters"
L79:             raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L80:     if "\\" in raw:
L81:         msg = "Backslash path separators are forbidden; use forward slash '/'"
L82:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L83:     if raw.startswith("-"):
L84:         msg = "Path begins with '-' which could be interpreted as a command-line option"
L85:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L86:     if raw.startswith((":", "^")):
L87:         msg = "Path begins with ':' or '^' which could be interpreted as Git pathspec magic"
L88:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L89: 
L90: 
L91: def _strip_benign_prefix(raw: str) -> str:
L92:     """Strip the mount root, a leading slash, or a leading './'."""
L93:     if raw in (_MOUNT_ROOT, "."):
L94:         return ""
L95:     if raw.startswith(_MOUNT_ROOT + "/"):
L96:         return raw[len(_MOUNT_ROOT) + 1 :]
L97:     if raw.startswith("/"):
L98:         return raw[1:]
L99:     if raw.startswith("./"):
L100:         return raw[2:]
L101:     return raw
L102: 
L103: 
L104: def normalize_repo_relpath(raw: str) -> str:
L105:     """Normalize and validate a repository-relative path.
L106: 
L107:     Strips benign root prefixes ('/', './', '/workspace/repo'), collapses '.' and
L108:     empty segments, and strictly rejects '..', control chars, backslashes, leading
L109:     '-', ':' and '^' Git pathspec magic (before and after stripping and
L110:     normalization), and paths over 512 UTF-8 bytes. Callers must still run
L111:     is_secret_repo_path() on the result. Returns "" for the repo root.
L112: 
L113:     Raises:
L114:         RepoToolPolicyError: with code "REPO_PATH_INVALID" on any violation.
L115: 
L116:     """
L117:     raw_val: object = raw
L118:     if not isinstance(raw_val, str):
L119:         msg = f"Path must be a string, got {type(raw_val).__name__}"
L120:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L121: 
L122:     _validate_raw_path(raw)
L123:     stripped = _strip_benign_prefix(raw)
L124:     if stripped.startswith((":", "^")):
L125:         msg = "Path begins with ':' or '^' after prefix stripping (Git pathspec magic forbidden)"
L126:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L127:     if not stripped:
L128:         return ""
L129: 
L130:     kept: list[str] = []
L131:     for segment in stripped.split("/"):
L132:         if segment == "..":
L133:             msg = "Path traversal segment '..' is strictly forbidden"
L134:             raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L135:         if segment in ("", "."):
L136:             continue
L137:         kept.append(segment)
L138:     norm = "/".join(kept)
L139:     if norm.startswith("-"):
L140:         msg = "Path begins with '-' after normalization"
L141:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L142:     if norm.startswith((":", "^")):
L143:         msg = "Path begins with ':' or '^' after normalization (Git pathspec magic forbidden)"
L144:         raise RepoToolPolicyError(CODE_REPO_PATH_INVALID, msg)
L145:     return norm
L146: 
L147: 
L148: def is_secret_repo_path(relpath: str) -> bool:
L149:     """Check whether a repository path references sensitive configuration or keys.
L150: 
L151:     Case-insensitively tests the full path, basename, and individual path segments
L152:     against SECRET_PATH_PATTERNS.
L153:     """
L154:     if not relpath:
L155:         return False
L156: 
L157:     lowered = relpath.strip().lower()
L158:     if lowered == ".git" or lowered.startswith((".git/", ".git\\")):
L159:         return True
L160: 
L161:     segments = lowered.replace("\\", "/").split("/")
L162:     basename = segments[-1] if segments else ""
L163: 
L164:     for pattern in SECRET_PATH_PATTERNS:
L165:         pat_lower = pattern.lower()
L166:         # Test full relative path
L167:         if fnmatch.fnmatchcase(lowered, pat_lower):
L168:             return True
L169:         # Test file basename
L170:         if basename and fnmatch.fnmatchcase(basename, pat_lower):
L171:             return True
L172:         # Test each directory / file segment
L173:         for segment in segments:
L174:             if segment and fnmatch.fnmatchcase(segment, pat_lower):
L175:                 return True
L176: 
L177:     return False
```

## 2. `repo_tools.py`, `repo_snapshot.py`, `cli_pipe.py`, `in_app_sdk.py`, `storage_contracts.py`
`agent/tools/repo_tools.py:L101-L104, L140, L143, L146-L147, L667, L901, L904, L958, L961, L1009, L1015` (.direnv excludes, GIT_LITERAL_PATHSPECS & :(literal)):
```python
L101:     ":(exclude,icase).direnv",
L102:     ":(exclude,icase).direnv/*",
L103:     ":(exclude,icase)*/.direnv",
L104:     ":(exclude,icase)*/.direnv/*",
L140: _CLEAN_GIT_ENV: Final[dict[str, str]] = {
L143:     "GIT_LITERAL_PATHSPECS": "1",
L146: _EXCLUDE_GIT_ENV: Final[dict[str, str]] = {
L147:     k: v for k, v in _CLEAN_GIT_ENV.items() if k != "GIT_LITERAL_PATHSPECS"
L667:         env = _CLEAN_GIT_ENV if literal_pathspecs else _EXCLUDE_GIT_ENV
L901:         cmd_args.append(f":(literal){norm_path}" if norm_path else ".")
L904:         rc, stdout, stderr = await self._exec_git(*cmd_args, literal_pathspecs=False)
L958:         cmd_args.append(f":(literal){norm_path}" if norm_path else ".")
L961:         rc, stdout, stderr = await self._exec_git(*cmd_args, literal_pathspecs=False)
L1009:             cmd_args.extend(["--", f":(literal){norm_path}"])
L1015:         rc, stdout, stderr = await self._exec_git(*cmd_args, literal_pathspecs=False)
```
`agent/runners/repo_snapshot.py:L226-L230, L255, L529-L530, L538-L539` (STOR-03 containment & whiteouts):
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
`agent/runners/cli_pipe.py:L651-L655` (fail-closed resolve_git_mirrors_dir()):
```python
L651:         allowed_mirror_root: Path | str = (
L652:             raw_allowed_root
L653:             if raw_allowed_root is not None and str(raw_allowed_root).strip()
L654:             else resolve_git_mirrors_dir()
L655:         )
```
`agent/harnesses/in_app_sdk.py:L2698-L2707` (dict & ORM allowed_mirror_root):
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
`kanban/storage_contracts.py:L66, L177-L178, L507, L511` (STOR-03 canonical bare git mirrors contract):
```python
L66: # CASCADING CONTRACT [STOR-03]: Canonical shared bare git mirrors root.
L177:     "STOR-03": StorageContract(
L178:         contract_id="STOR-03",
L507: def resolve_git_mirrors_dir(
L511:     """Resolve canonical STOR-03 shared bare git mirrors root."""
```

## 3. Decode-Before-Scrub Base64 & Runner Guards (`hub.py`, `remote_runners.py`, `executor.py`)
`kanban/runners/hub.py:L69, L289-L290, L295-L297, L300, L708-L709, L712, L715, L724, L859` (strict b64 decode-before-scrub):
```python
L69: MAX_POST_SCRUB_STREAM_BYTES: Final[int] = MAX_DECODED_STREAM_BYTES * 4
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
`kanban/api/v1/remote_runners.py:L986-L993` (WS 4401 on RemoteRunnerExecutionError):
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
`agent/remote_runner/executor.py:L195-L198` (strip untrusted WSS allowed_mirror_root):
```python
L195:             # Strip any untrusted allowed_mirror_root arriving over WSS in dispatch.agent_spec.
L196:             sanitized_spec = {k: v for k, v in agent_spec.items() if k != "allowed_mirror_root"}
L197:             if resolved_repo_path is not None and mount_root is not None:
L198:                 sanitized_spec["allowed_mirror_root"] = str(mount_root)
```
