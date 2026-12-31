# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Integration and unit tests for /llms.txt, /llms-full.txt, and skills catalog (KAN-80)."""

from __future__ import annotations

import ast
import base64
import json
import re
import tomllib
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from kanban.app import create_app

if TYPE_CHECKING:
    from fastapi import FastAPI
from kanban.ops.llms_txt import (
    _SKILL_SIGNATURE_CACHE,
    _SOURCE_KEY_ID_CACHE,
    ALLOWED_SETUP_STAGE_SLUGS,
    ALLOWED_SKILL_SLUGS,
    MAX_LLMS_FULL_BYTES,
    MAX_LLMS_SETUP_BYTES,
    MAX_LLMS_SETUP_STAGE_BYTES,
    MAX_LLMS_TXT_BYTES,
    MAX_SKILL_BYTES,
    SKILL_SIGNING_ALG,
    SKILL_SIGNING_DOMAIN_PREFIX,
    SKILL_SIGNING_HKDF_PURPOSE,
    _stat_keyring_descriptor,
    build_skill_signing_frame,
    clear_skill_signature_cache,
    get_llms_full_txt_content,
    get_llms_setup_stage_content,
    get_llms_setup_txt_content,
    get_llms_skills_index_content,
    get_llms_txt_content,
    get_skill_assets,
    sign_skill_asset,
    verify_skill_signature,
)
from kanban.security.keys import KeyMaterial, KeyMaterialError, derive_subkey
from kanban.settings import Settings

_DOCS_INIT_PATH = Path(__file__).resolve().parents[3] / "mcp" / "surfaces" / "docs" / "__init__.py"


def _load_docs_tool_names() -> tuple[str, ...]:
    """Read DOCS_TOOL_NAMES from mcp/surfaces/docs/__init__.py via AST (preserves layer rules)."""
    tree = ast.parse(_DOCS_INIT_PATH.read_text(encoding="utf-8"), filename=str(_DOCS_INIT_PATH))
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "DOCS_TOOL_NAMES"
            and node.value is not None
        ):
            val = ast.literal_eval(node.value)
            if isinstance(val, tuple) and all(isinstance(item, str) for item in val):
                return val
    msg = f"DOCS_TOOL_NAMES tuple literal not found in {_DOCS_INIT_PATH}"
    raise AssertionError(msg)


@pytest.fixture
def app() -> FastAPI:
    """Create test FastAPI application instance with all routes mounted."""
    settings = Settings()
    application = create_app(settings)
    application.state.key_material = KeyMaterial(
        master_kek=b"\x19" * 32,
        auth_pepper=b"\x29" * 32,
        session_hmac_key=b"\x39" * 32,
        master_kek_kid="kek-test-llms",
    )
    return application


