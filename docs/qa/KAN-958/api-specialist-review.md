# API & Runner Security Architecture Specialist Review - KAN-958

**Ticket:** KAN-958 (`[SEC-RUNNER-001]` Harden `repo_path_guard`, Snapshot Whiteout Parity, Mirror Containment, and Runner Base64 Scrubbing)
**Reviewer:** backend-architect (Native Custom Subagent)
**Reviewed Code Commit:** `7a913ef76` (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat 7a913ef76..HEAD -- ':!docs/qa/' being empty.)
**Verdict: APPROVED**

## Executive Summary

All `[SEC-RUNNER-001]` security requirements across all 6 target modules (`repo_path_guard.py`, `repo_tools.py`, `repo_snapshot.py`, `cli_pipe.py`, `in_app_sdk.py`, `hub.py`) and `kanban/storage_contracts.py` (`STOR-03`), plus runner/CLI boundary guards (`remote_runners.py`, `executor.py`, `validate_transition.py`), are verified intact with zero regressions on `dc2af21eb0113e0df62b5039006bd247cb7df520`. No destructive probes or modifications were performed against `k.hackedyour.info` or `192.168.1.101`, and `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` is untouched.

## Requirement-by-Requirement Security Audit

1. **Unified `SECRET_PATH_PATTERNS` & Pathspec Magic Guard - PASS**
   - `kanban/ops/qa_packet_verifier.py:L117-L126`: Canonical `SECRET_PATH_PATTERNS` blocks `.env_*`, `.env-*`, `.envrc`, `.direnv`, `.direnv/*`, and `*/.direnv/*`.
   - `agent/tools/repo_path_guard.py:L10, L59-L177`: Imports `SECRET_PATH_PATTERNS` directly from `kanban.ops.qa_packet_verifier` (preserving unidirectional `agent -> mcp -> kanban -> database` import-linter layering). `_validate_raw_path` (`L59-L90`) rejects leading `:` and `^` Git pathspec magic (`L86-L87`). `_strip_benign_prefix` (`L91-L103`) strips `./` and `/workspace/repo/` prefixes. `normalize_repo_relpath` (`L104-L147`, docstring explicitly documents leading `:` and `^` rejection) re-checks leading `:` and `^` both immediately after prefix stripping (`L124-L126`) and after segment normalization (`L142-L144`), raising `REPO_PATH_INVALID` on every bypass variant (`:!secret`, `./:!/secret`, `./:(glob).env`, `/workspace/repo/:(top).env`, `^secret`, `./^secret`). `is_secret_repo_path` (`L148-L177`) evaluates every normalized path against the unified pattern tuple.
   - `agent/tools/repo_tools.py:L101-L104, L140-L147, L667, L901-L904, L958-L961, L1009-L1015`: Blocks `.direnv`, `.direnv/*`, `*/.direnv`, and `*/.direnv/*` in `_SECRET_PATH_EXCLUDES`, enforces `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV` (used by `ls-tree`, `cat-file`, `rev-parse`). For `grep`, `log`, and `diff`, explicitly prefixes `f":(literal){norm_path}"` for caller-supplied paths while using `_EXCLUDE_GIT_ENV` (`literal_pathspecs=False`) so Git continues honoring `_SECRET_PATH_EXCLUDES` rather than treating exclude magic as literal filenames.

2. **Snapshot Whiteout Parity & `STOR-03` Mirror Containment - PASS**
   - `kanban/storage_contracts.py:L66, L177-L178, L507-L511`: Declares canonical `STOR-03` contract (`git_mirrors_data` persistent volume) and `resolve_git_mirrors_dir()`.
   - `agent/runners/repo_snapshot.py:L226-L230, L255, L529-L539`: `validate_mirror_containment` resolves `effective_root` to explicit `allowed_mirror_root` or falls back strictly to `resolve_git_mirrors_dir()` (zero writable `<tempdir>` or `None` fallback) and verifies `resolved_mirror.is_relative_to(resolved_root)` to defeat symlink escapes. `discover_whiteout_targets` uses `is_secret_repo_path` (plus `.env` prefix guard preserving `SEC-RUNNR-002`) for both files and directories.
   - `agent/runners/cli_pipe.py:L651-L655`: Removes untrusted `ctx.yaml_bytes` `repo_context:` fallback and resolves `allowed_mirror_root` strictly to configured value or `resolve_git_mirrors_dir()`.
   - `agent/harnesses/in_app_sdk.py:L2698-L2707`: Extracts `allowed_mirror_root` across both dict and ORM `AgentDefinition` objects and falls back strictly to `resolve_git_mirrors_dir()`.

3. **Decode-Before-Scrub Runner Base64 & Boundary Enforcement - PASS**
   - `kanban/runners/hub.py:L69, L289-L300, L708-L724, L859`: `_decode_b64_strict` caps encoded length `((max_bytes + 2) // 3) * 4`, calls `base64.b64decode(raw_ascii, validate=True)`, fails closed with `INVALID_RUNNER_BASE64` on `binascii.Error` or `ValueError`, and enforces post-decode byte limit `max_bytes`. `_handle_job_result` pops `stdout_b64` and `stderr_b64` prior to `scrub_transcript_payload` so regex scrubbing never corrupts base64 tokens before decoding, then validates/scrubs decoded UTF-8 plaintext via `_decode_validate_and_scrub_b64` and re-encodes canonically. `dispatch_job` permits legitimate post-scrub redaction expansion using `MAX_POST_SCRUB_STREAM_BYTES = MAX_DECODED_STREAM_BYTES * 4`.
   - `kanban/api/v1/remote_runners.py:L986-L993`: Catches `RemoteRunnerExecutionError`, logs sanitized error code, and closes the WebSocket with `4401`.
   - `agent/remote_runner/executor.py:L195-L198`: Strips untrusted `allowed_mirror_root` arriving over WSS in `dispatch.agent_spec` and pins `mount_root`.
   - `agent/cli_commands/validate_transition.py:L1841, L1959`: Pins `allowed_mirror_root` to resolved CLI repository path via `setdefault`.

4. **Verification Artifacts, Coverage & Integrity Checks - PASS**
   - `docs/qa/KAN-958/primary-source-excerpts.md` (`236` lines, `VERIFIED_LINES=197`, `EXCERPT_MISMATCHES=0`): verbatim excerpts verified back against disk.
   - `docs/qa/KAN-958/unit-test-results.txt`: unfiltered `COVERAGE_CORE=ctrace coverage run --branch -m pytest -v -W error` (zero `-W 'ignore:...'` flags; third-party `google.genai.types` pre-compiled once and transparently disclosed) across 41 test files including all 4 mandated suites (`test_repo_tools.py`, `test_repo_snapshot.py`, `test_hub.py`, `test_storage_and_url_contracts.py`) plus `test_repo_path_guard.py`, achieving `>=95%` branch coverage across all 6 target modules and `EXIT=0`.
   - `docs/qa/KAN-958/build-check.txt`: full `7/7` `make check` on `dc2af21eb0113e0df62b5039006bd247cb7df520`, every `STEP_EXIT=0`, literal `EXIT=0`.
   - `docs/qa/KAN-958/changed-files-manifest.txt` and `docs/qa/KAN-958/manifest-verify.txt`: complete commit-scoped SHA-256 verification (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
   - `docs/qa/KAN-958/ui-specialist-review.md`: `N/A - Non-UI Ticket`.
