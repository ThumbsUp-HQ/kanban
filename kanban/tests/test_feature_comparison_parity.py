# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Automated consistency and parity tests for Feature Comparison and Core Docs (KAN-322)."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Final

from database.models.base import Base
from kanban.app import create_app

ROOT_DIR: Final[Path] = Path(__file__).resolve().parents[2]
WIKI_ROOT_DIR: Final[Path] = (
    ROOT_DIR / "thumbs-up-kanban.wiki"
    if (ROOT_DIR / "thumbs-up-kanban.wiki").is_dir()
    else Path("/home/adamoutler/kanban/thumbs-up-kanban.wiki")
)
DOCS_FC_PATH: Final[Path] = ROOT_DIR / "docs" / "FEATURE_COMPARISON.md"
WIKI_FC_PATH: Final[Path] = WIKI_ROOT_DIR / "Feature-Comparison.md"
README_PATH: Final[Path] = ROOT_DIR / "README.md"
DOCKERHUB_README_PATH: Final[Path] = ROOT_DIR / "deploy" / "dockerhub" / "README.md"
DOCS_DELTA_PATH: Final[Path] = ROOT_DIR / "docs" / "ARCHITECTURE_DELTA.md"
WIKI_DELTA_PATH: Final[Path] = WIKI_ROOT_DIR / "Architecture-Delta-and-Missing-Features.md"
WIKI_HOME_PATH: Final[Path] = WIKI_ROOT_DIR / "Home.md"
WIKI_MANIFEST_PATH: Final[Path] = (
    ROOT_DIR / "kanban" / "web" / "src" / "features" / "docs-center" / "wikiManifest.ts"
)

SHIPPED_FEATURES: Final[list[str]] = [
    "Atomic Agent Lease & Fencing",
    "Provenance & Blast-Radius Gate",
    "Dedicated Agent Workpad Slot",
    "Pre-Write Secret Redaction",
    "Crypto-Shredded Audit Chain",
    "Ephemeral OIDC Agent Auth",
    "Git Worktree / PR & Sig Gate",
    "Idempotent Import & Full Export",
    "Deterministic JSON/Unix CLI",
    "Native CFD, Lead & Aging WIP",
]

EXPECTED_KANBAN_STATUS_OVERRIDES: Final[dict[str, str]] = {}

VALID_LEGEND_TOKENS: Final[frozenset[str]] = frozenset({"✅", "⚠️", "🔐", "🆓🔌", "💰", "💸", "❌"})
FOSS_ZERO_PAYWALL_COLUMNS: Final[dict[int, str]] = {
    0: "👍kanban",
    4: "Vibe Kanban",
    5: "OpenAI Symphony",
}
FOSS_FORBIDDEN_PAYWALL_TOKENS: Final[frozenset[str]] = frozenset({"🔐", "💰"})

OBSOLETE_FEATURE_TITLES: Final[tuple[str, ...]] = (
    "Prompt-Injection Taint Gate",
    "Lossless Import & Full Export",
)

FORBIDDEN_INTERNAL_HOSTS: Final[tuple[str, ...]] = (
    "192.168.1.101",
    "k.hackedyour.info",
    "kanban.hackedyour.info",
    "inferrence1",
)

EDITION_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"\*\*Edition & Verification Date:\*\*\s*\d{4}-\d{2}-\d{2}\b"
)
GITHUB_REPO_LINK_RE: Final[re.Pattern[str]] = re.compile(
    r"https://github\.com/ThumbsUp-HQ/kanban/(?:blob|tree)/main/([A-Za-z0-9_./-]+)"
)


def extract_section_rows(content: str) -> tuple[list[tuple[str, list[str]]], dict[str, int]]:
    """Extract all 9-column capability rows and per-section counts from Sections 1-5."""
    section_rows: list[tuple[str, list[str]]] = []
    section_counts: dict[str, int] = {}
    current_section = ""
    in_section = False

    for line in content.splitlines():
        if line.startswith(("## 1. ", "## 2. ", "## 3. ", "## 4. ", "## 5. ")):
            in_section = True
            current_section = line.split(".")[0].replace("## ", "").strip()
            section_counts[current_section] = 0
            continue
        if line.startswith(("## Skeptic's FAQ", "## 6. ")):
            break
        if in_section and line.startswith("|") and not line.startswith(("| Feature", "| ---")):
            cells = [c.strip() for c in line.strip("|").split("|")]
            assert len(cells) == 9, f"Expected 9 GFM columns in row: {line}"
            section_rows.append((cells[0], cells[1:]))
            section_counts[current_section] += 1

    return section_rows, section_counts