@pytest.mark.asyncio
async def test_llms_txt_positive_get_and_head(app: FastAPI) -> None:  # noqa: PLR0915
    """Verify GET and HEAD /llms.txt returns 200, text/plain, valid ETag, and required content."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # 1. GET /llms.txt
        res = await client.get("/llms.txt")
        assert res.status_code == 200
        assert "text/plain" in res.headers["content-type"]
        assert "charset=utf-8" in res.headers["content-type"].lower()
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("cache-control") == "public, max-age=300, must-revalidate"
        etag = res.headers.get("etag")
        assert etag is not None
        assert etag.startswith('"')
        assert etag.endswith('"')

        body_text = res.text
        raw_bytes = res.content
        assert len(raw_bytes) <= MAX_LLMS_TXT_BYTES

        # Verify Humans and Agents sections
        assert "## Humans" in body_text
        assert "## Agents" in body_text
        assert "Copy and paste the contents of `/llms.txt`" in body_text
        assert "Deliver this `/llms.txt` URL directly to your agent" in body_text
        assert "Claude Code, OpenAI Codex, Gemini CLI / Antigravity, Cursor" in body_text

        # Verify section ordering: ## Humans < ## Agents < ### 1. < ### 2. < ### 3. < ### 4.
        idx_humans = body_text.index("## Humans")
        idx_agents = body_text.index("## Agents")
        idx_sec1 = body_text.index("### 1. Platform & 3-Surface MCP Quick-Map")
        idx_sec2 = body_text.index("### 2. How to Create & Approach Tickets (kanban-ticket Rules)")
        idx_sec3 = body_text.index("### 3. Mandatory Interactive Onboarding Directive")
        idx_sec4 = body_text.index("### 4. Recommended Skills Catalog")
        assert idx_humans < idx_agents < idx_sec1 < idx_sec2 < idx_sec3 < idx_sec4

        # Negative checks: zero demoted numbered headings remain at ## level
        assert "\n## 1. " not in body_text
        assert "\n## 2. " not in body_text
        assert "\n## 3. " not in body_text
        assert "\n## 4. " not in body_text
        for line in body_text.splitlines():
            for i in (1, 2, 3, 4):
                assert not line.startswith(f"## {i}. "), f"Found demoted H2 heading: {line}"

        # Verify Platform & 3-Surface MCP Quick-Map
        assert "Platform & 3-Surface MCP Quick-Map" in body_text
        assert "/mcp/agent" in body_text
        assert "/mcp/docs" in body_text
        assert "/mcp/admin" in body_text
        assert "OAuth 2.1" in body_text
        assert "summary" in body_text
        assert "1,000-token" in body_text

        # Verify How to Create & Approach Tickets
        assert "How to Create & Approach Tickets" in body_text
        assert "Definition of Done" in body_text
        assert "Verification Proof" in body_text
        assert "reality-checker" in body_text

        # Verify Recommended Skills Catalog (4 skills)
        assert "Recommended Skills Catalog" in body_text
        for slug in ALLOWED_SKILL_SLUGS:
            assert f"/llms-skills/{slug}.md" in body_text

        # Verify Mandatory Interactive Onboarding Directive & 4 preference axes
        assert "Interview Before Writing Skills" in body_text
        assert "Axis 1 (Execution Topology)" in body_text
        assert "[1A] Single-Threaded" in body_text
        assert "[1B] Teamwork" in body_text
        assert "[1C] Multi-Agent Swarm" in body_text

        assert "Axis 2 (Token Budget & Model Tier)" in body_text
        assert "[2A] Quota-Sipping" in body_text
        assert "Gemini 4 Hydrogen" in body_text
        assert "Flash 3.8" not in body_text
        assert 'search_tickets(query="project:KEY")' in body_text
        assert "[2B] Balanced Hybrid" in body_text
        assert "[2C] Unconstrained" in body_text
        assert "Sol MAX" in body_text
        assert "Claude Ultra" in body_text
        assert "Gemini Carbon" in body_text

        assert "Axis 3 (QA, Coverage & CI Rigor)" in body_text
        assert "[3A] Pragmatic" in body_text
        assert "[3B] Clean-Room Forensic" in body_text
        assert "reality-checker" in body_text

        assert "Axis 4 (Persistence Scope)" in body_text
        assert "[4A] Local Project Folder Only" in body_text
        assert "[Default / Recommended]" in body_text
        assert "[4B] Global" in body_text
        assert "[4C] Both" in body_text

        # Verify /llms-full.txt reference
        assert "/llms-full.txt" in body_text

        # Verify KAN-563 / KAN-905 gate wiring map, llmstxt.org Markdown links, and error semantics
        assert (
            "[Automating Workflows and QA Gates](/docs/automating-workflows-and-qa-gates)"
            in body_text
        )
        assert "[First-Boot Setup Guide](/llms-setup.txt)" in body_text
        assert "[Official Agent Skills Index](/llms-skills)" in body_text
        assert "[Getting Started Documentation](/docs/getting-started)" in body_text
        assert "[Feature Comparison Matrix](/docs/feature-comparison)" in body_text
        assert "24 low-token MCP tools" in body_text
        assert "3600000" in body_text
        assert "300000" in body_text
        assert "num_ctx" in body_text
        assert "GATE_REJECTED" in body_text
        assert "REWORK_LOOP_LIMIT_EXCEEDED" in body_text
        assert "system_error=false" in body_text
        assert "system_error=true" in body_text
        assert "rework_rejection_streak" in body_text
        assert "\u26a0\ufe0f\U0001f916" in body_text
        assert "\U0001f6d1\U0001f916" in body_text

        # 2. HEAD /llms.txt
        head_res = await client.head("/llms.txt")
        assert head_res.status_code == 200
        assert "text/plain" in head_res.headers["content-type"]
        assert head_res.headers.get("etag") == etag
        assert head_res.headers.get("content-length") == str(len(raw_bytes))
        assert head_res.content == b""

        # 3. Conditional GET with matching If-None-Match -> 304 Not Modified
        not_mod_res = await client.get("/llms.txt", headers={"If-None-Match": etag})
        assert not_mod_res.status_code == 304
        assert not_mod_res.headers.get("etag") == etag
        assert not_mod_res.content == b""

        # 4. Conditional GET with stale If-None-Match -> 200 OK
        stale_res = await client.get("/llms.txt", headers={"If-None-Match": '"stale-etag-value"'})
        assert stale_res.status_code == 200
        assert stale_res.text == body_text


@pytest.mark.asyncio
async def test_llms_full_txt_positive_get_and_head(app: FastAPI) -> None:
    """Verify GET and HEAD /llms-full.txt returns 200, concatenated skill bundle with delimiters."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # 1. GET /llms-full.txt
        res = await client.get("/llms-full.txt")
        assert res.status_code == 200
        assert "text/plain" in res.headers["content-type"]
        assert "charset=utf-8" in res.headers["content-type"].lower()
        assert res.headers.get("x-content-type-options") == "nosniff"
        etag = res.headers.get("etag")
        assert etag is not None

        body_text = res.text
        raw_bytes = res.content
        assert len(raw_bytes) <= MAX_LLMS_FULL_BYTES

        # Verify standard /llms.txt header content is included
        assert "## Humans" in body_text
        assert "## Agents" in body_text
        assert "### 1. Platform & 3-Surface MCP Quick-Map" in body_text
        assert "Interview Before Writing Skills" in body_text
        assert "\n## 1. " not in body_text
        assert "\n## 2. " not in body_text
        assert "\n## 3. " not in body_text
        assert "\n## 4. " not in body_text
        for line in body_text.splitlines():
            for i in (1, 2, 3, 4):
                assert not line.startswith(f"## {i}. "), f"Found demoted H2 heading: {line}"

        # Verify all 4 skills are concatenated with clear delimiters
        for slug in ALLOWED_SKILL_SLUGS:
            assert f"<!-- BEGIN SKILL: {slug} -->" in body_text
            assert f"<!-- END SKILL: {slug} -->" in body_text

        # 2. HEAD /llms-full.txt
        head_res = await client.head("/llms-full.txt")
        assert head_res.status_code == 200
        assert head_res.headers.get("etag") == etag
        assert head_res.headers.get("content-length") == str(len(raw_bytes))
        assert head_res.content == b""

        # 3. Conditional GET with matching If-None-Match -> 304 Not Modified
        not_mod_res = await client.get("/llms-full.txt", headers={"If-None-Match": etag})
        assert not_mod_res.status_code == 304
        assert not_mod_res.content == b""


