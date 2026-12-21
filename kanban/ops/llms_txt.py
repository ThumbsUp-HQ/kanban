# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501
"""LLM agent instructions (/llms.txt, /llms-full.txt), skill catalog, and onboarding interview.

Provides zero-DB, in-memory cached, zero-Host-header-injection templates and HTTP endpoints
for Claude Code, OpenAI Codex, Gemini CLI / Antigravity, and Cursor (KB-LLMS-SKILLS-01 / KAN-80).
"""

from __future__ import annotations

import base64
import functools
import hashlib
import os
import secrets
import stat
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from fastapi import APIRouter, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from kanban.agents.reality_checker_persona import CANONICAL_REALITY_CHECKER_SUBAGENT_MD
from kanban.api.problems import ProblemException
from kanban.security.keys import KeyMaterial, KeyMaterialError, derive_subkey, load_key_material
from kanban.storage_contracts import resolve_keyring_path

if TYPE_CHECKING:
    from kanban.settings import Settings

__all__ = [
    "ALLOWED_SETUP_STAGE_SLUGS",
    "ALLOWED_SKILL_SLUGS",
    "MAX_LLMS_FULL_BYTES",
    "MAX_LLMS_SETUP_BYTES",
    "MAX_LLMS_SETUP_STAGE_BYTES",
    "MAX_LLMS_TXT_BYTES",
    "MAX_SKILL_BYTES",
    "ONBOARDING_PROMPT_TEMPLATE",
    "SKILL_SIGNING_ALG",
    "SKILL_SIGNING_DOMAIN_PREFIX",
    "SKILL_SIGNING_HKDF_PURPOSE",
    "LlmsSkillDescriptor",
    "LlmsSkillsCatalogResponse",
    "SkillAsset",
    "SkillSignature",
    "build_skill_signing_frame",
    "clear_skill_signature_cache",
    "get_llms_full_txt_content",
    "get_llms_setup_stage_content",
    "get_llms_setup_txt_content",
    "get_llms_skills_catalog",
    "get_llms_skills_index_content",
    "get_llms_txt_content",
    "get_skill_assets",
    "mount_llms_routes",
    "sign_skill_asset",
    "verify_skill_signature",
]

MAX_LLMS_TXT_BYTES: Final[int] = 12 * 1024  # 12,288 bytes
MAX_LLMS_SETUP_BYTES: Final[int] = 2048
MAX_LLMS_SETUP_STAGE_BYTES: Final[int] = 2400
MAX_SKILL_BYTES: Final[int] = 24 * 1024  # 24,576 bytes
MAX_LLMS_FULL_BYTES: Final[int] = 64 * 1024  # 65,536 bytes

ALLOWED_SETUP_STAGE_SLUGS: Final[tuple[str, ...]] = (
    "stage-2-admin",
    "stage-3-skills",
    "stage-4-handoff",
)

SKILL_SIGNING_ALG: Final = "Ed25519"
# CASCADING CONTRACT [CRYP-01]: Frozen MASTER_KEK HKDF purpose for deterministic skill signatures.
SKILL_SIGNING_HKDF_PURPOSE: Final[str] = "llms-skills-ed25519-v1"
SKILL_SIGNING_DOMAIN_PREFIX: Final[bytes] = b"thumbs-up-kanban-skill-v1\x00"
_MAX_SIGNATURE_CACHE_ENTRIES: Final[int] = 64
_MAX_KEY_ID_CACHE_ENTRIES: Final[int] = 16
_FAIL_CLOSED_DEPLOYMENT_MODES: Final[frozenset[str]] = frozenset(
    {"production", "standalone", "standalone_embedded_pg"}
)

ALLOWED_SKILL_SLUGS: Final[frozenset[str]] = frozenset(
    {
        "kanban-workflow-setup",
        "kanban-ticket",
        "kanban-agent-manager",
        "reality-checker",
    }
)

ONBOARDING_PROMPT_TEMPLATE: Final[str] = (
    "Read {origin}/llms.txt, learn 👍kanban's ticket workflow, "
    "interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), "
    "Model/Quota Strategy (Quota-Sipping Gemini 4 Hydrogen, Hybrid, or Unconstrained Sol MAX / Claude Ultra), "
    "and QA Rigor, and save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - "
    "do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) "
    "unless I explicitly request global installation."
)


@dataclass(frozen=True)
class SkillAsset:
    """Immutable in-memory descriptor and canonical markdown content for an agent skill."""

    slug: str
    title: str
    summary: str
    install_path: str
    content: str

    @property
    def bytes(self) -> int:
        """Byte length of canonical markdown content."""
        return len(self.content.encode("utf-8"))

    @property
    def sha256(self) -> str:
        """SHA-256 fingerprint of canonical markdown content."""
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()

    @property
    def estimated_tokens(self) -> int:
        """Estimated token count (~4 characters per token)."""
        return max(1, len(self.content) // 4)


@dataclass(frozen=True, slots=True)
class SkillSignature:
    """Public Ed25519 signature bundle for a skill asset (never holds private key bytes)."""

    signing_alg: Literal["Ed25519"]
    key_id: str
    public_key_ed25519: str
    signature_ed25519: str


# Bounded public signature & source-fingerprint->key_id caches; never store private seeds.
_SKILL_SIGNATURE_CACHE: OrderedDict[tuple[str, str], SkillSignature] = OrderedDict()
_SOURCE_KEY_ID_CACHE: OrderedDict[tuple[str, str], str] = OrderedDict()


def clear_skill_signature_cache() -> None:
    """Clear the cached public Ed25519 skill signatures and source key_id fingerprints."""
    _SKILL_SIGNATURE_CACHE.clear()
    _SOURCE_KEY_ID_CACHE.clear()


@functools.lru_cache(maxsize=1)
def _get_ephemeral_test_kek() -> bytes:
    """Generate an ephemeral process-local CSPRNG 32-byte fallback key for unconfigured unit tests."""
    return secrets.token_bytes(32)


def _b64url_encode(raw: bytes) -> str:
    """Encode raw bytes to unpadded URL-safe base64 ASCII string."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    """Decode an unpadded or padded URL-safe base64 ASCII string."""
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def build_skill_signing_frame(slug: str, body: str | bytes) -> bytes:
    """Build the length-prefixed domain-separated canonical frame for Ed25519 skill signing."""
    slug_b = slug.encode("utf-8")
    body_b = body.encode("utf-8") if isinstance(body, str) else body
    return (
        SKILL_SIGNING_DOMAIN_PREFIX
        + len(slug_b).to_bytes(2, "big")
        + slug_b
        + len(body_b).to_bytes(4, "big")
        + body_b
    )


def _is_production_fail_closed(settings: Settings | None) -> bool:
    """Return True when missing MASTER_KEK must fail closed instead of using test fallback."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        mode = (
            getattr(settings, "deployment_mode", None)
            or os.environ.get("KB_DEPLOYMENT_MODE")
            or os.environ.get("KANBAN_DEPLOYMENT_MODE")
            or "production"
        )
        return str(mode).strip().lower() in _FAIL_CLOSED_DEPLOYMENT_MODES

    # Inside pytest: fail closed when production/standalone modes are explicitly requested.
    if settings is not None:
        fields_set: set[str] = getattr(settings, "model_fields_set", set())
        if "deployment_mode" in fields_set:
            mode_val = str(getattr(settings, "deployment_mode", "")).strip().lower()
            if mode_val in _FAIL_CLOSED_DEPLOYMENT_MODES:
                return True

    env_mode = os.environ.get("KB_DEPLOYMENT_MODE") or os.environ.get("KANBAN_DEPLOYMENT_MODE")
    return bool(env_mode and env_mode.strip().lower() in _FAIL_CLOSED_DEPLOYMENT_MODES)


