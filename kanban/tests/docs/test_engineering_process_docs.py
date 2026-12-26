# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Verification tests for engineering, Dual-Gate QA, and release process docs (KAN-837)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from scripts.check_docs_taxonomy import extract_wiki_anchors, slugify_gfm_anchor

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
ROOT_README: Final[Path] = REPO_ROOT / "README.md"
ENGINEERING_DOC: Final[Path] = REPO_ROOT / "docs" / "ENGINEERING_AND_RELEASE_PROCESS.md"

PRIVATE_IPV4_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:10\.(?:\d{1,3}\.){2}\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3})\b"
)
INTERNAL_HOSTNAMES: Final[tuple[str, ...]] = ("k.hackedyour.info", "inferrence1")
DEAD_GH_ACTIONS_PREFIX: Final[str] = "github.com/ThumbsUp-HQ/kanban/actions/workflows/"
MD_LINK_RE: Final[re.Pattern[str]] = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
MERMAID_BLOCK_RE: Final[re.Pattern[str]] = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)
NODE_LABEL_RE: Final[re.Pattern[str]] = re.compile(r"\b[A-Za-z0-9_]+\[\"([^\"]+)\"\]")

MANDATORY_ENGINEERING_HEADINGS: Final[tuple[str, ...]] = (
    "Primary Forgejo Git & Mirror Topology",
    "12-Job CI & Dash Telemetry",
    "Dual-Gate Forensic QA Protocol",
    "Tag-Driven Release & SBOM Verification",
    "Rollback Procedures",
)

EXPECTED_CI_SHARDS: Final[tuple[str, ...]] = (
    "lint-type",
    "license-gate",
    "web-check-build",
    "web-unit",
    "py-unit-fast",
    "py-db-tests",
    "py-kanban-api",
    "py-kanban-core",
    "coverage-gate",
    "stride-security-gate",
    "perf-budgets",
    "docker-build",
)


def extract_markdown_section(doc_text: str, heading: str, *, level: int = 2) -> str:
    """Return the Markdown slice starting at ``heading`` until the next heading of ``<= level``."""
    hashes = "#" * level
    marker = f"{hashes} {heading}"
    lines = doc_text.splitlines(keepends=True)
    in_fence = False
    collected: list[str] = []
    capturing = False
    stop_re = re.compile(rf"^#{{1,{level}}}\s+")

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        if not in_fence:
            if not capturing and stripped == marker:
                capturing = True
            elif capturing and stop_re.match(stripped):
                break
        if capturing:
            collected.append(line)

    if not capturing:
        msg = f"Heading not found: {marker}"
        raise ValueError(msg)
    return "".join(collected)


def find_security_hygiene_violations(text: str) -> list[str]:
    """Scan Markdown for private IPs, internal hostnames, dead GH Actions, or Unicode dashes."""
    violations: list[str] = []
    if ip_hits := PRIVATE_IPV4_RE.findall(text):
        violations.append(f"Private RFC-1918 IPv4 address(es): {ip_hits}")
    lowered = text.lower()
    violations.extend(
        f"Internal pre-production hostname found: {host}"
        for host in INTERNAL_HOSTNAMES
        if host in lowered
    )
    if DEAD_GH_ACTIONS_PREFIX.lower() in lowered:
        violations.append(f"Dead GitHub Actions workflow URL found: {DEAD_GH_ACTIONS_PREFIX}")
    if "\u2014" in text or "\u2013" in text:
        violations.append("Unicode em-dash (U+2014) or en-dash (U+2013) found")
    return violations


def strip_fenced_code_blocks(text: str) -> str:
    """Remove triple-backtick fenced blocks so regex link checks ignore code samples."""
    return re.sub(r"```.*?```", "", text, flags=re.DOTALL)