@pytest.mark.asyncio
async def test_llms_skills_endpoints_positive(app: FastAPI) -> None:
    """Verify GET and HEAD /llms-skills/{skill_slug}.md for all allowed skills."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        assets = get_skill_assets()
        for slug in ALLOWED_SKILL_SLUGS:
            res = await client.get(f"/llms-skills/{slug}.md")
            assert res.status_code == 200
            assert "text/markdown" in res.headers["content-type"]
            assert "charset=utf-8" in res.headers["content-type"].lower()
            assert res.headers.get("x-content-type-options") == "nosniff"
            assert res.headers.get("cache-control") == "public, max-age=300, must-revalidate"
            etag = res.headers.get("etag")
            assert etag is not None
            assert len(res.content) <= MAX_SKILL_BYTES
            assert res.text == assets[slug].content

            # HEAD request
            head_res = await client.head(f"/llms-skills/{slug}.md")
            assert head_res.status_code == 200
            assert head_res.headers.get("etag") == etag
            assert head_res.headers.get("content-length") == str(len(res.content))
            assert head_res.content == b""

            # Conditional GET 304
            not_mod = await client.get(
                f"/llms-skills/{slug}.md",
                headers={"If-None-Match": etag},
            )
            assert not_mod.status_code == 304
            assert not_mod.content == b""


@pytest.mark.asyncio
async def test_system_skills_catalog_endpoint(app: FastAPI) -> None:
    """Verify GET /api/v1/system/skills returns complete catalog and formatted onboarding prompt."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        res = await client.get("/api/v1/system/skills")
        assert res.status_code == 200
        data = res.json()

        assert data["llms_txt_url"] == "/llms.txt"
        assert data["llms_full_url"] == "/llms-full.txt"
        assert "onboarding_prompt" in data
        assert "interview me on Execution Mode" in data["onboarding_prompt"]
        assert "strictly to the local project folder" in data["onboarding_prompt"]
        assert "do NOT modify global home/system directories" in data["onboarding_prompt"]

        skills = data["skills"]
        assert len(skills) == len(ALLOWED_SKILL_SLUGS)
        assets = get_skill_assets()
        for item in skills:
            slug = item["slug"]
            assert slug in ALLOWED_SKILL_SLUGS
            assert item["url"] == f"/llms-skills/{slug}.md"
            asset = assets[slug]
            assert item["title"] == asset.title
            assert item["summary"] == asset.summary
            assert item["install_path"] == asset.install_path
            assert item["bytes"] == asset.bytes
            assert item["sha256"] == asset.sha256
            assert item["estimated_tokens"] == asset.estimated_tokens
            assert item["bytes"] > 0
            assert item["estimated_tokens"] > 0


