# Verification Proof Packet - KAN-847

**Ticket:** KAN-847 (`[KB-TRUST-SONAR-BADGES-08] Replace Broken Shields.io Sonar Integer Proxy Badges with Native SonarQube Cloud Measure SVGs`)
**Target Repository:** `ThumbsUp-HQ/kanban` (`sonar.projectKey = ThumbsUp-HQ_kanban`)

## 1. Literal Definition of Done Mapping

### A. Replace Broken Shields.io Sonar Proxy Badges with Native SonarQube Cloud Measure SVGs
All 7 SonarQube Cloud badges in `README.md` (and both SonarQube Cloud badges in `deploy/dockerhub/README.md`) now render directly from official `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=<metric>` endpoints with WCAG 1.1.1 human-readable alt text and 0 remaining `img.shields.io/sonar/` URLs:

1. **Quality Gate (`README.md:20`, `deploy/dockerhub/README.md:6`):**
   - Alt: `Sonar Quality Gate Status`
   - Image: `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=alert_status`
   - Link: `https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban`
   - Live HTTP probe: `HTTP/2 200`, `content-type: image/svg+xml`, SVG text `['quality gate', 'quality gate', 'passed', 'passed']`
2. **Combined Coverage (`README.md:16`, `deploy/dockerhub/README.md:7`):**
   - Alt: `Combined Coverage (>=95% Gate)`
   - Image: `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=coverage`
   - Link: `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=coverage`
   - Live HTTP probe: `HTTP/2 200`, `content-type: image/svg+xml`, SVG text `['coverage', 'coverage', '97%', '97%']`
3. **Security Rating (`README.md:21`):**
   - Alt: `Sonar Security Rating`
   - Image: `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=security_rating`
   - Link: `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=security_rating`
   - Live HTTP probe: `HTTP/2 200`, `content-type: image/svg+xml`, SVG text `['security', 'security', 'A', 'A']`
4. **Reliability Rating (`README.md:22`):**
   - Alt: `Sonar Reliability Rating`
   - Image: `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=reliability_rating`
   - Link: `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=reliability_rating`
   - Live HTTP probe: `HTTP/2 200`, `content-type: image/svg+xml`, SVG text `['reliability', 'reliability', 'A', 'A']`
5. **Maintainability Rating (`README.md:23`):**
   - Alt: `Sonar Maintainability Rating`
   - Image: `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=sqale_rating`
   - Link: `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=sqale_rating`
   - Live HTTP probe: `HTTP/2 200`, `content-type: image/svg+xml`, SVG text `['maintainability', 'maintainability', 'A', 'A']`
6. **Vulnerabilities (`README.md:24`):**
   - Alt: `Sonar Vulnerabilities`
   - Image: `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=vulnerabilities`
   - Link: `https://sonarcloud.io/project/issues?id=ThumbsUp-HQ_kanban&types=VULNERABILITY&resolved=false`
   - Live HTTP probe: `HTTP/2 200`, `content-type: image/svg+xml`, SVG text `['vulnerabilities', 'vulnerabilities', '0', '0']`
7. **Duplicated Lines (`README.md:25`):**
   - Alt: `Sonar Duplicated Lines (%)`
   - Image: `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=duplicated_lines_density`
   - Link: `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=duplicated_lines_density`
   - Live HTTP probe: `HTTP/2 200`, `content-type: image/svg+xml`, SVG text `['duplicated lines', 'duplicated lines', '2.2%', '2.2%']`

- Preserved 4-row `6 / 5 / 6 / 4` badge matrix (`21` linked badges separated by `<br/>` across `README.md:7-30`), with all non-Sonar Shields badges carrying `style=flat-square&labelColor=111827`.

### B. Badge Matrix Contract Unit Tests (`kanban/tests/docs/test_readme_trust_badges.py`)
- `EXPECTED_SONAR_METRICS` updated to `("alert_status", "security_rating", "reliability_rating", "sqale_rating", "vulnerabilities", "duplicated_lines_density", "coverage")`.
- Added `validate_sonar_badge_url` parsing `urlsplit`/`parse_qs` to require `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=...` and reject `img.shields.io/sonar/` and `metric=quality_gate`.
- Added `_assert_badge_accessibility` requiring >= 4 char human-readable alt labels with zero raw `alert_status` / `sqale_rating` identifiers.
- Added negative test `test_validate_sonar_badge_url_rejects_legacy_proxy_and_invalid_metric` and non-vacuous Shields style count checks (`>= 13` in `README.md`, `>= 2` in `deploy/dockerhub/README.md`).
- Hygiene checks verify `deploy/dockerhub/README.md` is `18,289 / 24,000` UTF-8 bytes with zero relative links, zero RFC-1918 IPs, zero internal hostnames, and zero Unicode dashes.

### C. Live Visual & API Proof
- `docs/qa/KAN-847/screenshots/github-readme-badges.png`: Live Chromium capture of `https://github.com/ThumbsUp-HQ/kanban` showing all 7 SonarQube Cloud badges rendering green (`coverage 97%`, `quality gate passed`, `security A`, `reliability A`, `maintainability A`, `vulnerabilities 0`, `duplicated lines 2.2%`).
- `docs/qa/KAN-847/screenshots/sonarcloud-overview.png`: Live Chromium capture of `https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban` showing `main`, commit `50f7e4af`, and `Quality gate Passed`.
- Live SonarQube Cloud measures API response recorded in `docs/qa/KAN-847/build-check.txt`:
  `alert_status=OK`, `security_rating=1.0 (A)`, `reliability_rating=1.0 (A)`, `sqale_rating=1.0 (A)`, `bugs=0`, `vulnerabilities=0`, `security_hotspots=0`, `coverage=97.0`, `duplicated_lines_density=2.2`.

## 2. Specialist & Test Gate Summary
- `docs/qa/KAN-847/unit-test-results.txt`: `9 passed in 0.07s` (`kanban/tests/docs/test_readme_trust_badges.py` + `test_engineering_process_docs.py`).
- `docs/qa/KAN-847/build-check.txt`: `make check` exited `0`, `sync_dockerhub_readme --dry-run` exited `0` (`18289/24000` bytes), all 7 live SonarCloud SVG probes returned `HTTP/2 200` `image/svg+xml`.
- `docs/qa/KAN-847/ui-specialist-review.md`: Native `ux-architect` review -> **APPROVED**.
- `docs/qa/KAN-847/api-specialist-review.md`: **N/A** (Markdown badges and docs test files only; zero REST/WS/MCP schema changes).
- `docs/qa/KAN-847/git-diff.patch`: Complete scoped diff (`README.md`, `deploy/dockerhub/README.md`, `kanban/tests/docs/test_readme_trust_badges.py`).
- `docs/qa/KAN-847/changed-files-manifest.txt`: Verified with `sha256sum -c`.
