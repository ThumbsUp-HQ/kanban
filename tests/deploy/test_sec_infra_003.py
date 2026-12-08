# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-702 (SEC-INFRA-003).

Covers CWE-284 closure for Caddy /internal/* 404 perimeter block against
exact path, non-v1 prefix, mixed case, and percent-encoded slash (%2f/%2F)
bypasses, plus Caddyfile handle-block ordering ahead of /api/* and fallback.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CADDYFILE_PATH = REPO_ROOT / "deploy" / "caddy" / "Caddyfile"
EXPECTED_PATTERN = r"(?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)"
EXPECTED_NORM_PATTERN = (
    r"(?i)(^/+(api/+(v[0-9]+/+)?)*internal($|/|%2f)"
    r"|/(\.|%2e){1,2}/+((api|v[0-9]+)/+)*internal($|/|%2f))"
)


def _strip_caddy_comments(text: str) -> str:
    """Strip Caddyfile `#` comment lines so commented directives never satisfy assertions."""
    return re.sub(r"^\s*#.*$", "", text, flags=re.MULTILINE)


def _extract_public_site_block(caddyfile_text: str) -> str:
    """Return active (uncommented) public `{$KB_DOMAIN:localhost}` site block ahead of `:8444`."""
    active = _strip_caddy_comments(caddyfile_text)
    mtls_marker = "{$KB_DOMAIN:localhost}:8444 {"
    assert mtls_marker in active, "Missing `{$KB_DOMAIN:localhost}:8444 {` mTLS site block"
    before_mtls, _ = active.split(mtls_marker, maxsplit=1)
    public_marker = "{$KB_DOMAIN:localhost} {"
    assert public_marker in before_mtls, (
        "Missing public `{$KB_DOMAIN:localhost} {` site block ahead of `:8444`"
    )
    return before_mtls.split(public_marker, maxsplit=1)[1]


def _extract_internal_regex(caddyfile_text: str) -> re.Pattern[str]:
    """Extract and compile `@internal_routes` from the active public site block."""
    public_site = _extract_public_site_block(caddyfile_text)
    match = re.search(
        r"^\s*@internal_routes\s+path_regexp\s+(\S+)\s*$",
        public_site,
        re.MULTILINE,
    )
    assert match is not None, "Missing @internal_routes path_regexp matcher in public site block"
    raw_pattern = match.group(1)
    assert raw_pattern == EXPECTED_PATTERN
    return re.compile(raw_pattern)


def _extract_internal_norm_regex(caddyfile_text: str) -> re.Pattern[str]:
    """Extract and compile `@internal_routes_norm` from the active public site block."""
    public_site = _extract_public_site_block(caddyfile_text)
    match = re.search(
        r"^\s*@internal_routes_norm\s+path_regexp\s+(\S+)\s*$",
        public_site,
        re.MULTILINE,
    )
    assert match is not None, (
        "Missing @internal_routes_norm path_regexp matcher in public site block"
    )
    raw_pattern = match.group(1)
    assert raw_pattern == EXPECTED_NORM_PATTERN
    return re.compile(raw_pattern)


def _assert_internal_handle_ordering(caddyfile_text: str) -> None:
    """Assert active @internal_routes and @internal_routes_norm handles precede other handles."""
    public_site = _extract_public_site_block(caddyfile_text)
    assert "@internal_routes path /internal/*" not in public_site

    internal_handle = re.search(
        r"handle\s+@internal_routes\s*\{\s*respond\s+404\s*\}",
        public_site,
    )
    assert internal_handle is not None, (
        "Caddyfile must wrap respond 404 inside `handle @internal_routes` so Caddy "
        "evaluates it before `handle /api/*` and catch-all `handle`"
    )
    assert not re.search(r"^\s*respond\s+@internal_routes\s+404\b", public_site, re.MULTILINE), (
        "Bare `respond @internal_routes 404` outside `handle` sorts after `handle /api/*` in Caddy"
    )

    # Confirm handle @internal_routes appears strictly before every other handle block,
    # and handle @internal_routes_norm appears immediately after it ahead of /llms* and /api/*
    first_handle = re.search(r"^\s*(handle(?:\s+|\s*\{))", public_site, re.MULTILINE)
    assert first_handle is not None
    assert internal_handle.start() == first_handle.start(1)

    norm_handle = re.search(
        r"handle\s+@internal_routes_norm\s*\{\s*respond\s+404\s*\}",
        public_site,
    )
    assert norm_handle is not None, (
        "Caddyfile must wrap respond 404 inside `handle @internal_routes_norm` ahead of `/api/*`"
    )
    assert not re.search(
        r"^\s*respond\s+@internal_routes_norm\s+404\b",
        public_site,
        re.MULTILINE,
    ), "Bare `respond @internal_routes_norm 404` outside `handle` sorts after `handle /api/*`"
    llms_handle = re.search(r"^\s*handle\s+/llms\*", public_site, re.MULTILINE)
    api_handle = re.search(r"^\s*handle\s+/api/\*", public_site, re.MULTILINE)
    assert llms_handle is not None
    assert api_handle is not None
    assert internal_handle.end() < norm_handle.start() < llms_handle.start() < api_handle.start()


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "allowed_path",
    [
        "/",
        "/index.html",
        "/assets/main-abc123.js",
        "/llms.txt",
        "/llms-full.txt",
        "/.well-known/oauth-authorization-server",
        "/.well-known/openid-configuration",
        "/oauth/token",
        "/api/v1/workspaces",
        "/api/v1/projects/internal-tools/issues",
        "/api/v1/projects/internal/issues",
        "/api/v1/projects/foo/../bar/issues",
        "/api/v1/internal_public",
        "/api/v1/internal-status",
        "/api/v1/internalized/items",
        "/api/v1/agent-runners/ws",
        "/api/v/internal",
        "/v1/internal",
        "/docs/internal/architecture",
        "/ws",
        "/sse",
        "/mcp",
        "/mcp/agent",
    ],
)
def test_sec_infra_003_legitimate_paths_not_blocked_and_handlers_preserved(
    allowed_path: str,
) -> None:
    """Authorized public, API, OAuth, MCP, WS, SSE, and SPA routes remain unblocked."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")
    public_site = _extract_public_site_block(content)
    pattern = _extract_internal_regex(content)
    norm_pattern = _extract_internal_norm_regex(content)
    assert pattern.search(allowed_path) is None, (
        f"Legitimate path {allowed_path!r} erroneously matched @internal_routes"
    )
    assert norm_pattern.search(allowed_path) is None, (
        f"Legitimate path {allowed_path!r} erroneously matched @internal_routes_norm"
    )

    for required_block in (
        "handle /llms* {",
        "handle /.well-known/oauth-* {",
        "handle /.well-known/openid-configuration* {",
        "handle /oauth/* {",
        "handle /api/* {",
        "handle /ws {",
        "handle /sse* {",
        "handle @mcp {",
        "file_server {",
    ):
        assert required_block in public_site, f"Missing upstream block {required_block}"


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-003 Negative Security Invariant)
# -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bypass_path",
    [
        "/internal",
        "/internal/",
        "/internal/v1/mcp/introspect",
        "/Internal",
        "/Internal/v1/mcp/introspect",
        "/INTERNAL/health",
        "/api/internal",
        "/api/internal/",
        "/api/internal/health",
        "/Api/Internal/foo",
        "/api/v1/internal",
        "/api/v1/internal/",
        "/api/v1/internal/mint",
        "/api/v1/Internal/mint",
        "/API/V1/INTERNAL",
        "/api/v2/internal",
        "/api/v2/internal/status",
        "/internal%2f",
        "/internal%2fv1/mcp/introspect",
        "/internal%2Fv1/mcp/introspect",
        "/api/internal%2ffoo",
        "/api/v1/internal%2f",
        "/api/v1/internal%2fping",
        "/api/v1/internal%2Fping",
        "/api/v1/Internal%2Fping",
        "//internal",
        "//api/v1/internal",
        "/api//v1/internal",
        "/api/v1//internal",
        "/api/v1/./internal",
        "/api/v1/x/../internal",
        "/api/v1/x/%2e%2e/internal",
        "/api/v1/x/%2e/internal",
        "/api/v1/x/%2E%2E/internal",
        "/api/v1/x/../api/v1/internal",
        "/api/./v1/internal",
        "/api/./v1/internal/gate-worker/claim",
        "/api/x/../v1/internal/gate-worker/claim",
        "/api/%2e/v1/internal",
        "/api/x/%2e%2e/v1/internal",
        "/api/v1/x/.%2e/internal",
        "/api/v1/x/%2e./internal",
        "/api/v1/x/.%2E/internal",
        "/api/v1/x/%2E./internal",
    ],
)
def test_sec_infra_003_blocks_exact_mixed_case_and_encoded_slash_bypasses(
    bypass_path: str,
) -> None:
    """Exact, non-v1, mixed-case, multi-slash, dot-segment, and %2f bypasses match early 404."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")
    pattern = _extract_internal_regex(content)
    norm_pattern = _extract_internal_norm_regex(content)
    assert (
        pattern.search(bypass_path) is not None or norm_pattern.search(bypass_path) is not None
    ), f"Bypass vector {bypass_path!r} evaded @internal_routes and @internal_routes_norm patterns"


def test_sec_infra_003_internal_handle_precedes_all_other_handles() -> None:
    """@internal_routes uses handle @internal_routes { respond 404 } ahead of all handle blocks."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")
    _assert_internal_handle_ordering(content)


def test_sec_infra_003_commented_or_misplaced_directives_fail_extraction() -> None:
    """Commented-out matchers/handles and directives outside public site block fail checks."""
    commented_matcher_caddy = (
        "{$KB_DOMAIN:localhost} {\n"
        f"\t# @internal_routes path_regexp {EXPECTED_PATTERN}\n"
        f"\t# @internal_routes_norm path_regexp {EXPECTED_NORM_PATTERN}\n"
        "\t# handle @internal_routes {\n"
        "\t# \trespond 404\n"
        "\t# }\n"
        "\t# handle @internal_routes_norm {\n"
        "\t# \trespond 404\n"
        "\t# }\n"
        "\thandle /llms* {\n\t}\n"
        "\thandle /api/* {\n\t}\n"
        "}\n"
        "{$KB_DOMAIN:localhost}:8444 {\n\trespond 404\n}\n"
    )
    with pytest.raises(AssertionError, match="Missing @internal_routes"):
        _extract_internal_regex(commented_matcher_caddy)
    with pytest.raises(AssertionError, match="Missing @internal_routes_norm"):
        _extract_internal_norm_regex(commented_matcher_caddy)
    with pytest.raises(AssertionError, match="handle @internal_routes"):
        _assert_internal_handle_ordering(commented_matcher_caddy)

    commented_norm_handle_caddy = (
        "{$KB_DOMAIN:localhost} {\n"
        f"\t@internal_routes path_regexp {EXPECTED_PATTERN}\n"
        "\thandle @internal_routes {\n\t\trespond 404\n\t}\n"
        f"\t# @internal_routes_norm path_regexp {EXPECTED_NORM_PATTERN}\n"
        "\t# handle @internal_routes_norm {\n\t# \trespond 404\n\t# }\n"
        "\thandle /llms* {\n\t}\n"
        "\thandle /api/* {\n\t}\n"
        "}\n"
        "{$KB_DOMAIN:localhost}:8444 {\n\trespond 404\n}\n"
    )
    with pytest.raises(AssertionError, match="handle @internal_routes_norm"):
        _assert_internal_handle_ordering(commented_norm_handle_caddy)

    misplaced_in_mtls_caddy = (
        "{$KB_DOMAIN:localhost} {\n"
        "\thandle /llms* {\n\t}\n"
        "\thandle /api/* {\n\t}\n"
        "}\n"
        "{$KB_DOMAIN:localhost}:8444 {\n"
        f"\t@internal_routes path_regexp {EXPECTED_PATTERN}\n"
        f"\t@internal_routes_norm path_regexp {EXPECTED_NORM_PATTERN}\n"
        "\thandle @internal_routes {\n\t\trespond 404\n\t}\n"
        "\thandle @internal_routes_norm {\n\t\trespond 404\n\t}\n"
        "\trespond 404\n"
        "}\n"
    )
    with pytest.raises(AssertionError, match="Missing @internal_routes"):
        _extract_internal_regex(misplaced_in_mtls_caddy)
    with pytest.raises(AssertionError, match="Missing @internal_routes_norm"):
        _extract_internal_norm_regex(misplaced_in_mtls_caddy)
    with pytest.raises(AssertionError, match="handle @internal_routes"):
        _assert_internal_handle_ordering(misplaced_in_mtls_caddy)


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_003_mtls_port_and_internal_header_stripping_parity() -> None:
    """Port :8444 mTLS listener defaults to 404 and edge blocks strip internal auth headers."""
    content = _strip_caddy_comments(CADDYFILE_PATH.read_text(encoding="utf-8"))

    # :8444 listener only permits @runner_ws and responds 404 everywhere else (incl. /internal*)
    public_section, mtls_section = content.split("{$KB_DOMAIN:localhost}:8444 {", maxsplit=1)
    assert "@runner_ws path /api/v1/agent-runners/ws /api/v1/agent-runners/ws/*" in mtls_section
    assert "\trespond 404\n" in mtls_section

    snippet_match = re.search(r"\(strip_internal_headers\)\s*\{([^}]*)\}", content)
    assert snippet_match is not None, "Missing (strip_internal_headers) snippet definition"
    strip_snippet = snippet_match.group(1)

    for hdr in (
        "header_up -X-KB-Service-Principal",
        "header_up -X-KB-Internal-Auth",
        "header_up -X-KB-Internal-Timestamp",
        "header_up -X-KB-Internal-Signature",
    ):
        assert hdr in strip_snippet, f"Missing {hdr!r} in (strip_internal_headers)"
        assert hdr in mtls_section, f"Missing {hdr!r} on :8444 reverse_proxy"

    public_proxy_blocks = re.findall(r"reverse_proxy\s+[^\n{]+\{([^}]*)\}", public_section)
    assert len(public_proxy_blocks) >= 8
    for idx, proxy_body in enumerate(public_proxy_blocks):
        assert "import strip_internal_headers" in proxy_body, (
            f"Public reverse_proxy block #{idx + 1} missing `import strip_internal_headers`"
        )


# -----------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits
# -----------------------------------------------------------------------------
def test_sec_infra_003_version_boundaries_and_redos_resistance() -> None:
    """Version segment boundaries (v0..v99 vs v) and oversized paths evaluate fast."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")
    pattern = _extract_internal_regex(content)
    norm_pattern = _extract_internal_norm_regex(content)

    # Multi-digit API versions match; malformed non-numeric version or unanchored prefixes do not
    assert pattern.search("/api/v0/internal") is not None
    assert pattern.search("/api/v12/internal/audit") is not None
    assert pattern.search("/api/v/internal") is None
    assert norm_pattern.search("/api/v/internal") is None
    assert pattern.search("/v1/internal") is None
    assert norm_pattern.search("/v1/internal") is None

    # Long adversarial path evaluates linearly without backtracking stall (< 25ms)
    long_attack = "/api/v1/internal/" + ("a/" * 2048)
    long_benign = "/api/v1/" + ("a/" * 2048) + "internal"
    long_dot_benign = "/./" + ("api/v1/" * 2048) + "x"
    t0 = time.perf_counter()
    assert pattern.search(long_attack) is not None
    assert pattern.search(long_benign) is None
    assert norm_pattern.search(long_benign) is None
    assert norm_pattern.search(long_dot_benign) is None
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 25.0, f"Regex evaluation took too long: {elapsed_ms:.2f}ms"
