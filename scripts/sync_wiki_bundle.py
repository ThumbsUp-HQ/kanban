"""Synchronize and bundle wiki chapters and configuration references into offline manifest."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Final

_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[1]
DEFAULT_WIKI_DIR = (
    "thumbs-up-kanban.wiki"
    if Path("thumbs-up-kanban.wiki").is_dir()
    else str(_REPO_ROOT_ANCHOR / "thumbs-up-kanban.wiki")
)
_WIKI_SLUG_ALIAS_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("custom-fields", "guide-custom-fields"),
    ("roles", "role-and-permission-matrix"),
    ("permissions", "role-and-permission-matrix"),
    ("auth", "multi-card-authentication-studio"),
    ("mcp", "mcp-tools-reference"),
    ("mcp-server", "three-surface-mcp-server-architecture"),
    ("api", "rest-api-architecture-and-openapi-guide"),
    ("workflows", "scripted-workflows-and-transition-helpers"),
    ("ai", "multi-provider-ai-engine-and-runners"),
    ("standalone", "production-promotion-and-backup-runbook"),
    ("links", "universal-object-graph-and-link-auditor"),
    ("config", "configuration-value-reference"),
    ("configuration", "configuration-value-reference"),
    ("studio-config", "studio-configuration-reference"),
    ("studio-configuration", "studio-configuration-reference"),
    ("workspace-settings", "studio-configuration-reference"),
    ("project-settings", "studio-configuration-reference"),
    ("personal-settings", "studio-configuration-reference"),
    ("user-profile-and-personal-settings", "studio-configuration-reference"),
    ("diagnostics", "admin-diagnostics-and-link-inspector-studio"),
    ("link-inspector", "admin-diagnostics-and-link-inspector-studio"),
    ("migration", "multi-source-migration-and-key-alias-redirects"),
    ("migrations", "multi-source-migration-and-key-alias-redirects"),
    ("importers", "multi-source-migration-and-key-alias-redirects"),
    ("service-auth", "zero-trust-service-auth-and-workload-oidc"),
    ("workload-oidc", "zero-trust-service-auth-and-workload-oidc"),
    ("flow", "statistical-flow-telemetry-and-lean-analytics"),
    ("flow-telemetry", "statistical-flow-telemetry-and-lean-analytics"),
    ("analytics", "statistical-flow-telemetry-and-lean-analytics"),
    ("lease", "agent-lease-fencing-workpads-and-push-protection"),
    ("leases", "agent-lease-fencing-workpads-and-push-protection"),
    ("workpad", "agent-lease-fencing-workpads-and-push-protection"),
    ("push-protection", "agent-lease-fencing-workpads-and-push-protection"),
    ("rbac", "role-and-permission-matrix"),
    ("auth-studio", "multi-card-authentication-studio"),
)
DEFAULT_OUT_FILE = "kanban/web/src/features/docs-center/wikiManifest.ts"
DEFAULT_PUBLIC_DIR = "kanban/web/public"
MAX_ALIAS_HOPS: Final[int] = 8

CHAPTER_TAXONOMY: dict[str, dict[str, str]] = {
    "home": {
        "category": "informational",
        "track": "Overview",
        "subtrack": "Overview",
        "audience": "All Roles & Stakeholders",
    },
    # Track 1: Step-by-Step Guides
    "production-promotion-and-backup-runbook": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "Deployment & Backups",
        "audience": "DevOps & Platform Operators",
    },
    "migration-and-cutover-runbook": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "Data Migration",
        "audience": "Enterprise Administrators",
    },
    "guide-custom-fields": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "Custom Fields",
        "audience": "Project & Workspace Admins",
    },
    "scripted-workflows-and-transition-helpers": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "Workflow Automation",
        "audience": "Engineers & Workflow Designers",
    },
    "multi-card-authentication-studio": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "Authentication & Identity",
        "audience": "Security & Identity Administrators",
    },
    "multi-provider-ai-engine-and-runners": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "AI & Distributed Runners",
        "audience": "DevOps & Platform Architects",
    },
    "three-surface-mcp-server-architecture": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "MCP & OAuth Clients",
        "audience": "Autonomous Agent Developers",
    },
    "admin-diagnostics-and-link-inspector-studio": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "Diagnostics & Maintenance",
        "audience": "System Administrators & Core Maintainers",
    },
    "multi-source-migration-and-key-alias-redirects": {
        "category": "guide",
        "track": "Step-by-Step Guides",
        "subtrack": "Data Migration",
        "audience": "Enterprise Administrators & DevOps Engineers",
    },
    # Track 2: Feature & Field Reference
    "studio-configuration-reference": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Studio Configuration",
        "audience": "Workspace & Project Administrators",
    },
    "enterprise-whitespace-and-kanban-board": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Board & Visual Design",
        "audience": "End Users & Product Leads",
    },
    "ticket-screen-and-work-item-features": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Issue Studio & Peek Drawer",
        "audience": "Software Engineers & Contributors",
    },
    "hierarchical-docs-and-stickies-with-smart-promotion": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Knowledge Management",
        "audience": "Technical Writers & Product Managers",
    },
    "blinking-cursor-sparkle-completion-engine": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Inline AI Completion",
        "audience": "Authors & Engineers",
    },
    "mcp-tools-reference": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Protocol Reference",
        "audience": "AI Integrators & Developers",
    },
    "rest-api-architecture-and-openapi-guide": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "API & SDK Reference",
        "audience": "Frontend & Backend Developers",
    },
    "statistical-flow-telemetry-and-lean-analytics": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Flow Telemetry & Analytics",
        "audience": "Engineering Leads, Product Managers & Scrum Masters",
    },
    # Track 3: Security & Adoption Overview
    "role-and-permission-matrix": {
        "category": "informational",
        "track": "Security & Adoption Overview",
        "subtrack": "Access Control & Governance",
        "audience": "Security Officers & Compliance Auditors",
    },
    "zero-trust-security-and-access-visibility": {
        "category": "informational",
        "track": "Security & Adoption Overview",
        "subtrack": "Zero-Trust Architecture",
        "audience": "Security Architects & Hardening Engineers",
    },
    "security-and-stride-threat-matrix": {
        "category": "informational",
        "track": "Security & Adoption Overview",
        "subtrack": "Zero-Trust Architecture",
        "audience": "Security Officers & Compliance Auditors",
    },
    "feature-comparison": {
        "category": "informational",
        "track": "Security & Adoption Overview",
        "subtrack": "Market & Capability Analysis",
        "audience": "Technology Evaluators & Leadership",
    },
    # Track 4: Engineering & Security Architecture
    "system-topology-and-multi-container-architecture": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Functional Architecture",
        "audience": "Infrastructure & Systems Architects",
    },
    "universal-object-graph-and-link-auditor": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Functional Architecture",
        "audience": "Database Engineers & Core Architects",
    },
    "real-time-web-and-websocket-architecture": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Functional Architecture",
        "audience": "Realtime Systems & Network Engineers",
    },
    "canonical-markdown-and-safe-media-pipeline": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Functional Architecture",
        "audience": "Security Engineers & Content Architects",
    },
    "clean-db-testing-and-governance-gates": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Functional Architecture",
        "audience": "QA Engineers & Test Automation Leads",
    },
    "admin-custom-scripted-fields-and-sandbox": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Security Architecture",
        "audience": "Security Architects & Sandbox Engineers",
    },
    "custom-scripts-and-json-security-architecture": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Security Architecture",
        "audience": "Application Security Engineers",
    },
    "zero-trust-service-auth-and-workload-oidc": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Security Architecture",
        "audience": "Security Architects & Application Engineers",
    },
    "agent-lease-fencing-workpads-and-push-protection": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Agent Systems Architecture",
        "audience": "AI Platform Architects & Autonomous Agent Developers",
    },
    "architecture-delta-and-missing-features": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Engineering Appendix",
        "audience": "Core Contributors & Maintainers",
    },
    "user-tasks-and-qa-matrix": {
        "category": "architectural",
        "track": "Engineering & Security Architecture",
        "subtrack": "Engineering Appendix",
        "audience": "Forensic QA & Certification Auditors",
    },
    "configuration-value-reference": {
        "category": "informational",
        "track": "Feature & Field Reference",
        "subtrack": "Studio Configuration",
        "audience": "System Administrators",
    },
}


def slugify(text: str) -> str:
    """Generate a clean URL-safe anchor slug from heading text."""
    clean = re.sub(r"\[.*?\]\(.*?\)", "", text)  # remove links
    clean = re.sub(r"`([^`]*)`", r"\1", clean)  # unwrap inline code
    clean = re.sub(r"^[0-9]+\.\s*", "", clean.strip())  # remove leading numbers
    clean = clean.lower().strip()
    clean = re.sub(r"[^a-z0-9\s_-]", "", clean)
    clean = re.sub(r"[\s_]+", "-", clean)
    return clean.strip("-") or "section"


def _strip_heading_decorations(raw_heading: str) -> str:
    """Strip inline HTML anchor tags and trailing (`#...`) suffixes identically to renderer."""
    cleaned = re.sub(
        r'<a\s+(?:id|name)=["\'][^"\']*["\']\s*>\s*</a>',
        "",
        raw_heading,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s*\(`#[^`]+`\)$", "", cleaned).strip()


def _advance_code_fence(
    trimmed: str,
    *,
    in_code_block: bool,
    fence_char: str | None,
    fence_len: int,
) -> tuple[bool, str | None, int, bool]:
    """Track CommonMark backtick/tilde code fences; return updated state and whether to skip."""
    if in_code_block:
        close_match = re.match(r"^(`{3,}|~{3,})\s*$", trimmed)
        if (
            close_match
            and fence_char is not None
            and close_match.group(1).startswith(fence_char)
            and len(close_match.group(1)) >= fence_len
        ):
            return False, None, 0, True
        return True, fence_char, fence_len, True

    open_match = re.match(r"^(`{3,}|~{3,})(.*)$", trimmed)
    if open_match:
        marker = open_match.group(1)
        info = open_match.group(2).strip()
        if not marker.startswith("`") or "`" not in info:
            return True, ("~" if marker.startswith("~") else "`"), len(marker), True
    return False, None, 0, False


def sanitize_dashes(text: str) -> str:
    """Ensure zero em-dash or en-dash characters exist in output."""
    return text.replace("\u2014", "-").replace("\u2013", "-")


def parse_sidebar(sidebar_content: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Parse _Sidebar.md to extract category hierarchies and chapter titles."""
    categories: list[dict[str, Any]] = []
    current_category: dict[str, Any] | None = None
    file_to_category: dict[str, str] = {}

    for line in sidebar_content.splitlines():
        cat_match = re.match(r"^-\s+\*\*(.*?)\*\*", line)
        if cat_match:
            cat_name = cat_match.group(1).strip()
            current_category = {"name": cat_name, "chapters": []}
            categories.append(current_category)
            continue

        item_match = re.match(r"^\s*-\s+\[(.+)\]\(([^)]+)\)", line)
        if item_match and current_category:
            title = item_match.group(1).strip()
            target = item_match.group(2).strip()
            target_slug = target.split("#", 1)[0].removesuffix(".md")
            current_category["chapters"].append({"title": title, "file": target_slug})
            file_to_category[target_slug.lower()] = current_category["name"]

    return categories, file_to_category


