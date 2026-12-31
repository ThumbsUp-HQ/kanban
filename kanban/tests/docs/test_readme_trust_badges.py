# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Verification tests for README 4-row certification badge matrix and Docker Hub sync."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts.ci import sync_dockerhub_readme

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
ROOT_README: Final[Path] = REPO_ROOT / "README.md"
DOCKERHUB_README: Final[Path] = REPO_ROOT / "deploy" / "dockerhub" / "README.md"

LINKED_BADGE_RE: Final[re.Pattern[str]] = re.compile(r"\[!\[([^\]]+)\]\(([^)]+)\)\]\(([^)]+)\)")
MD_LINK_RE: Final[re.Pattern[str]] = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
DOCKER_RUN_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"```bash\n((?:export KB_IMAGE=.*?\n)?docker run\b.*?)```",
    re.DOTALL,
)
PRIVATE_IPV4_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:10\.(?:\d{1,3}\.){2}\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3})\b"
)
INTERNAL_HOSTNAMES: Final[tuple[str, ...]] = ("k.hackedyour.info", "inferrence1")
DEAD_GH_ACTIONS_PREFIX: Final[str] = "github.com/ThumbsUp-HQ/kanban/actions/workflows/"

EXPECTED_SONAR_METRICS: Final[tuple[str, ...]] = (
    "alert_status",
    "security_rating",
    "reliability_rating",
    "sqale_rating",
    "vulnerabilities",
    "duplicated_lines_density",
    "coverage",
)
EXPECTED_RELATIVE_BADGE_TARGETS: Final[tuple[str, ...]] = (
    "./LICENSE",
    "./pyproject.toml",
    "./docs/SECURITY.md",
    "./.forgejo/workflows/ci.yml",
    "./scripts/license_gate.py",
)


def extract_badge_matrix_rows(readme_text: str) -> list[list[tuple[str, str, str]]]:
    """Extract consecutive linked-badge rows across README blocks separated by ``<br/>``."""
    rows: list[list[tuple[str, str, str]]] = []
    current_block: list[str] = []
    in_fence = False

    for line in readme_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("[![") or (current_block and stripped == "<br/>"):
            current_block.append(stripped)
            continue
        if current_block:
            raw_rows = "\n".join(current_block).split("<br/>")
            rows.extend(LINKED_BADGE_RE.findall(chunk) for chunk in raw_rows if chunk.strip())
            current_block = []

    if current_block:
        raw_rows = "\n".join(current_block).split("<br/>")
        rows.extend(LINKED_BADGE_RE.findall(chunk) for chunk in raw_rows if chunk.strip())

    return rows


def find_security_hygiene_violations(text: str) -> list[str]:
    """Return any private IP, internal hostname, dead GitHub Actions, or dash violations."""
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


def validate_sonar_badge_url(url: str) -> str:
    """Validate native SonarQube Cloud badge endpoint URL and return its metric key."""
    if "img.shields.io/sonar/" in url:
        msg = f"Forbidden Shields.io Sonar proxy badge URL: {url}"
        raise ValueError(msg)
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "sonarcloud.io"
        or parsed.path != "/api/project_badges/measure"
    ):
        msg = f"Invalid SonarQube Cloud badge endpoint: {url}"
        raise ValueError(msg)
    query = parse_qs(parsed.query, strict_parsing=True)
    if query.get("project") != ["ThumbsUp-HQ_kanban"]:
        msg = f"Invalid SonarQube project parameter in badge URL: {url}"
        raise ValueError(msg)
    metrics = query.get("metric", [])
    if len(metrics) != 1 or metrics[0] not in EXPECTED_SONAR_METRICS:
        msg = f"Invalid or unsupported SonarQube metric in badge URL: {url}"
        raise ValueError(msg)
    return metrics[0]


def _assert_badge_accessibility(badges: list[tuple[str, str, str]]) -> None:
    for alt, _, _ in badges:
        stripped = alt.strip()
        assert len(stripped) >= 4, f"Badge alt text too short: {alt!r}"
        assert "alert_status" not in stripped, f"Raw slug forbidden in alt text: {alt!r}"
        assert "sqale_rating" not in stripped, f"Raw slug forbidden in alt text: {alt!r}"


