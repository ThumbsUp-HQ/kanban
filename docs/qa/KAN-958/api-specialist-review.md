# API & Backend Security Architect Review - KAN-958

- **Ticket:** `KAN-958` (`[SEC-RUNNER-001] Harden repo_path_guard, Snapshot Whiteout Parity, Mirror Containment, and Runner Base64 Scrubbing`)
- **Reviewer:** `api-auditor` (independent read-only swarm verifier, Gemini Helium High)
- **Branch:** `feat/KAN-958`
- **Verdict:** **APPROVED**

## Round 1 Audit (Initial Review - `NEEDS_WORK`)

### Verified Controls (Pass)
1. **Unified `SECRET_PATH_PATTERNS`:** `agent/tools/repo_path_guard.py:10` imports `SECRET_PATH_PATTERNS` directly from `kanban/ops/qa_packet_verifier.py:117-156` (includes `.env`, `.env.*`, `.env_*`, `.env-*`, `.envrc`, `.direnv`, `.direnv/*`, `*/.direnv/*`). `docs/qa/KAN-958/build-check.txt:25-27` confirms `lint-imports` keeps `agent -> mcp -> kanban -> database` (2 kept, 0 broken).
2. **Git pathspec magic and literal env:** `agent/tools/repo_path_guard.py:86-88`, `123-125`, and `141-143` reject leading `:` and `^` with `REPO_PATH_INVALID` before `_strip_benign_prefix`, after prefix stripping, and after normalization. `agent/tools/repo_tools.py:139-147` sets `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV` and omits it in `_EXCLUDE_GIT_ENV`. `repo_tools.py:642-667`, `900-903`, `957-960`, and `1008-1014` pass `:(literal){norm_path}` with `literal_pathspecs=False` on `grep`/`log`/`diff` so `_SECRET_PATH_EXCLUDES` stay active alongside Python post-filters (`is_secret_repo_path`, `_filter_log_records`, `_filter_diff_blocks`). All 6 magic probes pass in `docs/qa/KAN-958/unit-test-results.txt:325-333`.
3. **Snapshot whiteout parity & `STOR-03` containment:** `agent/runners/repo_snapshot.py:505-547` uses `is_secret_repo_path` plus `.lower().startswith(".env")`, prunes secret dirs from `os.walk`, adds `.git/config` and `.git/hooks`, and skips `.git/` entries to preserve stub `.git/HEAD` (`repo_snapshot.py:618`). `validate_mirror_containment` (`repo_snapshot.py:209-260`, called at `595`) enforces resolved `is_relative_to` containment defaulting to `resolve_git_mirrors_dir()`. `agent/runners/cli_pipe.py:640-655`, `706-711` removes the untrusted `ctx.yaml_bytes` `repo_context:` fallback and passes `allowed_mirror_root`. `agent/harnesses/in_app_sdk.py:2474-2492` resolves `allowed_mirror_root` for both dict and ORM `AgentDefinition` objects and falls back to `resolve_git_mirrors_dir()` instead of passing `None`.
4. **Strict base64 decoding & decode-before-scrub (core logic):** `kanban/runners/hub.py:68`, `269-322`, `692-729` implement `MAX_DECODED_STREAM_BYTES = 1_048_576`, pre-decode encoded cap `((max_bytes + 2) // 3) * 4`, `base64.b64decode(..., validate=True)`, post-decode byte cap, strict UTF-8 decode, `scrub_transcript_text` on plaintext with no `extra_secrets` (preserving `verdict_nonce`), re-encoding to base64 after popping `stdout_b64`/`stderr_b64` from `scrub_transcript_payload`, and `fut.set_exception(exc)` + `active_jobs.discard` on error.
5. **Reality Checker instructions:** Zero edits to `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` or `kanban/agents/reality_checker_persona.py` in `git diff main`.

### Round 1 Blocking Defects (Remediated in Round 2)
1. Unhandled `RemoteRunnerExecutionError` escaped the live WebSocket frame handler in `kanban/api/v1/remote_runners.py:980-987` when `_handle_job_result` rejected malformed base64, oversized stream, or invalid UTF-8.
2. Post-scrub redaction expansion (`PASSWORD=abc` -> `PASSWORD=[REDACTED:ENV_SECRET]`) could exceed `MAX_DECODED_STREAM_BYTES` when `dispatch_job` re-decoded `stdout_b64`.

## Round 2 Re-Check (`APPROVED`)

1. `kanban/api/v1/remote_runners.py:986-993` catches `RemoteRunnerExecutionError` (imported at line 48 with `sanitize_log_arg` at line 38), logs sanitized `runner_id` and `exc.code`, closes cleanly with code `4401`, and breaks out of the loop.
2. `kanban/runners/hub.py:69`, `856-872` keeps strict `MAX_DECODED_STREAM_BYTES` enforcement on inbound runner frames in `_handle_job_result` while bounding `dispatch_job` post-scrub re-decoding with `MAX_POST_SCRUB_STREAM_BYTES = MAX_DECODED_STREAM_BYTES * 4`. `kanban/tests/runners/test_hub.py:274-318` verifies a `MAX_DECODED_STREAM_BYTES` stream expanding on secret redaction passes cleanly with the secret removed.
3. Static checks and test results verified in `docs/qa/KAN-958/build-check.txt:1-28` (`EXIT=0`) and `docs/qa/KAN-958/unit-test-results.txt:302-305` (280 passed, 2 deselected, `EXIT=0`).

## Non-Blocking Follow-Up Notes
- **Exclude-list drift risk (`agent/tools/repo_tools.py:98-137`):** `_SECRET_PATH_EXCLUDES` is still hardcoded separately from `SECRET_PATH_PATTERNS`. Current coverage matches (no bypass today); deriving excludes or adding a parity test prevents future drift.
- **Direct caller containment (`agent/tools/repo_tools.py:609`):** `BareGitRepoToolkit.__init__` only checks `allowed_mirror_root` when not `None`. `in_app_sdk.py` no longer passes `None`, so this is safe for the harness path.
- **Coverage report (`docs/qa/KAN-958/unit-test-results.txt:365-380`):** Updated with full DB-backed runner suites + executor/CLI suites (`KB_TEST_DB_PREFIX=kb_k958`): `repo_path_guard.py` 98%, `cli_pipe.py` 97%, `hub.py` 97%, `repo_snapshot.py` 96%, `repo_tools.py` 95%, TOTAL 96% (`357 passed in 52.60s`, `-v -W error`).