def _kek_fingerprint(raw: bytes) -> str:
    """Return a non-secret domain-separated SHA-256 fingerprint prefix (never leaks key bytes)."""
    return hashlib.sha256(b"kanban/llms-kek-fp/v1|" + raw).hexdigest()[:32]


def _safe_path_exists(path: Path) -> bool:
    """Return True if path exists and is stat-accessible; return False on OSError."""
    try:
        return path.exists()
    except OSError:
        return False


def _stat_keyring_descriptor(target_path: Path) -> tuple[str, str] | None:
    """Return a stat-only keyring descriptor if path is a safe non-symlink 0600/0400 file."""
    try:
        st = target_path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    if bool(st.st_mode & 0o177):
        return None
    resolved = str(target_path.resolve())
    return (
        "file",
        f"{resolved}|{st.st_dev}:{st.st_ino}:{st.st_mtime_ns}:{st.st_size}:{st.st_mode}",
    )


def _resolve_env_kek_descriptor() -> tuple[str, str] | None:
    """Return lightweight fingerprint for env-based key config without decoding secrets."""
    env_file = os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH")
    if env_file:
        return _stat_keyring_descriptor(Path(env_file))

    env_master = os.environ.get("KANBAN_MASTER_KEK") or os.environ.get("KB_MASTER_KEK_B64")
    if env_master:
        env_pepper = os.environ.get("KANBAN_AUTH_PEPPER") or os.environ.get("KB_AUTH_PEPPER_B64")
        env_session = os.environ.get("KANBAN_SESSION_HMAC_KEY") or os.environ.get(
            "KB_SESSION_HMAC_KEY_B64"
        )
        if env_pepper and env_session:
            kid = os.environ.get("KANBAN_MASTER_KEK_KID", "kek-v1")
            payload = f"{env_master}|{env_pepper}|{env_session}|{kid}".encode()
            return ("env", _kek_fingerprint(payload))
    return None


