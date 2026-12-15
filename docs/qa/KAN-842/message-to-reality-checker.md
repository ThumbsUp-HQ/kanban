## Turn-1 Primary Source Files

| File | Line Range | Purpose |
| :--- | :--- | :--- |
| `deploy/standalone/compose.yaml` | `L1-L29` | Turnkey standalone Docker Compose definition (`image: "${KB_IMAGE:-adamoutler/thumbs-up-kanban:latest}"`, `stop_grace_period: 15s`, `KB_PUBLIC_ORIGIN`, `/run/kanban` tmpfs, Python `urllib.request` `/api/v1/healthz` healthcheck, zero `KB_WEBAUTHN_RP_ID`) |
| `README.md` | `L59-L207` | 3-track Quick Start in 60 Seconds (Option 1 Docker Hub Compose + root `docker-compose.yml` warning + Docker Hub `docker run`, Option 2 GitHub `.git#main` `docker build` + `docker run`, Option 3 local source `docker build` with Git provenance + `docker run`) and First-Boot Claim Flow with newline-safe `printf` `/setup?token=...` URL and origin-specific MFA guidance |
| `deploy/dockerhub/README.md` | `L44-L257` | Option 1 Docker Compose from Docker Hub placed first (`L60-L105`), followed by `docker run` from Docker Hub (`L110-L133`) and GitHub / local source builds (`L135-L176`), newline-safe `printf` `/setup?token=...` flow (`L192-L212`), and `KB_TRUSTED_PROXIES` default fixed to `""` (`L252`); `18,425 / 24,000` bytes, `0` `curl`, `0` relative/`#anchor` links |
| `.forgejo/workflows/ci.yml` | `L531-L570` | `docker-push` checkout `fetch-depth: 0`, `build_meta` provenance step (`git rev-list --count HEAD` + `git show -s --format=%cI HEAD`), and `KB_GIT_COMMIT` / `KB_GIT_COMMIT_COUNT` / `KB_BUILD_TIMESTAMP` `build-args` |
| `scripts/ci/sync_dockerhub_readme.py` | `L22-L24` | Updated `DEFAULT_SHORT_DESCRIPTION` from `24-tool MCP` to `25-tool MCP` (`93 / 100` chars) |
| `kanban/web/src/features/auth/SetupClaimPage.tsx` | `L24-L26,L99-L108,L180-L237,L568-L586` | Aligned `USERNAME_REGEX` (`^[a-z0-9][a-z0-9._-]{2,62}$`, `3-63` chars), `WORKSPACE_SLUG_REGEX` (`^[a-z0-9][a-z0-9-]{1,62}$`, `maxLength={63}`), and underscore-stripping sanitization (`[^a-z0-9-]`) with `kanban/api/v1/auth_setup.py` |
| `kanban/web/src/features/auth/SetupClaimPage.test.tsx` | `L231-L235,L701-L704,L1101-L1255` | Updated `3-63` username assertions and added 4 `KAN-842` unit tests (underscore stripping, 64-char username & invalid slug rejection, plain-HTTP TOTP auto-start, failed clipboard copy); note: repo places this test at `features/auth/SetupClaimPage.test.tsx` rather than `features/auth/__tests__/SetupClaimPage.test.tsx` |
| `kanban/tests/docs/test_first_run_onboarding.py` | `L1-L183` | Positive, negative/security, and CI build-arg parity tests covering standalone Compose, 3-track READMEs, `/setup?token=` flow, `SetupClaimPage` vs `auth_setup.py` parity, zero dashes/curl, and `sync_dockerhub_readme` |

---

# Reality Checker Forensic Verification Packet - KAN-842

**Scope:** 3-Track First-Run Onboarding, Standalone Compose, `/setup` Client/Server Regex Parity, Docker Hub Sync, and CI Build Provenance (`KAN-842`).

## Scoped Definition of Done Traceability

1. **Turnkey Standalone Compose & 3-Track First-Run Onboarding (`deploy/standalone/compose.yaml`, `README.md`, `deploy/dockerhub/README.md`):**
   - `deploy/standalone/compose.yaml` (`L1-L29`) passes `docker compose -f deploy/standalone/compose.yaml config --quiet` and `yaml.safe_load`, using `${KB_IMAGE:-adamoutler/thumbs-up-kanban:latest}`, `container_name: thumbs-up-kanban`, `restart: unless-stopped`, `stop_grace_period: 15s`, `ports: ["8080:8080"]`, `KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-http://localhost:8080}"` (no hardcoded `KB_WEBAUTHN_RP_ID`), `volumes: ["kanban_data:/var/lib/kanban/data"]`, `tmpfs: ["/run/kanban:rw,noexec,nosuid,nodev,size=16m"]`, and Python `urllib.request` `/api/v1/healthz` healthcheck.
   - `README.md` (`L63-L207`) presents Option 1 (Docker Hub Compose + root `docker-compose.yml` warning + Docker Hub `docker run`), Option 2 (direct GitHub `.git#main` `docker build --target standalone` + `docker run ... thumbs-up-kanban:github`), and Option 3 (local source `docker build` with `KB_GIT_COMMIT`/`KB_GIT_COMMIT_COUNT`/`KB_BUILD_TIMESTAMP` + `docker run ... thumbs-up-kanban:local`), all converging on `thumbs-up-kanban` and the shared First-Boot Claim Flow.
   - `deploy/dockerhub/README.md` (`L44-L257`) puts Option 1 Docker Compose first, retains `docker run` and GitHub/local build tracks, fixes `KB_TRUSTED_PROXIES` default to `""` (empty / disabled), validates at `18,425 / 24,000` UTF-8 bytes, and has `0` `curl` substrings and `0` relative/anchor links.
