# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-703 (SEC-INFRA-004).

Covers CWE-290 closure for Caddy edge perimeter header stripping on /llms*
and :8444 via (strip_internal_headers), explicit X-Client-Cert-CN and
X-SSL-Client-Cert stripping on :8444, {$KB_DOMAIN:localhost}:8444 host
binding + security headers, client_auth mode require_and_verify, and admin off.
"""

from __future__ import annotations

import re
from pathlib import Path

from kanban.security.headers import build_csp_policy
from kanban.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
CADDYFILE_PATH = REPO_ROOT / "deploy" / "caddy" / "Caddyfile"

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


def _extract_snippet_body(content: str, snippet_name: str) -> str:
    match = re.search(rf"\({re.escape(snippet_name)}\)\s*\{{([^}}]*)\}}", content, re.DOTALL)
    assert match is not None, f"Missing snippet ({snippet_name}) in Caddyfile"
    return match.group(1)


def _extract_reverse_proxy_blocks(section: str) -> list[str]:
    blocks: list[str] = []
    for match in re.finditer(r"reverse_proxy\s+\S+\s*\{", section):
        start = match.end()
        depth = 1
        idx = start
        while idx < len(section) and depth > 0:
            if section[idx] == "{":
                depth += 1
            elif section[idx] == "}":
                depth -= 1
            idx += 1
        blocks.append(section[match.start() : idx])
    return blocks


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_004_shared_snippet_and_authorized_routes_preserved() -> None:
    """Shared strip_internal_headers snippet covers all 8 headers across public blocks."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")
    snippet = _extract_snippet_body(content, "strip_internal_headers")
    for hdr in ALL_EIGHT_STRIPPED_HEADERS:
        assert hdr in snippet, f"Missing {hdr!r} in (strip_internal_headers)"

    public_site, mtls_site = content.split("{$KB_DOMAIN:localhost}:8444 {", maxsplit=1)
    public_rp_blocks = _extract_reverse_proxy_blocks(public_site)
    assert len(public_rp_blocks) == 8
    for block in public_rp_blocks:
        assert "import strip_internal_headers" in block, (
            f"Public reverse_proxy missing `import strip_internal_headers`: {block}"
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
    content = CADDYFILE_PATH.read_text(encoding="utf-8")

    # 1. Global admin off closes 127.0.0.1:2019 Admin API
    global_block = content.split("(strip_internal_headers)", maxsplit=1)[0]
    assert re.search(r"^\s*admin\s+off\b", global_block, re.MULTILINE), (
        "Global Caddy options must include `admin off`"
    )

    # 2. /llms* reverse_proxy MUST sanitize all internal/mTLS headers
    llms_match = re.search(
        r"handle\s+/llms\*\s*\{(.*?)\n\t\}",
        content,
        re.DOTALL,
    )
    assert llms_match is not None
    assert "import strip_internal_headers" in llms_match.group(1)

    # 3. :8444 listener binds to {$KB_DOMAIN:localhost}:8444 (never wildcard :8444)
    assert not re.search(r"^\s*:8444\s*\{", content, re.MULTILINE), (
        "Unbound `:8444 {` listener must be bound to `{$KB_DOMAIN:localhost}:8444 {`"
    )
    assert "{$KB_DOMAIN:localhost}:8444 {" in content

    mtls_site = content.split("{$KB_DOMAIN:localhost}:8444 {", maxsplit=1)[1]

    # 4. Enforce require_and_verify (never unverified `mode require` alone)
    assert re.search(r"mode\s+require_and_verify\b", mtls_site), (
        ":8444 client_auth must enforce `mode require_and_verify`"
    )
    assert not re.search(r"mode\s+require\s*$", mtls_site, re.MULTILINE)

    # 5. Explicitly strip spoofable CN, SSL-Client-Cert, and KB internal headers on :8444
    for hdr in (
        "header_up -X-Client-Cert-CN",
        "header_up -X-SSL-Client-Cert",
        "header_up -X-KB-Service-Principal",
        "header_up -X-KB-Internal-Auth",
        "header_up -X-KB-Internal-Timestamp",
        "header_up -X-KB-Internal-Signature",
    ):
        assert hdr in mtls_site, f":8444 reverse_proxy missing {hdr!r}"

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
    """Domain templating, TLS 1.3, CSP parity, and trust_pool guidance remain intact."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")

    assert content.count("protocols tls1.3") == 2
    assert "{$KB_DOMAIN:localhost} {" in content
    assert "{$KB_DOMAIN:localhost}:8444 {" in content
    assert "trust_pool" in content

    csp_match = re.search(r'Content-Security-Policy\s+"([^"]+)"', content)
    assert csp_match is not None
    expected_csp = build_csp_policy(Settings(public_origin="https://localhost"))
    assert csp_match.group(1).replace("{$KB_DOMAIN:localhost}", "localhost") == expected_csp


# -----------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits
# -----------------------------------------------------------------------------
def test_sec_infra_004_every_reverse_proxy_audited_and_streaming_preserved() -> None:
    """Every reverse_proxy block in Caddyfile strips headers and keeps streaming flush."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")
    all_rp_blocks = _extract_reverse_proxy_blocks(content)
    assert len(all_rp_blocks) == 9

    for block in all_rp_blocks:
        has_snippet = "import strip_internal_headers" in block
        has_explicit_mtls = (
            "header_up -X-Client-Cert-CN" in block
            and "header_up -X-SSL-Client-Cert" in block
            and "header_up -X-KB-Service-Principal" in block
            and "header_up -X-KB-Internal-Auth" in block
            and "header_up -X-KB-Internal-Timestamp" in block
            and "header_up -X-KB-Internal-Signature" in block
            and "header_up X-Client-Cert-Pem" in block
            and "header_up X-Client-Cert-Der-B64" in block
        )
        assert has_snippet or has_explicit_mtls, f"Unsanitized reverse_proxy block: {block}"

    assert content.count("flush_interval -1") == 4