def extract_section6_non_goal_rows(content: str) -> list[tuple[str, list[str]]]:
    """Extract all 9-column Non-Goal comparison rows from Section 6."""
    rows: list[tuple[str, list[str]]] = []
    in_sec6 = False

    for line in content.splitlines():
        if line.startswith("## 6. "):
            in_sec6 = True
            continue
        if not in_sec6:
            continue
        if line.startswith("| Use Case |"):
            break
        if line.startswith("|") and not line.startswith(("| Non-Goal Use Case", "| ---")):
            cells = [c.strip() for c in line.strip("|").split("|")]
            assert len(cells) == 9, f"Expected 9 GFM columns in Section 6 row: {line}"
            rows.append((cells[0], cells[1:]))

    return rows


def _validate_foss_zero_paywall(
    row_label: str,
    platform_cells: list[str],
) -> list[str]:
    """Enforce zero commercial paywall tokens on pure Apache-2.0 FOSS platform columns."""
    violations: list[str] = []
    for col_offset, platform_name in FOSS_ZERO_PAYWALL_COLUMNS.items():
        token = platform_cells[col_offset]
        if token in FOSS_FORBIDDEN_PAYWALL_TOKENS:
            violations.append(
                f"Feature '{row_label}' col {col_offset + 2} ({platform_name}) "
                f"violates FOSS zero-paywall invariant with '{token}'"
            )
    if platform_cells[0] == "💸":
        violations.append(
            f"Feature '{row_label}' col 2 (👍kanban) violates FOSS zero-paywall invariant with '💸'"
        )
    return violations


def validate_feature_comparison_tables(content: str) -> list[str]:
    """Validate Legend tokens, FOSS zero-paywall invariant, and Section 1-6 rows."""
    violations: list[str] = []
    try:
        section_rows, _ = extract_section_rows(content)
        section6_rows = extract_section6_non_goal_rows(content)
    except AssertionError as exc:
        return [str(exc)]

    for feat_name, platform_cells in section_rows:
        for col_idx, cell in enumerate(platform_cells, start=2):
            if cell not in VALID_LEGEND_TOKENS:
                violations.append(
                    f"Feature '{feat_name}' col {col_idx} has invalid legend token '{cell}'"
                )
        expected_status = EXPECTED_KANBAN_STATUS_OVERRIDES.get(feat_name, "✅")
        actual_status = platform_cells[0]
        if actual_status != expected_status:
            violations.append(
                f"Feature '{feat_name}' has status '{actual_status}', expected '{expected_status}'"
            )
        violations.extend(_validate_foss_zero_paywall(feat_name, platform_cells))

    for non_goal_name, platform_cells in section6_rows:
        for col_idx, cell in enumerate(platform_cells, start=2):
            if cell not in VALID_LEGEND_TOKENS:
                violations.append(
                    f"Section 6 '{non_goal_name}' col {col_idx} has invalid legend token '{cell}'"
                )
        if platform_cells[0] != "❌":
            violations.append(
                f"Section 6 '{non_goal_name}' has status '{platform_cells[0]}', expected '❌'"
            )
        violations.extend(
            _validate_foss_zero_paywall(f"Section 6: {non_goal_name}", platform_cells)
        )
    return violations


def validate_feature_comparison_hygiene(content: str) -> list[str]:
    """Validate citation, leak, obsolete-title, and dash hygiene in Feature Comparison text."""
    violations: list[str] = []
    if not EDITION_DATE_RE.search(content):
        violations.append("Missing explicit '**Edition & Verification Date:** YYYY-MM-DD' stamp")
    violations.extend(
        f"Obsolete capability title found: '{obsolete}'"
        for obsolete in OBSOLETE_FEATURE_TITLES
        if obsolete in content
    )
    if "../" in content:
        violations.append("Relative repo link '../' is forbidden")
    kan_matches = re.findall(r"\bKAN-\d+\b", content)
    if kan_matches:
        violations.append(f"Internal ticket citation(s) found: {kan_matches}")
    if ".up.sql" in content:
        violations.append("Raw migration path '.up.sql' is forbidden")
    lowered = content.lower()
    violations.extend(
        f"Internal hostname/IP leak found: '{host}'"
        for host in FORBIDDEN_INTERNAL_HOSTS
        if host in lowered
    )
    if "\u2014" in content or "\u2013" in content:
        violations.append("Unicode em-dash (U+2014) or en-dash (U+2013) is forbidden")
    return violations


