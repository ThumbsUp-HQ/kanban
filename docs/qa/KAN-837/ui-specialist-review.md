# UI & Information Architecture Review - KAN-837

**Status: APPROVED**
**Reviewer Role:** `ux-architect` (UX / Information Architecture, Anti-Fatigue Layout, Mermaid Readability & Link Discoverability Audit)
**Target Files:** `README.md`, `docs/ENGINEERING_AND_RELEASE_PROCESS.md`

---

## 1. Information Architecture & Scannability (`README.md:36, 226-287` & `docs/ENGINEERING_AND_RELEASE_PROCESS.md`)

- **Above-the-Fold Quick-Jump Navigation (`README.md:36`):** Exposes `[Engineering & CI/CD](#how-we-engineer-and-certify-every-commit)` directly between `[Architecture](#system-architecture)` and `[Local Dev & CLI](#local-development-and-cli-validation)`, matching exact reading order without crowding the header. All internal `#anchor` links in `README.md` and all 5 TOC links in `docs/ENGINEERING_AND_RELEASE_PROCESS.md:5-10` resolve cleanly under `scripts.check_docs_taxonomy` GFM anchor rules.
- **Modular Section Boundaries (`README.md:224-289`):** Horizontal dividers (`---`) cleanly separate `## System Architecture` (`L203-222`), `## How We Engineer and Certify Every Commit` (`L226-287`), and `## Local Development and CLI Validation` (`L291-326`), keeping `Getting Started` and `Security, Contributing, and License` isolated from adjacent edits.
- **Reference Document Hierarchy (`docs/ENGINEERING_AND_RELEASE_PROCESS.md`):** Organizes Primary Forgejo Git & Mirror Topology, 12-Job CI & Dash Telemetry, Dual-Gate Forensic QA Protocol, Tag-Driven Release & SBOM Verification, and Rollback Procedures into 5 scannable top-level sections with numbered TOC navigation.

## 2. Anti-Fatigue Layout Audit (`README.md:239-247, 271-287`)

- **Compact 5-Row Proof Matrix (`README.md:239-247`):** `### System of Record & Public Proof` distills each lifecycle stage into a scannable 3-column, 5-row table (`Primary Git & Workflow Runs`, `Live CI/CD Log Telemetry`, `Independent Static & Coverage Certification`, `Dual-Gate Reality Checker Forensic QA`, `Stable Releases & Container Registry`) with direct clickable public URLs.
- **Progressive Disclosure (`README.md:271-287`):** The 12-job Forgejo CI shard breakdown (`lint-type`, `license-gate`, `web-check-build`, `web-unit`, `py-unit-fast`, `py-db-tests`, `py-kanban-api`, `py-kanban-core`, `coverage-gate`, `stride-security-gate`, `perf-budgets`, `docker-build`) is collapsed inside `<details><summary><strong>12-Job Forgejo CI Shard Breakdown (Click to Expand)</strong></summary>...</details>` to avoid README scroll fatigue while keeping the full 12-row tabular matrix accessible in `docs/ENGINEERING_AND_RELEASE_PROCESS.md:67-80`.

## 3. Mermaid `flowchart LR` Readability & Syntax Audit (`README.md:230-237`)

- **Linear Left-to-Right Topology:** Visualizes the 6-stage verification pipeline (`S1` -> `S6`) cleanly in `flowchart LR` format without branching clutter.
- **Strict Syntax Hygiene:** Every node label containing special characters (`(`, `)`, `>=`, `%`, `.`, `&`) is enclosed in double quotes (`S1["..."]` through `S6["..."]`) with zero HTML tags inside labels, preventing Mermaid parser failures on GitHub and inside `DocMarkdownViewer`.

## 4. Link Discoverability, Runnable Snippets & Hygiene

- **Verified Public & Relative Links:** Exposes clickable links to Forgejo repo/actions (`https://git.adamoutler.com/ThumbsUp-HQ/kanban`, `/actions`), Dash CI (`https://dash.hackedyour.info`), SonarQube Cloud (`https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban`), GitHub Releases (`https://github.com/ThumbsUp-HQ/kanban/releases`), Docker Hub (`https://hub.docker.com/r/adamoutler/thumbs-up-kanban`), `./.forgejo/workflows/ci.yml`, `./docs/GATELAB_EVALUATION.md`, `./docs/ENGINEERING_AND_RELEASE_PROCESS.md`, and `./cosign.pub`.
- **Copy-Paste Release & Container Verification (`README.md:253-269`):** `### Verify Release and Container Integrity` provides commented, runnable `curl` + `sha256sum -c SHA256SUMS.txt` + authenticated `/api/v1/system/about` and `/api/v1/system/sbom` verification commands.
- **Character & Security Hygiene:** Zero Unicode em-dashes (`U+2014`) or en-dashes (`U+2013`), zero RFC-1918 IPv4 addresses, zero internal runner/pre-production hostnames, and zero dead GitHub Actions URLs.

**Status: APPROVED**
