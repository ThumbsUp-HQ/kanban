## Turn-1 Primary Source Files

| File | Line Range | Purpose |
| :--- | :--- | :--- |
| `README.md` | `L36` | Added `[Engineering & CI/CD](#how-we-engineer-and-certify-every-commit)` to the top Quick-Jump navigation bar |
| `README.md` | `L339-L400` | Added `## How We Engineer and Certify Every Commit` (Primary Forgejo vs GitHub mirror rationale, `flowchart LR` Mermaid pipeline with quoted labels, 5-row System of Record & Public Proof matrix, runnable `### Verify Release and Container Integrity` commands, and collapsible 12-job Forgejo CI `<details>` breakdown) |
| `docs/ENGINEERING_AND_RELEASE_PROCESS.md` | `L1-L204` | Comprehensive engineering, Shift-Left (`make check-parallel`), `FORCE RLS` (`kanban_app` `NOBYPASSRLS`) test isolation, 12-job CI + Dash telemetry, Dual-Gate `Reality Checker` QA, tag-driven Cosign/SBOM release promotion, and stateless SemVer vs. stateful `.kbbak` (`KBBAK1`) rollback reference |
| `kanban/tests/docs/test_engineering_process_docs.py` | `L1-L283` | All 4 required verification tests (README section + Mermaid + links + 5-row matrix + 12 shards, `ENGINEERING_AND_RELEASE_PROCESS.md` 5 mandatory headings + contracts, zero private IPs / internal hostnames / dead GH Actions / Unicode dashes, `check_docs_taxonomy` GFM anchor & relative-link boundary checks) |

---

# Reality Checker Forensic Verification Packet - KAN-837

**Scope:** Non-Web-App Repository Documentation Ticket (`N/A` for live browser Playwright screenshots; `ux-architect` IA/anti-fatigue/Mermaid/link-discoverability review included in `docs/qa/KAN-837/ui-specialist-review.md`; `api-specialist-review.md` records `N/A - Non-Web-App Repository Documentation Ticket`).

## Scoped Definition of Done Traceability

1. **README Engineering, CI/CD & Primary Git Transparency Section (`README.md:36, 339-400`):**
   - Quick-Jump navigation bar (`L36`) exposes `[Engineering & CI/CD](#how-we-engineer-and-certify-every-commit)`.
   - `## How We Engineer and Certify Every Commit` sits immediately after `## System Architecture` (`L203-L222`) and before `## Local Development and CLI Validation` (`L291`).
   - Documents self-hosted Forgejo (`https://git.adamoutler.com/ThumbsUp-HQ/kanban`) as primary Git + CI origin vs. `github.com/ThumbsUp-HQ/kanban` as a synchronized public code and release mirror with GitHub Actions disabled (`KAN-627`).
   - Includes a valid 6-node `mermaid` `flowchart LR` pipeline (`L230-L237`) with quoted special-character node labels and zero HTML tags.
   - Includes the 5-row `### System of Record & Public Proof` matrix (`L239-L247`) linking to Forgejo Repo/Actions, Dash CI (`https://dash.hackedyour.info`), `./.forgejo/workflows/ci.yml`, SonarQube Cloud (`https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban`), `./docs/GATELAB_EVALUATION.md`, `./docs/ENGINEERING_AND_RELEASE_PROCESS.md`, GitHub Releases (`https://github.com/ThumbsUp-HQ/kanban/releases`), and Docker Hub (`https://hub.docker.com/r/adamoutler/thumbs-up-kanban`).
   - Includes runnable `### Verify Release and Container Integrity` commands (`L249-L269`) verifying `SHA256SUMS.txt`, `thumbs-up-kanban-${VERSION}-sbom.cdx.json`, `sha256sum -c SHA256SUMS.txt`, and authenticated `/api/v1/system/about` (`openapi_bundle_hash`, `frontend_bundle_hash`, `git_commit`, `version`) and `/api/v1/system/sbom` queries.
   - Collapses all 12 Forgejo CI shards (`lint-type`, `license-gate`, `web-check-build`, `web-unit`, `py-unit-fast`, `py-db-tests`, `py-kanban-api`, `py-kanban-core`, `coverage-gate`, `stride-security-gate`, `perf-budgets`, `docker-build`) inside `<details>` (`L271-L287`).
2. **Comprehensive Engineering & Release Reference (`docs/ENGINEERING_AND_RELEASE_PROCESS.md:1-204`):**
   - Covers all 5 mandatory headings: `Primary Forgejo Git & Mirror Topology` (`L14`), `12-Job CI & Dash Telemetry` (`L34`), `Dual-Gate Forensic QA Protocol` (`L86`), `Tag-Driven Release & SBOM Verification` (`L109`), and `Rollback Procedures` (`L158`).
   - Documents Shift-Left gates (`make check-parallel`), non-superuser `kanban_app` (`NOBYPASSRLS`) `FORCE ROW LEVEL SECURITY` isolation, specialist reviews, `docs/qa/<TICKET_ID>/` packets, `GATELAB` + Clean-Room `Reality Checker`, Forgejo -> Dash -> SonarQube Cloud -> GitHub Releases -> Docker Hub + Cosign (`cosign.pub`) flow, and stateless SemVer vs. stateful encrypted `.kbbak` (`KBBAK1`) rollback preserving `MASTER_KEK` and `KB_AUTH_PEPPER`.
   - Zero RFC-1918 private IPs, zero internal pre-production hostnames (`k.hackedyour.info`, `inferrence1`), zero dead GitHub Actions URLs, and zero Unicode em/en-dashes.
3. **Unit Tests & Coverage (`docs/qa/KAN-837/unit-test-results.txt`):**
   - `uv run pytest -W error kanban/tests/docs/ scripts/tests/test_ci_workflow.py --cov=kanban.tests.docs --cov-report=term-missing -v` exited `0` (`70 passed in 7.16s`, `0` warnings).
   - Coverage across `kanban/tests/docs/`: `99%` total (`test_engineering_process_docs.py` `98%`, `test_readme_trust_badges.py` `100%`, `test_check_docs_taxonomy.py` `99%`, `test_wiki_media_audit.py` `98%`).
4. **Build, Type, Lint, Taxonomy & Dash Hygiene (`docs/qa/KAN-837/build-check.txt`):**
   - `make check` (`ruff check .`, `ruff format --check .`, `mypy` across `1785` source files, `lint-imports` `2 kept, 0 broken`, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `check-migrations --static-only`) and `scripts.check_no_dashes` on all modified files exited `0` with `0` violations.
5. **Forensic Artifacts (`docs/qa/KAN-837/`):**
   - `git-diff.patch` (against `377e3f46`, excluding `docs/qa/`)
   - `unit-test-results.txt`
   - `build-check.txt`
   - `ui-specialist-review.md` (`Status: APPROVED`)
   - `api-specialist-review.md` (`N/A - Non-Web-App Repository Documentation Ticket`)
   - `message-to-reality-checker.md`
   - `changed-files-manifest.txt` (`sha256sum -c` verified)
