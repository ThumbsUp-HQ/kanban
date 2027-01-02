# KAN-960 Primary Source Excerpts

Generated programmatically from disk (1-indexed line numbers).

## kanban/repos/mirror.py:L58-L61 (_SAFE_FETCH_REFSPECS)
```
58: _SAFE_FETCH_REFSPECS: Final[tuple[str, ...]] = (
59:     "+refs/heads/*:refs/heads/*",
60:     "+refs/tags/*:refs/tags/*",
61: )
```

## kanban/repos/mirror.py:L239-L257 (_validate_default_ref)
```
239: def _validate_default_ref(default_ref: str) -> str:
240:     """Validate binding default_ref against option injection, control chars, and refs/replace."""
241:     if not default_ref or not default_ref.strip():
242:         _reject_pinned_ip("INVALID_DEFAULT_REF", "default_ref cannot be empty")
243:     clean_ref = default_ref.strip()
244:     if clean_ref.startswith("-"):
245:         _reject_pinned_ip(
246:             "INVALID_DEFAULT_REF",
247:             "Leading option characters in default_ref are rejected",
248:         )
249:     if any(ch.isspace() or ord(ch) < _ASCII_SPACE or ord(ch) == _ASCII_DEL for ch in clean_ref):
250:         _reject_pinned_ip(
251:             "INVALID_DEFAULT_REF",
252:             "Whitespace or control characters in default_ref are rejected",
253:         )
254:     lowered = clean_ref.lower()
255:     if lowered == "refs/replace" or lowered.startswith("refs/replace/"):
256:         _reject_pinned_ip("INVALID_DEFAULT_REF", "refs/replace references are forbidden")
257:     return clean_ref
```

## kanban/repos/mirror.py:L618-L659 (_build_base_argv and _build_env)
```
618:     def _build_base_argv(self) -> list[str]:
619:         """Construct the hardened common git argv prefix."""
620:         allow_file = self.policy.allow_file_protocol if self.policy else False
621:         return [
622:             "git",
623:             "--no-replace-objects",
624:             "-c",
625:             "http.followRedirects=false",
626:             "-c",
627:             "core.hooksPath=/dev/null",
628:             "-c",
629:             f"protocol.file.allow={'always' if allow_file else 'never'}",
630:             "-c",
631:             "protocol.ext.allow=never",
632:             "-c",
633:             "core.fsmonitor=false",
634:             "-c",
635:             "submodule.recurse=false",
636:             "-c",
637:             "transfer.fsckObjects=true",
638:         ]
639: 
640:     def _build_env(
641:         self,
642:         tmp_dir: str,
643:         *,
644:         extra_env: Mapping[str, str] | None = None,
645:     ) -> dict[str, str]:
646:         """Construct replaced (not inherited) environment dictionary."""
647:         allow_file = self.policy.allow_file_protocol if self.policy else False
648:         env = {
649:             "GIT_CONFIG_NOSYSTEM": "1",
650:             "GIT_CONFIG_GLOBAL": "/dev/null",
651:             "GIT_NO_REPLACE_OBJECTS": "1",
652:             "GIT_TERMINAL_PROMPT": "0",
653:             "GIT_ALLOW_PROTOCOL": "https:ssh:file" if allow_file else "https:ssh",
654:             "HOME": tmp_dir,
655:             "PATH": "/usr/bin:/bin",
656:         }
657:         if extra_env:
658:             env.update(extra_env)
659:         return env
```

## kanban/repos/mirror.py:L852-L897 (warm refs/replace purge and cold init+fetch)
```
852:                     is_existing_mirror = (target_path / "HEAD").exists()
853:                     if is_existing_mirror:
854:                         replace_dir = target_path / "refs" / "replace"
855:                         if replace_dir.is_symlink() or replace_dir.is_file():
856:                             replace_dir.unlink(missing_ok=True)
857:                         elif replace_dir.is_dir():
858:                             shutil.rmtree(replace_dir, ignore_errors=True)
859: 
860:                     fetch_url = validated.normalized_url if validated else binding.remote_url
861:                     if not is_existing_mirror:
862:                         init_argv = [
863:                             *self._build_base_argv(),
864:                             "init",
865:                             "--bare",
866:                             "--",
867:                             str(target_path),
868:                         ]
869:                         try:
870:                             init_res = await runner.run(
871:                                 init_argv, base_env, timeout_seconds=_DEFAULT_TIMEOUT_SECONDS
872:                             )
873:                         except TimeoutError:
874:                             shutil.rmtree(target_path, ignore_errors=True)
875:                             binding.last_fetch_error = "MIRROR_TIMEOUT"
876:                             msg_timeout = "Git operation timed out after 120s"
877:                             raise MirrorTimeoutError(msg_timeout) from None
878:                         if init_res.returncode != 0:
879:                             shutil.rmtree(target_path, ignore_errors=True)
880:                             err_snip = init_res.stderr.strip()[:200]
881:                             binding.last_fetch_error = scrub_text(
882:                                 f"GIT_EXIT_{init_res.returncode}: {err_snip}"
883:                             )
884:                             msg_err = scrub_text(f"Git command failed: {init_res.stderr.strip()}")
885:                             raise GitExecutionError(msg_err)
886: 
887:                     argv = [
888:                         *self._build_base_argv(),
889:                         *extra_c_flags,
890:                         f"--git-dir={target_path}",
891:                         "fetch",
892:                         "--prune",
893:                         "--no-tags",
894:                         "--",
895:                         fetch_url,
896:                         *_SAFE_FETCH_REFSPECS,
897:                     ]
```