def extract_sections_and_summary(content: str) -> tuple[list[dict[str, Any]], str, str]:
    """Extract sections, deduplicated anchor ids, main title, and excerpt summary from markdown."""
    normalized = content.replace("\r\n", "\n")
    normalized = re.sub(r"<!--[\s\S]*?-->", "", normalized)
    lines = normalized.splitlines()
    sections: list[dict[str, Any]] = []
    title = ""
    summary = ""
    paragraph_lines: list[str] = []
    excluded_prefixes = ("#", "-", "*", "|", ">", "```", "~~~", "---", "<", "!")
    seen_slugs: dict[str, int] = {}
    in_code_block = False
    fence_char: str | None = None
    fence_len = 0

    for line in lines:
        trimmed = line.strip()
        in_code_block, fence_char, fence_len, should_skip = _advance_code_fence(
            trimmed,
            in_code_block=in_code_block,
            fence_char=fence_char,
            fence_len=fence_len,
        )
        if should_skip:
            continue

        h_all_match = re.match(r"^(#{1,6})\s+(.+)$", trimmed)
        if h_all_match:
            level = len(h_all_match.group(1))
            raw_heading = _strip_heading_decorations(h_all_match.group(2))
            if level == 1 and not title:
                title = sanitize_dashes(raw_heading)

            base_slug = slugify(raw_heading)
            prev_count = seen_slugs.get(base_slug, 0)
            seen_slugs[base_slug] = prev_count + 1
            sec_id = base_slug if prev_count == 0 else f"{base_slug}-{prev_count + 1}"

            if level in (2, 3):
                sec_title = sanitize_dashes(raw_heading.replace("`", ""))
                sections.append({"id": sec_id, "title": sec_title, "level": level})
            continue

        if not summary and trimmed and not trimmed.startswith(excluded_prefixes):
            paragraph_lines.append(trimmed)
        elif paragraph_lines and not summary:
            summary = sanitize_dashes(" ".join(paragraph_lines))

    if not summary and paragraph_lines:
        summary = sanitize_dashes(" ".join(paragraph_lines))

    return sections, title, summary


