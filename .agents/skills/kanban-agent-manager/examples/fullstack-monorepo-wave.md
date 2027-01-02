# Example: Full-Stack Monorepo Wave (Python + TypeScript/Vite + Dual Remote)

This concrete example adapts the generic `kanban-agent-manager` playbook to a full-stack monorepo using a Python backend, TypeScript/Vite frontend, reverse-proxy edge config, and dual git mirrors (`forgejo` primary + `github` mirror). Treat every repository-specific command below as illustrative; swap in your target repository's actual checks and URLs.

## 1. Test Isolation & `>=95%` Coverage Capture
- Isolate backend database tests via per-test transaction `SAVEPOINT` rollbacks and hermetic local stubs (for example, an in-memory `FixtureLLMProvider` instead of live model APIs).
- Redirect full verbose output directly into `docs/qa/<KEY>/unit-test-results.txt` while printing only the exit code and coverage summary to the builder terminal:
  - Backend example: `pytest --cov=<touched_module> --cov-report=term-missing -W error` (requiring `>=95%` on every new/modified file, `0` warnings, `0` failures).
  - Security / push-protection regression tests (for example, `test_push_protection.py`): run with `-q` and sanitize any synthetic `AKIA...`, `ghp_...`, or high-entropy fixture strings from captured stdout before committing to `docs/qa/<KEY>/`.

## 2. Static & Build Gate (`docs/qa/<KEY>/build-check.txt`)
Capture exit-`0` output for every repository-required static check and build step, for example:
- Python: `ruff`, `mypy`, `lint-imports`, `check-migrations`
- Frontend: `tsc`, `eslint --max-warnings 0`, `vite build`
- Prose/style gate (if configured in that repository): `check_no_dashes --all` (normalize third-party stdout em-dashes such as Vitest worker tips when capturing tool logs)

## 3. Edge-Proxy & Surface-Area Specialist Routing
- When HTTP response headers, CSP rules, CORS, or routing prefixes change, have native `backend-architect` and `security-engineer` inspect edge proxy configs alongside application code (for example, `deploy/caddy/Caddyfile` or `nginx.conf`).
- When UI components or styles change, have `ux-architect` / `ui-designer` inspect post-merge screenshots across `1440x900`, `1024x768`, and `390x844` so cross-ticket CSS regressions are caught before push.
- Pure internal tickets whose spec marks UI and API reviews as `N/A` receive literal stub files (`N/A - Non-UI Ticket`, `N/A - Non-API Ticket`) in `docs/qa/<KEY>/`.

## 4. Dual-Remote Mirror Sync (`forgejo` + `github`) & `ci_run_url`
- When `.forgejo/workflows/ci.yml` sets `cancel-in-progress: true` on `main`, coalesce merges and push once per 4-6 ticket wave.
- Before `ticket-closer` submits any ticket, `@merge-ci` verifies mirror parity so GitHub Push Protection (`GH013`) has not silently left `github/main` behind `forgejo/main`:
  ```bash
  PRIMARY=$(git ls-remote forgejo refs/heads/main | awk '{print $1}')
  MIRROR=$(git ls-remote github refs/heads/main | awk '{print $1}')
  LOCAL=$(git rev-parse HEAD)
  test "$PRIMARY" = "$MIRROR" && test "$MIRROR" = "$LOCAL"
  ```
- Pass that repository's live CI run URL in `verification_proof.ci_run_url` (for example, `https://git.adamoutler.com/<ORG>/<REPO>/actions/runs/<RUN_ID>`).