2. **First-Boot Claim URL Flow & Client/Server Validation Parity (`SetupClaimPage.tsx`, `SetupClaimPage.test.tsx`):**
   - Both `README.md` (`L195`) and `deploy/dockerhub/README.md` (`L202`) print the full `/setup?token=...` URL using newline-safe `printf` wrapping `$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)` and document `http://localhost:8080` (Passkeys + TOTP) vs `127.0.0.1` / `http://<LAN_IP>:8080` (Authenticator App / TOTP) vs HTTPS FQDN reverse proxies.
   - `SetupClaimPage.tsx` enforces `USERNAME_REGEX = /^[a-z0-9][a-z0-9._-]{2,62}$/` (`3-63` chars), `WORKSPACE_SLUG_REGEX = /^[a-z0-9][a-z0-9-]{1,62}$/`, `maxLength={63}`, and `replace(/[^a-z0-9-]/g, '')` matching `kanban/api/v1/auth_setup.py`.
3. **CI Provenance & Docker Hub Sync (`ci.yml`, `sync_dockerhub_readme.py`):**
   - `.forgejo/workflows/ci.yml` (`docker-push`) checks out with `fetch-depth: 0`, computes `git_commit_count` + `build_timestamp`, and passes `KB_GIT_COMMIT`, `KB_GIT_COMMIT_COUNT`, and `KB_BUILD_TIMESTAMP` in `build-args`.
   - `scripts/ci/sync_dockerhub_readme.py` updates `DEFAULT_SHORT_DESCRIPTION` to `25-tool MCP` (`93 / 100` chars).
4. **Unit Tests & Coverage (`docs/qa/KAN-842/unit-test-results.txt`):**
   - `uv run pytest -W error kanban/tests/docs/test_first_run_onboarding.py kanban/tests/docs/ scripts/tests/test_sync_dockerhub_readme.py scripts/tests/test_ci_workflow.py --cov=scripts.ci.sync_dockerhub_readme --cov=kanban.tests.docs.test_first_run_onboarding --cov-branch --cov-report=term-missing -v` -> **85 passed in 7.52s** (`0` warnings; `100%` coverage on `test_first_run_onboarding.py`, `97%` on `sync_dockerhub_readme.py`, `98%` combined). Also ran full `kanban/tests/docs/` + `scripts/tests/` -> **257 passed in 35.65s**.
   - `pnpm --dir kanban/web test:unit SetupClaimPage --coverage --coverage.include=src/features/auth/SetupClaimPage.tsx` -> **28 passed** (`97.6%` stmts, `95.58%` branches, `95.74%` funcs, `100%` lines on `SetupClaimPage.tsx`).
5. **Build, Type, Lint, Compose & Actionlint (`docs/qa/KAN-842/build-check.txt`):**
   - `make check`, `make compose-check`, `docker compose -f deploy/standalone/compose.yaml config`, `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web build`, `sync_dockerhub_readme --dry-run`, `scripts.check_no_dashes`, and `actionlint -config-file .github/actionlint.yaml .forgejo/workflows/ci.yml` all exit `0`.
6. **Zero-Mock Playwright Verification (`docs/qa/KAN-842/screenshots/`):**
   - `desktop-setup-claim-1440x900.png` (Light, `1440x900`)
   - `desktop-setup-claim-dark-1440x900.png` (Dark, `1440x900`)
   - `tablet-setup-claim-1024x768.png` (Light, `1024x768`)
   - `mobile-setup-claim-390x844.png` (Light, `390x844`)
   - Captured against real `uvicorn kanban.app:create_app` + PostgreSQL (`kanban_template` clone) + real built `kanban/web/dist`, verifying `/setup?token=...` history replacement to `/setup` and live workspace slug sanitization (`my_team` -> `myteam`).
7. **Specialist Reviews:**
   - `docs/qa/KAN-842/ui-specialist-review.md` (`Status: APPROVED`, `ux-architect-842` read-only audit)
   - `docs/qa/KAN-842/api-specialist-review.md` (`Status: APPROVED`, client/server contract parity verified)
