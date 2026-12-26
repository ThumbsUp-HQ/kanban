# API & Backend Architecture Specialist Gate Review - KAN-851

- **Ticket:** KAN-851 (`[KB-TRUST-DASH-CUTOVER-12] Add Dash Stale Repo Auditor/Pruner (AI/thumbs-up-kanban), Secret Log Scrubbing & Forgejo 7-Secret Readiness Checklist`)
- **Reviewed Commit:** `e6a3a0391a25c017387b4082777d89e1993b0ac0`
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-851-10b089fc`
- **Reviewer:** `backend-architect` (Native Read-Only Subagent)

---

## 1. Scope & Security Architecture Audit

### 1.1 Hardened CI Cutover Auditor & Stale Dash Repo Pruner (`scripts/ci/audit_ci_cutover.py`)
- **Zero-Dependency Stdlib Implementation (`lines 7-22`):** Uses Python 3.12 standard library modules only (`argparse`, `json`, `os`, `re`, `sys`, `urllib.*`, `dataclasses`, `datetime`, `pathlib`) with zero third-party runtime dependencies.
- **Strict 4-Host HTTPS Allowlist & Redirect Confinement (`lines 28-35, 242-293`):**
  - `validate_https_url()` enforces `scheme == "https"`, rejects control/whitespace characters, rejects embedded `username`/`password` userinfo, rejects explicit non-default ports, and restricts outbound requests strictly to `{"dash.hackedyour.info", "hub.docker.com", "sonarcloud.io", "api.github.com"}`.
  - `_StrictHTTPSRedirectHandler` validates every redirect target against `validate_https_url()`, blocks cross-host redirects and `http://` scheme downgrades, and strips `Authorization` headers before raising `CutoverSecurityError` (`ValueError` subclass).
- **7-Secret & Multiline PEM Scrubbing (`lines 55-103, 216-240`):**
  - `scrub_secrets()` redacts multiline PEM private key blocks first, followed by `Authorization: Bearer` / `token` headers, known credential prefixes (`ghp_*`, `github_pat_*`, `dckr_pat_*`, `squ_*`, `kb_*`), and all 7 Forgejo secrets (`DASH_TOKEN`, `SONAR_TOKEN`, `DOCKERHUB_TOKEN`, `DOCKERHUB_README_TOKEN`, `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`, `GITHUB_RELEASE_TOKEN`, plus `GITHUB_TOKEN`) across raw, stripped, CRLF-normalized, and `\n`-escaped forms sorted longest-first.
  - Applied uniformly to JSON report files, CLI stdout/stderr, and `HTTPError`/`URLError` exception bodies (`lines 317-325, 818, 886-889`).
- **Path Containment & Symlink Rejection on `--json-out` (`lines 335-389`):**
  - `validate_json_out_path()` rejects absolute paths, `..` traversal, control characters, any symlink component along the path (`_reject_symlink_chain`), targets escaping `repo_root.resolve(strict=True)`, `.git/*`, `.env*`, and directory targets.
- **Offline Cutover Scan & Remediation Context Separation (`lines 435-565`):**
  - `run_offline_audit()` scans `.forgejo/workflows/*.yml`, `scripts/ci/*`, `scripts/release/*`, `README.md`, `deploy/dockerhub/README.md`, and `docs/*.md` (34 files verified in `docs/qa/KAN-851/cutover-audit-report.json` with `leak_count: 0`), flagging any active retired URL or `owner=AI&repo=thumbs-up-kanban` query unconditionally while allowing documented `--prune-stale-dash-repo` remediation examples in `docs/CI.md` and `docs/ENGINEERING_AND_RELEASE_PROCESS.md`.
- **2-Step Confirmed Stale Dash Repo Pruner (`lines 46-53, 392-432, 720-776`):**
  - `normalize_and_validate_prune_slug()` normalizes trailing slashes and `.git` suffixes and fails closed with `CutoverSecurityError` (`ValueError`) on `PROTECTED_CANONICAL_SLUGS` (`thumbsup-hq/kanban`, `thumbsup-hq/kanban.wiki`, `updates/thumbs-up-kanban/main`, `updates/thumbs-up-kanban`) regardless of letter case.
  - `prune_stale_dash_repo()` refuses destructive execution unless `confirm_prune=True` (`--confirm-prune`), reads `DASH_TOKEN` strictly from `os.environ` (zero secret CLI flags), validates `provider`, issues `DELETE https://dash.hackedyour.info/api/repos`, and performs post-delete `GET /api/status` readback verification.

### 1.2 Hardened Dash Log Uploader (`scripts/ci/upload_dash_log.sh`)
- **Endpoint, Redirect & Workflow-ID Hardening (`lines 42-53, 66, 141, 163`):**
  - Enforces `DASH_ENDPOINT` allowlisting (`https://dash.hackedyour.info`, plus loopback `http://127.0.0.1|localhost|[::1]` strictly for hermetic local unit tests) and passes `--max-redirs 0` to `curl` on both `GET` and `POST`.
  - Validates optional `CI_WORKFLOW_ID` against `^[a-zA-Z0-9._-]+$` (defaulting cleanly to `ci.yml` and exiting `64` on malformed input) while preserving `flock`-serialized `(repo, sha)` append semantics and best-effort `exit 0` resilience.
- **Expanded Stream Redaction (`lines 77-130`):**
  - `_scrub_log_stream` strips multiline PEM private keys (`COSIGN_PRIVATE_KEY`), all 7 Forgejo secrets (including CRLF and `\n`-escaped variants), `Bearer` headers, and provider PAT prefixes before any log bytes leave the runner.

### 1.3 Forgejo 7-Secret Readiness Checklist & Doc Hygiene (`docs/CI.md`, `docs/ENGINEERING_AND_RELEASE_PROCESS.md`)
- Both documents define the complete 7-secret table (`DASH_TOKEN`, `SONAR_TOKEN`, `DOCKERHUB_TOKEN`, `DOCKERHUB_README_TOKEN`, `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`, `GITHUB_RELEASE_TOKEN`), workflow/script consumers, `trusted-push` vs `ephemeral-pr-sandbox` secret isolation, and the 3-command `audit_ci_cutover` verification and 2-step stale Dash pruning runbook.
- `docs/ENGINEERING_AND_RELEASE_PROCESS.md` retains all 5 mandatory H2 headings with zero RFC-1918 private IPs, zero internal hostnames, zero broken GFM anchors (`check_docs_taxonomy` 0 violations), and zero Unicode dashes.

---

## 2. Test & Build Evidence Audit

- `docs/qa/KAN-851/unit-test-results.txt`:
  - **22 passed** across `scripts/tests/test_audit_ci_cutover.py`, `scripts/tests/test_upload_dash_log.py`, and `kanban/tests/docs/test_engineering_process_docs.py` with **98% statement/branch coverage** on `scripts/ci/audit_ci_cutover.py` (exceeding the `>= 95%` threshold), plus **33 passed** across related CI and GitHub workflow isolation regression suites.
- `docs/qa/KAN-851/build-check.txt` & `docs/qa/KAN-851/cutover-audit-report.json`:
  - `ruff check .`, `ruff format --check .`, `mypy` (1,884 source files), `lint-imports` (2/2 contracts kept), `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`, `audit_ci_cutover --offline` (`status: "passed"`, `leak_count: 0` across 34 files), and `bash -n scripts/ci/upload_dash_log.sh` all exited `0`.

Verdict: APPROVED
