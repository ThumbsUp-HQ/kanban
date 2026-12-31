# API & CI/CD Security Architecture Specialist Review - KAN-972

**Ticket:** KAN-972 (`[SEC-CICD-001]` Restrict `trusted-push` Runner `inferrence1` to `main` and Fail Closed in `with_ci_base.sh`)
**Reviewer:** backend-architect (Native Custom Subagent)
**Commit Audited:** `b595616a82128c7a9a695a0351bcf7632251a256`
**Verdict: APPROVED**

## Executive Summary

All Round-1 audit findings and `[SEC-CICD-001]` requirements are cleanly resolved at commit `b595616a82128c7a9a695a0351bcf7632251a256`. Privileged `trusted-push` execution, `runs-on: ["inferrence1"]`, `DASH_TOKEN` log uploads, and `coverage-gate` (`kanban-ci-cov` shared volume access) are strictly confined to `push` events on `refs/heads/main` without breaking normal `main` builds, Dash uploads, coverage aggregation, or `docker-push`. Non-`main` pushes and `pull_request` runs route to `["ephemeral-pr-sandbox"]`, extract both `run_and_log.sh` and Python security gates from `PR_BASE_SHA` under `python3 -I -B`, enforce SHA-bound `ci:ok:<head.sha>` fork approvals with `synchronize` label revocation, and run inside fail-closed, capability-restricted, read-only `with_ci_base.sh` containers.

## Requirement-by-Requirement Verification

1. **Main-Only `trusted-push`, `inferrence1`, `DASH_TOKEN` & `coverage-gate` Routing (`.forgejo/workflows/ci.yml:1-47, 667-794`, `.github/actionlint.yaml:1-5`, `docs/CI.md:1-12`) - PASS**
   - Preserves `on.push.branches: ["**"]` with zero `tags:` or `tags-ignore:` keys (`ci.yml:3-8`), keeping Forgejo push triggers intact while adding `pull_request.types: [opened, synchronize, reopened, labeled, unlabeled]`.
   - Restricts `CI_RUNNER_SANDBOX_MODE=trusted-push` (`ci.yml:15`), `runs-on: ["inferrence1"]` (`ci.yml:25, 49, 117, 169, 198, 228, 273, 319, 368, 412, 452, 502, 669, 718`), `DASH_TOKEN` upload steps (`if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'`), and `coverage-gate` (`ci.yml:668`) exclusively to `refs/heads/main` pushes.
   - Scopes `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}` paths and `docker-build` image tags (`kanban:runtime-slim-${GITHUB_SHA}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}`) per run attempt (`ci.yml:134-135, 215-216, 248-249, 293-294, 339-340, 524-543, 677-691`) to eliminate cross-run tampering.

2. **SHA-Bound Fork PR Approval, `clear-stale-ci-approval` & Trusted `PR_BASE_SHA` Gate Extraction (`.forgejo/workflows/ci.yml:26, 72-104, 460-489, 546-581, 592-664`) - PASS**
   - Replaces unpinned `ci:approved` checks with `github.event.action != 'synchronize' && contains(github.event.pull_request.labels.*.name, format('ci:ok:{0}', github.event.pull_request.head.sha))` across all PR-eligible jobs.
   - `clear-stale-ci-approval` (`ci.yml:592-664`) runs on `["ephemeral-pr-sandbox"]` without `actions/checkout` or `DASH_TOKEN`, validates `PR_NUMBER`, `HEAD_SHA`, and `FORGEJO_REPO`, rejects `[[:cntrl:]]` in `GH_TOKEN`, escapes `\` and `"` before writing `0600` `curl_cfg` (`ci.yml:614-621`), and deletes stale `ci:approved*` / non-current `ci:ok:*` labels.
   - All three `pull_request` security gates (`python_dep_audit.py` at `ci.yml:72-100`, `secret_scan_gate.py` at `ci.yml:462-488`, and `run_trivy_gate.py` at `ci.yml:548-580`) regex-validate 40-hex `PR_BASE_SHA`, extract `${PR_BASE_SHA}:scripts/ci/run_and_log.sh` + gate scripts + `security/openvex.json` / `.secret-scan-baseline.json` into a temporary `${TRUSTED_DIR}`, and invoke `"${TRUSTED_DIR}/scripts/ci/run_and_log.sh"` with `python3 -I -B "${TRUSTED_DIR}/scripts/ci/<gate>.py"`, neutralizing untrusted workspace wrappers, `sys.path[0]`, `PYTHONPATH`, and bytecode injection.

3. **Fail-Closed Sandbox Selection & Container Isolation (`scripts/ci/with_ci_base.sh:1-224`, `scripts/ci/local_parallel_gate.py:92-128`) - PASS**
   - Validates CI metadata tokens and path variables against strict allowlist regexes (`with_ci_base.sh:10-65`) and defaults `_IS_UNTRUSTED_PR=1` fail-closed (`L69-L76`) whenever `GITHUB_EVENT_NAME=pull_request` or `CI_RUNNER_SANDBOX_MODE` is unknown/unset in CI.
   - Removes `|| docker image inspect "${IMAGE_TAG}"` build-error masking (`_do_build` at `L93-L101`), scopes untrusted PR image tags to `kanban-ci-base-pr:${LOCK_HASH}-${PR_SCOPE}` (`L79-L84`), and isolates untrusted `/ci-cov` and `/locks` mounts under `${WORKDIR_PATH}/.ci-tmp/` (`L197-L202`) without `--volumes-from` (`L216-L220`).
   - Hardens both lock helper (`L131-L139`) and worker container (`L170-L195`) with `--read-only`, `--cap-drop=ALL` (`--cap-add=DAC_OVERRIDE` on worker so rootful runner `uid=0` can write artifacts into non-root `0755` `WORKDIR_PATH`), `--security-opt=no-new-privileges:true`, `--pids-limit`, tmpfs mounts (`/tmp`, `/run`, `/root`, `/var/tmp`), anonymous writable `/opt/ci-venv` and `/opt/ci-cache/pnpm-store` volumes, and `PATH` appending (`L221`) instead of overwriting `/usr/bin/ssh-keygen`.
   - Synchronizes `scripts/ci/local_parallel_gate.py` shard targets (`mcp/tests/surfaces/test_manage_access_policies_lemmas.py`) with `ci.yml`.

4. **Unit Test Coverage, Full-Workspace Static Checks & QA Evidence Bounds - PASS**
   - `docs/qa/KAN-972/unit-test-results.txt` (`L1-L18`): `553 passed in 52.16s` under `pytest -W error`, with `98%` branch coverage on `scripts/ci/local_parallel_gate.py`.
   - `docs/qa/KAN-972/build-check.txt` (`L1-L21`): `bash -n`, `shellcheck`, SHA-pinned `actionlint`, and full-workspace `uv run ruff check .`, `uv run ruff format --check .` (`4926` files), `uv run mypy` (`1940` files), and `uv run python -m scripts.check_no_dashes --all` all exited `0`.
   - Every `file:start-end` citation in `docs/qa/KAN-972/message-to-reality-checker.md` (`L8-L12`, `391` Turn-1 lines `<= 420`) is verified within actual file line bounds (`<= wc -l`).