def test_feature_comparison_markdown_parity() -> None:
    """Verify 1:1 parity between docs/FEATURE_COMPARISON.md and wiki Feature-Comparison.md."""
    assert DOCS_FC_PATH.exists(), f"Missing {DOCS_FC_PATH}"
    docs_lines = DOCS_FC_PATH.read_text(encoding="utf-8").splitlines()
    assert docs_lines[0] == "# Comparing 👍kanban against the others"

    if WIKI_FC_PATH.exists():
        wiki_lines = WIKI_FC_PATH.read_text(encoding="utf-8").splitlines()
        assert wiki_lines[0] == "# Comparing 👍kanban against the others"
        # All lines from line 2 onwards must match with 100% identical content
        assert docs_lines[1:] == wiki_lines[1:], (
            "Parity mismatch between docs and wiki Feature-Comparison"
        )
    else:
        manifest_text = WIKI_MANIFEST_PATH.read_text(encoding="utf-8")
        assert (
            "Comparing 👍kanban against the others" in manifest_text
            or "Comparing \\ud83d\\udc4dkanban against the others" in manifest_text
        )


def test_feature_comparison_tables_and_shipped_status() -> None:
    """Assert all 50 comparison rows in Sections 1-5 match Legend tokens and expected status."""
    content = DOCS_FC_PATH.read_text(encoding="utf-8")
    section_rows, section_counts = extract_section_rows(content)

    assert len(section_rows) == 50, f"Expected 50 feature rows, got {len(section_rows)}"
    assert section_counts == {"1": 10, "2": 9, "3": 13, "4": 8, "5": 10}, (
        f"Unexpected section row counts: {section_counts}"
    )

    feature_names = [feat for feat, _ in section_rows]
    assert "Active Directory / LDAP" in feature_names
    assert "OIDC" in feature_names
    assert "/llms.txt & Skills Discovery" in feature_names
    assert "Issue Tracker" in feature_names
    assert "Kanban Board" in feature_names
    assert "Synaptic Hybrid Vector Search" in feature_names
    assert "Inline Editor AI Autocomplete" in feature_names
    assert "Provenance & Blast-Radius Gate" in feature_names
    assert "Idempotent Import & Full Export" in feature_names
    assert "Cursor Sparkle FIM" not in feature_names
    assert "Multi-Card OIDC & LDAPS" not in feature_names
    assert "Core Kanban & Issues" not in feature_names
    assert "## Skeptic's FAQ & Methodology Notes" in content

    for token in VALID_LEGEND_TOKENS:
        assert f"* `{token}`" in content, f"Missing Legend bullet for token '{token}'"

    section6_rows = extract_section6_non_goal_rows(content)
    assert len(section6_rows) == 7, f"Expected 7 Section 6 non-goal rows, got {len(section6_rows)}"
    sec6_by_name = dict(section6_rows)
    assert "Telemetry & Usage Data Collection" in sec6_by_name
    # Symmetric rubric: both 👍kanban (col 0) and OpenAI Symphony (col 5) ship zero outbound
    # product analytics SDKs (❌), whereas Vibe Kanban (col 4) ships optional PostHog/Sentry (⚠️).
    assert sec6_by_name["Telemetry & Usage Data Collection"] == [
        "❌",
        "✅",
        "✅",
        "✅",
        "⚠️",
        "❌",
        "✅",
        "✅",
    ]
    assert "wss://<authority>" in content
    assert "KB_PUBLIC_ORIGIN" in content

    table_violations = validate_feature_comparison_tables(content)
    assert not table_violations, f"Table validation failed: {table_violations}"