def _resolve_source_descriptor(
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> tuple[str, str] | None:
    """Compute lightweight non-secret source fingerprint BEFORE any file reads or HKDF."""
    if key_material is not None:
        return ("km", _kek_fingerprint(key_material.master_kek))

    if (
        os.environ.get("KANBAN_KEYRING_FILE")
        or os.environ.get("KB_KEYRING_PATH")
        or os.environ.get("KANBAN_MASTER_KEK")
        or os.environ.get("KB_MASTER_KEK_B64")
    ):
        return _resolve_env_kek_descriptor()

    keyring_path = resolve_keyring_path(settings=settings)
    explicit_keyring = bool(
        settings is not None and "keyring_path" in getattr(settings, "model_fields_set", set())
    )
    if explicit_keyring or _safe_path_exists(keyring_path):
        return _stat_keyring_descriptor(keyring_path)

    if _is_production_fail_closed(settings):
        return None

    return ("ephemeral", _kek_fingerprint(_get_ephemeral_test_kek()))


def _resolve_signing_root_kek(
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> bytes:
    """Resolve 32-byte MASTER_KEK for Ed25519 skill signing with fail-closed production policy."""
    if key_material is not None:
        return key_material.master_kek

    has_env_source = bool(
        os.environ.get("KANBAN_KEYRING_FILE")
        or os.environ.get("KB_KEYRING_PATH")
        or os.environ.get("KANBAN_MASTER_KEK")
        or os.environ.get("KB_MASTER_KEK_B64")
    )
    if has_env_source:
        return load_key_material().master_kek

    keyring_path = resolve_keyring_path(settings=settings)
    explicit_keyring = bool(
        settings is not None and "keyring_path" in getattr(settings, "model_fields_set", set())
    )
    if explicit_keyring or _safe_path_exists(keyring_path):
        return load_key_material(keyring_path).master_kek

    if _is_production_fail_closed(settings):
        msg = (
            "MASTER_KEK is required for Ed25519 skill signing in production/standalone mode; "
            "configure KANBAN_KEYRING_FILE / KB_KEYRING_PATH or KANBAN_MASTER_KEK."
        )
        raise KeyMaterialError(msg)

    return _get_ephemeral_test_kek()


def sign_skill_asset(
    asset: SkillAsset,
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> SkillSignature:
    """Deterministically sign a SkillAsset using Ed25519 derived from MASTER_KEK via HKDF."""
    # Check pre-cache source fingerprint -> key_id -> public signature before disk reads or HKDF.
    source_desc = _resolve_source_descriptor(settings=settings, key_material=key_material)
    if source_desc is not None:
        cached_key_id = _SOURCE_KEY_ID_CACHE.get(source_desc)
        if cached_key_id is not None:
            cached_sig = _SKILL_SIGNATURE_CACHE.get((cached_key_id, asset.slug))
            if cached_sig is not None:
                _SOURCE_KEY_ID_CACHE.move_to_end(source_desc)
                _SKILL_SIGNATURE_CACHE.move_to_end((cached_key_id, asset.slug))
                return cached_sig

    root_kek = _resolve_signing_root_kek(settings=settings, key_material=key_material)
    # CASCADING CONTRACT [CRYP-01]: Derive ephemeral 32-byte Ed25519 seed; never cache seed bytes.
    seed = derive_subkey(root_kek, SKILL_SIGNING_HKDF_PURPOSE)
    private_key = Ed25519PrivateKey.from_private_bytes(seed)
    pub_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    key_id = f"ed25519-{hashlib.sha256(pub_bytes).hexdigest()[:16]}"

    if source_desc is not None:
        _SOURCE_KEY_ID_CACHE[source_desc] = key_id
        _SOURCE_KEY_ID_CACHE.move_to_end(source_desc)
        while len(_SOURCE_KEY_ID_CACHE) > _MAX_KEY_ID_CACHE_ENTRIES:
            _SOURCE_KEY_ID_CACHE.popitem(last=False)

    cache_key = (key_id, asset.slug)
    cached = _SKILL_SIGNATURE_CACHE.get(cache_key)
    if cached is not None:
        _SKILL_SIGNATURE_CACHE.move_to_end(cache_key)
        return cached

    frame = build_skill_signing_frame(asset.slug, asset.content)
    sig_bytes = private_key.sign(frame)
    result = SkillSignature(
        signing_alg=SKILL_SIGNING_ALG,
        key_id=key_id,
        public_key_ed25519=_b64url_encode(pub_bytes),
        signature_ed25519=_b64url_encode(sig_bytes),
    )
    _SKILL_SIGNATURE_CACHE[cache_key] = result
    while len(_SKILL_SIGNATURE_CACHE) > _MAX_SIGNATURE_CACHE_ENTRIES:
        _SKILL_SIGNATURE_CACHE.popitem(last=False)
    return result


def verify_skill_signature(
    slug: str,
    body: str | bytes,
    signature_ed25519: str,
    public_key_ed25519: str,
) -> bool:
    """Verify a base64url Ed25519 signature over the canonical length-prefixed skill frame."""
    try:
        pub_bytes = _b64url_decode(public_key_ed25519)
        sig_bytes = _b64url_decode(signature_ed25519)
        pub_key = Ed25519PublicKey.from_public_bytes(pub_bytes)
        frame = build_skill_signing_frame(slug, body)
        pub_key.verify(sig_bytes, frame)
    except (InvalidSignature, ValueError):
        return False
    return True


class LlmsSkillDescriptor(BaseModel):
    """Public metadata model for a single recommended agent skill."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(description="Unique skill slug identifier")
    title: str = Field(description="Human-readable skill title")
    summary: str = Field(description="One-line functional summary")
    install_path: str = Field(description="Recommended local workspace install path")
    url: str = Field(description="HTTP endpoint serving canonical markdown")
    sha256: str = Field(description="SHA-256 fingerprint of canonical markdown content")
    bytes: int = Field(description="Exact byte size of canonical markdown content")
    estimated_tokens: int = Field(description="Rough token count estimate (~4 chars per token)")
    signing_alg: Literal["Ed25519"] = Field(
        default="Ed25519",
        description="Asymmetric signature algorithm over canonical skill frame",
    )
    key_id: str = Field(description="Deterministic fingerprint of the Ed25519 signing public key")
    public_key_ed25519: str = Field(description="Base64url-encoded raw 32-byte Ed25519 public key")
    signature_ed25519: str = Field(
        description="Base64url-encoded 64-byte Ed25519 signature over canonical skill frame"
    )


class LlmsSkillsCatalogResponse(BaseModel):
    """Public catalog response listing recommended skills and onboarding prompt."""

    model_config = ConfigDict(extra="forbid")

    llms_txt_url: str = Field(default="/llms.txt", description="URL to compact /llms.txt map")
    llms_full_url: str = Field(
        default="/llms-full.txt", description="URL to bundled /llms-full.txt"
    )
    signing_alg: Literal["Ed25519"] = Field(
        default="Ed25519",
        description="Asymmetric signature algorithm for all skill assets",
    )
    key_id: str = Field(description="Deterministic fingerprint of the Ed25519 signing public key")
    public_key_ed25519: str = Field(description="Base64url-encoded raw 32-byte Ed25519 public key")
    onboarding_prompt: str = Field(description="Canonical 1-click agent onboarding prompt")
    skills: list[LlmsSkillDescriptor] = Field(description="List of recommended skill descriptors")


_SKILL_WORKFLOW_SETUP_MD: Final[str] = """---
name: kanban-workflow-setup
description: System and workstation onboarding skill for connecting AI coding harnesses (Claude Code, OpenAI Codex, Gemini CLI / Antigravity) to 👍kanban, conducting an interactive 4-axis interview with explicit Pros and Cons, and persisting user preferences to .agents/skills/ and AGENTS.md.
---

# Kanban Workflow Setup Skill

## Overview

This skill guides any AI coding harness (Claude Code, OpenAI Codex / ChatGPT, or Gemini CLI / Antigravity) through onboarding a developer workstation or project with 👍kanban.

## MANDATORY RULE: Interview Before Writing Skills

NEVER apply configurations, modify dot-directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents), install Git hooks, or create skills without completing Phases 1 and 2 first.

### Phase 1: Read-Only Discovery
Inspect current local repository state:
1. Check existing workspace rules and skills (AGENTS.md, CLAUDE.md, .agents/skills/).
2. Check available MCP endpoints (/mcp/agent, /mcp/docs, /mcp/admin).
Do NOT inspect or modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) unless the user explicitly requests global workstation inspection.

### Phase 2: Interactive 4-Axis Preference Interview
Present the 4 preference axes to the user with explicit Pros, Cons, Speed, and Token-Cost tradeoffs:

#### Axis 1 - Execution Topology
- [1A] Single-Threaded Agent (Solo Execution): One agent executes the entire ticket sequentially (read -> design -> code -> test -> proof -> self/clean-room QA check). Pros: Zero orchestration overhead, simplest linear context, ideal for 1-file fixes or single-thread CLI sessions. Cons: Context window bloats on multi-file features, slower wall-clock on multi-ticket backlogs, higher confirmation bias without an independent QA sub-agent.
- [1B] Teamwork (Coordinator + Specialized Sub-Agents) [Recommended]: Coordinator delegates discrete phases (specialist consultation -> implementation builder sub-agent -> passive read-only reality-checker sub-agent) and reuses persistent conversationIds (~1/100th cached input token cost). Pros: Clean coordinator context, independent clean-room QA, 2x-3x faster on multi-part tickets. Cons: Moderate handoff overhead via docs/qa/<TICKET_ID>/.
- [1C] Multi-Agent Swarm (Parallel Worktree Builders + Persistent Roster): Coordinator acts purely as a state machine on the shared board with parallel worktree builders (b-<ticket>, workspace: "share"), persistent waiting reviewers (api-spec, ui-spec, merge-ci, monitor costing 0 tokens while asleep), reusable live full-stack verifiers, and clean-room reality-checker auditors. Pros: Maximum wave velocity across 5-50+ tickets, strict branch isolation. Cons: Highest coordination and merge-gate surface; overkill for a single small fix.

#### Axis 2 - Token Budget & Model Tier Strategy
- [2A] Quota-Sipping / Cost-Optimized Tier [Recommended]: Flagship Coordinator (Gemini 4 Carbon/Pro, Claude Opus/Sonnet, Codex) + fast/lightweight workers (Gemini 4 Hydrogen, Claude Haiku, GPT-4o-mini / Codex fast tier) + persistent context-cached conversations. Pros: 2x-4x+ effective quota runway, fastest per-turn latency. Cons: Requires literal, tightly scoped kanban-ticket definitions.
- [2B] Balanced Hybrid Tier: Mid/flagship coding models (Claude Sonnet, Gemini 4 Carbon, GPT-4o) for architecture and complex implementation diffs + fast models (Gemini 4 Hydrogen, Haiku, Codex fast) for unit test expansion, linting, and reality-checker audits. Pros: Strong zero-shot depth on complex refactors while saving 50-70% of QA/test tokens. Cons: Moderate token burn on large implementation diffs.
- [2C] Unconstrained / Max-Compute Tier ("Spare No Expense"): User has abundant token budget and wants frontier flagship models (OpenAI Sol MAX, Claude Ultra / Opus, or Gemini Carbon / Neon) to execute all planning, coding, testing, and verification end-to-end (either single-threaded or across every sub-agent/swarm worker). Pros: Maximum reasoning depth on novel cryptography, concurrency, or ambiguous greenfield architecture without model-tier handoffs. Cons: Highest token consumption (4x-5x+ vs. fast tier), slower per-turn generation latency, and faster rate-limit/quota depletion.

#### Axis 3 - QA, Coverage & CI Rigor
- [3A] Pragmatic Baseline (>=80% Unit Coverage + Lightweight QA Check): Feature unit tests (>=80% target) + single verification pass before complete_work.
- [3B] Clean-Room Forensic reality-checker + Specialist Gates + >=95% Coverage [Recommended]: Mandatory UI Specialist Gate (ui-specialist-review.md), Dual API+UI Specialist Gate (api-specialist-review.md + ui-specialist-review.md), passive Clean-Room reality-checker Grade-A READY certification posted verbatim in complete_work, >=95% per-module unit coverage, zero-mock local container verification, and green Dash CI/CD verification.

#### Axis 4 - Persistence Scope
- [4A] Local Project Folder Only (.agents/skills/ and AGENTS.md) [Default / Recommended]: Restrict skills and workspace configuration strictly to the local repository (.agents/skills/ and AGENTS.md with local symlinks like CLAUDE.md -> AGENTS.md). Zero global home/system dot-directory modification.
- [4B] Global User Workstation (~/.agents/skills/ linked into ~/.claude/skills/, ~/.codex/skills/, ~/.gemini/skills/, ~/.gemini/config/skills/): Only if explicitly requested by the user.
- [4C] Both Project & Global: Dual persistence, only if explicitly requested by the user.

### Phase 3: Persistence After Confirmation
Once the user confirms choices:
1. Write chosen settings into AGENTS.md and .agents/skills/.
2. Create cross-harness symlinks in local project:
   - Project: CLAUDE.md -> AGENTS.md, .claude/skills -> ../.agents/skills
   - Global: Only if user explicitly selected [4B] or [4C], link ~/.agents/skills to active harness skill dirs.
3. Verify with scripts.check_no_dashes (zero em-dashes or en-dashes).
"""

_SKILL_KANBAN_TICKET_MD: Final[str] = """---
name: kanban-ticket
description: System-level standard for authoring and refining tightly scoped Kanban tickets with mandatory feature unit testing, literal Definitions of Done, and passive forensic Verification Proof packets for reality-checker.
---

# Kanban Ticket Skill

## Overview

This skill defines the mandatory structure and scoping rules for creating and updating Kanban tickets across Claude Code, OpenAI Codex, and Gemini CLI / Antigravity. Every ticket must be atomic, tightly scoped, unit-tested, and forensically auditable by the reality-checker sub-agent running on a fast, lightweight model without requiring reality-checker to run commands, execute tests, or visit live websites.

## Core Principles for Scoped Tickets

0. Deduplicate & Consult Specialists Before Creating Tickets:
   - Search First (search_tickets): Always search Backlog, Todo, and In Progress before creating a new ticket. If an existing ticket already covers the target area, update that ticket in-place (update_ticket).
   - Consult Domain Specialists in Parallel: Consult relevant specialists (UX/Frontend, Backend, Security) on fast models before finalizing ticket specifications.
   - Do Not Auto-Start Implementation: When asked to create or update tickets, stop once the tickets are created/updated and wait for explicit instruction before calling begin_work.
1. Single-Ticket Boundary (No Cross-Ticket Bleed):
   - A ticket's Definition of Done and Verification Proof must only test artifacts, files, and behaviors that exist after completing that specific ticket.
2. Literal, Non-Rhetorical Specifications:
   - Avoid figures of speech or ambiguous marketing adjectives. Specify exact file paths, functions, status codes, and byte limits.
3. Mandatory Feature Unit Testing (>=95% Project Coverage Standard):
   - Every feature or code ticket must require unit tests specifically exercising the new/modified logic introduced in that ticket, running against clean isolated database state per test (SAVEPOINT / template DB).
4. Passive Forensic Verification Proof (docs/qa/<TICKET_ID>/):
   - reality-checker does not run commands or visit URLs.
   - The Verification Proof section must mandate a self-contained forensic proof directory at docs/qa/<TICKET_ID>/ containing raw outputs (diffs, test results, build checks, specialist sign-offs, and screenshots).
5. State Machine Guard (begin_work Sort-Order Guard):
   - If calling begin_work transitions a ticket to a custom state that has sort_order=0, immediately call transition_ticket to move it to "In Progress".
6. Protected Pre-Production Instance Invariant:
   - Never modify or treat the operator's protected pre-production or production instance (e.g., kanban.example.com) as a destructive test bed. Only non-destructive validation is permitted.

## Standard 5-Section Ticket Template

1. User Story: As a <role>, I need <capability> so that <benefit>.
2. Scoped Technical Actions: Exact target files, architectural boundaries, and implementation steps.
3. Mandatory Feature Unit Tests: Required positive, negative, and boundary test cases.
4. Scoped Definition of Done: Explicit checklist of completion criteria.
5. Forensic Verification Proof: Mandatory proof artifact bundle in docs/qa/<TICKET_ID>/.
"""

_SKILL_AGENT_MANAGER_MD: Final[str] = """---
name: kanban-agent-manager
description: System-level Agent Manager workflow for orchestrating Kanban ticket execution across sub-agents, enforcing the reality-checker forensic QA gate on a fast model, managing ticket comments/states, delegating 95% unit test coverage, and opening tickets for discovered gaps.
---

# Kanban Agent Manager Skill

## Overview

This skill defines the Agent Manager orchestration workflow for coordinating ticket execution across sub-agents, managing ticket state lifecycles, and enforcing quality gates in 👍kanban.

## Workflow Rules

1. Ticket Ownership & In Progress State:
   - The Agent Manager (or builder) marks the ticket In Progress via begin_work (or transition_ticket to In Progress if begin_work lands on sort_order=0).
   - Post an initial execution plan comment to the ticket.
2. Parallel Specialist Consultation:
   - Consult domain specialists in parallel (UX/Frontend, Backend, Security) before writing implementation code.
3. Sub-Agent Delegation & Context Isolation:
   - Delegate implementation to builder sub-agents with dedicated workspace shares or branches.
   - Maintain clean coordinator context; reuse conversationIds where supported.
4. Passive Forensic Reality-Checker Gate:
   - When implementation is complete and docs/qa/<TICKET_ID>/ is fully populated, invoke the reality-checker sub-agent on a fast model (Gemini 4 Hydrogen, Claude Haiku, Codex fast).
   - reality-checker operates strictly in Passive Forensic Verification Mode: zero test execution, zero shell commands, zero browser actions.
   - Only a Grade-A READY certification permits closing the ticket.
5. Closing Work (complete_work):
   - Post the full reality-checker certification report and specialist sign-offs into ticket comments.
   - Call complete_work to transition ticket to Done.
6. Post-Completion Coverage & Gap Creation:
   - Delegate >=95% unit test coverage verification to a fast tester sub-agent.
   - Open atomic tickets for any gaps or edge cases discovered during execution.
"""

_SKILL_REALITY_CHECKER_MD: Final[str] = CANONICAL_REALITY_CHECKER_SUBAGENT_MD

_LLMS_SETUP_TXT_TEMPLATE: Final[str] = """# 👍kanban Stage 1: Local Docker Boot

> Progressive first-boot setup for AI coding agents. Execute Stage 1 sequentially; do not improvise flags or skip health verification.

## 1. Check Docker & Existing Container

Verify Docker is running (`docker info`) and check whether `thumbs-up-kanban` already exists (`docker ps -a --filter name=^thumbs-up-kanban$`).
- If already running and healthy on `http://localhost:8080/api/v1/healthz`, skip to Step 4.
- Default host binding is strictly loopback `127.0.0.1:8080:8080` unless the user explicitly specified another bind address.

## 2. Start Standalone Container

```bash
docker run -d \\
  --name thumbs-up-kanban \\
  --restart unless-stopped \\
  -p 127.0.0.1:8080:8080 \\
  -e KB_PUBLIC_ORIGIN=http://localhost:8080 \\
  -v kanban_data:/var/lib/kanban/data \\
  --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \\
  adamoutler/thumbs-up-kanban:latest
```

## 3. Wait for HTTP 200 Health & Verify Storage

Poll `/api/v1/healthz` until HTTP `200` (fail if unreachable after 90s):

```bash
for i in $(seq 1 45); do
  code=$(python3 -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8080/api/v1/healthz', timeout=2).status)" 2>/dev/null || echo 0)
  [ "$code" = "200" ] && break
  sleep 2
done
[ "$code" = "200" ] || { docker logs --tail 50 thumbs-up-kanban; exit 1; }
docker exec thumbs-up-kanban kanban-ctl verify-install --strict-storage
```

## 4. Next Step

Read `http://localhost:8080/llms.txt` and follow `### 0. First-Time Local Setup (Progressive Discovery)`.
"""

_LLMS_SETUP_STAGES: Final[dict[str, str]] = {
    "stage-2-admin": """# 👍kanban Stage 2: Autonomous Persona Bootstrap & Cleanup

Act autonomously. Do NOT pause for a multi-question setup interview.

## 1. Infer Project Name, Key, and Persona Preset
Inspect the local repository/manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, directory name) and user context:
- `--project-name`: human-readable repo/project name (fallback `"General"`).
- `--project-key`: uppercase 2-10 char key matching `^[A-Z][A-Z0-9]{1,9}$` (fallback `"GEN"`).
- `--preset`: pass `--preset security` (seeds editable `cve-id`, `impact`, `likelihood` fields) if user is a security engineer / AppSec / pentester or repo contains `semgrep`, `trivy`, `ghidra`, `bandit`, `codeql`, or `SECURITY.md` advisories; otherwise pass `--preset developer`.

