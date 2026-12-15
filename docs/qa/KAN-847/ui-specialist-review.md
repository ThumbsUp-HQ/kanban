# UI & Accessibility Specialist Review: KAN-847 (`[KB-TRUST-SONAR-BADGES-08]`)

## Scope & Inspected Artifacts
- [README.md](file:///home/adamoutler/kanban/README.md#L1-L60)
- [deploy/dockerhub/README.md](file:///home/adamoutler/kanban/deploy/dockerhub/README.md#L1-L40)
- [test_readme_trust_badges.py](file:///home/adamoutler/kanban/kanban/tests/docs/test_readme_trust_badges.py#L1-L283)
- Visual Screenshot: [github-readme-badges.png](file:///home/adamoutler/kanban/docs/qa/KAN-847/screenshots/github-readme-badges.png)
- Visual Screenshot: [sonarcloud-overview.png](file:///home/adamoutler/kanban/docs/qa/KAN-847/screenshots/sonarcloud-overview.png)

## UX, Accessibility & Visual Verification

### 1. Native SonarQube Cloud Badge Matrix & Alt Text Accessibility
- All 7 native SonarQube Cloud badges in [README.md](file:///home/adamoutler/kanban/README.md#L16-L25) point directly to `https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=...` instead of third-party Shields proxies:
  - Row 2 (`L16`): `Combined Coverage (>=95% Gate)` (`metric=coverage`) linking to `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=coverage`
  - Row 3 (`L20`): `Sonar Quality Gate Status` (`metric=alert_status`) linking to `https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban`
  - Row 3 (`L21`): `Sonar Security Rating` (`metric=security_rating`) linking to `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=security_rating`
  - Row 3 (`L22`): `Sonar Reliability Rating` (`metric=reliability_rating`) linking to `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=reliability_rating`
  - Row 3 (`L23`): `Sonar Maintainability Rating` (`metric=sqale_rating`) linking to `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=sqale_rating`
  - Row 3 (`L24`): `Sonar Vulnerabilities` (`metric=vulnerabilities`) linking to `https://sonarcloud.io/project/issues?id=ThumbsUp-HQ_kanban&types=VULNERABILITY&resolved=false`
  - Row 3 (`L25`): `Sonar Duplicated Lines (%)` (`metric=duplicated_lines_density`) linking to `https://sonarcloud.io/component_measures?id=ThumbsUp-HQ_kanban&metric=duplicated_lines_density`
- Screen-reader alt text on all 7 badges uses descriptive human-readable labels and avoids raw Sonar metric keys (`alert_status`, `sqale_rating`), matching `_assert_badge_accessibility` in [test_readme_trust_badges.py](file:///home/adamoutler/kanban/kanban/tests/docs/test_readme_trust_badges.py#L109-L114).
- Across [README.md](file:///home/adamoutler/kanban/README.md#L7-L30), the 4-row certification matrix maintains `<br/>` row separators (`L13`, `L19`, `L26`), 4 to 6 badges per row (21 total badges), and uniform `style=flat-square&labelColor=111827` styling on Shields badges.

### 2. Docker Hub README Synchronization & Hygiene
- [deploy/dockerhub/README.md](file:///home/adamoutler/kanban/deploy/dockerhub/README.md#L5-L20) uses absolute HTTPS badge and repository links (5 linked badges including `Sonar Quality Gate Status` via `alert_status` and `Combined Coverage (>=95% Gate)` via `coverage`, plus the SonarQube Cloud summary link at `L20`).
- [test_readme_trust_badges.py](file:///home/adamoutler/kanban/kanban/tests/docs/test_readme_trust_badges.py#L34-L263) encodes validation checks covering `EXPECTED_SONAR_METRICS`, `validate_sonar_badge_url`, `_assert_badge_accessibility`, `test_readme_four_row_certification_badge_matrix`, `test_readmes_zero_internal_leaks_dead_badges_or_dashes` (blocking RFC-1918 IPs, internal hostnames, dead badges, and Unicode em/en-dashes), and the 24,000-byte Docker Hub README payload limit. (Verified via code inspection of the test suite; test execution was not run in this read-only review.)

### 3. Visual Inspection of Screenshots
- **[github-readme-badges.png](file:///home/adamoutler/kanban/docs/qa/KAN-847/screenshots/github-readme-badges.png):**
  - All 4 badge rows, the Quick-Jump navigation strip, and the Privacy callout render cleanly in GitHub's README width with crisp text contrast, generous vertical whitespace, and zero overlapping or clipped badges.
  - Row 1 (6 badges) wraps gracefully across 2 visual lines (`MCP 2025-06-18 | 3 Surfaces | 25 Tools` wraps cleanly onto the second line).
  - Row 2 renders `ci.yml running`, `Dash CI 12-Job Verified Logs`, `coverage 97%`, `Security Gate STRIDE & FORCE RLS`, and `Perf Budgets <20ms RLS SLA`.
  - Row 3 renders all 6 Sonar metrics cleanly on one visual line: `quality gate passed`, `security A`, `reliability A`, `maintainability A`, `vulnerabilities 0`, and `duplicated lines 2.2%`.
  - Row 4 wraps cleanly across 2 visual lines (`Browser Hardening SHA-384 SRI & CSP` wraps onto line 2).
- **[sonarcloud-overview.png](file:///home/adamoutler/kanban/docs/qa/KAN-847/screenshots/sonarcloud-overview.png):**
  - Confirms `Adam Outler / thumbs-up-kanban / Summary` on branch `main` (`431k Lines of code`, `Last analysis 34 minutes ago`, commit `50f7e4af`, `Quality gate Passed`), showing `New Issues 34`, `Accepted issues 0`, `Coverage 82.28%` (`Required: >= 80.0% on 1.1k New Lines to cover`), `Duplications 2.15%`, and `Security hotspots (Deprecated) 0`.

## Findings
- Blocking visual or accessibility defects: None.

**Verdict: APPROVED**