@pytest.mark.asyncio
async def test_negative_and_security_cases(app: FastAPI) -> None:
    """Verify 404 ProblemDetails, 405 on disallowed methods, and security headers."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # 1. Unknown skill slug -> 404 ProblemDetails
        res404 = await client.get("/llms-skills/unknown-skill.md")
        assert res404.status_code == 404
        assert "application/problem+json" in res404.headers["content-type"]
        problem = res404.json()
        assert problem["title"] == "Not Found"
        assert problem["status"] == 404

        # 2. Path traversal slug attempt -> 404 ProblemDetails
        res_trav = await client.get("/llms-skills/..%2Fetc%2Fpasswd.md")
        assert res_trav.status_code == 404
        assert "application/problem+json" in res_trav.headers["content-type"]

        # 3. Missing .md suffix -> 404 ProblemDetails
        res_no_ext = await client.get("/llms-skills/kanban-ticket")
        assert res_no_ext.status_code == 404

        # 4. Disallowed HTTP methods -> 405 Method Not Allowed
        res_post_txt = await client.post("/llms.txt", content=b"attack")
        assert res_post_txt.status_code == 405
        assert "Allow" in res_post_txt.headers
        assert "GET" in res_post_txt.headers["Allow"]
        assert "HEAD" in res_post_txt.headers["Allow"]

        res_post_full = await client.post("/llms-full.txt", content=b"attack")
        assert res_post_full.status_code == 405
        assert "Allow" in res_post_full.headers

        res_post_skill = await client.post("/llms-skills/kanban-ticket.md", content=b"attack")
        assert res_post_skill.status_code == 405
        assert "Allow" in res_post_skill.headers

        res_post_index = await client.post("/llms-skills", content=b"attack")
        assert res_post_index.status_code == 405
        assert "Allow" in res_post_index.headers
        assert "GET" in res_post_index.headers["Allow"]
        assert "HEAD" in res_post_index.headers["Allow"]

        res_put = await client.put("/llms.txt", content=b"attack")
        assert res_put.status_code == 405

        res_del = await client.delete("/llms.txt")
        assert res_del.status_code == 405

        # 5. Host header control characters / CRLF rejection
        res_crlf = await client.get("/llms.txt", headers={"Host": "localhost\r\nInjected: 1"})
        assert res_crlf.status_code == 400
        assert "application/problem+json" in res_crlf.headers["content-type"]

        # 6. Hardened security headers enforced by SecurityHeadersMiddleware
        get_res = await client.get("/llms.txt")
        assert get_res.headers.get("x-frame-options") == "DENY"
        assert get_res.headers.get("referrer-policy") == "no-referrer"
        assert "default-src 'none'" in get_res.headers.get("content-security-policy", "")


def test_content_invariants_and_byte_budgets() -> None:
    """Verify byte budgets, zero UTF-16 surrogates, zero em/en-dashes, and caching invariants."""
    # 1. Byte budgets
    llms_txt = get_llms_txt_content()
    assert len(llms_txt.encode("utf-8")) <= MAX_LLMS_TXT_BYTES

    llms_full = get_llms_full_txt_content()
    assert len(llms_full.encode("utf-8")) <= MAX_LLMS_FULL_BYTES

    assets = get_skill_assets()
    assert set(assets.keys()) == ALLOWED_SKILL_SLUGS
    for slug, asset in assets.items():
        assert asset.bytes <= MAX_SKILL_BYTES, f"Skill '{slug}' exceeds {MAX_SKILL_BYTES} bytes"

    # 2. Zero non-ASCII em/en-dashes across all templates
    all_texts = [llms_txt, llms_full] + [a.content for a in assets.values()]
    for text in all_texts:
        assert "\u2014" not in text, "Found forbidden em-dash U+2014"
        assert "\u2013" not in text, "Found forbidden en-dash U+2013"

    # 3. Zero UTF-16 lone surrogates
    for text in all_texts:
        for ch in text:
            code = ord(ch)
            assert not (0xD800 <= code <= 0xDFFF), f"Found UTF-16 surrogate U+{code:04X}"

    # 4. In-memory caching identity check
    assert get_llms_txt_content() is get_llms_txt_content()
    assert get_llms_full_txt_content() is get_llms_full_txt_content()
    assert get_skill_assets() is get_skill_assets()

    # 5. Section headings structure: ## Humans, ## Agents, and ### 1. - 4.
    for doc in (llms_txt, llms_full):
        assert "## Humans" in doc
        assert "## Agents" in doc
        assert "### 1. Platform & 3-Surface MCP Quick-Map" in doc
        assert "### 2. How to Create & Approach Tickets (kanban-ticket Rules)" in doc
        assert "### 3. Mandatory Interactive Onboarding Directive" in doc
        assert "### 4. Recommended Skills Catalog" in doc
        assert "\n## 1. " not in doc
        assert "\n## 2. " not in doc
        assert "\n## 3. " not in doc
        assert "\n## 4. " not in doc
        for line in doc.splitlines():
            for i in (1, 2, 3, 4):
                assert not line.startswith(f"## {i}. "), f"Found demoted H2 heading: {line}"

    # 6. Wheel package inclusion in kanban/pyproject.toml
    pyproject_path = Path("kanban/pyproject.toml")
    with pyproject_path.open("rb") as f:
        data = tomllib.load(f)
    hatch_build = data.get("tool", {}).get("hatch", {}).get("build", {})
    wheel_include = hatch_build.get("targets", {}).get("wheel", {}).get("include", [])
    assert "*.md" in wheel_include or "**/*.md" in wheel_include
    assert "*.txt" in wheel_include or "**/*.txt" in wheel_include


def test_byte_limit_exceeded_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify RuntimeError is raised if byte limits are exceeded."""
    get_llms_txt_content.cache_clear()
    get_llms_full_txt_content.cache_clear()
    get_skill_assets.cache_clear()

    try:
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_TXT_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_txt_content()
        get_llms_txt_content.cache_clear()
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_TXT_BYTES", MAX_LLMS_TXT_BYTES)

        monkeypatch.setattr("kanban.ops.llms_txt.MAX_SKILL_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_skill_assets()
        get_skill_assets.cache_clear()
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_SKILL_BYTES", MAX_SKILL_BYTES)

        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_FULL_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_full_txt_content()
        get_llms_full_txt_content.cache_clear()

        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_TXT_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_skills_index_content(
                key_material=KeyMaterial(
                    master_kek=b"\x19" * 32,
                    auth_pepper=b"\x29" * 32,
                    session_hmac_key=b"\x39" * 32,
                )
            )
    finally:
        get_llms_txt_content.cache_clear()
        get_llms_full_txt_content.cache_clear()
        get_skill_assets.cache_clear()


def _decode_b64url(val: str) -> bytes:
    padding = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + padding)


def _clear_kek_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for env_key in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
    ):
        monkeypatch.delenv(env_key, raising=False)