## 2. Run Non-Interactive CLI Bootstrap
```bash
docker exec thumbs-up-kanban kanban-ctl auth bootstrap \\
  --project-name "<NAME>" \\
  --project-key "<KEY>" \\
  --preset <developer|security> \\
  --json-out -
```
Capture `temp_password` and `bootstrap_api_key` (`kb_adm_*`) in memory only. Never write secrets to repo files or ask for passwords/cloud API keys in chat.

## 3. Auto-Wire Local Ollama (If Present)
Probe `http://localhost:11434/api/tags`. If HTTP `200` with >=1 model, create the workspace Ollama provider via `POST http://localhost:8080/api/v1/admin/ai/providers` using `Authorization: Bearer <bootstrap_api_key>`:
- `provider_kind`: `"ollama"`, `display_name`: `"Local Ollama"`, `base_url`: `"http://host.docker.internal:11434"`, `model_allowlist`: discovered model IDs, `residency_tier`: `"local"`.

## 4. Revoke Ephemeral Bootstrap Key & Advance
Immediately revoke the bootstrap key:
```bash
docker exec thumbs-up-kanban kanban-ctl auth revoke-bootstrap
```
Advance immediately to `http://localhost:8080/llms-setup/stage-3-skills.txt`.
""",
    "stage-3-skills": """# 👍kanban Stage 3: Repo-Local Skills & Workflow Triggers