def find_broken_anchors_and_relative_links(
    doc_path: Path,
    override_text: str | None = None,
) -> list[str]:
    """Verify every local ``#anchor`` and relative file link resolves using taxonomy anchors."""
    text = doc_path.read_text(encoding="utf-8") if override_text is None else override_text
    local_anchors = extract_wiki_anchors(text)
    prose = strip_fenced_code_blocks(text)
    violations: list[str] = []

    for match in MD_LINK_RE.finditer(prose):
        target = match.group(1).strip()
        if target.startswith(("https://", "http://", "mailto:")):
            continue
        if target.startswith("#"):
            slug = target[1:].lower().strip("-")
            if slug and slug not in local_anchors:
                violations.append(f"{doc_path.name}: broken local anchor '{target}'")
            continue

        file_part, _, frag_part = target.partition("#")
        resolved = (doc_path.parent / file_part).resolve()
        if not resolved.exists():
            violations.append(f"{doc_path.name}: broken relative file target '{target}'")
            continue
        if frag_part and resolved.is_file() and resolved.suffix.lower() == ".md":
            target_anchors = extract_wiki_anchors(resolved.read_text(encoding="utf-8"))
            frag_slug = frag_part.lower().strip("-")
            if frag_slug not in target_anchors:
                violations.append(
                    f"{doc_path.name}: broken anchor '#{frag_part}' in target '{file_part}'"
                )

    return violations


def test_readme_engineering_section_mermaid_and_trust_links() -> None:
    """Verify README engineering section, Mermaid flowchart LR, 5-row matrix, and verify snippet."""
    readme_text = ROOT_README.read_text(encoding="utf-8")

    # Quick-Jump nav bar & ordering check
    assert "[Engineering & CI/CD](#how-we-engineer-and-certify-every-commit)" in readme_text
    arch_idx = readme_text.index("## System Architecture")
    eng_idx = readme_text.index("## How We Engineer and Certify Every Commit")
    local_idx = readme_text.index("## Local Development and CLI Validation")
    assert arch_idx < eng_idx < local_idx

    section = extract_markdown_section(readme_text, "How We Engineer and Certify Every Commit")

    # Mermaid flowchart LR with quoted special-character node labels and zero HTML tags
    mermaid_blocks = MERMAID_BLOCK_RE.findall(section)
    assert len(mermaid_blocks) == 1
    diagram = mermaid_blocks[0]
    assert diagram.lstrip().startswith("flowchart LR")
    labels = NODE_LABEL_RE.findall(diagram)
    assert len(labels) == 6
    assert all("<" not in label and ">" not in label for label in labels if "=" not in label)
    for expected_stage in (
        "1. Scoped Ticket & Specialist Design",
        "2. Primary Forgejo Git (git.adamoutler.com)",
        "3. 12-Job CI & Dash Telemetry (>=95% FORCE RLS Cov, STRIDE, Perf)",
        "4. SonarQube Cloud & Zero-Secrets Image Cert",
        "5. Dual-Gate Reality Checker QA",
        "6. Tagged GitHub Release & Docker Hub Promotion",
    ):
        assert expected_stage in labels

    # Clickable trust links in the engineering section
    for expected_url in (
        "https://git.adamoutler.com/ThumbsUp-HQ/kanban",
        "https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions",
        "https://dash.hackedyour.info",
        "https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban",
        "https://github.com/ThumbsUp-HQ/kanban/releases",
        "https://hub.docker.com/r/adamoutler/thumbs-up-kanban",
        "./docs/ENGINEERING_AND_RELEASE_PROCESS.md",
        "./docs/GATELAB_EVALUATION.md",
        "./.forgejo/workflows/ci.yml",
    ):
        assert expected_url in section, f"Missing URL in README engineering section: {expected_url}"

    # 5-row System of Record & Public Proof table
    assert "### System of Record & Public Proof" in section
    table_rows = [
        line
        for line in extract_markdown_section(
            section, "System of Record & Public Proof", level=3
        ).splitlines()
        if line.startswith("| **")
    ]
    assert len(table_rows) == 5

    # Runnable release & container integrity snippet
    assert "### Verify Release and Container Integrity" in section
    for cmd_token in (
        "SHA256SUMS.txt",
        "sbom.cdx.json",
        "sha256sum -c SHA256SUMS.txt",
        "/api/v1/system/about",
        "openapi_bundle_hash",
        "frontend_bundle_hash",
        "/api/v1/system/sbom",
    ):
        assert cmd_token in section

    # Collapsible <details> breakdown covering all 12 Forgejo CI shards
    assert "<details>" in section
    assert "</details>" in section
    for shard in EXPECTED_CI_SHARDS:
        assert f"`{shard}`" in section, f"Missing CI shard in <details>: {shard}"