@pytest.mark.asyncio
async def test_llms_txt_docs_surface_tools_parity(app: FastAPI) -> None:
    """Verify /llms.txt /mcp/docs tool list matches mcp.surfaces.docs.DOCS_TOOL_NAMES."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        res = await client.get("/llms.txt")
        assert res.status_code == 200
        body = res.text

    docs_tool_names = _load_docs_tool_names()
    expected_list = ", ".join(docs_tool_names)
    expected_line = (
        f"Docs Surface (/mcp/docs): {len(docs_tool_names)} knowledge tools ({expected_list})."
    )
    assert expected_line in body
    for stale_tool in ("search_docs", "read_doc", "manage_stickies", "promote_sticky_to_doc"):
        assert stale_tool not in body


@pytest.mark.asyncio
async def test_llms_skills_index_and_ed25519_verification(app: FastAPI) -> None:  # noqa: PLR0915
    """Verify GET/HEAD/304 /llms-skills index, signature headers, and raw Ed25519 verification."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        catalog_res = await client.get("/api/v1/system/skills")
        assert catalog_res.status_code == 200
        catalog = catalog_res.json()

        assert catalog["signing_alg"] == SKILL_SIGNING_ALG == "Ed25519"
        catalog_key_id = catalog["key_id"]
        catalog_pub_b64 = catalog["public_key_ed25519"]
        assert catalog_key_id.startswith("ed25519-")
        assert len(_decode_b64url(catalog_pub_b64)) == 32

        pub_key = Ed25519PublicKey.from_public_bytes(_decode_b64url(catalog_pub_b64))
        by_slug = {item["slug"]: item for item in catalog["skills"]}

        # 1. Verify each skill's catalog signature and HTTP headers via raw Ed25519 + helper
        for slug in sorted(ALLOWED_SKILL_SLUGS):
            item = by_slug[slug]
            assert item["signing_alg"] == "Ed25519"
            assert item["key_id"] == catalog_key_id
            assert item["public_key_ed25519"] == catalog_pub_b64

            skill_res = await client.get(f"/llms-skills/{slug}.md")
            assert skill_res.status_code == 200
            hdr_sig = skill_res.headers.get("x-kanban-skill-signature")
            hdr_kid = skill_res.headers.get("x-kanban-skill-key-id")
            assert hdr_sig == item["signature_ed25519"]
            assert hdr_kid == catalog_key_id
            assert len(_decode_b64url(hdr_sig)) == 64

            # Raw cryptography verification over length-prefixed canonical frame
            slug_b = slug.encode("utf-8")
            body_b = skill_res.content
            expected_frame = (
                SKILL_SIGNING_DOMAIN_PREFIX
                + len(slug_b).to_bytes(2, "big")
                + slug_b
                + len(body_b).to_bytes(4, "big")
                + body_b
            )
            assert build_skill_signing_frame(slug, body_b) == expected_frame
            pub_key.verify(_decode_b64url(hdr_sig), expected_frame)
            assert verify_skill_signature(slug, body_b, hdr_sig, catalog_pub_b64) is True

            # HEAD preserves signature headers
            head_skill = await client.head(f"/llms-skills/{slug}.md")
            assert head_skill.status_code == 200
            assert head_skill.headers.get("x-kanban-skill-signature") == hdr_sig
            assert head_skill.headers.get("x-kanban-skill-key-id") == hdr_kid

        # 2. Negative: 1-byte body tamper MUST fail Ed25519 verification
        sample_slug = "kanban-ticket"
        sample_item = by_slug[sample_slug]
        sample_body = get_skill_assets()[sample_slug].content.encode("utf-8")
        tampered = bytearray(sample_body)
        tampered[0] ^= 0x01
        assert (
            verify_skill_signature(
                sample_slug, bytes(tampered), sample_item["signature_ed25519"], catalog_pub_b64
            )
            is False
        )
        with pytest.raises(InvalidSignature):
            pub_key.verify(
                _decode_b64url(sample_item["signature_ed25519"]),
                build_skill_signing_frame(sample_slug, bytes(tampered)),
            )

        # 3. Negative: cross-slug substitution MUST fail Ed25519 verification
        other_slug = "reality-checker"
        assert (
            verify_skill_signature(
                other_slug, sample_body, sample_item["signature_ed25519"], catalog_pub_b64
            )
            is False
        )
        assert (
            verify_skill_signature(sample_slug, sample_body, "!!!not-base64!!!", catalog_pub_b64)
            is False
        )

        # 4. GET /llms-skills Markdown index route
        idx_res = await client.get("/llms-skills")
        assert idx_res.status_code == 200
        assert "text/markdown" in idx_res.headers["content-type"]
        assert "charset=utf-8" in idx_res.headers["content-type"].lower()
        assert idx_res.headers.get("x-content-type-options") == "nosniff"
        assert idx_res.headers.get("cache-control") == "public, max-age=300, must-revalidate"
        assert idx_res.headers.get("x-kanban-skill-key-id") == catalog_key_id
        idx_etag = idx_res.headers.get("etag")
        assert idx_etag is not None
        assert len(idx_res.content) <= MAX_LLMS_TXT_BYTES

        idx_text = idx_res.text
        assert "\u2014" not in idx_text
        assert "\u2013" not in idx_text
        assert "/api/v1/system/skills" in idx_text
        assert catalog_key_id in idx_text
        assert catalog_pub_b64 in idx_text
        for slug in sorted(ALLOWED_SKILL_SLUGS):
            item = by_slug[slug]
            assert slug in idx_text
            assert f"/llms-skills/{slug}.md" in idx_text
            assert item["sha256"] in idx_text
            assert item["signature_ed25519"] in idx_text

        # 5. HEAD /llms-skills
        head_idx = await client.head("/llms-skills")
        assert head_idx.status_code == 200
        assert head_idx.headers.get("etag") == idx_etag
        assert head_idx.headers.get("content-length") == str(len(idx_res.content))
        assert head_idx.headers.get("x-kanban-skill-key-id") == catalog_key_id
        assert head_idx.content == b""

        # 6. Conditional GET /llms-skills -> 304 Not Modified
        not_mod_idx = await client.get("/llms-skills", headers={"If-None-Match": idx_etag})
        assert not_mod_idx.status_code == 304
        assert not_mod_idx.headers.get("etag") == idx_etag
        assert not_mod_idx.content == b""

        # 7. Host CRLF rejection on /llms-skills
        crlf_idx = await client.get("/llms-skills", headers={"Host": "evil\r\nX-Inject: 1"})
        assert crlf_idx.status_code == 400
        assert "application/problem+json" in crlf_idx.headers["content-type"]


@pytest.mark.asyncio
async def test_production_missing_kek_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """In production mode without MASTER_KEK, signing fails closed with KeyMaterialError / 503."""
    _clear_kek_env(monkeypatch)
    missing_data_dir = tmp_path / "empty_prod_data"
    prod_settings = Settings(deployment_mode="production", data_dir=missing_data_dir)
    prod_app = create_app(prod_settings)

    asset = get_skill_assets()["kanban-ticket"]
    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        sign_skill_asset(asset, settings=prod_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=prod_app),
        base_url="http://testserver",
    ) as client:
        for path in ("/api/v1/system/skills", "/llms-skills", "/llms-skills/kanban-ticket.md"):
            res = await client.get(path)
            assert res.status_code == 503, f"Expected 503 on {path}, got {res.status_code}"
            assert "application/problem+json" in res.headers["content-type"]
            body = res.json()
            assert body["code"] == "SIGNING_KEY_UNAVAILABLE"

    # Also verify non-pytest runtime fails closed even with default Settings()
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    default_settings = Settings(data_dir=missing_data_dir)
    with pytest.raises(KeyMaterialError, match="MASTER_KEK"):
        sign_skill_asset(asset, settings=default_settings)


