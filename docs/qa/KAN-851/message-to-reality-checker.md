# KAN-851 Verification Proof Packet (`b-851`)

## Scope Summary
- **Ticket:** `KAN-851` (`[KB-TRUST-DASH-CUTOVER-12] Add Dash Stale Repo Auditor/Pruner (AI/thumbs-up-kanban), Secret Log Scrubbing & Forgejo 7-Secret Readiness Checklist`)
- **Screenshots:** `N/A - Non-UI Ticket` (CLI cutover auditor/pruner, CI log upload hardening, CI/release documentation, and unit/doc tests; zero UI/frontend changes)
- **Implementation Summary:**
  1. **Stdlib-Only Cutover Auditor, Strict 4-Host HTTPS Allowlist & 2-Step Dash Pruner (`scripts/ci/audit_ci_cutover.py`):**
     - **4-Host HTTPS Allowlist & Redirect Guard (`validate_https_url`, `_StrictHTTPSRedirectHandler`):** Enforces `scheme == "https"`, rejects embedded userinfo (`username`/`password`), rejects explicit non-default ports, confines hostnames strictly to `{"dash.hackedyour.info", "hub.docker.com", "sonarcloud.io", "api.github.com"}`, blocks cross-host and `http://` redirects, and strips `Authorization` across host boundaries.
     - **7-Secret Scrubbing (`scrub_secrets`, `os.environ`-Only Credentials):** Reads `DASH_TOKEN`, `SONAR_TOKEN`, `DOCKERHUB_TOKEN`, `DOCKERHUB_README_TOKEN`, `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`, and `GITHUB_RELEASE_TOKEN` / `GITHUB_TOKEN` strictly from `os.environ` (zero CLI secret flags) and redacts env values, multiline/CRLF/escaped PEM private key blocks, `Bearer` headers, and token prefixes (`ghp_`, `github_pat_`, `dckr_pat_`, `squ_`, `kb_*_`) to `[REDACTED]`.
     - **Offline Cutover Check (`--offline` / `--check-workflows` + `--json-out <repo-rel-path>`):** Scans `.forgejo/workflows/*.yml`, `scripts/ci/*`, `scripts/release/*`, `README.md`, `deploy/dockerhub/README.md`, and `docs/*.md` (excluding `docs/tickets/` and `docs/qa/`), distinguishes active retired Forgejo URL/query/slug leaks from documented `--prune-stale-dash-repo AI/thumbs-up-kanban` remediation instructions (0 leaks on the live repository), and enforces `--json-out` containment (`is_relative_to(repo_root.resolve(strict=True))`, symlink rejection across parent chain, `.git/*` and `.env*` refusal).
     - **Live Probes & 2-Step Confirmed Pruner (`--probe-dash`, `--probe-all`, `--fail-on-stale`, `--prune-stale-dash-repo ... --confirm-prune`):** Probes Dash `/api/status` plus Docker Hub, SonarQube Cloud, and GitHub Releases; refuses protected canonical slugs (`ThumbsUp-HQ/kanban`, `Updates/thumbs-up-kanban/main`, case-insensitive and `.git`-normalized) with `CutoverSecurityError(ValueError)`; refuses execution without `--confirm-prune`; and executes `DELETE https://dash.hackedyour.info/api/repos` followed by `GET /api/status` readback verification.
  2. **Hardened CI Log Uploader (`scripts/ci/upload_dash_log.sh`):**
     - Validates `DASH_ENDPOINT` (`https://dash.hackedyour.info` plus loopback `127.0.0.1`/`localhost`/`[::1]` test fixtures) without `-L` (`--max-redirs 0`), supports optional `CI_WORKFLOW_ID` validated against `^[a-zA-Z0-9._-]+$` (defaulting to `ci.yml`), and expands `_scrub_log_stream` to redact all 7 Forgejo secrets including multiline/escaped `COSIGN_PRIVATE_KEY` PEM blocks.
  3. **7-Secret Forgejo Cutover Readiness Checklist (`docs/CI.md`, `docs/ENGINEERING_AND_RELEASE_PROCESS.md`):**
     - Documented all 7 Forgejo secrets (`DASH_TOKEN`, `SONAR_TOKEN`, `DOCKERHUB_TOKEN`, `DOCKERHUB_README_TOKEN`, `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`, `GITHUB_RELEASE_TOKEN`), `CI_WORKFLOW_ID`, and `scripts/ci/audit_ci_cutover.py` commands using plain ASCII hyphens only and zero forbidden runner/internal hostnames in `docs/ENGINEERING_AND_RELEASE_PROCESS.md`.

## Turn-1 Primary Source Files

| File | Modified Line Ranges | Purpose |
| :--- | :--- | :--- |
| `scripts/ci/audit_ci_cutover.py` | `L1-L902` | Stdlib-only cutover auditor, 4-host HTTPS redirect guard, 7-secret scrubber, `--json-out` containment, live probes, and 2-step Dash pruner. |
| `scripts/ci/upload_dash_log.sh` | `L1-L224` | `DASH_ENDPOINT` validation, `--max-redirs 0`, optional `CI_WORKFLOW_ID` validation, and 7-secret + multiline PEM stream redaction. |
| `docs/CI.md` | `L1-L186` | Document `CI_WORKFLOW_ID`, `audit_ci_cutover.py` usage, and the 7-Secret Forgejo Cutover Readiness Checklist. |
| `docs/ENGINEERING_AND_RELEASE_PROCESS.md` | `L1-L226` | Add the 7-Secret Forgejo Cutover Readiness Checklist and `audit_ci_cutover.py` operator commands (zero internal hostnames/dashes). |
| `scripts/tests/test_audit_ci_cutover.py` | `L1-L655` | Unit tests covering 4-host HTTPS allowlist, redirect blocking, 7-secret/PEM scrubbing, `--json-out` containment, offline leak detection, live probes, and 2-step pruner guards (`98%` branch+line coverage). |
| `scripts/tests/test_upload_dash_log.py` | `L1-L221` | Behavior tests for `DASH_ENDPOINT` rejection, `CI_WORKFLOW_ID` validation, and 7-secret + PEM log scrubbing. |
| `kanban/tests/docs/test_engineering_process_docs.py` | `L1-L292` | Verify the 7-Secret Forgejo Cutover Readiness Checklist and `audit_ci_cutover` docs alongside existing security hygiene and GFM anchor checks. |

## Proof Artifacts
- `docs/qa/KAN-851/unit-test-results.txt` - Unedited `pytest -W error -q` output (`22 passed` in target suite with `98%` branch+line coverage on `scripts/ci/audit_ci_cutover.py`; `33 passed` in `test_ci_workflow.py` and `test_github_workflows.py`).
- `docs/qa/KAN-851/build-check.txt` - Unedited `ruff check .`, `ruff format --check .`, `mypy` (`1884` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`, `audit_ci_cutover --offline --json-out`, and `bash -n scripts/ci/upload_dash_log.sh` outputs.
- `docs/qa/KAN-851/cutover-audit-report.json` - Live repository `--offline` cutover audit JSON output (`"status": "passed"`, `"leak_count": 0`, `34` files scanned).
- `docs/qa/KAN-851/git-diff.patch` - Unified diff of all 7 owned source, doc, and test files.
- `docs/qa/KAN-851/api-specialist-review.md` - Explicit N/A marker (non-API CI/CLI/docs ticket).
- `docs/qa/KAN-851/ui-specialist-review.md` - Explicit N/A marker (`N/A - Non-UI Ticket`).
- `docs/qa/KAN-851/changed-files-manifest.txt` - Verified SHA-256 checksum manifest (`sha256sum -c`).
