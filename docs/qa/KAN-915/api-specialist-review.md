# API & CI Specialist Review (Round 2 - Approved): KAN-915

- **Reviewer:** Backend Architect (API/CI Specialist Gate)
- **Worktree / Commit:** `swarm-b-915-r2-e07d6741` (`689dbbec`, base `1f4a241c`)
- **Scope:** Finding 1 re-check and final Round 2 API/CI sign-off prior to Clean-Room `reality-checker`
- **Verdict:** **`APPROVED`**

## Finding 1 Remediation Verification

1. **Direct `TrivyGateError` on `config.sandbox_mode != resolved_mode`:** **PASS**
   - `scripts/ci/python_dep_audit.py:1015-1021`: `run_python_dep_audit` resolves `resolved_mode = resolve_sandbox_mode(active_env)` and raises `TrivyGateError(f"config.sandbox_mode {config.sandbox_mode!r} does not match resolved environment sandbox mode {resolved_mode!r}.")` directly on any mismatch, closing the non-PR bypass identified in commit `2f7203a3`.
   - Verified `docs/qa/KAN-915/git-diff.patch:1049-1056` matches commit `689dbbec`.

2. **Non-PR `push` + `pull_request` Mismatch Test Coverage:** **PASS**
   - `scripts/tests/test_python_dep_audit.py:1307-1319`: tests `config.sandbox_mode="trusted-push"` with `env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr", "GITHUB_EVENT_NAME": "push"}` asserting `pytest.raises(TrivyGateError, match="does not match")`.
   - `scripts/tests/test_python_dep_audit.py:1320-1332`: tests `config.sandbox_mode="trusted-push"` with `env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr", "GITHUB_EVENT_NAME": "pull_request"}` asserting `pytest.raises(TrivyGateError, match="does not match")`.

3. **Test Results, Combined Coverage, and Manifest Integrity:** **PASS**
   - `docs/qa/KAN-915/unit-test-results.txt:1-23`: exact `-W error` pytest command echoed, `43 passed in 5.51s`, `EXIT=0`. Coverage is `678 Stmts, 4 Miss, 270 Branch, 8 BrPart, Cover 99%` -> `(678 - 4 + 270 - 8) / (678 + 270) = 936 / 948 = 98.73%` (`>= 95.0%`).
   - `docs/qa/KAN-915/changed-files-manifest.txt:1-10`: lists and SHA-256 hashes all `10` files with updated digests for `git-diff.patch`, `unit-test-results.txt`, `scripts/ci/python_dep_audit.py`, and `scripts/tests/test_python_dep_audit.py`.
   - `docs/qa/KAN-915/git-diff.patch`: refreshed and verified aligned with `689dbbec`.

## Previously Verified Round 2 Items (Unchanged, Still PASS)
- Fail-closed OSV-Scanner JSON parsing (`results[]`, `packages[]`, `package.{name,version,ecosystem}`, `vulnerabilities[]`, `aliases[]`, `affected[].package`, `groups[].ids`) and exit `0`/`1`/unexpected exit handling (`scripts/ci/python_dep_audit.py:741-913,976-1004`).
- PyPI-only OpenVEX waiver check (`finding.ecosystem.lower() == "pypi"` at `scripts/ci/python_dep_audit.py:922`).
- Strict `dependencies`, `extra`, and `optional-dependencies` validation and active extra traversal (`scripts/ci/python_dep_audit.py:268-327,397-428`).
- Hardened Docker flags (`--rm`, `--security-opt=no-new-privileges:true`, `--read-only`, `--tmpfs`, `:ro`, `--volumes-from <host>:ro`), `DEFAULT_SUBPROCESS_TIMEOUT_SECONDS = 300`, and `_resolve_contained_path` guards on `lock_path`, `openvex_path`, and `requirements_path`.
- Live `ghcr.io/google/osv-scanner:v2.8.1` digest inspection (`sha256:d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612`), live OSV-Scanner pass (`0 unwaived, 1 waived via OpenVEX`), `uv 0.5.4` vs CI `uv 0.13.7` (`deploy/ci/Dockerfile.ci-base:10`) `--no-annotate` note, and honest `make license` `EXIT=2` worktree note in `docs/qa/KAN-915/build-check.txt`.
- `.forgejo/workflows/ci.yml:45-85` modifies `license-gate` only with `if: always()` cleanup prior to Dash upload.
- Plain ASCII hyphens only; `ui-specialist-review.md:1` reads `N/A - Non-UI CI Gate Ticket`.

## Non-Blocking Handoff Reminder
- Before invoking Clean-Room `reality-checker`, update `docs/qa/KAN-915/message-to-reality-checker.md:7` (`Pending Round 2 backend-architect review` -> `APPROVED`) and line `15` (`677` stmts -> `678` stmts to match `unit-test-results.txt:19`), and refresh SHA-256 entries for `docs/qa/KAN-915/api-specialist-review.md` and `docs/qa/KAN-915/message-to-reality-checker.md` in `docs/qa/KAN-915/changed-files-manifest.txt`.
- Verify live Forgejo `license-gate` CI run (`uv 0.13.7` `--no-annotate` + `make license`) after push (`build-check.txt:50` notes no `DASH_TOKEN` in worker env).

## Final Verdict

**`APPROVED`**