@pytest.mark.asyncio
async def test_kek_rotation_keyring_resolution_and_cache_hygiene(  # noqa: PLR0915
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify KEK rotation, keyring loading, and zero raw private-seed retention in cache."""
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()

    km1 = KeyMaterial(
        master_kek=b"\x11" * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid="kek-v1",
    )
    km2 = KeyMaterial(
        master_kek=b"\x44" * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid="kek-v2",
    )

    rot_app = create_app(Settings(deployment_mode="production", data_dir=tmp_path / "d"))
    rot_app.state.key_material = km1

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=rot_app),
        base_url="http://testserver",
    ) as client:
        cat1 = (await client.get("/api/v1/system/skills")).json()
        idx1 = await client.get("/llms-skills")
        skill1 = await client.get("/llms-skills/kanban-ticket.md")
        assert idx1.status_code == 200
        assert skill1.status_code == 200

        # Rotate MASTER_KEK on app.state
        rot_app.state.key_material = km2
        cat2 = (await client.get("/api/v1/system/skills")).json()
        idx2 = await client.get("/llms-skills")
        skill2 = await client.get("/llms-skills/kanban-ticket.md")
        assert idx2.status_code == 200
        assert skill2.status_code == 200

    assert cat1["key_id"] != cat2["key_id"]
    assert cat1["public_key_ed25519"] != cat2["public_key_ed25519"]
    assert idx1.headers["etag"] != idx2.headers["etag"]
    sig1 = skill1.headers["x-kanban-skill-signature"]
    sig2 = skill2.headers["x-kanban-skill-signature"]
    assert sig1 != sig2

    # Cross-key verification fails; matching key verification succeeds
    assert verify_skill_signature("kanban-ticket", skill1.content, sig1, cat1["public_key_ed25519"])
    assert verify_skill_signature("kanban-ticket", skill2.content, sig2, cat2["public_key_ed25519"])
    assert not verify_skill_signature(
        "kanban-ticket", skill2.content, sig2, cat1["public_key_ed25519"]
    )

    # Verify raw 32-byte private seeds are NOT retained in _SKILL_SIGNATURE_CACHE values
    seed1 = derive_subkey(km1.master_kek, SKILL_SIGNING_HKDF_PURPOSE)
    seed2 = derive_subkey(km2.master_kek, SKILL_SIGNING_HKDF_PURPOSE)
    for cached_key, cached_val in _SKILL_SIGNATURE_CACHE.items():
        assert len(cached_key) == 3
        rendered = repr(cached_val)
        assert seed1.hex() not in rendered
        assert seed2.hex() not in rendered
        assert base64.urlsafe_b64encode(seed1).decode("ascii").rstrip("=") not in rendered
        assert base64.urlsafe_b64encode(seed2).decode("ascii").rstrip("=") not in rendered

    # Verify keyring file resolution via Settings(keyring_path=...) and env KANBAN_KEYRING_FILE
    keyring_file = tmp_path / "secrets" / "keyring.json"
    keyring_file.parent.mkdir(parents=True, exist_ok=True)
    keyring_file.parent.chmod(0o700)
    b64_k1 = base64.urlsafe_b64encode(km1.master_kek).decode("ascii").rstrip("=")
    b64_p = base64.urlsafe_b64encode(km1.auth_pepper).decode("ascii").rstrip("=")
    b64_s = base64.urlsafe_b64encode(km1.session_hmac_key).decode("ascii").rstrip("=")
    keyring_file.write_text(
        json.dumps(
            {
                "MASTER_KEK": b64_k1,
                "KB_AUTH_PEPPER": b64_p,
                "SESSION_HMAC_KEY": b64_s,
            }
        ),
        encoding="utf-8",
    )
    keyring_file.chmod(0o600)

    asset = get_skill_assets()["kanban-ticket"]
    sig_from_settings_kr = sign_skill_asset(
        asset, settings=Settings(deployment_mode="production", keyring_path=keyring_file)
    )
    assert sig_from_settings_kr.key_id == cat1["key_id"]
    assert sig_from_settings_kr.signature_ed25519 == sig1

    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(keyring_file))
    sig_from_env_kr = sign_skill_asset(asset, settings=Settings(deployment_mode="production"))
    assert sig_from_env_kr.key_id == cat1["key_id"]
    assert sig_from_env_kr.signature_ed25519 == sig1

    # Verify bounded signature cache eviction when exceeding _MAX_SIGNATURE_CACHE_ENTRIES
    monkeypatch.setattr("kanban.ops.llms_txt._MAX_SIGNATURE_CACHE_ENTRIES", 1)
    clear_skill_signature_cache()
    sign_skill_asset(get_skill_assets()["kanban-ticket"], key_material=km1)
    sign_skill_asset(get_skill_assets()["reality-checker"], key_material=km1)
    assert len(_SKILL_SIGNATURE_CACHE) == 1


def test_openapi_schema_count_parity_preserved(app: FastAPI) -> None:
    """Verify scalar/Literal Ed25519 fields do not add extra OpenAPI schemas."""
    schema = app.openapi()
    schemas = schema.get("components", {}).get("schemas", {})
    assert "LlmsSkillDescriptor" in schemas
    assert "LlmsSkillsCatalogResponse" in schemas
    desc_props = schemas["LlmsSkillDescriptor"]["properties"]
    for field in ("signing_alg", "key_id", "public_key_ed25519", "signature_ed25519"):
        assert field in desc_props
        assert "$ref" not in desc_props[field]
    cat_props = schemas["LlmsSkillsCatalogResponse"]["properties"]
    for field in ("signing_alg", "key_id", "public_key_ed25519"):
        assert field in cat_props
        assert "$ref" not in cat_props[field]
    llms_schemas = {name for name in schemas if name.startswith("Llms")}
    assert llms_schemas == {"LlmsSkillDescriptor", "LlmsSkillsCatalogResponse"}


async def _assert_llms_setup_stage1_and_index(client: httpx.AsyncClient) -> None:
    """Assert Stage 1 /llms-setup.txt and /llms.txt Section ### 0. headers, caps, and pointers."""
    res = await client.get("/llms-setup.txt")
    assert res.status_code == 200
    assert "text/plain" in res.headers["content-type"]
    assert "charset=utf-8" in res.headers["content-type"].lower()
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("cache-control") == "public, max-age=300, must-revalidate"
    etag = res.headers.get("etag")
    assert etag is not None
    assert len(res.content) <= MAX_LLMS_SETUP_BYTES

    setup_body = res.text
    assert "-p 127.0.0.1:8080:8080" in setup_body
    assert "-e KB_PUBLIC_ORIGIN=http://localhost:8080" in setup_body
    assert "-v kanban_data:/var/lib/kanban/data" in setup_body
    assert "--tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m" in setup_body
    assert "ghcr.io/thumbsup-hq/thumbs-up-kanban@sha256:" in setup_body
    assert "adamoutler/thumbs-up-kanban:latest" not in setup_body
    assert "--security-opt no-new-privileges:true" in setup_body
    assert "--cap-drop=ALL" in setup_body
    assert "--pids-limit 512" in setup_body
    assert "--memory 2g" in setup_body
    assert "/api/v1/healthz" in setup_body
    assert "kanban-ctl verify-install --strict-storage" in setup_body
    assert "http://localhost:8080/llms.txt" in setup_body

    head_res = await client.head("/llms-setup.txt")
    assert head_res.status_code == 200
    assert head_res.headers.get("etag") == etag
    assert head_res.headers.get("content-length") == str(len(res.content))
    assert head_res.content == b""

    not_mod = await client.get("/llms-setup.txt", headers={"If-None-Match": etag})
    assert not_mod.status_code == 304

    assert (await client.post("/llms-setup.txt", content=b"x")).status_code == 405
    assert (await client.get("/llms-setup.txt", headers={"Host": "bad\r\nhost"})).status_code == 400

    llms_res = await client.get("/llms.txt")
    assert llms_res.status_code == 200
    llms_body = llms_res.text
    assert len(llms_res.content) <= MAX_LLMS_TXT_BYTES
    idx_agents = llms_body.index("## Agents")
    idx_sec0 = llms_body.index("### 0. First-Time Local Setup (Progressive Discovery)")
    idx_sec1 = llms_body.index("### 1. Platform & 3-Surface MCP Quick-Map")
    assert idx_agents < idx_sec0 < idx_sec1
    assert "/api/v1/setup/status" in llms_body
    for slug in ALLOWED_SETUP_STAGE_SLUGS:
        assert f"/llms-setup/{slug}.txt" in llms_body


@pytest.mark.asyncio
async def test_llms_setup_progressive_stages_and_sync(
    tmp_path: Path,
) -> None:
    """Verify /llms-setup.txt, /llms.txt Section ### 0., stages, and 404 SPA guard."""
    # Populate a fake SPA dist/index.html to prove /llms-setup/* never falls back to index.html
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    spa_app = create_app(Settings(web_dist=dist_dir))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=spa_app),
        base_url="http://testserver",
    ) as client:
        await _assert_llms_setup_stage1_and_index(client)

        # 3. GET & HEAD /llms-setup/{stage_slug}.txt
        assert ALLOWED_SETUP_STAGE_SLUGS == (
            "stage-2-admin",
            "stage-3-skills",
            "stage-4-handoff",
        )
        stages_text: dict[str, str] = {}
        for slug in ALLOWED_SETUP_STAGE_SLUGS:
            s_res = await client.get(f"/llms-setup/{slug}.txt")
            assert s_res.status_code == 200
            assert "text/plain" in s_res.headers["content-type"]
            assert s_res.headers.get("x-content-type-options") == "nosniff"
            assert s_res.headers.get("cache-control") == "public, max-age=300, must-revalidate"
            assert len(s_res.content) <= MAX_LLMS_SETUP_STAGE_BYTES
            s_etag = s_res.headers.get("etag")
            assert s_etag is not None
            assert (await client.head(f"/llms-setup/{slug}.txt")).status_code == 200
            assert (
                await client.get(f"/llms-setup/{slug}.txt", headers={"If-None-Match": s_etag})
            ).status_code == 304
            stages_text[slug] = s_res.text

        _assert_stage_contents(stages_text)

        # 4. Unknown / invalid / traversal /llms-setup/* MUST return 404 (not SPA index.html)
        for bad_path in (
            "/llms-setup/invalid.txt",
            "/llms-setup/stage-2-admin",
            "/llms-setup/..%2Fetc%2Fpasswd.txt",
            "/llms-setup",
        ):
            r404 = await client.get(bad_path)
            assert r404.status_code == 404, f"Expected 404 on {bad_path}, got {r404.status_code}"
            assert "SPA" not in r404.text


