# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and contract tests for 3-track first-run onboarding and /setup parity (KAN-842)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

import pytest
import yaml

from scripts.ci import sync_dockerhub_readme

if TYPE_CHECKING:
    from collections.abc import Callable

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
ROOT_README: Final[Path] = REPO_ROOT / "README.md"
DOCKERHUB_README: Final[Path] = REPO_ROOT / "deploy" / "dockerhub" / "README.md"
STANDALONE_COMPOSE: Final[Path] = REPO_ROOT / "deploy" / "standalone" / "compose.yaml"
FORGEJO_CI: Final[Path] = REPO_ROOT / ".forgejo" / "workflows" / "ci.yml"
SYNC_SCRIPT: Final[Path] = REPO_ROOT / "scripts" / "ci" / "sync_dockerhub_readme.py"
SETUP_CLAIM_TSX: Final[Path] = (
    REPO_ROOT / "kanban" / "web" / "src" / "features" / "auth" / "SetupClaimPage.tsx"
)
SETUP_CLAIM_TEST_TSX: Final[Path] = (
    REPO_ROOT / "kanban" / "web" / "src" / "features" / "auth" / "SetupClaimPage.test.tsx"
)
AUTH_SETUP_PY: Final[Path] = REPO_ROOT / "kanban" / "api" / "v1" / "auth_setup.py"

_YAML_BLOCK_RE: Final[re.Pattern[str]] = re.compile(r"```yaml\n(.*?)```", re.DOTALL)
_MD_LINK_RE: Final[re.Pattern[str]] = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


def _assert_valid_standalone_compose(compose_data: dict[str, Any], source_label: str) -> None:
    """Assert standalone Compose dict satisfies KAN-842 runtime and healthcheck contracts."""
    services = cast("dict[str, Any]", compose_data["services"])
    svc = cast("dict[str, Any]", services["kanban"])

    assert "ghcr.io/thumbsup-hq/thumbs-up-kanban:v0.1.0@sha256:<RELEASE_DIGEST>" in str(
        svc["image"]
    ), source_label
    assert svc["container_name"] == "thumbs-up-kanban", source_label
    assert svc["restart"] == "unless-stopped", source_label
    assert svc["stop_grace_period"] == "15s", source_label
    assert "no-new-privileges:true" in svc["security_opt"], source_label
    assert svc["pids_limit"] == 256, source_label
    assert svc["mem_limit"] == "1g", source_label
    assert "127.0.0.1:8080:8080" in svc["ports"], source_label
    assert "8080:8080" not in svc["ports"], source_label

    env = cast("dict[str, Any]", svc["environment"])
    assert "http://localhost:8080" in str(env["KB_PUBLIC_ORIGIN"]), source_label
    assert "KB_BLOCK_CLEARTEXT_HTTP" in env, source_label
    assert "KB_WEBAUTHN_RP_ID" not in env, source_label

    assert "kanban_data:/var/lib/kanban/data" in svc["volumes"], source_label
    assert any(str(entry).startswith("/run/kanban:") for entry in svc["tmpfs"]), source_label

    healthcheck = cast("dict[str, Any]", svc["healthcheck"])
    hc_cmd = " ".join(str(part) for part in healthcheck["test"])
    assert "urllib.request" in hc_cmd, source_label
    assert "/api/v1/healthz" in hc_cmd, source_label
    assert "curl" not in hc_cmd.lower(), source_label

    volumes = cast("dict[str, Any]", compose_data["volumes"])
    assert "kanban_data" in volumes, source_label


def _extract_first_yaml_block(path: Path) -> str:
    """Return the first fenced YAML block from a Markdown document."""
    match = _YAML_BLOCK_RE.search(path.read_text(encoding="utf-8"))
    assert match is not None, f"Missing ```yaml block in {path}"
    return match.group(1)


@pytest.mark.parametrize(
    ("source_name", "loader"),
    [
        ("deploy/standalone/compose.yaml", lambda: STANDALONE_COMPOSE.read_text(encoding="utf-8")),
        ("README.md", lambda: _extract_first_yaml_block(ROOT_README)),
        ("deploy/dockerhub/README.md", lambda: _extract_first_yaml_block(DOCKERHUB_README)),
    ],
)
def test_standalone_compose_yamls_match_contract(
    source_name: str,
    loader: Callable[[], str],
) -> None:
    """Positive: Standalone Compose file and Option 1 README YAML blocks match KAN-842 spec."""
    parsed = cast("dict[str, Any]", yaml.safe_load(loader()))
    _assert_valid_standalone_compose(parsed, source_name)


