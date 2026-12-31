# API & Runner Security Architecture Specialist Review - KAN-958

**Ticket:** KAN-958 (`[SEC-RUNNER-001]` Harden `repo_path_guard`, Snapshot Whiteout Parity, Mirror Containment, and Runner Base64 Scrubbing)
**Reviewer:** backend-architect (Native Custom Subagent)
**Branch Commit Audited:** `ed60d251ce9c504598d2f1eed87cb1001ae82180` (`fix/KAN-958-r2` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-958/changed-files-manifest.txt`)
**Verdict: APPROVED**

## Executive Summary

All `[SEC-RUNNER-001]` security requirements across all 6 target files, all Round-1 Done-gate traceability items, and all QA-packet coverage/CLI verification items are completely resolved at commit `ed60d251ce9c504598d2f1eed87cb1001ae82180`. `repo_path_guard.py` and `repo_tools.py` reuse unified `SECRET_PATH_PATTERNS` from `kanban.ops.qa_packet_verifier`, reject leading `:` and `^` Git pathspec magic both before and after prefix stripping/normalization, and enforce `GIT_LITERAL_PATHSPECS=1`; `repo_snapshot.py`, `cli_pipe.py`, and `in_app_sdk.py` enforce `is_secret_repo_path` whiteout parity and fail-closed `STOR-03` (`resolve_git_mirrors_dir()`) mirror containment with zero `<tempdir>` or `None` fallbacks; and `kanban/runners/hub.py` strictly validates, size-bounds, and decodes `stdout_b64`/`stderr_b64` prior to plaintext secret scrubbing.

## Requirement-by-Requirement Verification

1. **Unified `SECRET_PATH_PATTERNS` & Pathspec Magic Guard (`agent/tools/repo_path_guard.py:10, 86-88, 121-145`, `agent/tools/repo_tools.py:139-148, 900-903`) - PASS**
   - Imports `SECRET_PATH_PATTERNS` directly from `kanban.ops.qa_packet_verifier` (`agent -> mcp -> kanban -> database` import-linter contract kept), blocking `.envrc`, `.env_*`, `.env-*`, `.direnv`, `.direnv/*`, and `*/.direnv/*`.
   - Rejects leading `:` and `^` Git pathspec magic in `_validate_raw_path` (`L86`), after `_strip_benign_prefix` (`L123`), and after segment normalization (`L141`) with `REPO_PATH_INVALID`, sets `GIT_LITERAL_PATHSPECS=1` in `_CLEAN_GIT_ENV`, and prefixes `:(literal)` on `grep`/`log`/`diff` path arguments.

2. **Snapshot Whiteout Parity & `STOR-03` Mirror Containment (`agent/runners/repo_snapshot.py:226-256, 526-545`, `agent/runners/cli_pipe.py:645-655`, `agent/harnesses/in_app_sdk.py:2478-2492`) - PASS**
   - Replaces narrow `_is_secret_filename` checks in `discover_whiteout_targets` with `is_secret_repo_path`, pruning secret directories from `os.walk` while preserving top-level `.git/HEAD` and `.git/config` + `.git/hooks` static whiteouts.
   - Enforces `validate_mirror_containment` against `kanban.storage_contracts.resolve_git_mirrors_dir()` (`STOR-03`) with zero `<tempdir>` fallback, removes untrusted `ctx.yaml_bytes` `repo_context` fallback in `cli_pipe.py`, and resolves `allowed_mirror_root` across both dict and ORM `AgentDefinition` objects in `in_app_sdk.py` without modifying `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD`.

3. **Decode-Before-Scrub Runner Base64 (`kanban/runners/hub.py:289-304, 708-725, 854-870`) - PASS**
   - Pops `stdout_b64` and `stderr_b64` prior to `scrub_transcript_payload`, validates and decodes with `base64.b64decode(..., validate=True)`, enforces `MAX_DECODED_STREAM_BYTES` (`1 MiB`) and `binascii.Error` fail-closed `INVALID_RUNNER_BASE64` handling, scrubs decoded UTF-8 plaintext via `scrub_transcript_text`, and re-encodes to canonical base64.

4. **Unit Test Coverage, CLI Probes, Full-Workspace Static Checks & QA Evidence Bounds - PASS**
   - `docs/qa/KAN-958/unit-test-results.txt` (`L1-L58`): pure unfiltered `pytest -q -W error` (zero `-k` filters, `505 passed in 67.75s`, `0` deselected, `0` warnings) achieving `>= 95%` branch coverage across all 6 target modules (`repo_path_guard.py` `98%`, `cli_pipe.py` `97%`, `hub.py` `97%`, `in_app_sdk.py` `96%`, `repo_snapshot.py` `96%`, `repo_tools.py` `95%`, `TOTAL 96%`), plus unedited `uv run kanban-agent validate-tool-call --verbose-tools` (`EXIT_CODE=0`) and unedited 6/6 pathspec-magic `REPO_PATH_INVALID` probes (`EXIT_CODE=0`).
   - `docs/qa/KAN-958/build-check.txt` (`L1-L28`): unedited full-workspace `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run python -m scripts.check_no_dashes --all` (`4944` formatted, `1945` mypy clean, `2` contracts kept / `0` broken, `EXIT_CODE=0`).
   - `docs/qa/KAN-958/primary-source-excerpts.md` (`83` lines), `docs/qa/KAN-958/changed-files-manifest.txt` (`20` entries covering all 6 target files, all 4 mandatory test files, and all 3 top-level test files), `docs/qa/KAN-958/ui-specialist-review.md` (`N/A - Non-UI Ticket`), and every `file:Lstart-Lend` citation in `docs/qa/KAN-958/message-to-reality-checker.md` (`238` Turn-1 lines `<= 240`) are verified within actual file line bounds (`<= wc -l`).