def _assert_stage_contents(stages_text: dict[str, str]) -> None:
    """Assert required directives across all 3 progressive setup stages."""
    s2 = stages_text["stage-2-admin"]
    assert "--preset security" in s2
    assert "--preset developer" in s2
    assert "cve-id" in s2
    assert "impact" in s2
    assert "likelihood" in s2
    assert "kanban-ctl auth bootstrap" in s2
    s2_urls = [urllib.parse.urlsplit(u) for u in re.findall(r'https?://[^\s"\'<>`]+', s2)]
    assert any(u.scheme == "http" and u.netloc == "host.docker.internal:11434" for u in s2_urls)
    assert "http://localhost:11434/api/tags" in s2
    assert "kanban-ctl auth revoke-bootstrap" in s2
    assert "/llms-setup/stage-3-skills.txt" in s2

    s3 = stages_text["stage-3-skills"]
    assert "/llms-skills/kanban-ticket.md" in s3
    assert "/llms-skills/kanban-agent-manager.md" in s3
    assert "/llms-skills/reality-checker.md" in s3
    assert "CLAUDE.md" in s3
    assert ".claude/skills" in s3
    assert "<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->" in s3
    assert "/llms-setup/stage-4-handoff.txt" in s3

    s4 = stages_text["stage-4-handoff"]
    assert "webbrowser" in s4
    assert "/settings/profile?onboarding=password#change-password" in s4
    assert "/settings/mcp?scope=project&project=<KEY>&onboarding=token" in s4
    assert "temp_password" in s4