def build_configuration_reference() -> dict[str, list[dict[str, str]]]:
    """Build structured configuration value reference tables."""
    return {
        "environment_variables": [
            {
                "key": "DATABASE_URL",
                "type": "string (URL)",
                "default": "postgresql://<db_user>:<db_password>@localhost:5432/kanban",
                "description": "PostgreSQL connection string with UTF-8 and RLS support.",
            },
            {
                "key": "KANBAN_STANDALONE_MODE",
                "type": "boolean",
                "default": "false",
                "description": "Single-container standalone flag. Gates nsjail sandboxes.",
            },
            {
                "key": "KANBAN_SECRET_KEY",
                "type": "string (min 32 chars)",
                "default": "(required)",
                "description": "Cryptographic key for signing session cookies and tokens.",
            },
            {
                "key": "AI_PROVIDER",
                "type": "enum (openai, gemini, ollama, custom)",
                "default": "gemini",
                "description": "Default active AI engine provider for sparkle completions.",
            },
            {
                "key": "RUNNER_MTLS_CERT_PATH",
                "type": "string (filesystem path)",
                "default": "/etc/kanban/certs/client.crt",
                "description": "Client cert for outbound mTLS remote repository runners.",
            },
            {
                "key": "KANBAN_REPO_MIRROR_DIR",
                "type": "string (filesystem path)",
                "default": "/var/lib/kanban/data/git-mirrors",
                "description": "Primary root directory for read-only project bare Git mirrors.",
            },
            {
                "key": "KANBAN_GIT_MIRRORS_DIR",
                "type": "string (filesystem path)",
                "default": "/var/lib/kanban/data/git-mirrors",
                "description": "Fallback alias directory for bare Git mirror storage.",
            },
            {
                "key": "KANBAN_ALLOW_FILE_PROTOCOL_MIRRORS",
                "type": "enum (0, 1)",
                "default": "0",
                "description": (
                    "Permit local file:// bare mirrors in gate worker tests "
                    "(set 1 only in test harnesses)."
                ),
            },
            {
                "key": "KANBAN_OLLAMA_NUM_CTX",
                "type": "integer (2048..262144)",
                "default": "65536",
                "description": (
                    "Default Ollama context window (num_ctx) when omitted from provider settings."
                ),
            },
        ],
        "custom_field_tiers": [
            {
                "tier": "scalar",
                "latency_budget": "<1ms",
                "standalone": "Supported",
                "compose": "Supported",
                "description": "Static metadata, manual attributes, default strings.",
            },
            {
                "tier": "formula",
                "latency_budget": "<5ms",
                "standalone": "Supported",
                "compose": "Supported",
                "description": "In-process Python AST math, date arithmetic, conditionals.",
            },
            {
                "tier": "wasm",
                "latency_budget": "<25ms",
                "standalone": "Supported",
                "compose": "Supported",
                "description": "Compiled C, Rust, or AssemblyScript wasmtime runtime.",
            },
            {
                "tier": "nsjail",
                "latency_budget": "<250ms",
                "standalone": "Gated (Fail-closed)",
                "compose": "Supported",
                "description": "Isolated Linux namespace sandbox container.",
            },
        ],
        "system_roles_and_capabilities": [
            {
                "role": "SERVER_ADMIN",
                "scope": "Server",
                "description": "Full administrative authority over authentication and runners.",
            },
            {
                "role": "WORKSPACE_ADMIN",
                "scope": "Workspace",
                "description": "Workspace policy, user provisioning, and group management.",
            },
            {
                "role": "PROJECT_ADMIN",
                "scope": "Project",
                "description": "Project workflows, transition helpers, and custom fields.",
            },
            {
                "role": "MEMBER",
                "scope": "Project/Workspace",
                "description": "Create, edit, transition, and comment on work items and docs.",
            },
            {
                "role": "VIEWER",
                "scope": "Project/Workspace",
                "description": "Read-only access to work items, boards, and docs.",
            },
        ],
    }