_TEXT_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"```text\n(.*?)```", re.DOTALL)
_WIKI_MANIFEST: Final[Path] = (
    REPO_ROOT / "kanban" / "web" / "src" / "features" / "docs-center" / "wikiManifest.ts"
)
_EXPECTED_HERO_PROMPT: Final[str] = (
    "Goal: set up 👍kanban locally and hand control back to me. Read "
    "https://raw.githubusercontent.com/ThumbsUp-HQ/kanban/v0.1.0/llms-setup.txt "
    "and execute one step at a time: start Docker, read "
    "http://localhost:8080/llms.txt, tailor my project and repo skills, then open "
    "the password and MCP token tabs. Never read /run/kanban/setup_token; ask me "
    "to retrieve it in my own terminal."
)


def _assert_hero_onboarding_section(text: str, source_label: str) -> None:
    """Assert Setup: Just copy it to your agent hero, 38-word prompt, and custody receipt."""
    assert "1. Paste 1 Prompt" in text, source_label
    assert "2. Agent Boots & Tailors Board" in text, source_label
    assert "3. You Take Over in 2 Tabs" in text, source_label
    assert "What your agent automates:" in text, source_label
    assert "CVE / Advisory ID" in text, source_label
    assert "What your agent never touches:" in text, source_label
    assert "Where you take over:" in text, source_label

    match = _TEXT_FENCE_RE.search(text)
    assert match is not None, f"Missing ```text block in {source_label}"
    fence_body = match.group(1).strip("\n")
    lines = fence_body.splitlines()
    assert all(len(line) <= 77 for line in lines), f"Line > 77 chars in {source_label}: {lines}"
    joined = " ".join(line.strip() for line in lines)
    assert joined == _EXPECTED_HERO_PROMPT, source_label
    assert len(joined.split()) == 50, source_label


def test_readme_documents_three_tracks_and_query_token_setup_flow() -> None:
    """Positive: README.md documents hero, loopback binding, 3 tracks, and /setup?token= flow."""
    text = ROOT_README.read_text(encoding="utf-8")

    hero_idx = text.index("### Setup: Just copy it to your agent")
    opt1_idx = text.index("#### Option 1: Docker Compose from Docker Hub")
    opt2_idx = text.index("#### Option 2: Build and Run Directly from GitHub")
    opt3_idx = text.index("#### Option 3: Build and Run from Local Source")
    claim_idx = text.index("### First-Boot Claim Flow (Zero Default Passwords)")
    assert hero_idx < opt1_idx < opt2_idx < opt3_idx < claim_idx

    _assert_hero_onboarding_section(text[hero_idx:opt1_idx], "README.md")
    assert text.count("-p 127.0.0.1:8080:8080") >= 3
    assert "-p 8080:8080" not in text

    assert "deploy/standalone/compose.yaml" in text
    assert "docker compose -f deploy/standalone/compose.yaml up -d --wait" in text
    assert "https://github.com/ThumbsUp-HQ/kanban.git#v0.1.0" in text
    assert "thumbs-up-kanban:v0.1.0" in text
    assert "KB_GIT_COMMIT=" in text
    assert "KB_GIT_COMMIT_COUNT=" in text
    assert "KB_BUILD_TIMESTAMP=" in text
    assert "thumbs-up-kanban:local" in text

    claim_section = text[claim_idx:]
    assert "printf 'http://localhost:8080/setup?token=%s\\n'" in claim_section
    assert "$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)" in claim_section
    assert "never navigate to bare `/setup` without `?token=...`" in claim_section
    assert "127.0.0.1" in claim_section
    assert "Authenticator App (TOTP)" in claim_section
    assert "KB_TRUSTED_PROXIES" in claim_section