def test_shipped_tickets_documented() -> None:
    """Assert all shipped capabilities are documented cleanly and obsolete titles are absent."""
    fc_text = DOCS_FC_PATH.read_text(encoding="utf-8")
    readme_text = README_PATH.read_text(encoding="utf-8")
    manifest_text = WIKI_MANIFEST_PATH.read_text(encoding="utf-8")
    combined = fc_text + "\n" + readme_text

    for feature in SHIPPED_FEATURES:
        assert feature in combined, (
            f"Feature {feature} is not documented in FEATURE_COMPARISON or README"
        )
    for obsolete in OBSOLETE_FEATURE_TITLES:
        assert obsolete not in fc_text, f"Obsolete title {obsolete} in {DOCS_FC_PATH}"
        assert obsolete not in manifest_text, f"Obsolete title {obsolete} in {WIKI_MANIFEST_PATH}"
        if WIKI_FC_PATH.exists():
            wiki_text = WIKI_FC_PATH.read_text(encoding="utf-8")
            assert obsolete not in wiki_text, f"Obsolete title {obsolete} in {WIKI_FC_PATH}"
    assert not re.findall(r"\bKAN-\d+\b", fc_text)


def test_feature_comparison_citation_leak_and_symbol_hygiene() -> None:
    """Assert zero internal leaks, valid GitHub repo citations, and clean hygiene."""
    docs_text = DOCS_FC_PATH.read_text(encoding="utf-8")
    violations = validate_feature_comparison_hygiene(docs_text)
    assert not violations, f"Hygiene violations in {DOCS_FC_PATH}: {violations}"

    for match in GITHUB_REPO_LINK_RE.finditer(docs_text):
        rel_path = match.group(1)
        target = ROOT_DIR / rel_path
        assert target.exists(), f"Cited GitHub repo path does not exist locally: {rel_path}"

    if WIKI_FC_PATH.exists():
        wiki_text = WIKI_FC_PATH.read_text(encoding="utf-8")
        wiki_violations = validate_feature_comparison_hygiene(wiki_text)
        assert not wiki_violations, f"Hygiene violations in {WIKI_FC_PATH}: {wiki_violations}"


def test_feature_comparison_hygiene_negative_cases() -> None:
    """Verify hygiene and table validator helpers catch negative synthetic fixtures."""
    valid_baseline = "**Edition & Verification Date:** 2026-12-04\nClean content.\n"
    assert validate_feature_comparison_hygiene(valid_baseline) == []

    missing_date = "Clean content without date.\n"
    missing_date_hits = validate_feature_comparison_hygiene(missing_date)
    assert any("Edition & Verification Date" in v for v in missing_date_hits)

    obsolete_doc = (
        f"{valid_baseline}Prompt-Injection Taint Gate and Lossless Import & Full Export\n"
    )
    obsolete_hits = validate_feature_comparison_hygiene(obsolete_doc)
    assert len(obsolete_hits) == 2

    rel_link_doc = f"{valid_baseline}[spec](../README.md)\n"
    assert any("../" in v for v in validate_feature_comparison_hygiene(rel_link_doc))

    ticket_doc = f"{valid_baseline}Implemented in KAN-609.\n"
    assert any("KAN-609" in v for v in validate_feature_comparison_hygiene(ticket_doc))

    migration_doc = f"{valid_baseline}See 0001_init.up.sql.\n"
    assert any(".up.sql" in v for v in validate_feature_comparison_hygiene(migration_doc))

    for host in FORBIDDEN_INTERNAL_HOSTS:
        leak_doc = f"{valid_baseline}Host: {host}\n"
        assert any(host in v for v in validate_feature_comparison_hygiene(leak_doc))

    dash_doc = f"{valid_baseline}Em\u2014dash and en\u2013dash.\n"
    assert any("em-dash" in v for v in validate_feature_comparison_hygiene(dash_doc))

    bad_table = (
        "## 1. Security\n"
        "| Feature | 👍kanban | Jira | Plane | GitHub | "
        "Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| On-Prem Multi-Container | ❌ | ❌ | ✅ | 💰 | 🎯✅ | ❌ | ❌ | 💰 |\n"
        "| Single-Container Run | 🔐 | ❌ | ❌ | ❌ | ✅ | ❌ | ❌ | ❌ |\n"
        "| Valid Partial Row | ✅ | ⚠️ | 🔐 | ⚠️ | ⚠️ | ⚠️ | ⚠️ | ⚠️ |\n"
        "| FOSS Paywall Breach | 💸 | ❌ | ❌ | ❌ | 🔐 | 💰 | ❌ | ❌ |\n"
        "## 6. When 👍kanban Is Not the Right Fit\n"
        "| Non-Goal Use Case | 👍kanban | Jira | Plane | GitHub | "
        "Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| Bad Non-Goal Row | ✅ | ❌ | ❌ | ❌ | 🔐 | 💰 | 🎯✅ | ⚠️ |\n"
    )
    table_violations = validate_feature_comparison_tables(bad_table)
    assert any("invalid legend token '🎯✅'" in v for v in table_violations)
    assert any("On-Prem Multi-Container" in v and "expected '✅'" in v for v in table_violations)
    assert any("Single-Container Run" in v and "expected '✅'" in v for v in table_violations)
    assert not any("Valid Partial Row" in v for v in table_violations)
    assert any("FOSS Paywall Breach" in v and "👍kanban" in v for v in table_violations)
    assert any("FOSS Paywall Breach" in v and "Vibe Kanban" in v for v in table_violations)
    assert any("FOSS Paywall Breach" in v and "OpenAI Symphony" in v for v in table_violations)
    assert any("Bad Non-Goal Row" in v and "expected '❌'" in v for v in table_violations)
    assert any("Bad Non-Goal Row" in v and "Vibe Kanban" in v for v in table_violations)
    assert any("Bad Non-Goal Row" in v and "OpenAI Symphony" in v for v in table_violations)
    assert any(
        "Bad Non-Goal Row" in v and "invalid legend token '🎯✅'" in v for v in table_violations
    )