def build_config_chapter(order_idx: int) -> dict[str, Any]:
    """Generate the synthetic Configuration Value Reference chapter."""
    config_refs = build_configuration_reference()
    config_sections = [
        {"id": "environment-variables", "title": "Environment Variables", "level": 2},
        {
            "id": "custom-field-execution-tiers",
            "title": "Custom Field Execution Tiers",
            "level": 2,
        },
        {
            "id": "system-roles-and-capabilities",
            "title": "System Roles and Capabilities",
            "level": 2,
        },
    ]

    lines = [
        "# [Informational] Configuration Value Reference",
        "",
        "Authoritative reference guide for system environment variables and execution tiers.",
        "",
        "## Environment Variables",
        "",
        "| Key | Type | Default | Description |",
        "| :--- | :--- | :--- | :--- |",
    ]
    lines.extend(
        f"| `{item['key']}` | {item['type']} | `{item['default']}` | {item['description']} |"
        for item in config_refs["environment_variables"]
    )
    lines.extend(
        [
            "",
            "## Custom Field Execution Tiers",
            "",
            "| Tier | Latency Budget | Standalone Mode | Multi-Container Compose | Best Used For |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    lines.extend(
        f"| **{t['tier']}** | {t['latency_budget']} | {t['standalone']} | "
        f"{t['compose']} | {t['description']} |"
        for t in config_refs["custom_field_tiers"]
    )
    lines.extend(
        [
            "",
            "## System Roles and Capabilities",
            "",
            "| Role | Scope | Description |",
            "| :--- | :--- | :--- |",
        ]
    )
    lines.extend(
        f"| **{r['role']}** | {r['scope']} | {r['description']} |"
        for r in config_refs["system_roles_and_capabilities"]
    )

    content = sanitize_dashes("\n".join(lines))
    meta = CHAPTER_TAXONOMY["configuration-value-reference"]
    return {
        "slug": "configuration-value-reference",
        "title": "[Informational] Configuration Value Reference",
        "category": meta["category"],
        "track": meta["track"],
        "subtrack": meta["subtrack"],
        "audience": meta["audience"],
        "order": order_idx,
        "summary": "Reference guide for system environment variables and execution tiers.",
        "sections": config_sections,
        "content": content,
    }


def sync_wiki_images(wiki_path: Path, public_dir: Path) -> int:
    """Copy wiki image assets into public/docs-images directory."""
    images_src = wiki_path / "images"
    if not images_src.exists() or not images_src.is_dir():
        fallback = _REPO_ROOT_ANCHOR / "thumbs-up-kanban.wiki" / "images"
        if fallback.exists() and fallback.is_dir():
            images_src = fallback
        else:
            return 0

    docs_images_dir = public_dir / "docs-images"
    docs_images_dir.mkdir(parents=True, exist_ok=True)

    copied = 0
    for img in sorted(images_src.iterdir()):
        if img.is_file() and img.suffix.lower() in {".png", ".svg", ".jpg", ".jpeg", ".webp"}:
            shutil.copy2(img, docs_images_dir / img.name)
            copied += 1
    return copied


def _build_slug_alias_map() -> dict[str, str]:
    """Build normalized lowercase alias -> target slug mapping."""
    return {k.lower().strip(): v.lower().strip() for k, v in _WIKI_SLUG_ALIAS_PAIRS}


def resolve_slug_alias(
    slug: str,
    slug_aliases: dict[str, str],
    known_slugs: set[str] | dict[str, Any],
    *,
    max_hops: int = MAX_ALIAS_HOPS,
) -> str:
    """Resolve a slug through up to max_hops transitive aliases with cycle detection."""
    current = slug.lower().strip()
    visited = {current}
    for _ in range(max_hops):
        if current in known_slugs:
            return current
        next_slug = slug_aliases.get(current, "").lower().strip()
        if not next_slug or next_slug in visited:
            return current
        visited.add(next_slug)
        current = next_slug
    return current


def _resolve_chapter_taxonomy(
    slug: str,
    title: str,
    file_to_cat: dict[str, str],
    alias_map: dict[str, str],
) -> dict[str, str]:
    """Resolve chapter taxonomy directly or via renamed-slug aliases in _WIKI_SLUG_ALIAS_PAIRS."""
    if slug in CHAPTER_TAXONOMY:
        return CHAPTER_TAXONOMY[slug]

    forward_target = resolve_slug_alias(slug, alias_map, CHAPTER_TAXONOMY)
    if forward_target in CHAPTER_TAXONOMY:
        return CHAPTER_TAXONOMY[forward_target]

    for candidate_slug, taxonomy in CHAPTER_TAXONOMY.items():
        if resolve_slug_alias(candidate_slug, alias_map, {slug}) == slug:
            return taxonomy

    return {
        "category": (
            "guide"
            if title.startswith("[Guide]")
            else ("architectural" if title.startswith("[Architectural]") else "informational")
        ),
        "track": file_to_cat.get(slug, "Feature & Field Reference"),
        "subtrack": "General",
        "audience": "Developers & Operators",
    }


def _append_sidebar_target(
    raw_target: str,
    files_by_slug: dict[str, Path],
    alias_map: dict[str, str],
    ordered_slots: list[str],
    seen_slots: set[str],
) -> None:
    """Resolve and append a single _Sidebar.md chapter target if not already scheduled."""
    if not raw_target or raw_target in seen_slots:
        return
    if raw_target == "configuration-value-reference" or raw_target in files_by_slug:
        ordered_slots.append(raw_target)
        seen_slots.add(raw_target)
        return
    resolved_target = resolve_slug_alias(raw_target, alias_map, files_by_slug)
    if resolved_target in files_by_slug and resolved_target not in seen_slots:
        ordered_slots.append(resolved_target)
        seen_slots.add(resolved_target)


def _collect_sidebar_ordered_slugs(
    files_by_slug: dict[str, Path],
    sidebar_categories: list[dict[str, Any]] | None,
    alias_map: dict[str, str],
) -> list[str]:
    """Compute chapter order: home first, _Sidebar.md sequence, unlisted sorted, config ref."""
    ordered_slots: list[str] = []
    seen_slots: set[str] = set()

    if "home" in files_by_slug:
        ordered_slots.append("home")
        seen_slots.add("home")

    for cat in sidebar_categories or ():
        for ch in cat.get("chapters", []):
            _append_sidebar_target(
                str(ch.get("file", "")).lower().strip(),
                files_by_slug,
                alias_map,
                ordered_slots,
                seen_slots,
            )

    for slug in sorted(files_by_slug):
        if slug not in seen_slots:
            ordered_slots.append(slug)
            seen_slots.add(slug)

    if "configuration-value-reference" not in seen_slots:
        ordered_slots.append("configuration-value-reference")

    return ordered_slots


def load_chapters_from_wiki(
    wiki_path: Path,
    file_to_cat: dict[str, str],
    sidebar_categories: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Scan and parse markdown files from the wiki directory in reading-journey order."""
    files_by_slug = {
        md_file.stem.lower(): md_file
        for md_file in sorted(wiki_path.glob("*.md"))
        if not md_file.stem.startswith("_")
    }
    alias_map = _build_slug_alias_map()
    ordered_slots = _collect_sidebar_ordered_slugs(files_by_slug, sidebar_categories, alias_map)

    chapters: list[dict[str, Any]] = []
    for order_idx, slug in enumerate(ordered_slots, start=1):
        if slug == "configuration-value-reference" and slug not in files_by_slug:
            chapters.append(build_config_chapter(order_idx))
            continue

        md_file = files_by_slug[slug]
        name = md_file.stem
        raw_content = md_file.read_text(encoding="utf-8")
        clean_content = sanitize_dashes(raw_content)

        sections, extracted_title, summary = extract_sections_and_summary(clean_content)
        title = extracted_title or name.replace("-", " ")
        taxonomy = _resolve_chapter_taxonomy(slug, title, file_to_cat, alias_map)

        chapters.append(
            {
                "slug": slug,
                "title": title,
                "category": taxonomy["category"],
                "track": taxonomy["track"],
                "subtrack": taxonomy["subtrack"],
                "audience": taxonomy["audience"],
                "order": order_idx,
                "summary": summary or f"Documentation guide for {title}.",
                "sections": sections,
                "content": clean_content,
            }
        )

    return chapters


def generate_manifest_ts(
    chapters: list[dict[str, Any]],
    slug_aliases: dict[str, str],
    sidebar_categories: list[dict[str, Any]] | None = None,
) -> str:
    """Format and generate the TypeScript bundle string."""
    slug_to_chapter = {ch["slug"]: ch for ch in chapters}
    categories_list: list[dict[str, Any]] = []

    if sidebar_categories:
        for cat in sidebar_categories:
            cat_chapters = []
            for ch in cat["chapters"]:
                target_slug = ch["file"].lower()
                ch_obj = slug_to_chapter.get(target_slug)
                if ch_obj:
                    cat_chapters.append(
                        {
                            "slug": target_slug,
                            "title": ch_obj["title"],
                            "category": ch_obj["category"],
                        }
                    )
            if cat_chapters:
                categories_list.append({"name": cat["name"], "chapters": cat_chapters})

    included_slugs = {item["slug"] for cat in categories_list for item in cat["chapters"]}
    for ch in chapters:
        if ch["slug"] not in included_slugs:
            target_cat_name = "Track 2: Feature & Field Reference"
            target_cat = next((c for c in categories_list if c["name"] == target_cat_name), None)
            if target_cat:
                target_cat["chapters"].append(
                    {
                        "slug": ch["slug"],
                        "title": ch["title"],
                        "category": ch["category"],
                    }
                )
            else:
                categories_list.append(
                    {
                        "name": ch["track"],
                        "chapters": [
                            {
                                "slug": ch["slug"],
                                "title": ch["title"],
                                "category": ch["category"],
                            }
                        ],
                    }
                )

    config_refs = build_configuration_reference()
    dumped_chapters = json.dumps(chapters, indent=2)
    dumped_categories = json.dumps(categories_list, indent=2)
    dumped_config = json.dumps(config_refs, indent=2)
    dumped_aliases = json.dumps(slug_aliases, indent=2)

    ts_code = f"""// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
// Generated automatically by scripts/sync_wiki_bundle.py. Do not edit manually.

export type WikiChapterCategory = 'guide' | 'informational' | 'architectural';

export interface WikiSection {{
  id: string;
  title: string;
  level: number;
}}

export interface WikiChapter {{
  slug: string;
  title: string;
  category: WikiChapterCategory;
  track: string;
  subtrack: string;
  audience: string;
  order: number;
  summary: string;
  sections: WikiSection[];
  content: string;
}}

export interface WikiCategory {{
  name: string;
  chapters: {{ slug: string; title: string; category?: WikiChapterCategory }}[];
}}

export type ConfigReferenceItem = Record<string, string>;

export const WIKI_CHAPTERS: WikiChapter[] = {dumped_chapters};

export const WIKI_CATEGORIES: WikiCategory[] = {dumped_categories};

export const CONFIG_REFERENCES: Record<string, ConfigReferenceItem[]> = {dumped_config};

export const SLUG_ALIASES: Record<string, string> = {dumped_aliases};

export const CHAPTER_BY_SLUG: Record<string, WikiChapter> = Object.fromEntries(
  WIKI_CHAPTERS.map((ch) => [ch.slug, ch]),
);

export function resolveChapterSlug(slugOrAlias: string): string {{
  let normalized = slugOrAlias.toLowerCase().trim();
  while (normalized.startsWith('#')) {{
    normalized = normalized.slice(1);
  }}
  const maxHops = {MAX_ALIAS_HOPS};
  const visited = new Set<string>([normalized]);
  let current = normalized;
  for (let hop = 0; hop < maxHops; hop += 1) {{
    if (Object.prototype.hasOwnProperty.call(CHAPTER_BY_SLUG, current)) {{
      return current;
    }}
    const rawNext = Object.prototype.hasOwnProperty.call(SLUG_ALIASES, current)
      ? SLUG_ALIASES[current]
      : undefined;
    if (!rawNext) {{
      return current;
    }}
    const nextSlug = rawNext.toLowerCase().trim();
    if (!nextSlug || visited.has(nextSlug)) {{
      return current;
    }}
    visited.add(nextSlug);
    current = nextSlug;
  }}
  return current;
}}

export function getChapter(slugOrAlias: string): WikiChapter | undefined {{
  const resolved = resolveChapterSlug(slugOrAlias);
  return CHAPTER_BY_SLUG[resolved];
}}
"""
    return sanitize_dashes(ts_code)


def _check_raw_cli_text(raw_path: str, *, label: str) -> None:
    if not raw_path.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):  # noqa: PLR2004
        msg = f"Invalid {label} path: {raw_path!r}"
        raise ValueError(msg)


def _resolve_allowed_cli_path(raw_path: str, *, label: str) -> Path:
    _check_raw_cli_text(raw_path, label=label)
    real_target = os.path.realpath(raw_path)
    repo_dir = os.path.realpath(_REPO_ROOT_ANCHOR)
    if real_target == repo_dir or real_target.startswith(repo_dir + os.sep):
        return Path(real_target)
    cwd_dir = os.path.realpath(Path.cwd())
    if real_target == cwd_dir or real_target.startswith(cwd_dir + os.sep):
        return Path(real_target)
    tmp_dir = os.path.realpath(tempfile.gettempdir())
    if real_target != tmp_dir and not real_target.startswith(tmp_dir + os.sep):
        msg = f"{label} escapes allowed roots: {raw_path}"
        raise ValueError(msg)
    return Path(real_target)


def sync_wiki(
    wiki_dir_str: str,
    out_file_str: str,
    public_dir_str: str = DEFAULT_PUBLIC_DIR,
) -> None:
    """Read wiki files, bundle into manifest, copy images, and write TypeScript module."""
    wiki_path = _resolve_allowed_cli_path(wiki_dir_str, label="--wiki-dir")
    out_path = _resolve_allowed_cli_path(out_file_str, label="--out-file")
    public_path = _resolve_allowed_cli_path(public_dir_str, label="--public-dir")

    if not wiki_path.exists() or not wiki_path.is_dir():
        sys.stderr.write(f"Error: wiki directory {wiki_dir_str} does not exist.\n")
        sys.exit(1)

    sidebar_file = wiki_path / "_Sidebar.md"
    sidebar_content = ""
    if sidebar_file.exists():
        sidebar_content = sidebar_file.read_text(encoding="utf-8")

    categories_spec, file_to_cat = parse_sidebar(sidebar_content)

    slug_aliases = dict(_WIKI_SLUG_ALIAS_PAIRS)

    copied_images = sync_wiki_images(wiki_path, public_path)

    chapters = load_chapters_from_wiki(wiki_path, file_to_cat, categories_spec)
    ts_code = generate_manifest_ts(chapters, slug_aliases, categories_spec)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(ts_code, encoding="utf-8")
    count = len(chapters)
    size = len(ts_code)
    sys.stdout.write(
        f"Successfully synchronized {count} wiki chapters into {out_file_str} ({size} bytes, "
        f"{copied_images} images copied to {public_dir_str}/docs-images).\n"
    )


def main() -> None:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(
        description="Synchronize wiki bundle into offline TypeScript manifest."
    )
    parser.add_argument(
        "--wiki-dir",
        default=DEFAULT_WIKI_DIR,
        help="Path to wiki repository directory containing .md chapters.",
    )
    parser.add_argument(
        "--out-file",
        default=DEFAULT_OUT_FILE,
        help="Target TypeScript file to generate.",
    )
    parser.add_argument(
        "--public-dir",
        default=DEFAULT_PUBLIC_DIR,
        help="Target public web directory for static documentation assets.",
    )
    args = parser.parse_args()
    sync_wiki(args.wiki_dir, args.out_file, args.public_dir)


if __name__ == "__main__":
    main()