def test_engineering_and_release_process_doc_headings_and_content() -> None:
    """Verify docs/ENGINEERING_AND_RELEASE_PROCESS.md exists with all 5 mandatory sections."""
    assert ENGINEERING_DOC.is_file(), "docs/ENGINEERING_AND_RELEASE_PROCESS.md must exist"
    doc_text = ENGINEERING_DOC.read_text(encoding="utf-8")

    headings = [
        line.removeprefix("## ").strip() for line in doc_text.splitlines() if line.startswith("## ")
    ]
    for mandatory in MANDATORY_ENGINEERING_HEADINGS:
        assert mandatory in headings, f"Missing mandatory H2 heading: {mandatory}"

    for expected_contract in (
        "make check-parallel",
        "kanban_app",
        "NOBYPASSRLS",
        "FORCE ROW LEVEL SECURITY",
        "docs/qa/<TICKET_ID>/",
        "KBBAK1",
        "MASTER_KEK",
        "KB_AUTH_PEPPER",
        "cosign.pub",
        "SHA256SUMS.txt",
        "/api/v1/system/about",
        "/api/v1/system/sbom",
        "7-Secret Forgejo Cutover Readiness Checklist",
        "DASH_TOKEN",
        "SONAR_TOKEN",
        "DOCKERHUB_TOKEN",
        "DOCKERHUB_README_TOKEN",
        "COSIGN_PRIVATE_KEY",
        "COSIGN_PASSWORD",
        "GITHUB_RELEASE_TOKEN",
        "audit_ci_cutover",
    ):
        assert expected_contract in doc_text, f"Missing process detail: {expected_contract}"


def test_engineering_docs_zero_internal_leaks_or_unicode_dashes() -> None:
    """Assert 0 RFC-1918 IPs, 0 internal hostnames, 0 dead GH Actions URLs, and 0 Unicode dashes."""
    for path in (ROOT_README, ENGINEERING_DOC):
        violations = find_security_hygiene_violations(path.read_text(encoding="utf-8"))
        assert not violations, f"Hygiene violations in {path}: {violations}"

    synthetic_bad = (
        "Runner 10.20.30.40 and 172.16.0.1 and 192.168.1.101 "
        "on k.hackedyour.info / inferrence1 with "
        "https://github.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml "
        "and bad\u2014em\u2013dash."
    )
    hits = find_security_hygiene_violations(synthetic_bad)
    assert len(hits) == 5


def test_engineering_docs_gfm_anchors_and_relative_links_boundary() -> None:
    """Run check_docs_taxonomy GFM anchor checks over README and ENGINEERING_AND_RELEASE_PROCESS."""
    for path in (ROOT_README, ENGINEERING_DOC):
        violations = find_broken_anchors_and_relative_links(path)
        assert not violations, f"Broken anchors/links in {path.name}: {violations}"

    readme_anchors = extract_wiki_anchors(ROOT_README.read_text(encoding="utf-8"))
    assert slugify_gfm_anchor("How We Engineer and Certify Every Commit") in readme_anchors

    doc_anchors = extract_wiki_anchors(ENGINEERING_DOC.read_text(encoding="utf-8"))
    for heading in MANDATORY_ENGINEERING_HEADINGS:
        assert slugify_gfm_anchor(heading) in doc_anchors

    # Boundary check: broken local anchor and missing relative file must be flagged
    synthetic_md = (
        "# Sample\n"
        "[Valid Target Anchor](./CI.md#jobs)\n"
        "[Broken Anchor](#does-not-exist)\n"
        "[Broken File](./nonexistent-doc.md)\n"
        "[Broken Target Anchor](./CI.md#not-a-real-heading)\n"
    )
    synthetic_violations = find_broken_anchors_and_relative_links(
        ENGINEERING_DOC, override_text=synthetic_md
    )
    assert len(synthetic_violations) == 3