def test_mcp_tool_counts_and_architecture_delta_parity() -> None:
    """Assert exact MCP tool counts and verify ARCHITECTURE_DELTA reports live metrics."""
    agent_mod = importlib.import_module("mcp.surfaces.agent")
    docs_mod = importlib.import_module("mcp.surfaces.docs")
    admin_mod = importlib.import_module("mcp.surfaces.admin")

    agent_reg = agent_mod.create_agent_registry()
    docs_reg = docs_mod.build_docs_registry()
    admin_reg = admin_mod.build_admin_registry()

    agent_count = len(agent_reg.list_specs())
    docs_count = len(docs_reg.list_specs())
    admin_count = len(admin_reg.list_specs())
    total_tools = agent_count + docs_count + admin_count

    assert agent_count == 9  # 9 core tools (workpad folded into update_ticket in KAN-881)
    assert docs_count == 3  # search, create, update
    assert admin_count == 12  # 12 admin governance tools
    assert total_tools == 24  # 9 agent + 3 docs + 12 admin

    for delta_path in [p for p in (DOCS_DELTA_PATH, WIKI_DELTA_PATH) if p.exists()]:
        text = delta_path.read_text(encoding="utf-8")
        # Ensure delta docs do not claim hybrid search is unexecuted or locked to lexical
        assert 'locking executed_mode="lexical"' not in text
        assert "24" in text

    fc_text = DOCS_FC_PATH.read_text(encoding="utf-8")
    readme_text = README_PATH.read_text(encoding="utf-8")
    assert "/mcp/agent` with 9 tools" in fc_text
    assert "24 intent-driven tools" in readme_text
    assert "24 tools / 3 surfaces" in readme_text
    assert "(`9` agent + `3` docs + `12` admin = `24` tools)" in readme_text


