# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-703 (SEC-INFRA-004).

Covers CWE-290 closure for Caddy edge perimeter header stripping on /llms*
and :8444 via (strip_internal_headers), explicit X-Client-Cert-CN and
X-SSL-Client-Cert stripping on :8444, {$KB_DOMAIN:localhost}:8444 host
binding + security headers, zero-touch mode {$KB_RUNNER_TLS_CLIENT_AUTH_MODE:require}
with {$KB_RUNNER_TLS_TRUST_POOL_GLOB:/etc/caddy/runner-ca.d/*.caddy} drop-in
(never naked mode require_and_verify without an active trust_pool), and admin off.
"""

from __future__ import annotations

import re
from pathlib import Path

from kanban.security.headers import build_csp_policy
from kanban.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
CADDYFILE_PATH = REPO_ROOT / "deploy" / "caddy" / "Caddyfile"
TRUST_POOL_EXAMPLE_PATH = (
    REPO_ROOT / "deploy" / "caddy" / "runner-ca.d" / "trust_pool.caddy.example"
)

ALL_EIGHT_STRIPPED_HEADERS: tuple[str, ...] = (
    "header_up -X-Client-Cert-Pem",
    "header_up -X-Client-Cert-Der-B64",
    "header_up -X-Client-Cert-CN",
    "header_up -X-SSL-Client-Cert",
    "header_up -X-KB-Service-Principal",
    "header_up -X-KB-Internal-Auth",
    "header_up -X-KB-Internal-Timestamp",
    "header_up -X-KB-Internal-Signature",
)


def _strip_caddy_comments(text: str) -> str:
    """Strip Caddyfile `#` comment lines so commented directives never satisfy assertions."""
    return re.sub(r"^\s*#.*$", "", text, flags=re.MULTILINE)


def _extract_snippet_body(content: str, snippet_name: str) -> str:
    match = re.search(rf"\({re.escape(snippet_name)}\)\s*\{{([^}}]*)\}}", content, re.DOTALL)
    assert match is not None, f"Missing snippet ({snippet_name}) in Caddyfile"
    return match.group(1)


def _extract_brace_blocks(section: str, start_pattern: str) -> list[str]:
    blocks: list[str] = []
    for match in re.finditer(start_pattern, section):
        depth = 1
        idx = match.end()
        while idx < len(section) and depth > 0:
            if section[idx] == "{":
                depth += 1
            elif section[idx] == "}":
                depth -= 1
            idx += 1
        blocks.append(section[match.start() : idx])
    return blocks


def _has_naked_require_and_verify(client_auth_block: str) -> bool:
    """Return True if active `mode require_and_verify` lacks an active `trust_pool`."""
    active = _strip_caddy_comments(client_auth_block)
    has_require_and_verify = bool(
        re.search(r"^\s*mode\s+require_and_verify\b", active, re.MULTILINE)
    )
    has_trust_pool = bool(re.search(r"^\s*trust_pool\b", active, re.MULTILINE))
    return has_require_and_verify and not has_trust_pool


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_004_shared_snippet_and_authorized_routes_preserved() -> None:
    """Shared strip_internal_headers snippet covers all 8 active headers across public blocks."""
    content = _strip_caddy_comments(CADDYFILE_PATH.read_text(encoding="utf-8"))
    snippet = _extract_snippet_body(content, "strip_internal_headers")
    for hdr in ALL_EIGHT_STRIPPED_HEADERS:
        assert re.search(rf"^\s*{re.escape(hdr)}\s*$", snippet, re.MULTILINE), (
            f"Missing active {hdr!r} in (strip_internal_headers)"
        )

    public_site, mtls_site = content.split("{$KB_DOMAIN:localhost}:8444 {", maxsplit=1)
    public_rp_blocks = _extract_brace_blocks(public_site, r"reverse_proxy\s+\S+\s*\{")
    assert len(public_rp_blocks) == 10
    for block in public_rp_blocks:
        assert re.search(r"^\s*import\s+strip_internal_headers\s*$", block, re.MULTILINE), (
            f"Public reverse_proxy missing active `import strip_internal_headers`: {block}"
        )

    assert "header_up X-Client-Cert-Pem {http.request.tls.client.certificate_pem}" in mtls_site
    assert (
        "header_up X-Client-Cert-Der-B64 {http.request.tls.client.certificate_der_base64}"
        in mtls_site
    )
    assert "@runner_ws path /api/v1/agent-runners/ws /api/v1/agent-runners/ws/*" in mtls_site


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-004 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_004_closes_llms_8444_headers_ca_mode_and_admin_api() -> None:
    """Verify admin off, /llms* header stripping, and :8444 mTLS/header/CA hardening."""
    content = _strip_caddy_comments(CADDYFILE_PATH.read_text(encoding="utf-8"))

    # 1. Global admin off closes 127.0.0.1:2019 Admin API
    global_block = content.split("(strip_internal_headers)", maxsplit=1)[0]
    assert re.search(r"^\s*admin\s+off\b", global_block, re.MULTILINE), (
        "Global Caddy options must include active `admin off`"
    )

    # 2. /llms* reverse_proxy MUST actively sanitize all internal/mTLS headers
    llms_match = re.search(
        r"handle\s+/llms\*\s*\{(.*?)\n\t\}",
        content,
        re.DOTALL,
    )
    assert llms_match is not None
    assert re.search(
        r"^\s*import\s+strip_internal_headers\s*$",
        llms_match.group(1),
        re.MULTILINE,
    )

    # 3. :8444 listener binds to {$KB_DOMAIN:localhost}:8444 (never wildcard :8444)
    assert not re.search(r"^\s*:8444\s*\{", content, re.MULTILINE), (
        "Unbound `:8444 {` listener must be bound to `{$KB_DOMAIN:localhost}:8444 {`"
    )
    assert "{$KB_DOMAIN:localhost}:8444 {" in content

    mtls_site = content.split("{$KB_DOMAIN:localhost}:8444 {", maxsplit=1)[1]

    # 4. Enforce zero-touch mode + optional trust_pool glob; forbid naked require_and_verify
    client_auth_blocks = _extract_brace_blocks(mtls_site, r"client_auth\s*\{")
    assert len(client_auth_blocks) == 1
    client_auth_block = client_auth_blocks[0]
    assert re.search(
        r"^\s*mode\s+\{\$KB_RUNNER_TLS_CLIENT_AUTH_MODE:require\}\s*$",
        client_auth_block,
        re.MULTILINE,
    ), ":8444 client_auth must declare active `mode {$KB_RUNNER_TLS_CLIENT_AUTH_MODE:require}`"
    assert re.search(
        r"^\s*import\s+\{\$KB_RUNNER_TLS_TRUST_POOL_GLOB:/etc/caddy/runner-ca\.d/\*\.caddy\}\s*$",
        client_auth_block,
        re.MULTILINE,
    ), (
        ":8444 client_auth must import "
        "`{$KB_RUNNER_TLS_TRUST_POOL_GLOB:/etc/caddy/runner-ca.d/*.caddy}`"
    )
    assert not _has_naked_require_and_verify(client_auth_block), (
        ":8444 client_auth must never use naked `mode require_and_verify` without an active "
        "`trust_pool` block"
    )

    # Non-tautological negative checks: commented directives must not satisfy assertions
    assert _has_naked_require_and_verify(
        "client_auth {\n\tmode require_and_verify\n\t# trust_pool file {\n\t# }\n}"
    )
    assert not _has_naked_require_and_verify(
        "client_auth {\n\tmode require_and_verify\n\ttrust_pool file {\n"
        "\t\tpem_file /ca.pem\n\t}\n}"
    )
    assert "header_up -X-KB-Internal-Auth" not in _strip_caddy_comments(
        "# header_up -X-KB-Internal-Auth\n"
    )

    # 5. Explicitly strip spoofable CN, SSL-Client-Cert, and KB internal headers on :8444
    mtls_rp_blocks = _extract_brace_blocks(mtls_site, r"reverse_proxy\s+\S+\s*\{")
    assert len(mtls_rp_blocks) == 1
    mtls_rp = mtls_rp_blocks[0]
    for hdr in (
        "header_up -X-Client-Cert-CN",
        "header_up -X-SSL-Client-Cert",
        "header_up -X-KB-Service-Principal",
        "header_up -X-KB-Internal-Auth",
        "header_up -X-KB-Internal-Timestamp",
        "header_up -X-KB-Internal-Signature",
    ):
        assert re.search(rf"^\s*{re.escape(hdr)}\s*$", mtls_rp, re.MULTILINE), (
            f":8444 reverse_proxy missing active {hdr!r}"
        )

    # 6. Security headers (-Server, HSTS, nosniff, Referrer-Policy, X-Frame-Options) on :8444
    for sec_hdr in (
        'Strict-Transport-Security "max-age=63072000; includeSubDomains"',
        'X-Content-Type-Options "nosniff"',
        'Referrer-Policy "no-referrer"',
        'X-Frame-Options "DENY"',
        "-Server",
    ):
        assert sec_hdr in mtls_site, f":8444 site block missing security header {sec_hdr!r}"


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_004_domain_templating_tls13_and_csp_parity() -> None:
    """Domain templating, TLS 1.3, CSP parity, and shared-CA trust_pool example stay intact."""
    content = _strip_caddy_comments(CADDYFILE_PATH.read_text(encoding="utf-8"))

    assert content.count("protocols tls1.3") == 2
    assert "{$KB_DOMAIN:localhost} {" in content
    assert "{$KB_DOMAIN:localhost}:8444 {" in content

    assert TRUST_POOL_EXAMPLE_PATH.is_file(), f"Missing {TRUST_POOL_EXAMPLE_PATH}"
    trust_pool_active = _strip_caddy_comments(TRUST_POOL_EXAMPLE_PATH.read_text(encoding="utf-8"))
    assert re.search(r"^\s*trust_pool\s+file\s*\{", trust_pool_active, re.MULTILINE)
    assert re.search(
        r"^\s*pem_file\s+\{\$KB_RUNNER_CA_PEM:/etc/caddy/runner-ca\.pem\}\s*$",
        trust_pool_active,
        re.MULTILINE,
    )

    csp_match = re.search(r'Content-Security-Policy\s+"([^"]+)"', content)
    assert csp_match is not None
    expected_csp = build_csp_policy(Settings(public_origin="https://localhost"))
    assert csp_match.group(1).replace("{$KB_DOMAIN:localhost}", "localhost") == expected_csp


# -----------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits
# -----------------------------------------------------------------------------
def test_sec_infra_004_every_reverse_proxy_audited_and_streaming_preserved() -> None:
    """Every active reverse_proxy block in Caddyfile strips headers and keeps streaming flush."""
    content = _strip_caddy_comments(CADDYFILE_PATH.read_text(encoding="utf-8"))
    all_rp_blocks = _extract_brace_blocks(content, r"reverse_proxy\s+\S+\s*\{")
    assert len(all_rp_blocks) == 11

    for block in all_rp_blocks:
        has_snippet = bool(
            re.search(r"^\s*import\s+strip_internal_headers\s*$", block, re.MULTILINE)
        )
        has_explicit_mtls = all(
            re.search(rf"^\s*{re.escape(directive)}", block, re.MULTILINE)
            for directive in (
                "header_up -X-Client-Cert-CN",
                "header_up -X-SSL-Client-Cert",
                "header_up -X-KB-Service-Principal",
                "header_up -X-KB-Internal-Auth",
                "header_up -X-KB-Internal-Timestamp",
                "header_up -X-KB-Internal-Signature",
                "header_up X-Client-Cert-Pem",
                "header_up X-Client-Cert-Der-B64",
            )
        )
        assert has_snippet or has_explicit_mtls, f"Unsanitized reverse_proxy block: {block}"

    assert content.count("flush_interval -1") == 4