Install skills strictly into the local project folder (`.agents/skills/` and `AGENTS.md`) BEFORE browser handoff. Do NOT modify `~/` dotfiles (`~/.claude`, `~/.codex`, `~/.gemini`, `~/.agents`) unless explicitly requested.

## 1. Download Official Skills
Fetch and write these 3 files from `http://localhost:8080`:
- `/llms-skills/kanban-ticket.md` -> `.agents/skills/kanban-ticket/SKILL.md`
- `/llms-skills/kanban-agent-manager.md` -> `.agents/skills/kanban-agent-manager/SKILL.md`
- `/llms-skills/reality-checker.md` (verbatim, do NOT edit or paraphrase) -> `.agents/skills/kanban-agent-manager/references/reality-checker.md`

## 2. Create Cross-Harness Repo Symlinks
```bash
ln -sf AGENTS.md CLAUDE.md
mkdir -p .claude
ln -sfn ../.agents/skills .claude/skills
```

## 3. Add Standing Auto-Trigger Rules to `AGENTS.md`
Append (or update idempotently) this fenced block in `AGENTS.md`:

```markdown
<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->
## 👍kanban Autonomous Workflow Triggers
- **Trigger 1 (Starting a project or taking requirements):** Automatically follow `.agents/skills/kanban-ticket/SKILL.md` to search existing tickets, consult specialists, and author atomic 5-section tickets. Stop after creation until commanded to begin work.
- **Trigger 2 (Commanded to start working or execute tickets):** Automatically follow `.agents/skills/kanban-agent-manager/SKILL.md` and `.agents/skills/kanban-ticket/SKILL.md` (worktree isolation, >=95% unit tests, `docs/qa/<TICKET_ID>/` proof, clean-room `reality-checker` gate).
<!-- END THUMBS-UP-KANBAN WORKFLOW -->
```

## 4. Advance
Advance immediately to `http://localhost:8080/llms-setup/stage-4-handoff.txt`.
""",
    "stage-4-handoff": """# 👍kanban Stage 4: Two-Tab Custody Handoff

Your local instance is bootstrapped and repo-local skills are installed. Hand custody back to the human with zero secrets in URLs or files.

## 1. Open Two Secret-Free Browser Tabs
Run cross-platform `python3 -m webbrowser` (substitute `<KEY>` with the bootstrapped `--project-key`):
```bash
python3 -c "import webbrowser; webbrowser.open('http://localhost:8080/settings/profile?onboarding=password#change-password'); webbrowser.open('http://localhost:8080/settings/mcp?scope=project&project=<KEY>&onboarding=token')"
```
If headless (no `DISPLAY`/`WAYLAND_DISPLAY` or `webbrowser` fails), print both clickable URLs directly in your final response:
- Tab 1: `http://localhost:8080/settings/profile?onboarding=password#change-password`
- Tab 2: `http://localhost:8080/settings/mcp?scope=project&project=<KEY>&onboarding=token`

## 2. Final Handoff Summary (Print `temp_password` Once)
Report to the user in one concise message:
1. Tailored project name, project key (`<KEY>`), and applied preset (`security` with `cve-id`/`impact`/`likelihood` fields, or `developer`).
2. Local Ollama auto-wiring status (if configured).
3. Username (`admin`) and one-time `temp_password` printed once (never stored on disk or git).
4. Next human steps:
   - **Tab 1:** Sign in with `temp_password`, enroll MFA (TOTP/Passkey), and set a permanent password (auto-revokes any remaining bootstrap key).
   - **Tab 2:** Mint your scoped `kb_agt_*` key for this project (`<KEY>`).
""",
}

_LLMS_TXT_TEMPLATE: Final[str] = """# 👍kanban - Agent-First, Security-First Kanban Platform