def test_codebase_metrics_parity() -> None:
    """Assert ORM model, migration, and OpenAPI counts in README match live codebase."""
    # Live ORM models
    orm_count = len(Base.metadata.tables)
    assert orm_count == 101, f"Expected 101 Base.metadata.tables, got {orm_count}"

    # Live migrations
    sql_up_files = list((ROOT_DIR / "database" / "migrations" / "sql").glob("*.up.sql"))
    versions_dir = ROOT_DIR / "database" / "migrations" / "versions"
    alembic_files = [f for f in versions_dir.glob("*.py") if not f.name.endswith("__init__.py")]
    assert len(sql_up_files) == 138, f"Expected 138 SQL up files, got {len(sql_up_files)}"
    assert len(alembic_files) == len(sql_up_files), (
        f"Expected {len(sql_up_files)} Alembic versions, got {len(alembic_files)}"
    )

    # Live OpenAPI schema
    app = create_app()
    openapi = app.openapi()
    paths_count = len(openapi.get("paths", {}))
    http_verbs = {"get", "post", "put", "delete", "patch", "options", "head"}
    ops_count = sum(
        len([m for m in methods if m.lower() in http_verbs])
        for methods in openapi.get("paths", {}).values()
    )
    schemas_count = len(openapi.get("components", {}).get("schemas", {}))

    assert paths_count == 332
    assert ops_count == 439
    assert schemas_count == 469

    readme_text = README_PATH.read_text(encoding="utf-8")
    assert "101 SQLAlchemy 2.0 models" in readme_text
    assert "137 Alembic single-head migrations" in readme_text
    assert "332" in readme_text
    assert "439" in readme_text
    assert "469" in readme_text


def test_wiki_manifest_synchronization() -> None:
    """Assert wikiManifest.ts contains synchronized feature comparison content."""
    assert WIKI_MANIFEST_PATH.exists()
    manifest_text = WIKI_MANIFEST_PATH.read_text(encoding="utf-8")
    assert (
        "Comparing 👍kanban against the others" in manifest_text
        or "Comparing \\ud83d\\udc4dkanban against the others" in manifest_text
    )
    assert "Atomic Agent Lease & Fencing" in manifest_text
    assert "Inline Editor AI Autocomplete" in manifest_text
    assert "Skeptic's FAQ & Methodology Notes" in manifest_text
    assert "Telemetry & Usage Data Collection" in manifest_text
    # Hermetic guard (no external wiki repo): the bundled manifest must carry the promoted row.
    assert (
        "| On-Prem Multi-Container | \\u2705 |" in manifest_text
        or "| On-Prem Multi-Container | ✅ |" in manifest_text
    )


def test_privacy_pledge_callout_present() -> None:
    """Assert verbatim zero-telemetry Privacy & Data Collection callout in both READMEs."""
    verbatim_pledge = "We request your permission to collect the following data: nothing."
    for path in (README_PATH, DOCKERHUB_README_PATH):
        assert path.exists(), f"Missing {path}"
        text = path.read_text(encoding="utf-8")
        assert verbatim_pledge in text, f"Missing verbatim privacy pledge in {path}"
        assert "connect-src 'self' wss://<authority>" in text, (
            f"Missing CSP connect-src explanation in {path}"
        )
        assert "'self'` baseline fallback" in text, (
            f"Missing strict 'self' baseline fallback explanation in {path}"
        )
        assert "'self' wss:`" not in text, (
            f"Stale wildcard wss: baseline fallback remains in {path}"
        )
        assert "connect-src 'self' wss:`)" not in text, (
            f"Stale wildcard wss: baseline fallback remains in {path}"
        )
    fc_text = DOCS_FC_PATH.read_text(encoding="utf-8")
    assert "`connect-src 'self'` baseline fallback" in fc_text, (
        "docs/FEATURE_COMPARISON.md must document strict connect-src 'self' baseline fallback"
    )
    assert "connect-src 'self' wss:`" not in fc_text, (
        "Stale wildcard wss: baseline fallback remains in docs/FEATURE_COMPARISON.md"
    )
    assert "daily outbound Codebeamer AI telemetry" in fc_text, (
        "docs/FEATURE_COMPARISON.md must justify Codebeamer ✅ with Codebeamer AI daily telemetry"
    )
    assert "SENTRY_DSN" in fc_text, (
        "docs/FEATURE_COMPARISON.md must mention SENTRY_DSN alongside POSTHOG keys for Vibe Kanban"
    )


def test_no_unicode_dashes() -> None:
    """Assert zero Unicode em-dashes (U+2014) or en-dashes (U+2013) across audited files."""
    files_to_check = [
        DOCS_FC_PATH,
        WIKI_FC_PATH,
        README_PATH,
        DOCS_DELTA_PATH,
        WIKI_DELTA_PATH,
        WIKI_HOME_PATH,
    ]
    for path in files_to_check:
        if path.exists():
            text = path.read_text(encoding="utf-8")
            assert "\u2014" not in text, f"Em-dash found in {path}"
            assert "\u2013" not in text, f"En-dash found in {path}"
