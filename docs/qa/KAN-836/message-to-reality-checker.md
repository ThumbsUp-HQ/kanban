## Turn-1 Primary Source Files

| File | Line Range | Purpose |
| :--- | :--- | :--- |
| `README.md` | `L7-L36` | 4-row uniform certification badge matrix (`21` badges across `<br/>` breaks) and updated Quick-Jump navigation bar with Docker Hub, GitHub Releases, and CI/CD Status links |
| `README.md` | `L63-L94` | Quick Start `docker run` updated to pullable `adamoutler/thumbs-up-kanban:latest`, SemVer tag pinning callout (`adamoutler/thumbs-up-kanban:<X.Y.Z>`), and updated Deployment Accuracy Note |
| `README.md` | `L270-L277` | Bottom Project Links & Resources under `Security, Contributing, and License` exposing Docker Hub, GitHub Releases, Forgejo Actions, Dash CI, and SonarQube Cloud |
| `deploy/dockerhub/README.md` | `L5-L26` | Absolute-HTTPS 5-badge certification row (`Release`, `Sonar Quality Gate`, `Combined Coverage`, `Primary Forgejo CI`, `License: Apache-2.0`) and resource links |
| `deploy/dockerhub/README.md` | `L77-L91` | Replaced `<dockerhub-namespace>/thumbs-up-kanban:latest` placeholders with pullable `adamoutler/thumbs-up-kanban:latest` plus SemVer tag pinning note |
| `deploy/dockerhub/README.md` | `L196-L210` | Updated Project Links & Resources section with Docker Hub, GitHub Releases, Forgejo CI, Dash CI, and SonarQube Cloud URLs |
| `kanban/tests/docs/test_readme_trust_badges.py` | `L1-L205` | All 4 required verification tests (4-row badge matrix + Sonar/CI/Hub parity, Quick Start + relative paths, zero leaks/dead GH Actions/dashes, Docker Hub 24,000-byte & absolute-link boundary) |

---

# Reality Checker Forensic Verification Packet - KAN-836

**Scope:** Non-Web-App Repository Markdown & Docker Hub Overview Ticket (`N/A` for live browser Playwright screenshots; `ux-architect` Markdown visual hierarchy & row-width audit included in `docs/qa/KAN-836/ui-specialist-review.md`; `api-specialist-review.md` records `N/A - Documentation & Badge Matrix Ticket`).

## Scoped Definition of Done Traceability

1. **4-Row Uniform Certification Badge Matrix (`README.md:7-30`):**
   - **Row 1 (6 badges, `L7-L12`):** GitHub Latest Release -> `https://github.com/ThumbsUp-HQ/kanban/releases`, Docker Hub Pulls -> `https://hub.docker.com/r/adamoutler/thumbs-up-kanban`, License `Apache-2.0` -> `./LICENSE`, `Python 3.12+ | FastAPI` -> `./pyproject.toml`, `PostgreSQL 16 | FORCE RLS` -> `./docs/SECURITY.md`, `MCP 2025-06-18 | 3 Surfaces | 25 Tools` -> Wiki MCP Architecture.
   - **Row 2 (5 badges, `L14-L18`):** Primary Forgejo CI (`https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml/badge.svg?branch=main` -> `https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions`), Dash CI 12-Job Verified Logs -> `https://dash.hackedyour.info`, Combined Coverage (`>=95%` Gate) -> `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=coverage`, STRIDE & `FORCE RLS` Security Gate -> `./.forgejo/workflows/ci.yml`, `<20ms` RLS SLA Perf Budgets -> `./.forgejo/workflows/ci.yml`.
   - **Row 3 (6 SonarQube Cloud badges, `L20-L25`):** `quality_gate`, `security_rating`, `reliability_rating`, `sqale_rating`, `vulnerabilities`, `duplicated_lines_density` all parameterized with `ThumbsUp-HQ_kanban` and `server=https%3A%2F%2Fsonarcloud.io` (exact parity with `KAN-834` `sonar-project.properties`).
   - **Row 4 (4 badges, `L27-L30`):** CycloneDX 1.5 SBOM & SHA-256 Checksums -> `https://github.com/ThumbsUp-HQ/kanban/releases`, Container `SEC-INFRA-006` Zero-Secrets Verified -> `./.forgejo/workflows/ci.yml`, Zero Copyleft Supply-Chain Gate -> `./scripts/license_gate.py`, SHA-384 Frontend SRI & Zero-Telemetry CSP -> `./docs/SECURITY.md`.
   - All 20 `img.shields.io` badges use uniform `style=flat-square&labelColor=111827`, separated into 4 rows via explicit `<br/>` tags (`L13`, `L19`, `L26`).
2. **Docker Hub, GitHub Releases & CI/CD Links (`README.md:36,63-94,270-277` and `deploy/dockerhub/README.md:5-26,77-91,196-210`):**
   - `README.md` Quick Start uses `adamoutler/thumbs-up-kanban:latest` (`L72`) with an explicit SemVer release pinning note (`adamoutler/thumbs-up-kanban:<X.Y.Z>`, `L75`), plus Quick-Jump (`L36`) and bottom Project Links (`L272-L274`).
   - `deploy/dockerhub/README.md` includes the 5-badge absolute-HTTPS row (`L5-L9`), top & bottom resource links (`L15-L20`, `L198-L202`), replaces all `<dockerhub-namespace>` placeholders with `adamoutler/thumbs-up-kanban:latest` (`L77`, `L91`), and validates at `15,031 / 24,000` UTF-8 bytes with `0` relative links.
3. **Unit Tests & Coverage (`docs/qa/KAN-836/unit-test-results.txt`):**
   - `uv run pytest -W error kanban/tests/docs/ kanban/tests/test_feature_comparison_parity.py scripts/tests/test_sync_dockerhub_readme.py scripts/tests/test_ci_workflow.py --cov=kanban.tests.docs --cov=scripts.ci.sync_dockerhub_readme --cov-report=term-missing -v` exited `0` (`87 passed`, `0` warnings).
   - Coverage: `kanban/tests/docs/test_readme_trust_badges.py` `100%` (`102` statements, `30` branches, `0` missed), `test_check_docs_taxonomy.py` `99%`, `test_wiki_media_audit.py` `98%`, `scripts/ci/sync_dockerhub_readme.py` `97%`, overall `99%`.
4. **Build, Type, Lint, Taxonomy & Dash Hygiene (`docs/qa/KAN-836/build-check.txt`):**
   - `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `check-migrations`), `scripts.ci.sync_dockerhub_readme --dry-run`, and `scripts.check_no_dashes README.md deploy/dockerhub/README.md kanban/tests/docs/test_readme_trust_badges.py` all exited `0` with `0` violations.
5. **Forensic Artifacts:**
   - `docs/qa/KAN-836/git-diff.patch`
   - `docs/qa/KAN-836/unit-test-results.txt`
   - `docs/qa/KAN-836/build-check.txt`
   - `docs/qa/KAN-836/ui-specialist-review.md`
   - `docs/qa/KAN-836/api-specialist-review.md`
   - `docs/qa/KAN-836/message-to-reality-checker.md`
   - `docs/qa/KAN-836/changed-files-manifest.txt`
