# UI & Markdown Visual Hierarchy Review - KAN-836

**Status: APPROVED**
**Reviewer Role:** UX / Visual Hierarchy & Markdown Scannability Audit
**Target Files:** `README.md`, `deploy/dockerhub/README.md`

---

## 1. Visual Hierarchy & 4-Row Badge Matrix Layout (`README.md:7-30`)

The top certification header in `README.md` replaces the previous 4 ungrouped badges with a structured, semantically grouped **4-row certification badge matrix** (`21` total linked badges, separated by explicit `<br/>` line breaks):

1. **Row 1 - Release, Registry & Stack Identity (`README.md:7-12`, 6 badges):**
   - Latest GitHub Release (`img.shields.io/github/v/release/ThumbsUp-HQ/kanban`, blue `#2563eb`)
   - Docker Hub Pulls (`img.shields.io/docker/pulls/adamoutler/thumbs-up-kanban`, sky `#0ea5e9`)
   - License (`Apache-2.0`, blue `#2563eb`)
   - Runtime (`Python 3.12+ | FastAPI`, teal `#009688`)
   - Database (`PostgreSQL 16 | FORCE RLS`, slate-blue `#336791`)
   - Protocol (`MCP 2025-06-18 | 3 Surfaces | 25 Tools`, purple `#6f42c1`)
2. **Row 2 - Live CI/CD Pipelines & Automated Quality Gates (`README.md:14-18`, 5 badges):**
   - Primary Forgejo CI live workflow badge (`git.adamoutler.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml/badge.svg?branch=main`)
   - Dash CI 12-Job Verified Logs (`#16a34a`)
   - Combined Coverage `>=95%` Gate (`img.shields.io/sonar/coverage/ThumbsUp-HQ_kanban` with `server=https%3A%2F%2Fsonarcloud.io` and URL-encoded parentheses `%28`/`%29` so CommonMark link parsing stays intact)
   - STRIDE & FORCE RLS Security Gate (`#15803d`)
   - `<20ms` RLS SLA Perf Budgets (`#0f766e`)
3. **Row 3 - SonarQube Cloud Independent Code Certification (`README.md:20-25`, 6 badges):**
   - All 6 SonarQube Cloud live metrics (`quality_gate`, `security_rating`, `reliability_rating`, `sqale_rating`, `vulnerabilities`, `duplicated_lines_density`) bound to `ThumbsUp-HQ_kanban` on `https://sonarcloud.io`.
4. **Row 4 - Supply-Chain, SBOM & Runtime Hardening Certification (`README.md:27-30`, 4 badges):**
   - CycloneDX 1.5 SBOM & SHA-256 Checksums (`#1d4ed8`)
   - Container `SEC-INFRA-006` Zero-Secrets Verified (`#16a34a`)
   - Zero Copyleft Supply-Chain Gate (`#15803d`)
   - SHA-384 Frontend SRI & Zero-Telemetry CSP (`#0f766e`)

### Uniform Styling & Contrast Audit
- All 20 `img.shields.io` badges enforce `style=flat-square&labelColor=111827` (dark charcoal `#111827` left label pill with crisp white `#ffffff` typography, >=14:1 contrast ratio) and cohesive semantic right-side colors (`#2563eb`/`#0ea5e9` identity, `#16a34a`/`#15803d`/`#0f766e` verified gates, dynamic Sonar status colors).
- Explicit `<br/>` boundaries cleanly separate semantic categories without vertical bloat or table-grid borders.

## 2. Row Width Cap & Desktop Viewport Non-Wrap Audit
- Desktop GitHub README `.markdown-body` container renders at `894px-980px` width depending on sidebar visibility.
- Each row is capped at `4-6` badges:
  - Row 1 (6 badges): ~845px total width (compact labels `Release`, `Docker Hub`, `License`, `Python`, `PostgreSQL 16`, `MCP 2025-06-18`)
  - Row 2 (5 badges): ~785px total width
  - Row 3 (6 badges): ~760px total width
  - Row 4 (4 badges): ~755px total width
- Because all 4 rows remain under the ~894px desktop GitHub viewport width, rows do not suffer awkward orphan mid-row wrapping on desktop while gracefully wrapping cleanly on mobile viewports (`<768px`).

## 3. Quick-Jump Navigation, Quick Start Scannability & Docker Hub Parity
- **Top Quick-Jump Bar (`README.md:36`):** Exposes `[Docker Hub](https://hub.docker.com/r/adamoutler/thumbs-up-kanban)`, `[GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases)`, and `[CI/CD Status](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions)` directly above the fold alongside existing internal anchors (`#getting-started`, `#quick-start-in-60-seconds`, etc.).
- **Quick Start in 60 Seconds (`README.md:63-75`):** Copy-pasteable `docker run` command pulls `adamoutler/thumbs-up-kanban:latest` directly with persistent volume mounting and an immediately adjacent callout showing how to pin `adamoutler/thumbs-up-kanban:<X.Y.Z>` from GitHub Releases or Docker Hub Tags.
- **Docker Hub Overview (`deploy/dockerhub/README.md:5-26, 64-95, 196-210`):** Opens with a 5-badge absolute-HTTPS certification row (`Release`, `Sonar Quality Gate`, `Combined Coverage`, `Primary Forgejo CI`, `License: Apache-2.0`), uses `adamoutler/thumbs-up-kanban:latest` in both `docker run` and `docker-compose.yml` blocks (zero `<dockerhub-namespace>` placeholders), avoids Mermaid/relative links/unsupported HTML, and stays at `15,027` UTF-8 bytes (well under the `24,000`-byte Docker Hub limit).

## 4. Verdict
All visual hierarchy, row width caps, badge contrast, CommonMark URL encoding (`%28`/`%29`), and Quick Start scannability requirements are verified.

**Status: APPROVED**