def test_readme_four_row_certification_badge_matrix() -> None:
    """Verify README renders 5 core badges above the fold and 3 detail rows under engineering."""
    text = ROOT_README.read_text(encoding="utf-8")
    above_fold_rows = extract_badge_matrix_rows(text.split("---", 1)[0])
    assert len(above_fold_rows) == 1, f"Expected 1 above-the-fold row, got {above_fold_rows}"
    assert len(above_fold_rows[0]) == 5, (
        f"Expected strictly 5 core badges above the fold, got {above_fold_rows[0]}"
    )

    rows = extract_badge_matrix_rows(text)
    assert len(rows) == 4, f"Expected 4 total badge rows across README, got {len(rows)}"

    for row_idx, row in enumerate(rows, start=1):
        assert 4 <= len(row) <= 6, (
            f"Row {row_idx} must contain 4-6 badges to prevent mid-row wrap, got {len(row)}"
        )

    all_badges = [badge for row in rows for badge in row]
    assert len(all_badges) >= 20, f"Expected >= 20 linked badges, got {len(all_badges)}"
    _assert_badge_accessibility(all_badges)

    img_urls = [img_url for _, img_url, _ in all_badges]
    link_urls = [link_url for _, _, link_url in all_badges]

    shields_urls = [url for url in img_urls if urlsplit(url).hostname == "img.shields.io"]
    assert len(shields_urls) >= 13, (
        f"Expected >= 13 non-Sonar Shields badges, got {len(shields_urls)}"
    )
    for img_url in shields_urls:
        assert "style=flat-square" in img_url, f"Missing flat-square style: {img_url}"
        assert "labelColor=111827" in img_url, f"Missing labelColor=111827: {img_url}"

    sonar_urls = [url for url in img_urls if "sonarcloud.io/api/project_badges/" in url]
    parsed_metrics = [validate_sonar_badge_url(url) for url in sonar_urls]
    assert len(parsed_metrics) == len(EXPECTED_SONAR_METRICS)
    assert set(parsed_metrics) == set(EXPECTED_SONAR_METRICS)
    assert not any("img.shields.io/sonar/" in url for url in img_urls)

    assert (
        "https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml/badge.svg?branch=main"
        in img_urls
    )
    assert "https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions" in link_urls
    assert any(u == "https://dash.hackedyour.info" for u in link_urls)
    assert "https://github.com/ThumbsUp-HQ/kanban/releases" in link_urls
    assert "https://hub.docker.com/r/adamoutler/thumbs-up-kanban" in link_urls

    # Verify top Quick-Jump nav bar and bottom project links expose Docker Hub, Releases, and CI
    for required_link in (
        "[Docker Hub](https://hub.docker.com/r/adamoutler/thumbs-up-kanban)",
        "[GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases)",
        "[CI/CD Status](https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions)",
    ):
        assert required_link in text, f"Missing Quick-Jump nav link: {required_link}"


def test_readme_quickstart_dockerhub_image_and_relative_badge_targets() -> None:
    """Verify Quick Start uses pullable adamoutler/thumbs-up-kanban and all relative files exist."""
    text = ROOT_README.read_text(encoding="utf-8")
    docker_run_match = DOCKER_RUN_BLOCK_RE.search(text)
    assert docker_run_match is not None, "Missing ```bash docker run block in README.md"
    docker_run_snippet = docker_run_match.group(1)
    assert "ghcr.io/thumbsup-hq/thumbs-up-kanban:v0.1.0@sha256:<RELEASE_DIGEST>" in (
        docker_run_snippet
    )
    assert not re.search(r"(?<![/\w-])thumbs-up-kanban:latest\b", docker_run_snippet)
    assert "adamoutler/thumbs-up-kanban" in text

    rows = extract_badge_matrix_rows(text)
    relative_links = {
        link_url for row in rows for _, _, link_url in row if link_url.startswith("./")
    }
    for expected_target in EXPECTED_RELATIVE_BADGE_TARGETS:
        assert expected_target in relative_links, f"Missing badge link target {expected_target}"
    for rel_target in relative_links:
        resolved = REPO_ROOT / rel_target.removeprefix("./")
        assert resolved.exists(), f"Badge target path missing on disk: {rel_target}"

    dockerhub_text = DOCKERHUB_README.read_text(encoding="utf-8")
    assert "<dockerhub-namespace>" not in dockerhub_text
    assert "ghcr.io/thumbsup-hq/thumbs-up-kanban:v0.1.0@sha256:<RELEASE_DIGEST>" in dockerhub_text
    for expected_url in (
        "https://github.com/ThumbsUp-HQ/kanban/releases",
        "https://git.adamoutler.com/ThumbsUp-HQ/kanban",
        "https://git.adamoutler.com/ThumbsUp-HQ/kanban/actions",
        "https://dash.hackedyour.info",
        "https://hub.docker.com/r/adamoutler/thumbs-up-kanban",
        "https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban",
    ):
        assert expected_url in dockerhub_text

    for metric in ("alert_status", "coverage"):
        assert (
            f"https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric={metric}"
            in dockerhub_text
        ), f"Missing native SonarCloud badge '{metric}' in Docker Hub README"
    assert "img.shields.io/sonar/" not in text
    assert "img.shields.io/sonar/" not in dockerhub_text


