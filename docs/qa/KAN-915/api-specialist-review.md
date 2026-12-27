Status: APPROVED

# API & CI Specialist Review (Round 3): KAN-915 (`[KB-CI-DEP-AUDIT-01]`)

- **Reviewer:** Backend Architect (API/CI Specialist Gate)
- **Worktree:** `swarm-b-kan915-f0ba0637`
- **Review Commit:** `1f59dbbdc74fc5eec6d8663efcaf01ad6405b9b6` (code SHA `259241c782bfd8a8dbe35fd685b24af31b6f6682`, base `1f4a241c`)
- **Scope:** Refreshed Round 3 verification of all RC R2 fixes in `scripts/ci/python_dep_audit.py`, `.forgejo/workflows/ci.yml`, `scripts/tests/test_python_dep_audit.py`, `scripts/tests/test_ci_workflow.py`, and `docs/qa/KAN-915/*`

## Round 3 Verification Summary

1. **Comment Continuation Swallow Fix (`# comment \` and inline `# note \`):** **PASS**
   - `scripts/ci/python_dep_audit.py:493-516` (`_join_continuation_lines`) checks every line ending with `\` and raises `PythonDepAuditError` if `line.lstrip().startswith("#")` or `re.search(r"\s+#", line)` matches.
   - Blocks standalone `# comment \`, inline `... # note \`, and nested `# nested comment \` continuations from swallowing the following logical line.

2. **Unicode Line Separator Rejection (`U+2028` / `U+2029`):** **PASS**
   - `scripts/ci/python_dep_audit.py:59` defines `_UNICODE_LINE_SEPARATORS: Final[frozenset[int]] = frozenset({0x2028, 0x2029})`.
   - `scripts/ci/python_dep_audit.py:157-159` (`validate_clean_string`) rejects both code points unconditionally, including when `allow_newlines=True`.

3. **Subprocess Exception Conversion (`OSError` and `subprocess.TimeoutExpired`):** **PASS**
   - `scripts/ci/python_dep_audit.py:955-978` (`_default_runner`) enforces `timeout=DEFAULT_SUBPROCESS_TIMEOUT_SECONDS` (`300`) and catches both `subprocess.TimeoutExpired` and `OSError`, raising `PythonDepAuditError` with exception chaining.
   - `scripts/ci/python_dep_audit.py:1035-1105` (`run_python_dep_audit`) also wraps `active_runner(...)` to convert `(subprocess.TimeoutExpired, OSError)` into `PythonDepAuditError`, ensuring `main()` exits `1` cleanly for both default and injected runners.

4. **Container Defense-in-Depth and PEP 503 Extra Normalization:** **PASS**
   - `scripts/ci/python_dep_audit.py:49` defines `CONTAINER_PIDS_LIMIT: Final[str] = "256"`.
   - `scripts/ci/python_dep_audit.py:637-693` (`build_osv_scan_cmd`) adds `--cap-drop=ALL` (`L658`) and `--pids-limit=256` (`L659`) alongside `--rm`, `--security-opt=no-new-privileges:true`, `--read-only`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, `-e HOME=/tmp`, and `:ro` mount / `--volumes-from <hostname>:ro`.
   - `scripts/ci/python_dep_audit.py:273-343` (`_validate_dep_list` and `_validate_optional_dependencies`) normalize `dependencies[].extra` items and `optional-dependencies` keys with `normalize_package_name` and fail closed on duplicate keys after PEP 503 normalization.

5. **Negative Regression Test Coverage:** **PASS**
   - `scripts/tests/test_python_dep_audit.py:378-386`: duplicate normalized `optional-dependencies` key (`my_extra` vs `my-extra`) rejected.
   - `scripts/tests/test_python_dep_audit.py:416-463`: PEP 503 extra traversal (`Async_Mode` -> `async-mode` / `async.mode`) passes while unused extras remain excluded.
   - `scripts/tests/test_python_dep_audit.py:481-539`: negative cases for `-r`, `-c`, `hg+`, `svn+`, `bzr+`, `file:///`, `file:./`, `# comment \`, inline `# note \`, nested `# nested comment \`, `U+2028`, and `U+2029` (including `allow_newlines=True`).
   - `scripts/tests/test_python_dep_audit.py:615-625`: asserts `--cap-drop=ALL` and `--pids-limit=256` in `build_osv_scan_cmd` output.
   - `scripts/tests/test_python_dep_audit.py:1430-1508`: tests missing executable (`FileNotFoundError`), `TimeoutExpired` in both `_default_runner` and `run_python_dep_audit`, clean exit `1` from `main()`, and exit `1` on an unwaived vulnerability finding.

6. **Diff Scope, Proof Artifacts, and Live CI Verification:** **PASS**
   - `docs/qa/KAN-915/git-diff.patch` (2788 lines): strictly 4 files (`.forgejo/workflows/ci.yml` lines 60-85 inside `license-gate` only, `scripts/ci/python_dep_audit.py`, `scripts/tests/test_ci_workflow.py` adding `test_forgejo_license_gate_wires_python_dep_audit_and_cleanup`, and `scripts/tests/test_python_dep_audit.py`). Zero `drain_cancelled_gate_queue` hunks or references.
   - `docs/qa/KAN-915/unit-test-results.txt`: `# HEAD=259241c782bfd8a8dbe35fd685b24af31b6f6682`, `-W error`, `34 passed in 5.37s`, `EXIT=0`. Coverage is `705 Stmts, 4 Miss, 276 Branch, 8 BrPart, Cover 99%` (`(701 + 268) / 981 = 98.78%`, exceeding `>= 95.0%`).
   - `docs/qa/KAN-915/build-check.txt`: `# HEAD=259241c782bfd8a8dbe35fd685b24af31b6f6682`; `ruff check`, `ruff format --check`, `mypy`, `scripts.check_no_dashes --all`, `secret_scan_gate.py --full-history`, `make -C /home/adamoutler/kanban license` (`SUMMARY python=120 node=1 violations=0`), digest-pinned `rhysd/actionlint@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9`, `kanban-ci-base:latest` `uv 0.13.7` `uv export --no-annotate` (`594` lines), live `python3 scripts/ci/python_dep_audit.py` (`0 unwaived, 1 waived via OpenVEX`), `docker buildx imagetools inspect ghcr.io/google/osv-scanner:v2.8.1` (`sha256:d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612`), and live Forgejo Run `1342` `license-gate` job `5198` (`status: "success"`, `SUMMARY python=120 node=1 violations=0`, `OSV-Scanner Python dependency audit passed (0 unwaived, 1 waived via OpenVEX)`, `rm -rf .ci-tmp/py-dep-audit`, `Job succeeded`) all exited `0`.
   - `docs/qa/KAN-915/message-to-reality-checker.md`: `40` lines (`< 95`), accurate code/base SHAs, zero `Pending` placeholders.
   - `docs/qa/KAN-915/ui-specialist-review.md`: `N/A - Non-UI CI Gate Ticket`.
   - `docs/qa/KAN-915/changed-files-manifest.txt`: lists and SHA-256 hashes all `10` files (all 4 diffed files plus all 6 `docs/qa/KAN-915/` artifacts).

## Non-Blocking Handoff Notes
- After writing this Round 3 review to `docs/qa/KAN-915/api-specialist-review.md`, update `docs/qa/KAN-915/message-to-reality-checker.md:9` to reference Round 3 `APPROVED` at `1f59dbbdc74fc5eec6d8663efcaf01ad6405b9b6` (code SHA `259241c782bfd8a8dbe35fd685b24af31b6f6682`), and refresh SHA-256 digests for `docs/qa/KAN-915/api-specialist-review.md` and `docs/qa/KAN-915/message-to-reality-checker.md` in `docs/qa/KAN-915/changed-files-manifest.txt`.
- Optional: Turn-1 rows `scripts/ci/python_dep_audit.py#L761-L934` (`174` lines) and `scripts/tests/test_python_dep_audit.py#L1332-L1508` (`177` lines) exceed 95 lines and can be split into two sub-ranges each if strict `< 95`-line slices are desired.
- Plain ASCII hyphens only; zero em-dashes or en-dashes.

## Previously Verified Contracts (Still PASS)
- Pure Python 3.12 stdlib + `scripts.ci.run_trivy_gate` helpers (zero new `pyproject.toml`/`uv.lock` deps).
- Fail-closed OSV-Scanner JSON schema parsing (`results[]`, `packages[]`, `package.{name,version,ecosystem}`, `vulnerabilities[]`, `aliases[]`, `affected[].package`, `groups[].ids`) and exit `0`/`1`/unexpected exit handling.
- PyPI-only OpenVEX exact `(ID, package, version)` matching (`finding.ecosystem.lower() == "pypi"`).
- Direct `TrivyGateError` on `config.sandbox_mode != resolved_mode` and `_resolve_contained_path` guards on `lock_path`, `openvex_path`, and `requirements_path`.