def test_dockerhub_readme_onboarding_order_hygiene_and_trusted_proxies_default() -> None:
    """Negative/Security: Docker Hub README passes byte cap, zero curl, Option 1, empty proxies."""
    text = DOCKERHUB_README.read_text(encoding="utf-8")
    assert 0 < len(text.encode("utf-8")) <= sync_dockerhub_readme.MAX_README_BYTES
    assert "curl" not in text.lower()

    hero_idx = text.index("### Setup: Just copy it to your agent")
    opt1_idx = text.index("## Option 1: Docker Compose from Docker Hub")
    docker_run_idx = text.index("### Option 1B: `docker run` (Digest-Pinned Release Image)")
    opt2_idx = text.index("### Option 2: Build and Run Directly from GitHub")
    opt3_idx = text.index("### Option 3: Build and Run from Local Source")
    assert hero_idx < opt1_idx < docker_run_idx < opt2_idx < opt3_idx

    _assert_hero_onboarding_section(text[hero_idx:opt1_idx], "deploy/dockerhub/README.md")
    assert text.count("-p 127.0.0.1:8080:8080") >= 3
    assert "-p 8080:8080" not in text

    manifest_text = _WIKI_MANIFEST.read_text(encoding="utf-8")
    assert "Setup: Just copy it to your agent" in manifest_text
    assert "1. Paste 1 Prompt" in manifest_text
    assert "CVE / Advisory ID" in manifest_text

    assert "printf 'http://localhost:8080/setup?token=%s\\n'" in text
    assert "$(docker exec thumbs-up-kanban cat /run/kanban/setup_token)" in text
    assert "never open bare `/setup` without `?token=...`" in text
    assert '| `KB_TRUSTED_PROXIES` | `""` (empty / disabled) |' in text

    for match in _MD_LINK_RE.finditer(text):
        assert match.group(1).strip().startswith("https://")


def test_client_server_setup_regex_parity_and_zero_unicode_dashes() -> None:
    """Negative/Security: SetupClaimPage regexes match auth_setup.py with zero Unicode dashes."""
    backend_text = AUTH_SETUP_PY.read_text(encoding="utf-8")
    frontend_text = SETUP_CLAIM_TSX.read_text(encoding="utf-8")

    assert 'pattern=r"^[a-z0-9][a-z0-9._-]{2,62}$"' in backend_text
    assert 'pattern=r"^[a-z0-9][a-z0-9-]{1,62}$"' in backend_text
    assert "USERNAME_REGEX = /^[a-z0-9][a-z0-9._-]{2,62}$/;" in frontend_text
    assert "WORKSPACE_SLUG_REGEX = /^[a-z0-9][a-z0-9-]{1,62}$/;" in frontend_text
    assert "[^a-z0-9_-]" not in frontend_text
    assert "3-64 characters" not in frontend_text

    touched_files = (
        ROOT_README,
        DOCKERHUB_README,
        STANDALONE_COMPOSE,
        FORGEJO_CI,
        SYNC_SCRIPT,
        SETUP_CLAIM_TSX,
        SETUP_CLAIM_TEST_TSX,
        Path(__file__),
    )
    for path in touched_files:
        content = path.read_text(encoding="utf-8")
        assert "\u2014" not in content, f"Em-dash found in {path}"
        assert "\u2013" not in content, f"En-dash found in {path}"


def test_ci_build_arg_parity_and_sync_short_description() -> None:
    """CI Build-Arg Parity: docker-push passes git provenance args and sync reports 24-tool MCP."""
    ci_cfg = cast("dict[str, Any]", yaml.safe_load(FORGEJO_CI.read_text(encoding="utf-8")))
    push_steps = cast("list[dict[str, Any]]", ci_cfg["jobs"]["docker-push"]["steps"])

    checkout = next(s for s in push_steps if s.get("name") == "Checkout repository")
    assert checkout["with"]["fetch-depth"] == 0

    build_push = next(
        s for s in push_steps if s.get("name") == "Build and push candidate Docker image"
    )
    build_args = str(build_push["with"]["build-args"])
    assert "KB_GIT_COMMIT=${{ github.sha }}" in build_args
    assert "KB_GIT_COMMIT_COUNT=" in build_args
    assert "KB_BUILD_TIMESTAMP=" in build_args

    desc = sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION
    assert "24-tool MCP" in desc
    assert "25-tool MCP" not in desc
    assert len(desc) <= sync_dockerhub_readme.MAX_SHORT_DESCRIPTION_CHARS