## kanban/repos/signature_verifier.py:L168-L218 (_build_sanitized_git_env, _try_resolve_trusted_binary, _hardened_git_prefix)
```
168: def _build_sanitized_git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
169:     """Build minimal replaced env for git/gpg subprocesses without inheriting os.environ."""
170:     env: dict[str, str] = {
171:         "GIT_CONFIG_NOSYSTEM": "1",
172:         "GIT_CONFIG_GLOBAL": "/dev/null",
173:         "GIT_NO_REPLACE_OBJECTS": "1",
174:         "GIT_TERMINAL_PROMPT": "0",
175:         "PATH": _SANITIZED_PATH,
176:         "LC_ALL": "C",
177:     }
178:     if extra:
179:         env.update(extra)
180:     return env
181: 
182: 
183: def _try_resolve_trusted_binary(name: str, fallback_paths: tuple[str, ...]) -> str:
184:     """Resolve trusted binary path, falling back to fixed system path for config overrides."""
185:     try:
186:         return _resolve_trusted_binary(name, fallback_paths)
187:     except _VerifierBinaryError:
188:         return fallback_paths[0]
189: 
190: 
191: def _hardened_git_prefix(repo_dir: Path, *extra_configs: str) -> list[str]:
192:     """Construct hardened git argv prefix neutralizing hooks, replace objects, and local config."""
193:     gpg_bin = _try_resolve_trusted_binary("gpg", _TRUSTED_GPG_PATHS)
194:     ssh_keygen_bin = _try_resolve_trusted_binary("ssh-keygen", _TRUSTED_SSH_KEYGEN_PATHS)
195:     argv = [
196:         "git",
197:         "--no-replace-objects",
198:         "-C",
199:         str(repo_dir),
200:         "-c",
201:         "core.hooksPath=/dev/null",
202:         "-c",
203:         "core.fsmonitor=false",
204:         "-c",
205:         "credential.helper=",
206:         "-c",
207:         "core.pager=cat",
208:         "-c",
209:         f"gpg.openpgp.program={gpg_bin}",
210:         "-c",
211:         f"gpg.program={gpg_bin}",
212:         "-c",
213:         f"gpg.ssh.program={ssh_keygen_bin}",
214:         "-c",
215:         "gpg.ssh.defaultKeyCommand=",
216:     ]
217:     for cfg in extra_configs:
218:         argv.extend(["-c", cfg])
```

## kanban/repos/signature_verifier.py:L462-L471 (_verify_ssh mandatory binary check)
```
462:         try:
463:             _resolve_trusted_binary("ssh-keygen", _TRUSTED_SSH_KEYGEN_PATHS)
464:         except _VerifierBinaryError as exc:
465:             return SignatureVerificationResult(
466:                 verified=False,
467:                 sig_scheme="ssh",
468:                 commit_sha=commit_sha,
469:                 error_code="VERIFIER_BINARY_UNAVAILABLE",
470:                 error_detail=str(exc),
471:             )
```

## kanban/repos/signature_verifier.py:L665-L674 (_verify_gpg mandatory binary check)
```
665:         try:
666:             gpg_bin = _resolve_trusted_binary("gpg", _TRUSTED_GPG_PATHS)
667:         except _VerifierBinaryError as exc:
668:             return SignatureVerificationResult(
669:                 verified=False,
670:                 sig_scheme="gpg",
671:                 commit_sha=commit_sha,
672:                 error_code="VERIFIER_BINARY_UNAVAILABLE",
673:                 error_detail=str(exc),
674:             )
```

## Dockerfile:L47-L56 (runtime-slim gpg and openssh-client)
```
47: RUN apt-get update && \
48:     apt-get upgrade -y --no-install-recommends && \
49:     apt-get install -y --no-install-recommends \
50:         tini \
51:         libpq5 \
52:         ca-certificates \
53:         git \
54:         gpg \
55:         openssh-client && \
56:     rm -rf /var/lib/apt/lists/* && \
```

## Dockerfile:L145-L152 (standalone purges curl only)
```
145:     apt-get upgrade -y --no-install-recommends && \
146:     apt-get install -y --no-install-recommends \
147:         postgresql-16 \
148:         postgresql-16-pgvector \
149:         procps \
150:         util-linux && \
151:     apt-get purge -y --auto-remove curl && \
152:     rm -rf /var/lib/apt/lists/*
```
