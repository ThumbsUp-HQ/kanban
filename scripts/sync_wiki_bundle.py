"""Synchronize and bundle wiki chapters and configuration references into offline manifest."""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import secrets
import stat
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Final

_PNG_SIGNATURE: Final[bytes] = b"\x89PNG\r\n\x1a\n"
_PNG_IHDR_HEADER_LEN: Final[int] = 24
_PNG_IHDR_DATA_LEN: Final[int] = 13
_MAX_PNG_DIMENSION: Final[int] = 0x7FFFFFFF
_MAX_TEXT_BYTES: Final[int] = 8 * 1024 * 1024
_MAX_IMAGE_BYTES: Final[int] = 25 * 1024 * 1024
_ASCII_SPACE_CODE: Final[int] = 0x20
_ASCII_DEL_CODE: Final[int] = 0x7F
_ALLOWED_IMAGE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".png", ".svg", ".jpg", ".jpeg", ".webp"}
)
_SVG_DTD_RE: Final[re.Pattern[str]] = re.compile(r"(?i)<!\s*(?:doctype|entity)\b")
_SVG_BOMS: Final[tuple[bytes, ...]] = (
    b"\xff\xfe",
    b"\xfe\xff",
    b"\x00\x00\xfe\xff",
    b"\xff\xfe\x00\x00",
)
_UNSAFE_SVG_TAGS: Final[frozenset[str]] = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "object",
        "embed",
        "applet",
        "meta",
        "base",
        "link",
        "audio",
        "video",
        "canvas",
        "form",
        "input",
        "button",
        "textarea",
        "select",
        "set",
        "animate",
        "animatemotion",
        "animatetransform",
        "animatecolor",
        "feimage",
        "handler",
        "listener",
    }
)
_SVG_URI_ATTRS: Final[frozenset[str]] = frozenset({"href", "src", "action", "formaction", "poster"})
_SVG_CSS_COMMENT_RE: Final[re.Pattern[str]] = re.compile(r"/\*.*?\*/", re.DOTALL)
_UNSAFE_SVG_STYLE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?is)@import\b|expression\s*\(|javascript\s*:|vbscript\s*:|data\s*:|url\s*\(\s*(?!['\"]?#)"
)
_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[1]


def _reject_symlink_path(path: Path, *, label: str) -> None:
    """Reject symlinks on the target path or any existing parent component."""
    if path.is_symlink():
        msg = f"Symlink refused for {label}: {path}"
        raise ValueError(msg)
    for parent in path.parents:
        if parent in {Path(), Path(parent.anchor)}:
            continue
        if parent.is_symlink():
            msg = f"Symlink parent directory refused for {label}: {parent}"
            raise ValueError(msg)


def _read_bytes_nofollow(path: Path, *, label: str, max_bytes: int) -> bytes:
    """Open path with O_NOFOLLOW, verify regular file, and read bounded bytes."""
    _reject_symlink_path(path, label=label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"Symlink refused for {label}: {path}"
            raise ValueError(msg) from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Non-regular file refused for {label}: {path}"
            raise ValueError(msg)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                msg = f"{label} exceeds maximum size of {max_bytes} bytes: {path}"
                raise ValueError(msg)
            chunks.append(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks)


def _read_text_nofollow(path: Path, *, label: str) -> str:
    """Read bounded UTF-8 text from a regular non-symlink file using O_NOFOLLOW."""
    return _read_bytes_nofollow(path, label=label, max_bytes=_MAX_TEXT_BYTES).decode("utf-8")


def _write_bytes_nofollow_atomic(path: Path, payload: bytes, *, label: str) -> None:
    """Atomically write bytes with O_NOFOLLOW temp creation and symlink re-verification."""
    _reject_symlink_path(path, label=label)
    path.parent.mkdir(parents=True, exist_ok=True)
    parent_st = os.lstat(path.parent)
    if stat.S_ISLNK(parent_st.st_mode) or not stat.S_ISDIR(parent_st.st_mode):
        msg = f"Invalid parent directory for {label}: {path.parent}"
        raise ValueError(msg)
    tmp_path = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, flags, 0o644)
    fd_owned = False
    try:
        handle = os.fdopen(fd, "wb")
        fd_owned = True
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _reject_symlink_path(path, label=label)
        tmp_path.replace(path)
    except BaseException:
        if not fd_owned:
            os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise


def _xml_local_name(name: str) -> str:
    """Return namespace-stripped lowercase XML element or attribute local name."""
    return name.rsplit("}", 1)[-1].split(":", 1)[-1].lower()


def _validate_svg_style(style_text: str, *, path: Path) -> None:
    """Reject dangerous CSS directives or non-fragment url() references in SVG styles."""
    cleaned = _SVG_CSS_COMMENT_RE.sub("", style_text)
    if _UNSAFE_SVG_STYLE_RE.search(cleaned):
        msg = f"Unsafe active content rejected in SVG asset: {path}"
        raise ValueError(msg)


def _validate_svg_element(elem: ET.Element, *, path: Path) -> None:
    """Reject unsafe SVG elements, event handlers, non-fragment URIs, and unsafe styles."""
    local_tag = _xml_local_name(elem.tag)
    if local_tag in _UNSAFE_SVG_TAGS:
        msg = f"Unsafe active content rejected in SVG asset: {path}"
        raise ValueError(msg)
    for attr_name, attr_val in elem.attrib.items():
        local_attr = _xml_local_name(attr_name)
        if local_attr.startswith("on"):
            msg = f"Unsafe active content rejected in SVG asset: {path}"
            raise ValueError(msg)
        if local_attr in _SVG_URI_ATTRS:
            stripped = "".join(
                ch for ch in attr_val if _ASCII_SPACE_CODE < ord(ch) != _ASCII_DEL_CODE
            )
            if not stripped.startswith("#"):
                msg = f"Unsafe active content rejected in SVG asset: {path}"
                raise ValueError(msg)
        elif local_attr == "style":
            _validate_svg_style(attr_val, path=path)
    if local_tag == "style" and elem.text:
        _validate_svg_style(elem.text, path=path)


def _validate_svg_bytes(svg_bytes: bytes, *, path: Path) -> None:
    """Parse SVG strictly and reject scripts, DTD/entities, handlers, and external URIs."""
    if b"\x00" in svg_bytes or svg_bytes.startswith(_SVG_BOMS):
        msg = f"Unsafe active content rejected in SVG asset: {path}"
        raise ValueError(msg)
    try:
        decoded = svg_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        msg = f"Unsafe active content rejected in SVG asset: {path}"
        raise ValueError(msg) from exc
    if _SVG_DTD_RE.search(decoded):
        msg = f"Unsafe active content rejected in SVG asset: {path}"
        raise ValueError(msg)
    try:
        root = ET.fromstring(decoded)  # noqa: S314 - DTD/ENTITY rejected; stdlib-only parser
    except ET.ParseError as exc:
        msg = f"Unsafe active content rejected in SVG asset: {path}"
        raise ValueError(msg) from exc
    if _xml_local_name(root.tag) != "svg":
        msg = f"Unsafe active content rejected in SVG asset: {path}"
        raise ValueError(msg)
    for elem in root.iter():
        _validate_svg_element(elem, path=path)


def git_common_repo_root(repo_root: Path) -> Path | None:
    """Resolve parent checkout root when running inside a linked git worktree."""
    dot_git = repo_root / ".git"
    if dot_git.is_symlink() or not dot_git.is_file():
        return None
    try:
        raw = dot_git.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not raw.startswith("gitdir:"):
        return None
    gitdir_str = raw.removeprefix("gitdir:").strip()
    gitdir_path = (repo_root / gitdir_str).resolve()
    if gitdir_path.parent.name == "worktrees" and gitdir_path.parents[1].name == ".git":
        return gitdir_path.parents[2]
    return None


def detect_default_wiki_dir(repo_root: Path) -> str:
    """Auto-detect thumbs-up-kanban.wiki across CWD, repo root, and parent git worktree root."""
    if Path("thumbs-up-kanban.wiki").is_dir():
        return "thumbs-up-kanban.wiki"
    local_candidate = repo_root / "thumbs-up-kanban.wiki"
    if local_candidate.is_dir():
        return str(local_candidate)
    common_root = git_common_repo_root(repo_root)
    if common_root is not None:
        common_wiki = common_root / "thumbs-up-kanban.wiki"
        if common_wiki.is_dir():
            return str(common_wiki)
    return str(local_candidate)


DEFAULT_WIKI_DIR = detect_default_wiki_dir(_REPO_ROOT_ANCHOR)
_WIKI_SLUG_ALIAS_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    # Legacy short aliases (chain through legacy slugs to new user-first slugs)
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
    # Stage 1..5 legacy wiki slug -> user-first slug redirects
    ("migration-and-cutover-runbook", "importing-from-jira-linear-github-and-plane"),
    (
        "multi-source-migration-and-key-alias-redirects",
        "importing-from-jira-linear-github-and-plane",
    ),
    ("enterprise-whitespace-and-kanban-board", "boards-views-and-swimlanes"),
    ("ticket-screen-and-work-item-features", "tickets-subtasks-and-activity"),
    ("hierarchical-docs-and-stickies-with-smart-promotion", "sticky-notes-and-project-docs"),
    (
        "blinking-cursor-sparkle-completion-engine",
        "markdown-editor-diagrams-and-ai-autocomplete",
    ),
    ("guide-custom-fields", "custom-fields-and-calculated-metrics"),
    ("statistical-flow-telemetry-and-lean-analytics", "delivery-analytics-and-forecasting"),
    ("three-surface-mcp-server-architecture", "connecting-coding-agents-via-mcp"),
    ("multi-provider-ai-engine-and-runners", "using-ai-agents-and-runners"),
    ("scripted-workflows-and-transition-helpers", "automating-workflows-and-qa-gates"),
    ("mcp-tools-reference", "mcp-tools-and-commands"),
    (
        "agent-lease-fencing-workpads-and-push-protection",
        "how-agent-leases-and-secret-scanning-work",
    ),
    ("production-promotion-and-backup-runbook", "self-hosting-docker-and-backups"),
    ("multi-card-authentication-studio", "sso-ldap-passkeys-and-2fa"),
    ("role-and-permission-matrix", "roles-permissions-and-guest-access"),
    ("studio-configuration-reference", "workspace-project-and-admin-settings"),
    ("admin-diagnostics-and-link-inspector-studio", "system-health-and-troubleshooting"),
    ("rest-api-architecture-and-openapi-guide", "rest-api-and-openapi-guide"),
    ("zero-trust-security-and-access-visibility", "database-row-level-security-and-access-model"),
    ("security-and-stride-threat-matrix", "security-architecture-and-threat-model"),
    ("zero-trust-service-auth-and-workload-oidc", "workload-oidc-and-service-authentication"),
    (
        "system-topology-and-multi-container-architecture",
        "multi-container-and-5-network-architecture",
    ),
    ("universal-object-graph-and-link-auditor", "object-graph-and-link-auditing-architecture"),
    ("real-time-web-and-websocket-architecture", "real-time-updates-and-websockets"),
    ("canonical-markdown-and-safe-media-pipeline", "markdown-sanitization-and-media-security"),
    ("admin-custom-scripted-fields-and-sandbox", "sandboxed-custom-scripts-and-json-limits"),
    ("custom-scripts-and-json-security-architecture", "sandboxed-custom-scripts-and-json-limits"),
    # Pruned maintainer-audit slugs -> closest user-facing guides
    ("architecture-delta-and-missing-features", "cycles-sprints-and-modules"),
    ("user-tasks-and-qa-matrix", "tickets-subtasks-and-activity"),
    ("clean-db-testing-and-governance-gates", "system-health-and-troubleshooting"),
    # Short human-friendly aliases
    ("quickstart", "getting-started"),
    ("import", "importing-from-jira-linear-github-and-plane"),
    ("cutover", "importing-from-jira-linear-github-and-plane"),
    ("compare", "feature-comparison"),
    ("boards", "boards-views-and-swimlanes"),
    ("views", "boards-views-and-swimlanes"),
    ("tickets", "tickets-subtasks-and-activity"),
    ("issues", "tickets-subtasks-and-activity"),
    ("cycles", "cycles-sprints-and-modules"),
    ("sprints", "cycles-sprints-and-modules"),
    ("modules", "cycles-sprints-and-modules"),
    ("stickies", "sticky-notes-and-project-docs"),
    ("docs", "sticky-notes-and-project-docs"),
    ("docs-and-stickies", "sticky-notes-and-project-docs"),
    ("markdown", "markdown-editor-diagrams-and-ai-autocomplete"),
    ("sparkle", "markdown-editor-diagrams-and-ai-autocomplete"),
    ("editor", "markdown-editor-diagrams-and-ai-autocomplete"),
    ("shortcuts", "keyboard-shortcuts-and-command-palette"),
    ("command-palette", "keyboard-shortcuts-and-command-palette"),
    ("mcp-setup", "connecting-coding-agents-via-mcp"),
    ("coding-agents", "connecting-coding-agents-via-mcp"),
    ("agents", "using-ai-agents-and-runners"),
    ("ai-agents", "using-ai-agents-and-runners"),
    ("runners", "using-ai-agents-and-runners"),
    ("mcp-tools", "mcp-tools-and-commands"),
    ("mcp-commands", "mcp-tools-and-commands"),
    ("qa-gates", "automating-workflows-and-qa-gates"),
    ("workflow-gates", "automating-workflows-and-qa-gates"),
    ("self-hosting", "self-hosting-docker-and-backups"),
    ("backups", "self-hosting-docker-and-backups"),
    ("docker", "self-hosting-docker-and-backups"),
    ("sso", "sso-ldap-passkeys-and-2fa"),
    ("oidc", "sso-ldap-passkeys-and-2fa"),
    ("ldap", "sso-ldap-passkeys-and-2fa"),
    ("passkeys", "sso-ldap-passkeys-and-2fa"),
    ("2fa", "sso-ldap-passkeys-and-2fa"),
    ("guests", "roles-permissions-and-guest-access"),
    ("settings", "workspace-project-and-admin-settings"),
    ("health", "system-health-and-troubleshooting"),
    ("troubleshooting", "system-health-and-troubleshooting"),
    ("environment-variables-and-docker-reference", "configuration-value-reference"),
    ("env-vars", "configuration-value-reference"),
    ("volumes", "configuration-value-reference"),
    ("ports", "configuration-value-reference"),
    ("rls", "database-row-level-security-and-access-model"),
    ("security", "security-architecture-and-threat-model"),
    ("threat-model", "security-architecture-and-threat-model"),
    ("topology", "multi-container-and-5-network-architecture"),
    ("realtime", "real-time-updates-and-websockets"),
    ("websockets", "real-time-updates-and-websockets"),
    ("media", "markdown-sanitization-and-media-security"),
    ("sandbox", "sandboxed-custom-scripts-and-json-limits"),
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
    # Stage 1: Getting Started & Switching
    "getting-started": {
        "category": "guide",
        "track": "Getting Started & Switching",
        "subtrack": "Quickstart",
        "audience": "Evaluators, Engineers & Team Leads",
    },
    "importing-from-jira-linear-github-and-plane": {
        "category": "guide",
        "track": "Getting Started & Switching",
        "subtrack": "Data Migration",
        "audience": "Enterprise Administrators & Engineering Leads",
    },
    "feature-comparison": {
        "category": "informational",
        "track": "Getting Started & Switching",
        "subtrack": "Capability & Cost Matrix",
        "audience": "Technology Evaluators & Leadership",
    },
    # Stage 2: Boards, Sprints & Docs
    "boards-views-and-swimlanes": {
        "category": "informational",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Boards & Project Views",
        "audience": "All Team Members & Product Leads",
    },
    "tickets-subtasks-and-activity": {
        "category": "informational",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Tickets & Collaboration",
        "audience": "Engineers, Contributors & PMs",
    },
    "cycles-sprints-and-modules": {
        "category": "guide",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Sprints & Roadmaps",
        "audience": "Engineering Leads, Scrum Masters & PMs",
    },
    "sticky-notes-and-project-docs": {
        "category": "informational",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Stickies & Nested Docs",
        "audience": "Product Managers & Technical Writers",
    },
    "markdown-editor-diagrams-and-ai-autocomplete": {
        "category": "informational",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Editor, Mermaid & AI Assist",
        "audience": "Authors & Engineers",
    },
    "custom-fields-and-calculated-metrics": {
        "category": "guide",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Custom Fields & Formulas",
        "audience": "Project & Workspace Admins",
    },
    "delivery-analytics-and-forecasting": {
        "category": "informational",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Flow Analytics & Forecasting",
        "audience": "Engineering Leads, PMs & Scrum Masters",
    },
    "keyboard-shortcuts-and-command-palette": {
        "category": "informational",
        "track": "Boards, Sprints & Docs",
        "subtrack": "Keyboard & Command Palette",
        "audience": "Power Users & Engineers",
    },
    # Stage 3: AI & Coding Agents
    "connecting-coding-agents-via-mcp": {
        "category": "guide",
        "track": "AI & Coding Agents",
        "subtrack": "MCP & Client Setup",
        "audience": "Developers & Coding Agent Users",
    },
    "using-ai-agents-and-runners": {
        "category": "guide",
        "track": "AI & Coding Agents",
        "subtrack": "AI Providers & Runners",
        "audience": "Platform Operators & Engineering Leads",
    },
    "automating-workflows-and-qa-gates": {
        "category": "guide",
        "track": "AI & Coding Agents",
        "subtrack": "Workflows & QA Gates",
        "audience": "Engineers & Workflow Designers",
    },
    "mcp-tools-and-commands": {
        "category": "informational",
        "track": "AI & Coding Agents",
        "subtrack": "MCP Command Reference",
        "audience": "AI Integrators & Coding Agents",
    },
    # Stage 4: Self-Hosting, SSO & Administration
    "self-hosting-docker-and-backups": {
        "category": "guide",
        "track": "Self-Hosting, SSO & Administration",
        "subtrack": "Deployment & Backups",
        "audience": "DevOps & Self-Hosters",
    },
    "sso-ldap-passkeys-and-2fa": {
        "category": "guide",
        "track": "Self-Hosting, SSO & Administration",
        "subtrack": "SSO, LDAP & MFA",
        "audience": "Security & Identity Administrators",
    },
    "roles-permissions-and-guest-access": {
        "category": "informational",
        "track": "Self-Hosting, SSO & Administration",
        "subtrack": "Roles & Permissions",
        "audience": "Workspace Admins & Security Officers",
    },
    "workspace-project-and-admin-settings": {
        "category": "informational",
        "track": "Self-Hosting, SSO & Administration",
        "subtrack": "Workspace & Project Settings",
        "audience": "Workspace & Project Administrators",
    },
    "system-health-and-troubleshooting": {
        "category": "guide",
        "track": "Self-Hosting, SSO & Administration",
        "subtrack": "Health Checks & Diagnostics",
        "audience": "System Administrators & SREs",
    },
    "configuration-value-reference": {
        "category": "informational",
        "track": "Self-Hosting, SSO & Administration",
        "subtrack": "Environment, Volumes & Ports",
        "audience": "Self-Hosters & System Administrators",
    },
    # Stage 5: Security, API & Architecture
    "rest-api-and-openapi-guide": {
        "category": "informational",
        "track": "Security, API & Architecture",
        "subtrack": "REST API & Webhooks",
        "audience": "Integrators & Backend Developers",
    },
    "database-row-level-security-and-access-model": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "Row-Level Security & Access",
        "audience": "Security Architects & CISOs",
    },
    "security-architecture-and-threat-model": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "Network & STRIDE Threat Model",
        "audience": "Security Officers & Compliance Auditors",
    },
    "workload-oidc-and-service-authentication": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "Workload OIDC & Service Auth",
        "audience": "Platform Security Engineers",
    },
    "how-agent-leases-and-secret-scanning-work": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "Agent Leases & Secret Push-Protection",
        "audience": "AI Platform & Security Architects",
    },
    "multi-container-and-5-network-architecture": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "5-Network Container Topology",
        "audience": "Infrastructure & Systems Architects",
    },
    "object-graph-and-link-auditing-architecture": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "Universal Object Graph & Auditing",
        "audience": "Database Engineers & Core Architects",
    },
    "real-time-updates-and-websockets": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "WebSockets & Realtime Sync",
        "audience": "Realtime Systems & Network Engineers",
    },
    "markdown-sanitization-and-media-security": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "Markdown Sanitization & Media Proxy",
        "audience": "Application Security Engineers",
    },
    "sandboxed-custom-scripts-and-json-limits": {
        "category": "architectural",
        "track": "Security, API & Architecture",
        "subtrack": "Script Sandboxes & JSON Caps",
        "audience": "Security Architects & Sandbox Engineers",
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
    """Build structured configuration value, Docker volume, and port reference tables."""
    return {
        "environment_variables": [
            {
                "key": "KB_PUBLIC_ORIGIN",
                "type": "string (origin URL)",
                "default": (
                    "http://localhost:8080 (standalone) / https://kanban.example.com (prod)"
                ),
                "description": (
                    "Canonical public origin for OIDC callbacks, CSP connect-src, "
                    "WebSocket origin checks, and WebAuthn rp_id auto-derivation."
                ),
            },
            {
                "key": "KB_EXTRA_PUBLIC_ORIGINS",
                "type": "string (CSV or JSON array)",
                "default": "(empty)",
                "description": (
                    "Optional comma-separated extra authorized HTTPS origins for "
                    "multi-domain SAN hosting."
                ),
            },
            {
                "key": "KB_TRUSTED_PROXIES",
                "type": "string (CSV CIDRs)",
                "default": '"" (empty / disabled)',
                "description": (
                    "Trusted reverse-proxy CIDRs permitted to supply X-Forwarded-Proto "
                    "and X-Forwarded-Host headers (e.g. 172.28.0.10/32,127.0.0.1/32)."
                ),
            },
            {
                "key": "KB_WEBAUTHN_RP_ID",
                "type": "string (ASCII FQDN)",
                "default": "(auto-derived from KB_PUBLIC_ORIGIN)",
                "description": (
                    "Optional WebAuthn Relying Party domain override. Leave unset in "
                    "single-domain setups; changing invalidates existing passkeys (URI-04)."
                ),
            },
            {
                "key": "KB_DATA_DIR",
                "type": "string (filesystem path)",
                "default": "/var/lib/kanban/data",
                "description": (
                    "Canonical persistent storage root (STOR-01) for attachments, "
                    "git-mirrors, backups, imports, and secrets/keyring.json."
                ),
            },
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
            {
                "key": "KB_AIR_GAP_MODE",
                "type": "boolean",
                "default": "false",
                "description": (
                    "Fail-closed air-gap mode blocking cloud AI calls and external webhooks."
                ),
            },
            {
                "key": "KB_MCP_MODE",
                "type": "enum (in_process, internal_hmac)",
                "default": "in_process (standalone) / internal_hmac (compose)",
                "description": (
                    "MCP transport auth mode; internal_hmac signs app_net calls with role-bound "
                    "HMAC and verifies OAuth JWTs via public JWKS without holding MASTER_KEK."
                ),
            },
            {
                "key": "KANBAN_SANDBOX_ADDR",
                "type": "string (host:port or unix:/path)",
                "default": "script-sandbox:9050 (compose)",
                "description": (
                    "Remote Tier B sandbox IPC endpoint for RemoteSandboxTierBRunner over "
                    "isolated sandbox_net (fails closed with 503 SANDBOX_UNAVAILABLE)."
                ),
            },
            {
                "key": "KANBAN_DB_PASSWORD_FILE",
                "type": "string (secret file path)",
                "default": "/run/secrets/kanban_db_password (compose)",
                "description": (
                    "Docker secret file supplying kanban_app PostgreSQL password via "
                    "database/dsn.py."
                ),
            },
            {
                "key": "KANBAN_MIGRATOR_PASSWORD_FILE",
                "type": "string (secret file path)",
                "default": "/run/secrets/kanban_migrator_password (compose)",
                "description": (
                    "Docker secret file supplying kanban_migrator DDL password for migrations."
                ),
            },
            {
                "key": "KANBAN_MASTER_KEK_FILE",
                "type": "string (secret file path)",
                "default": "/run/secrets/kanban_master_kek (compose)",
                "description": (
                    "Docker secret file supplying root MASTER_KEK without cleartext env vars."
                ),
            },
            {
                "key": "KANBAN_VALKEY_PASSWORD_FILE",
                "type": "string (secret file path)",
                "default": "/run/secrets/kanban_valkey_password (compose)",
                "description": ("Docker secret file supplying Valkey 8 ACL password on data_net."),
            },
        ],
        "docker_volumes": [
            {
                "contract": "STOR-01",
                "container_path": "/var/lib/kanban/data",
                "compose_volume": "kanban_data",
                "env_override": "KB_DATA_DIR",
                "description": (
                    "Standalone persistent data root (embedded PG, blobs, backups, keyring)."
                ),
            },
            {
                "contract": "STOR-02",
                "container_path": "/var/lib/kanban/data/attachments",
                "compose_volume": "attachments_data",
                "env_override": "KANBAN_ATTACHMENT_DIR",
                "description": "Content-addressed ticket attachments, project icons, and avatars.",
            },
            {
                "contract": "STOR-03",
                "container_path": "/var/lib/kanban/data/git-mirrors",
                "compose_volume": "git_mirrors_data",
                "env_override": "KANBAN_REPO_MIRROR_DIR",
                "description": (
                    "Shared bare Git mirrors mounted :ro by agent-runtime for QA gates."
                ),
            },
            {
                "contract": "STOR-04",
                "container_path": "/var/lib/kanban/data/backups",
                "compose_volume": "backups_data",
                "env_override": "KB_BACKUP_DIR",
                "description": (
                    "Encrypted .kbbak/.kbkp server snapshots and schedule retention files."
                ),
            },
            {
                "contract": "STOR-05",
                "container_path": "/var/lib/kanban/data/imports",
                "compose_volume": "imports_data",
                "env_override": "KANBAN_IMPORTS_DIR",
                "description": "Staged Jira, Linear, GitHub, and Plane migration bundles.",
            },
            {
                "contract": "STOR-06",
                "container_path": "/var/lib/kanban/data/secrets/keyring.json",
                "compose_volume": "kanban_data",
                "env_override": "KANBAN_KEYRING_FILE",
                "description": (
                    "Root keyring (MASTER_KEK, KB_AUTH_PEPPER, SESSION_HMAC_KEY; mode 0600)."
                ),
            },
            {
                "contract": "STOR-07",
                "container_path": "/run/kanban",
                "compose_volume": "(tmpfs, size=16m)",
                "env_override": "KB_RUN_DIR",
                "description": (
                    "Ephemeral runtime setup token and local IPC sockets (never stateful)."
                ),
            },
            {
                "contract": "STOR-08",
                "container_path": "/var/lib/kanban-runner",
                "compose_volume": "(host runner state)",
                "env_override": "KB_RUNNER_STATE_DIR",
                "description": "Remote mTLS agent-runner daemon certificates and enrollment state.",
            },
        ],
        "network_ports": [
            {
                "port": "8080/tcp",
                "mode": "Standalone container",
                "exposure": "127.0.0.1:8080:8080 (behind reverse proxy)",
                "description": "All-in-one Web UI, REST API, WebSocket /ws, SSE /sse, and /mcp/*.",
            },
            {
                "port": "80/tcp, 443/tcp+udp",
                "mode": "Production Compose (Caddy)",
                "exposure": "edge_net public ingress",
                "description": (
                    "HTTPS + HTTP/3 ingress with automatic Let's Encrypt TLS termination."
                ),
            },
            {
                "port": "8444/tcp",
                "mode": "Production Compose (Caddy)",
                "exposure": "edge_net mTLS runner ingress",
                "description": (
                    "Mutual TLS WebSocket endpoint (/api/v1/agent-runners/ws) for runners."
                ),
            },
            {
                "port": "8000/tcp",
                "mode": "Production Compose (internal)",
                "exposure": "app_net only (kanban-api, mcp-server)",
                "description": "Internal Uvicorn HTTP/WebSocket ports behind Caddy reverse proxy.",
            },
            {
                "port": "5432/tcp",
                "mode": "Production Compose (internal)",
                "exposure": "data_net only (postgres)",
                "description": (
                    "PostgreSQL 16 + pgvector DB tier (unreachable from edge_net/sandbox_net)."
                ),
            },
            {
                "port": "6379/tcp",
                "mode": "Production Compose (internal)",
                "exposure": "data_net only (valkey)",
                "description": "Valkey rate-limiter and pub/sub cache with ACL auth.",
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
    """Generate the Environment Variables, Docker Volumes, and Ports Reference chapter."""
    config_refs = build_configuration_reference()
    config_sections = [
        {
            "id": "minimal-production-env-template",
            "title": "Minimal Production .env Template",
            "level": 2,
        },
        {"id": "environment-variables", "title": "Environment Variables", "level": 2},
        {
            "id": "persistent-docker-volumes-and-paths",
            "title": "Persistent Docker Volumes and Paths",
            "level": 2,
        },
        {"id": "network-ports", "title": "Network Ports", "level": 2},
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
        "# Environment Variables, Docker Volumes, and Ports Reference",
        "",
        (
            "Copy-paste cheat sheet of every `KB_*` and `KANBAN_*` environment variable, "
            "persistent `/var/lib/kanban/data` volume path, and container port."
        ),
        "",
        "## Minimal Production .env Template",
        "",
        "```dotenv",
        "KB_DOMAIN=kanban.example.com",
        "KB_PUBLIC_ORIGIN=https://kanban.example.com",
        "KB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32",
        "KB_DATA_DIR=/var/lib/kanban/data",
        "KB_AIR_GAP_MODE=false",
        "AI_PROVIDER=gemini",
        "KANBAN_OLLAMA_NUM_CTX=65536",
        "KB_TRASH_RETENTION_DAYS=30",
        "KB_ENABLE_ISSUE_EXPORT=true",
        "KB_ENABLE_ISSUE_IMPORT=true",
        "```",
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
            "## Persistent Docker Volumes and Paths",
            "",
            "| Contract | Container Path | Compose Volume | Env Override | Purpose |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    lines.extend(
        f"| `{v['contract']}` | `{v['container_path']}` | `{v['compose_volume']}` | "
        f"`{v['env_override']}` | {v['description']} |"
        for v in config_refs["docker_volumes"]
    )
    lines.extend(
        [
            "",
            "## Network Ports",
            "",
            "| Port | Mode | Exposure | Purpose |",
            "| :--- | :--- | :--- | :--- |",
        ]
    )
    lines.extend(
        f"| `{p['port']}` | {p['mode']} | {p['exposure']} | {p['description']} |"
        for p in config_refs["network_ports"]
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
        "title": "Environment Variables, Docker Volumes, and Ports Reference",
        "category": meta["category"],
        "track": meta["track"],
        "subtrack": meta["subtrack"],
        "audience": meta["audience"],
        "order": order_idx,
        "summary": (
            "Copy-paste reference for KB_*/KANBAN_* environment variables, "
            "persistent /var/lib/kanban/data volumes, and network ports."
        ),
        "sections": config_sections,
        "content": content,
    }


def sync_wiki_images(wiki_path: Path, public_dir: Path) -> int:
    """Copy verified non-symlink wiki image assets into public/docs-images safely."""
    _reject_symlink_path(wiki_path, label="--wiki-dir")
    _reject_symlink_path(public_dir, label="--public-dir")
    images_src = wiki_path / "images"
    if images_src.is_symlink():
        msg = f"Symlink refused for wiki images directory: {images_src}"
        raise ValueError(msg)
    if not images_src.exists() or not images_src.is_dir():
        return 0

    docs_images_dir = public_dir / "docs-images"
    if docs_images_dir.is_symlink():
        msg = f"Symlink refused for docs-images output directory: {docs_images_dir}"
        raise ValueError(msg)
    docs_images_dir.mkdir(parents=True, exist_ok=True)

    copied = 0
    for img in sorted(images_src.iterdir()):
        if img.is_symlink():
            msg = f"Symlink refused for wiki image asset: {img}"
            raise ValueError(msg)
        if not img.is_file() or img.suffix.lower() not in _ALLOWED_IMAGE_SUFFIXES:
            continue
        payload = _read_bytes_nofollow(img, label=img.name, max_bytes=_MAX_IMAGE_BYTES)
        if img.suffix.lower() == ".svg":
            _validate_svg_bytes(payload, path=img)
        dest = docs_images_dir / img.name
        _write_bytes_nofollow_atomic(dest, payload, label=f"docs-images/{img.name}")
        copied += 1
    return copied


def _read_png_header(png_path: Path) -> bytes | None:
    """Open a regular non-symlink PNG with O_NOFOLLOW and read its 24-byte header."""
    if png_path.is_symlink():
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(png_path, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return os.read(fd, _PNG_IHDR_HEADER_LEN)
    except OSError:
        return None
    finally:
        os.close(fd)


def parse_png_dimensions(png_path: Path) -> dict[str, int] | None:
    """Parse width and height from a PNG file's 24-byte signature + IHDR chunk using stdlib."""
    header = _read_png_header(png_path)
    if (
        header is None
        or len(header) < _PNG_IHDR_HEADER_LEN
        or not header.startswith(_PNG_SIGNATURE)
    ):
        return None

    chunk_len, chunk_type, width, height = struct.unpack(">I4sII", header[8:_PNG_IHDR_HEADER_LEN])
    if (
        chunk_len != _PNG_IHDR_DATA_LEN
        or chunk_type != b"IHDR"
        or width <= 0
        or height <= 0
        or width > _MAX_PNG_DIMENSION
        or height > _MAX_PNG_DIMENSION
    ):
        return None
    return {"width": width, "height": height}


def collect_image_dimensions(docs_images_dir: Path) -> dict[str, dict[str, int]]:
    """Scan docs-images/*.png headers and return deterministic filename -> {width, height} map."""
    if docs_images_dir.is_symlink() or not docs_images_dir.is_dir():
        return {}
    dimensions: dict[str, dict[str, int]] = {}
    for img_path in sorted(docs_images_dir.iterdir(), key=lambda p: p.name):
        if img_path.is_symlink() or not img_path.is_file() or img_path.suffix.lower() != ".png":
            continue
        parsed = parse_png_dimensions(img_path)
        if parsed is not None:
            dimensions[img_path.name] = parsed
    return dimensions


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
    _reject_symlink_path(wiki_path, label="--wiki-dir")
    md_files = sorted(wiki_path.glob("*.md"))
    for md_file in md_files:
        if md_file.is_symlink():
            msg = f"Symlink refused for wiki markdown file: {md_file}"
            raise ValueError(msg)
    files_by_slug = {
        md_file.stem.lower(): md_file for md_file in md_files if not md_file.stem.startswith("_")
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
        raw_content = _read_text_nofollow(md_file, label=md_file.name)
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
    image_dimensions: dict[str, dict[str, int]] | None = None,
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
    dumped_image_dimensions = json.dumps(image_dimensions or {}, indent=2)
    img_dim_decl = (
        "export const IMAGE_DIMENSIONS: Record<string, { width: number; height: number }>"
    )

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

{img_dim_decl} = {dumped_image_dimensions};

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
    raw_obj = Path(raw_path)
    if ".." in raw_obj.parts:
        msg = f"Directory traversal '..' rejected in {label}: {raw_path}"
        raise ValueError(msg)
    _reject_symlink_path(raw_obj, label=label)
    candidate = raw_obj if raw_obj.is_absolute() else Path.cwd() / raw_obj
    _reject_symlink_path(candidate, label=label)
    real_target = os.path.realpath(candidate)
    allowed_roots = (
        os.path.realpath(_REPO_ROOT_ANCHOR),
        os.path.realpath(Path.cwd()),
    )
    for root_dir in allowed_roots:
        if real_target == root_dir or real_target.startswith(root_dir + os.sep):
            return Path(real_target)
    msg = f"{label} escapes allowed roots: {raw_path}"
    raise ValueError(msg)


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
    if sidebar_file.is_symlink():
        msg = f"Symlink refused for _Sidebar.md: {sidebar_file}"
        raise ValueError(msg)
    if sidebar_file.exists():
        sidebar_content = _read_text_nofollow(sidebar_file, label="_Sidebar.md")

    categories_spec, file_to_cat = parse_sidebar(sidebar_content)

    slug_aliases = dict(_WIKI_SLUG_ALIAS_PAIRS)

    copied_images = sync_wiki_images(wiki_path, public_path)
    image_dimensions = collect_image_dimensions(public_path / "docs-images")

    chapters = load_chapters_from_wiki(wiki_path, file_to_cat, categories_spec)
    ts_code = generate_manifest_ts(
        chapters,
        slug_aliases,
        categories_spec,
        image_dimensions=image_dimensions,
    )

    _write_bytes_nofollow_atomic(out_path, ts_code.encode("utf-8"), label="--out-file")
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