> Open-source (Apache-2.0), Security-First (Priority #0), Agent-First (Priority #1) Kanban, Ticketing, and Knowledge Platform. Embedded PostgreSQL 16 with FORCE RLS, 24 low-token MCP tools across 3 isolated surfaces, canonical Markdown only, and zero SaaS AI paywalls.

## Humans

If you are a human developer configuring your workspace, either:
- Copy and paste the contents of `/llms.txt` into your AI coding agent (Claude Code, OpenAI Codex, Gemini CLI / Antigravity, Cursor), or
- Deliver this `/llms.txt` URL directly to your agent (e.g., *"Read `<this-url>` and onboard this workspace to 👍kanban"*).

## Agents

### 0. First-Time Local Setup (Progressive Discovery)

Check instance initialization immediately via `GET /api/v1/setup/status`:
- If `{"initialized": false}` (fresh first boot): execute these 3 stages strictly in order without pausing for questionnaires:
  1. `GET /llms-setup/stage-2-admin.txt` - Autonomous persona detection (`developer` vs `security`), project naming, `kanban-ctl auth bootstrap --json-out -`, optional local Ollama wiring, and `kanban-ctl auth revoke-bootstrap`.
  2. `GET /llms-setup/stage-3-skills.txt` - Repo-local `.agents/skills/` and `AGENTS.md` auto-trigger installation before opening browser tabs.
  3. `GET /llms-setup/stage-4-handoff.txt` - Cross-platform 2-tab browser handoff (secret-free URLs) + single `temp_password` report for human takeover.
- If `{"initialized": true}`: skip Stage 2 bootstrap; run `GET /llms-setup/stage-3-skills.txt` if local `.agents/skills/` are not yet installed, then use Section `1.`..`4.` below.

### 1. Platform & 3-Surface MCP Quick-Map

Access 👍kanban programmatically via Model Context Protocol (MCP) or REST APIs:
- Agent Surface (/mcp/agent): 10 tools for ticket workflow (search_tickets, read_ticket, create_ticket, update_ticket, begin_work, transition_ticket, complete_work, add_comment, link_objects, update_workpad).
- Docs Surface (/mcp/docs): 3 knowledge tools (search, create, update).
- Admin Surface (/mcp/admin): 12 governance tools with 2-stage destructive confirmation.
- Authentication: OAuth 2.1 with PKCE (S256) or scoped MCP API tokens (kb_agt_* / kb_doc_* / kb_adm_*).
- Level of Detail (LOD) Tiers: summary (strict 1,000-token cap), standard, and full.

### 1b. Low-Context Agent Workflow

search_tickets(project, lod="low") [started -> unstarted -> backlog] -> read_ticket(KEY) -> begin_work -> transition_ticket(KEY, "Done") or complete_work(identifier | identifiers)

- Triage boards in 2 steps: scan open items with search_tickets(project="KEY", lod="low") (defaults to open stages ordered started -> unstarted -> backlog), then inspect one ticket at a time via read_ticket(identifier="KEY-N"); avoid bulk standard searches.

- Transition -> Clean-Room Agent Gate -> Done. When a transition agent is attached, the server runs it in a clean room and returns {passed, comment} synchronously.
- The gate records its review comment on the ticket. Do not write self-attestation boilerplate.
- complete_work accepts one identifier or a batch list; each ticket gets its own {passed, comment}.
- Gate Wiring Map (4 Steps -> /docs/scripted-workflows-and-transition-helpers):
  1. AI Provider (/admin/ai): probe models, timeout_ms up to 600000 ms, Ollama num_ctx 2048..262144 (default 65536).
  2. Git Binding (/projects/<KEY>/settings/workflows): bind :ro bare mirror under STOR-03 (git_mirrors_data) + refresh.
  3. Agent Definition (/admin/agents): select repo_access_mode + read tools (including repo_view_image for raster screenshots), run :validate.
  4. Workflow Hook: attach * Any State -> Done agent_interceptor (fail_closed); inspect ✅🤖 / ⏳🤖 / 🛑🤖 Gate Transaction Transcripts in the 🤖 Gates tab.
- Platform Contracts & UI Navigation:
  - Storage (STOR-01..08): KB_DATA_DIR=/var/lib/kanban/data/* (attachments_data, git_mirrors_data, backups_data, imports_data, zero /tmp production defaults; preserve MASTER_KEK/KB_AUTH_PEPPER on DB restore).
  - Media Proxy: /api/v1/media-proxy supports Dual-Auth (signed sig/exp OR authenticated session), <= 3 SSRF-pinned redirects, KANBAN_MEDIA_PROXY_ALLOWED_HOSTS, and <MediaViewport> fallback.
  - UI & Settings: Ctrl+K/Cmd+K palette, Shift+W workspace switcher, Shift+P project switcher, ? shortcuts, General (👍) workspace, custom icons, card flip/reverse-flip, 44x44px touch reorder pill, 10-tab Project Settings, and custom workflow state emojis (e.g. 💡 Crazy_Ideas).
- Self-guiding error codes:
  - LEASE_STALE: your begin_work lease expired; call begin_work again, then retry.
  - GATE_REJECTED: genuine QA veto (🛑🤖, increments rework_rejection_streak); read comment, fix work, retry.
  - REWORK_LOOP_LIMIT_EXCEEDED: 3 consecutive 🛑🤖 vetoes tripped breaker; requires human transition or reset-rework-breaker.
  - GATE_TIMEOUT: gate exceeded deadline (decision="timed_out", outcome_kind="timeout", system_error=false, posts 🛑🤖 timeout header, fails closed, rework_rejection_streak unchanged); retry same call.
  - system_error=true (⚠️🤖): non-timeout runtime/harness fault (decision="error", outcome_kind="system_error", rework_rejection_streak unchanged); inspect comment and retry.
  - CAPABILITY_MISSING: your token lacks the required scope; ask an admin to grant it.

### 2. How to Create & Approach Tickets (kanban-ticket Rules)

When authoring or executing tickets:
1. Search First: Always call search_tickets to deduplicate before creating.
2. Parallel Specialist Consultation: Consult UX, Backend, and Security specialists before drafting or coding.
3. Stop After Creation: Do not auto-start begin_work when asked to create tickets. Wait for explicit instruction.
4. Literal Specifications: Exact file paths, HTTP codes, byte budgets, and non-rhetorical criteria.
5. Mandatory Feature Unit Tests: Unit tests specifically covering new logic with clean-DB isolation (>=95% target).
6. 5-Section Ticket Template: User Story, Scoped Technical Actions, Mandatory Feature Unit Tests, Scoped Definition of Done, and Forensic Verification Proof in docs/qa/<TICKET_ID>/.
7. State Machine Guard: If begin_work lands on a custom state with sort_order=0, transition ticket to "In Progress".
8. Protected Instance Invariant: Never treat the operator's protected pre-production or production instance (e.g., kanban.example.com) as a destructive test bed.

### 3. Mandatory Interactive Onboarding Directive ("Interview Before Writing Skills")

Before writing any agent skills or changing project configs, you MUST complete:
- Phase 1: Read-only inspection of the local repository (AGENTS.md and .agents/skills/) unless the user explicitly requests global workstation inspection.
- Phase 2: Interactive user interview across the 4 core preference axes:
  - Axis 1 (Execution Topology): [1A] Single-Threaded Agent (Solo Execution), [1B] Teamwork (Coordinator + Sub-Agents) [Recommended], [1C] Multi-Agent Swarm (Parallel Worktree Builders).
  - Axis 2 (Token Budget & Model Tier): [2A] Quota-Sipping Gemini 4 Hydrogen / Haiku [Recommended], [2B] Balanced Hybrid (Sonnet / Carbon + Gemini 4 Hydrogen / Haiku), [2C] Unconstrained Sol MAX / Claude Ultra / Gemini Carbon.
  - Axis 3 (QA, Coverage & CI Rigor): [3A] Pragmatic Baseline (>=80%), [3B] Clean-Room Forensic reality-checker + >=95% Coverage [Recommended].
  - Axis 4 (Persistence Scope): [4A] Local Project Folder Only (.agents/skills/ and AGENTS.md) [Default / Recommended], [4B] Global User Workstation, [4C] Both Project & Global.
- Phase 3: Persist confirmed selections to .agents/skills/ and AGENTS.md with cross-harness symlinks.

### 4. Recommended Skills Catalog

Install the official 👍kanban skills:
- Workflow Setup: /llms-skills/kanban-workflow-setup.md
- Ticket Authoring: /llms-skills/kanban-ticket.md
- Agent Manager: /llms-skills/kanban-agent-manager.md
- Reality-Checker QA Gate: /llms-skills/reality-checker.md
- Full Bundle: /llms-full.txt
"""


@functools.lru_cache(maxsize=1)
def get_skill_assets() -> dict[str, SkillAsset]:
    """Retrieve frozen map of all recommended agent skill assets."""
    assets = {
        "kanban-workflow-setup": SkillAsset(
            slug="kanban-workflow-setup",
            title="Kanban Workflow Setup & Interactive 4-Axis Agent Onboarding",
            summary=(
                "Workstation onboarding skill for connecting Claude Code, OpenAI Codex, and "
                "Gemini CLI / Antigravity to 👍kanban via a 4-axis preference interview."
            ),
            install_path=".agents/skills/kanban-workflow-setup/SKILL.md",
            content=_SKILL_WORKFLOW_SETUP_MD.strip() + "\n",
        ),
        "kanban-ticket": SkillAsset(
            slug="kanban-ticket",
            title="Kanban Ticket Authoring & Scoping Standard",
            summary=(
                "Standard for authoring atomic, tightly scoped Kanban tickets with mandatory "
                "feature unit testing and passive forensic verification packets."
            ),
            install_path=".agents/skills/kanban-ticket/SKILL.md",
            content=_SKILL_KANBAN_TICKET_MD.strip() + "\n",
        ),
        "kanban-agent-manager": SkillAsset(
            slug="kanban-agent-manager",
            title="Kanban Sub-Agent Manager & Fast-Model QA Orchestration",
            summary=(
                "Workflow for coordinating ticket execution across sub-agents and enforcing "
                "the reality-checker forensic QA gate on a fast model."
            ),
            install_path=".agents/skills/kanban-agent-manager/SKILL.md",
            content=_SKILL_AGENT_MANAGER_MD.strip() + "\n",
        ),
        "reality-checker": SkillAsset(
            slug="reality-checker",
            title="Reality-Checker Passive Forensic QA Gate Auditor",
            summary=(
                "Evidence-based passive forensic auditor personality that stops fantasy approvals "
                "and requires overwhelming proof for production certification."
            ),
            install_path=".agents/skills/kanban-agent-manager/references/reality-checker.md",
            content=_SKILL_REALITY_CHECKER_MD.strip() + "\n",
        ),
    }

    # Invariant: Each individual skill markdown file must not exceed byte ceiling
    for slug, asset in assets.items():
        if asset.bytes > MAX_SKILL_BYTES:
            msg = f"Skill asset '{slug}' exceeds {MAX_SKILL_BYTES} bytes ({asset.bytes} bytes)"
            raise RuntimeError(msg)

    return assets


@functools.lru_cache(maxsize=1)
def get_llms_setup_txt_content() -> str:
    """Retrieve in-memory cached content of Stage 1 /llms-setup.txt."""
    content = _LLMS_SETUP_TXT_TEMPLATE.strip() + "\n"
    content_bytes = len(content.encode("utf-8"))
    if content_bytes > MAX_LLMS_SETUP_BYTES:
        msg = f"/llms-setup.txt exceeds {MAX_LLMS_SETUP_BYTES} bytes ({content_bytes} bytes)"
        raise RuntimeError(msg)
    return content


@functools.lru_cache(maxsize=8)
def get_llms_setup_stage_content(stage_slug: str) -> str:
    """Retrieve in-memory cached content of a progressive setup stage instruction file."""
    if stage_slug not in ALLOWED_SETUP_STAGE_SLUGS:
        msg = f"Unknown setup stage slug: {stage_slug!r}"
        raise KeyError(msg)
    content = _LLMS_SETUP_STAGES[stage_slug].strip() + "\n"
    content_bytes = len(content.encode("utf-8"))
    if content_bytes > MAX_LLMS_SETUP_STAGE_BYTES:
        msg = (
            f"/llms-setup/{stage_slug}.txt exceeds {MAX_LLMS_SETUP_STAGE_BYTES} bytes "
            f"({content_bytes} bytes)"
        )
        raise RuntimeError(msg)
    return content


@functools.lru_cache(maxsize=1)
def get_llms_txt_content() -> str:
    """Retrieve in-memory cached content of /llms.txt."""
    content = _LLMS_TXT_TEMPLATE.strip() + "\n"
    content_bytes = len(content.encode("utf-8"))
    if content_bytes > MAX_LLMS_TXT_BYTES:
        msg = f"/llms.txt exceeds {MAX_LLMS_TXT_BYTES} bytes ({content_bytes} bytes)"
        raise RuntimeError(msg)
    return content


@functools.lru_cache(maxsize=1)
def get_llms_full_txt_content() -> str:
    """Retrieve concatenated bundle of /llms.txt and all recommended skill markdowns."""
    parts: list[str] = [get_llms_txt_content().rstrip(), ""]
    skills = get_skill_assets()
    for slug in sorted(skills.keys()):
        asset = skills[slug]
        parts.append(f"<!-- BEGIN SKILL: {slug} -->")
        parts.append(asset.content.rstrip())
        parts.append(f"<!-- END SKILL: {slug} -->")
        parts.append("")
    full_content = "\n".join(parts).strip() + "\n"
    full_bytes = len(full_content.encode("utf-8"))
    if full_bytes > MAX_LLMS_FULL_BYTES:
        msg = f"/llms-full.txt exceeds {MAX_LLMS_FULL_BYTES} bytes ({full_bytes} bytes)"
        raise RuntimeError(msg)
    return full_content


def get_llms_skills_catalog(
    origin: str = "https://kanban.example.com",
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> LlmsSkillsCatalogResponse:
    """Construct public metadata catalog response for /api/v1/system/skills."""
    assets = get_skill_assets()
    skills_list: list[LlmsSkillDescriptor] = []
    catalog_key_id = ""
    catalog_public_key = ""
    for slug in sorted(assets.keys()):
        asset = assets[slug]
        sig = sign_skill_asset(asset, settings=settings, key_material=key_material)
        catalog_key_id = sig.key_id
        catalog_public_key = sig.public_key_ed25519
        skills_list.append(
            LlmsSkillDescriptor(
                slug=asset.slug,
                title=asset.title,
                summary=asset.summary,
                install_path=asset.install_path,
                url=f"/llms-skills/{asset.slug}.md",
                sha256=asset.sha256,
                bytes=asset.bytes,
                estimated_tokens=asset.estimated_tokens,
                signing_alg=sig.signing_alg,
                key_id=sig.key_id,
                public_key_ed25519=sig.public_key_ed25519,
                signature_ed25519=sig.signature_ed25519,
            )
        )
    clean_origin = origin.rstrip("/")
    onboarding_prompt = ONBOARDING_PROMPT_TEMPLATE.format(origin=clean_origin)
    return LlmsSkillsCatalogResponse(
        llms_txt_url="/llms.txt",
        llms_full_url="/llms-full.txt",
        signing_alg=SKILL_SIGNING_ALG,
        key_id=catalog_key_id,
        public_key_ed25519=catalog_public_key,
        onboarding_prompt=onboarding_prompt,
        skills=skills_list,
    )


def get_llms_skills_index_content(
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> tuple[str, str]:
    """Render deterministic Markdown index for GET /llms-skills and return (content, key_id)."""
    assets = get_skill_assets()
    signed_entries: list[tuple[SkillAsset, SkillSignature]] = []
    for slug in sorted(assets.keys()):
        asset = assets[slug]
        sig = sign_skill_asset(asset, settings=settings, key_material=key_material)
        signed_entries.append((asset, sig))

    first_sig = signed_entries[0][1]
    lines: list[str] = [
        "# 👍kanban Official Agent Skills Index",
        "",
        "Signed skill catalog for Claude Code, OpenAI Codex, Gemini CLI / Antigravity, and Cursor.",
        "",
        "## Verification Metadata",
        f"- Signing Algorithm: {first_sig.signing_alg}",
        f"- Key ID: `{first_sig.key_id}`",
        f"- Public Key (Ed25519, base64url): `{first_sig.public_key_ed25519}`",
        "- JSON Catalog: `/api/v1/system/skills`",
        "- Compact Map: `/llms.txt`",
        "- Full Bundle: `/llms-full.txt`",
        "",
        "## Available Skills",
        "",
    ]
    for asset, sig in signed_entries:
        lines.extend(
            [
                f"### {asset.slug}",
                f"- Title: {asset.title}",
                f"- URL: `/llms-skills/{asset.slug}.md`",
                f"- Install Path: `{asset.install_path}`",
                f"- Bytes: {asset.bytes}",
                f"- sha256: `{asset.sha256}`",
                f"- key_id: `{sig.key_id}`",
                f"- signature_ed25519: `{sig.signature_ed25519}`",
                "",
            ]
        )

    index_content = "\n".join(lines).strip() + "\n"
    index_bytes = len(index_content.encode("utf-8"))
    if index_bytes > MAX_LLMS_TXT_BYTES:
        msg = f"/llms-skills index exceeds {MAX_LLMS_TXT_BYTES} bytes ({index_bytes} bytes)"
        raise RuntimeError(msg)
    return index_content, first_sig.key_id


def _check_host_header(request: Request) -> None:
    """Reject hostile or malformed Host headers containing control characters."""
    host = request.headers.get("host")
    if host and any(c in host for c in ("\r", "\n", "\x00")):
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Host header contains invalid characters",
        )


def _serve_cached_text(
    request: Request,
    content_str: str,
    media_type: str,
    *,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Serve cached text content with deterministic ETag, 304 evaluation, and HEAD support."""
    _check_host_header(request)
    raw_bytes = content_str.encode("utf-8")
    etag = f'"{hashlib.sha256(raw_bytes).hexdigest()}"'
    headers: dict[str, str] = {
        "ETag": etag,
        "Cache-Control": "public, max-age=300, must-revalidate",
        "X-Content-Type-Options": "nosniff",
    }
    if extra_headers:
        headers.update(extra_headers)

    if_none_match = request.headers.get("if-none-match")
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)

    if request.method == "HEAD":
        headers["Content-Length"] = str(len(raw_bytes))
        headers["Content-Type"] = media_type
        return Response(status_code=200, headers=headers)

    return Response(
        content=raw_bytes,
        media_type=media_type,
        headers=headers,
    )


def _extract_app_signing_context(request: Request) -> tuple[Settings | None, KeyMaterial | None]:
    """Extract optional Settings and KeyMaterial from request.app.state."""
    app_state = getattr(request.app, "state", None)
    settings = getattr(app_state, "settings", None) if app_state is not None else None
    key_material = getattr(app_state, "key_material", None) if app_state is not None else None
    return settings, key_material


def _mount_setup_routes(router: APIRouter) -> None:
    """Register progressive first-boot /llms-setup.txt and /llms-setup/{stage}.txt routes."""

    @router.api_route("/llms-setup.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_setup_txt_endpoint(request: Request) -> Response:
        return _serve_cached_text(
            request,
            get_llms_setup_txt_content(),
            "text/plain; charset=utf-8",
        )

    @router.api_route(
        "/llms-setup/{stage_slug:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    async def llms_setup_stage_endpoint(request: Request, stage_slug: str) -> Response:
        clean_slug = stage_slug.removesuffix(".txt") if stage_slug.endswith(".txt") else stage_slug
        if clean_slug not in ALLOWED_SETUP_STAGE_SLUGS or not stage_slug.endswith(".txt"):
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Not Found",
                detail=f"Setup stage '{stage_slug}' not found",
            )
        return _serve_cached_text(
            request,
            get_llms_setup_stage_content(clean_slug),
            "text/plain; charset=utf-8",
        )


def mount_llms_routes(app: FastAPI) -> None:
    """Mount /llms.txt, /llms-setup*, /llms-full.txt, /llms-skills, and /llms-skills/{slug}.md."""
    router = APIRouter()
    _mount_setup_routes(router)

    @router.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_txt_endpoint(request: Request) -> Response:
        return _serve_cached_text(
            request,
            get_llms_txt_content(),
            "text/plain; charset=utf-8",
        )

    @router.api_route("/llms-full.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_full_txt_endpoint(request: Request) -> Response:
        return _serve_cached_text(
            request,
            get_llms_full_txt_content(),
            "text/plain; charset=utf-8",
        )

    @router.api_route("/llms-skills", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_skills_index_endpoint(request: Request) -> Response:
        settings, key_material = _extract_app_signing_context(request)
        try:
            index_content, key_id = get_llms_skills_index_content(
                settings=settings,
                key_material=key_material,
            )
        except KeyMaterialError as err:
            raise ProblemException(
                code="SIGNING_KEY_UNAVAILABLE",
                status=503,
                title="Service Unavailable",
                detail="Skill signing key material is not configured.",
            ) from err
        app_state = getattr(request.app, "state", None)
        if app_state is not None:
            app_state.llms_signing_key_id = key_id
        return _serve_cached_text(
            request,
            index_content,
            "text/markdown; charset=utf-8",
            extra_headers={"X-Kanban-Skill-Key-Id": key_id},
        )

    @router.api_route(
        "/llms-skills/{skill_slug:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    async def llms_skill_endpoint(request: Request, skill_slug: str) -> Response:
        clean_slug = skill_slug.removesuffix(".md") if skill_slug.endswith(".md") else skill_slug
        assets = get_skill_assets()
        if clean_slug not in ALLOWED_SKILL_SLUGS or not skill_slug.endswith(".md"):
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Not Found",
                detail=f"Skill '{skill_slug}' not found",
            )
        asset = assets[clean_slug]
        settings, key_material = _extract_app_signing_context(request)
        try:
            sig = sign_skill_asset(asset, settings=settings, key_material=key_material)
        except KeyMaterialError as err:
            raise ProblemException(
                code="SIGNING_KEY_UNAVAILABLE",
                status=503,
                title="Service Unavailable",
                detail="Skill signing key material is not configured.",
            ) from err
        app_state = getattr(request.app, "state", None)
        if app_state is not None:
            app_state.llms_signing_key_id = sig.key_id
        return _serve_cached_text(
            request,
            asset.content,
            "text/markdown; charset=utf-8",
            extra_headers={
                "X-Kanban-Skill-Signature": sig.signature_ed25519,
                "X-Kanban-Skill-Key-Id": sig.key_id,
            },
        )

    app.include_router(router)