def test_readmes_zero_internal_leaks_dead_badges_or_dashes() -> None:
    """Reject RFC-1918 IPs, internal hostnames, dead GH Actions URLs, and Unicode dashes."""
    for path in (ROOT_README, DOCKERHUB_README):
        violations = find_security_hygiene_violations(path.read_text(encoding="utf-8"))
        assert not violations, f"Hygiene violations in {path.name}: {violations}"

    synthetic_bad = (
        "Host 10.0.1.42 and 172.16.5.9 and 192.168.1.101 "
        "on k.hackedyour.info / inferrence1 with "
        "https://github.com/ThumbsUp-HQ/kanban/actions/workflows/ci.yml "
        "and bad\u2014dash."
    )
    synthetic_hits = find_security_hygiene_violations(synthetic_bad)
    assert len(synthetic_hits) == 5
    assert len(extract_badge_matrix_rows("[![a](https://a)](https://b)")) == 1


def test_dockerhub_readme_payload_budget_and_absolute_links_boundary() -> None:
    """Validate deploy/dockerhub/README.md stays <=24,000 UTF-8 bytes with 0 relative links."""
    dockerhub_text = DOCKERHUB_README.read_text(encoding="utf-8")
    byte_count = sync_dockerhub_readme.validate_payload(
        dockerhub_text,
        sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION,
    )
    assert 0 < byte_count <= sync_dockerhub_readme.MAX_README_BYTES
    assert sync_dockerhub_readme.main(["--readme", str(DOCKERHUB_README), "--dry-run"]) == 0

    for match in MD_LINK_RE.finditer(dockerhub_text):
        target = match.group(1).strip()
        assert target.startswith("https://"), f"Relative or non-HTTPS link forbidden: {target}"

    badge_row = LINKED_BADGE_RE.findall(dockerhub_text)
    assert len(badge_row) >= 5, (
        "Expected >=5 absolute-HTTPS certification badges in Docker Hub README"
    )
    _assert_badge_accessibility(badge_row)

    dh_shields = [img for _, img, _ in badge_row if urlsplit(img).hostname == "img.shields.io"]
    assert len(dh_shields) >= 2
    for img in dh_shields:
        assert "style=flat-square" in img
        assert "labelColor=111827" in img

    dh_sonar = [
        validate_sonar_badge_url(img)
        for _, img, _ in badge_row
        if "sonarcloud.io/api/project_badges/" in img
    ]
    assert set(dh_sonar) == {"alert_status", "coverage"}

    with pytest.raises(sync_dockerhub_readme.DockerHubValidationError, match="24000"):
        sync_dockerhub_readme.validate_payload(
            "x" * (sync_dockerhub_readme.MAX_README_BYTES + 1),
            sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION,
        )


def test_validate_sonar_badge_url_rejects_legacy_proxy_and_invalid_metric() -> None:
    """Negative regression: reject Shields Sonar proxy URLs and invalid quality_gate metric."""
    with pytest.raises(ValueError, match=r"Forbidden Shields\.io Sonar proxy"):
        validate_sonar_badge_url(
            "https://img.shields.io/sonar/security_rating/ThumbsUp-HQ_kanban?server=https://sonarcloud.io"
        )
    with pytest.raises(ValueError, match="unsupported SonarQube metric"):
        validate_sonar_badge_url(
            "https://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=quality_gate"
        )
    with pytest.raises(ValueError, match="Invalid SonarQube Cloud badge endpoint"):
        validate_sonar_badge_url(
            "http://sonarcloud.io/api/project_badges/measure?project=ThumbsUp-HQ_kanban&metric=coverage"
        )
    with pytest.raises(ValueError, match="Invalid SonarQube project parameter"):
        validate_sonar_badge_url(
            "https://sonarcloud.io/api/project_badges/measure?project=other&metric=coverage"
        )
