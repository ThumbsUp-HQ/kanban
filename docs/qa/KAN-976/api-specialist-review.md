Verdict: APPROVED
Branch Commit Audited: 96081a611 (feat/KAN-976 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-976/changed-files-manifest.txt)

Round-2 re-check verified all remediation items:
1. `.forgejo/workflows/release.yml`:
   - `py-unit-fast` (lines 179-199) and `release-db-gate` (lines 331-347) now export `.coverage.${CI_JOB_NAME}` shards to `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/` with `--cov=database --cov=kanban --cov=mcp --cov=agent --cov=scripts --cov-branch --cov-report=`.
   - `web-unit` (lines 285-286) exports `lcov.info` to the shared `/ci-cov/...` directory.
   - `coverage-gate` (lines 488-505) checks non-empty shards and `lcov.info`, executes `coverage combine --keep`, enforces `coverage report --fail-under=95`, and cleans up with `if: always()`.
2. `scripts/release/publish_github_release.py` (line 875): `HTTPError` handler now bounds reads via `exc.read(MAX_RESPONSE_BYTES)` before slicing `[:500]`.
3. `docs/qa/KAN-976/unit-test-results.txt` & `changed-files-manifest.txt`: command explicitly shows `-W error`, 91 passed in 58.04s, 97% total coverage (98%/99%/96%), `--verify-pub-only` EXIT=0, and manifest digests are refreshed.

All KAN-976 security findings are resolved.