def test_llms_setup_repo_sync_limits_and_dockerfile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify repo-root sync, unicode hygiene, size guards, and Dockerfile Stage 5 HEALTHCHECK."""
    repo_root = Path(__file__).resolve().parents[3]
    root_setup = (repo_root / "llms-setup.txt").read_text(encoding="utf-8")
    assert root_setup == get_llms_setup_txt_content()
    assert (repo_root / "llms.txt").read_text(encoding="utf-8") == get_llms_txt_content()

    for txt in [
        get_llms_setup_txt_content(),
        *(get_llms_setup_stage_content(s) for s in ALLOWED_SETUP_STAGE_SLUGS),
    ]:
        assert "\u2014" not in txt
        assert "\u2013" not in txt
        for ch in txt:
            assert not (0xD800 <= ord(ch) <= 0xDFFF)

    get_llms_setup_txt_content.cache_clear()
    get_llms_setup_stage_content.cache_clear()
    try:
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_SETUP_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_setup_txt_content()
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LLMS_SETUP_STAGE_BYTES", 10)
        with pytest.raises(RuntimeError, match="exceeds 10 bytes"):
            get_llms_setup_stage_content("stage-2-admin")
    finally:
        get_llms_setup_txt_content.cache_clear()
        get_llms_setup_stage_content.cache_clear()

    dockerfile_text = (repo_root / "Dockerfile").read_text(encoding="utf-8")
    stage5_idx = dockerfile_text.index("FROM runtime-slim AS standalone")
    stage5_text = dockerfile_text[stage5_idx:]
    assert "HEALTHCHECK" in stage5_text
    assert "/opt/kanban/.venv/bin/python" in stage5_text
    assert "/api/v1/healthz" in stage5_text


def test_llms_txt_stage_unknown_env_kek_and_keyring_descriptor_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cover unknown stage KeyError, env KEK descriptor, keyring stat guards, and key-id LRU."""
    with pytest.raises(KeyError, match="Unknown setup stage slug"):
        get_llms_setup_stage_content("stage-99-unknown")

    # Exercise _stat_keyring_descriptor fail-closed branches (missing, dir, symlink, 0644)
    assert _stat_keyring_descriptor(tmp_path / "does-not-exist.json") is None
    assert _stat_keyring_descriptor(tmp_path) is None
    real_kr = tmp_path / "kr.json"
    real_kr.write_text("{}", encoding="utf-8")
    real_kr.chmod(0o644)
    assert _stat_keyring_descriptor(real_kr) is None
    link_kr = tmp_path / "kr-link.json"
    link_kr.symlink_to(real_kr)
    assert _stat_keyring_descriptor(link_kr) is None

    # Exercise env KEK descriptor path and _SOURCE_KEY_ID_CACHE bounded eviction
    _clear_kek_env(monkeypatch)
    clear_skill_signature_cache()
    b64_kek = base64.urlsafe_b64encode(b"\x55" * 32).decode("ascii").rstrip("=")
    b64_pep = base64.urlsafe_b64encode(b"\x66" * 32).decode("ascii").rstrip("=")
    b64_ses = base64.urlsafe_b64encode(b"\x77" * 32).decode("ascii").rstrip("=")
    monkeypatch.setenv("KANBAN_MASTER_KEK", b64_kek)
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", b64_pep)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", b64_ses)
    asset = get_skill_assets()["kanban-ticket"]
    sig_env = sign_skill_asset(asset, settings=Settings(deployment_mode="production"))
    assert sig_env.key_id.startswith("ed25519-")

    monkeypatch.setattr("kanban.ops.llms_txt._MAX_KEY_ID_CACHE_ENTRIES", 1)
    km_alt = KeyMaterial(
        master_kek=b"\x88" * 32,
        auth_pepper=b"\x66" * 32,
        session_hmac_key=b"\x77" * 32,
        master_kek_kid="kek-alt",
    )
    sign_skill_asset(asset, key_material=km_alt)
    assert len(_SOURCE_KEY_ID_CACHE) == 1
