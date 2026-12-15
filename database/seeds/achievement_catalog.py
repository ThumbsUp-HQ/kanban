"""Authoritative Meatloaf collectible achievement catalog and idempotent DB seeder.

Defines all 76 unlockable Meatloaf achievement definitions mapped to the 28 curated
1:1 WebP artwork assets under ``/assets/meatloaf/*.webp``:
- 12 progressive 5-tier series (60 definitions across Common, Silver, Gold, Epic, Legendary)
- 16 single-shot and secret milestone definitions
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

Rarity = Literal["common", "silver", "gold", "epic", "legendary"]
ActorChannel = Literal["human", "agent_delegated", "all"]

ALLOWED_RARITIES: Final[tuple[Rarity, ...]] = (
    "common",
    "silver",
    "gold",
    "epic",
    "legendary",
)
ALLOWED_ACTOR_CHANNELS: Final[tuple[ActorChannel, ...]] = (
    "human",
    "agent_delegated",
    "all",
)

PROGRESSIVE_SERIES_COUNT: Final[int] = 12
TIERS_PER_SERIES: Final[int] = 5
SINGLE_MILESTONE_COUNT: Final[int] = 16
TOTAL_ACHIEVEMENT_COUNT: Final[int] = (
    PROGRESSIVE_SERIES_COUNT * TIERS_PER_SERIES + SINGLE_MILESTONE_COUNT
)

_TIER_RARITIES: Final[tuple[Rarity, ...]] = (
    "common",
    "silver",
    "gold",
    "epic",
    "legendary",
)

_UPSERT_ACHIEVEMENT_SQL = text(
    """
    INSERT INTO achievement_definitions (
        slug,
        series_slug,
        tier,
        title,
        description,
        category,
        rarity,
        icon_asset_path,
        metric_key,
        actor_channel,
        threshold_value,
        is_secret,
        criteria_rule,
        is_active
    )
    VALUES (
        :slug,
        :series_slug,
        :tier,
        :title,
        :description,
        :category,
        :rarity,
        :icon_asset_path,
        :metric_key,
        :actor_channel,
        :threshold_value,
        :is_secret,
        CAST(:criteria_rule AS jsonb),
        :is_active
    )
    ON CONFLICT (slug) DO UPDATE SET
        series_slug = EXCLUDED.series_slug,
        tier = EXCLUDED.tier,
        title = EXCLUDED.title,
        description = EXCLUDED.description,
        category = EXCLUDED.category,
        rarity = EXCLUDED.rarity,
        icon_asset_path = EXCLUDED.icon_asset_path,
        metric_key = EXCLUDED.metric_key,
        actor_channel = EXCLUDED.actor_channel,
        threshold_value = EXCLUDED.threshold_value,
        is_secret = EXCLUDED.is_secret,
        criteria_rule = EXCLUDED.criteria_rule,
        is_active = EXCLUDED.is_active
    """
)


@dataclass(frozen=True, slots=True)
class AchievementSeed:
    """Immutable definition record for a single Meatloaf achievement definition."""

    slug: str
    series_slug: str | None
    tier: int | None
    title: str
    description: str
    category: str
    rarity: Rarity
    icon_asset_path: str
    metric_key: str
    actor_channel: ActorChannel
    threshold_value: int
    is_secret: bool = False
    criteria_rule: dict[str, Any] = field(default_factory=dict)
    is_active: bool = True

    def to_db_params(self) -> dict[str, Any]:
        """Serialize this seed definition into SQL bind parameters."""
        return {
            "slug": self.slug,
            "series_slug": self.series_slug,
            "tier": self.tier,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "rarity": self.rarity,
            "icon_asset_path": self.icon_asset_path,
            "metric_key": self.metric_key,
            "actor_channel": self.actor_channel,
            "threshold_value": self.threshold_value,
            "is_secret": self.is_secret,
            "criteria_rule": json.dumps(self.criteria_rule, sort_keys=True),
            "is_active": self.is_active,
        }


@dataclass(frozen=True, slots=True)
class _SeriesSpec:
    """Internal specification for expanding a 5-tier progressive achievement series."""

    series_slug: str
    category: str
    icon_asset_path: str
    metric_key: str
    actor_channel: ActorChannel
    description_template: str
    tiers: tuple[tuple[str, str, int], ...]
    tier1_description: str | None = None


def _build_series(spec: _SeriesSpec) -> tuple[AchievementSeed, ...]:
    """Expand a 5-tier progressive series into five AchievementSeed records."""
    if len(spec.tiers) != TIERS_PER_SERIES:
        msg = f"Series {spec.series_slug} must define exactly {TIERS_PER_SERIES} tiers"
        raise ValueError(msg)

    records: list[AchievementSeed] = []
    for idx, (slug, title, threshold) in enumerate(spec.tiers):
        tier_num = idx + 1
        rarity = _TIER_RARITIES[idx]
        description = (
            spec.tier1_description
            if tier_num == 1 and spec.tier1_description is not None
            else spec.description_template.format(threshold=threshold)
        )
        records.append(
            AchievementSeed(
                slug=slug,
                series_slug=spec.series_slug,
                tier=tier_num,
                title=title,
                description=description,
                category=spec.category,
                rarity=rarity,
                icon_asset_path=spec.icon_asset_path,
                metric_key=spec.metric_key,
                actor_channel=spec.actor_channel,
                threshold_value=threshold,
                is_secret=False,
                criteria_rule={
                    "kind": "progressive",
                    "series_slug": spec.series_slug,
                    "tier": tier_num,
                    "metric_key": spec.metric_key,
                    "actor_channel": spec.actor_channel,
                    "threshold_value": threshold,
                },
                is_active=True,
            )
        )
    return tuple(records)


_PROGRESSIVE_SPECS: Final[tuple[_SeriesSpec, ...]] = (
    _SeriesSpec(
        series_slug="sniff_test_reader",
        category="knowledge",
        icon_asset_path="/assets/meatloaf/02-sniff-test-reader.webp",
        metric_key="view.full_read.any",
        actor_channel="human",
        description_template=(
            "Read {threshold} issues, docs, or wiki chapters to the end with visible dwell."
        ),
        tier1_description="Read 1 issue, doc, or wiki chapter to the end with visible dwell.",
        tiers=(
            ("sniff_test", "First Read", 1),
            ("ears_perk_up", "Keen Reader", 50),
            ("context_hound", "Context Hound", 100),
            ("lore_master_retriever", "Lore Keeper", 500),
            ("all_knowing_blue_eyes", "Omniscient Scholar", 1500),
        ),
    ),
    _SeriesSpec(
        series_slug="every_bark_heard",
        category="knowledge",
        icon_asset_path="/assets/meatloaf/03-every-bark-heard.webp",
        metric_key="view.full_read.comment_thread",
        actor_channel="human",
        description_template="Read {threshold} messages and long comment threads in entirety.",
        tier1_description="Read 1 message or long comment thread in entirety.",
        tiers=(
            ("good_listener", "Good Listener", 1),
            ("every_bark_heard", "Every Signal Heard", 50),
            ("thread_detective", "Thread Detective", 100),
            ("pack_historian", "Project Historian", 500),
            ("master_of_the_feed", "Master of the Feed", 1000),
        ),
    ),
    _SeriesSpec(
        series_slug="tidy_paws_editor",
        category="milestone",
        icon_asset_path="/assets/meatloaf/04-tidy-paws-editor.webp",
        metric_key="edit.object.any",
        actor_channel="human",
        description_template=(
            "Complete {threshold} substantive Issue, Comment, Doc, Page, or Sticky edits "
            "(120s coalesce)."
        ),
        tier1_description=(
            "Complete 1 substantive Issue, Comment, Doc, Page, or Sticky edit (120s coalesce)."
        ),
        tiers=(
            ("nudge_with_the_nose", "First Polish", 1),
            ("tidy_paws", "Clean Draft", 25),
            ("master_groomer", "Sharp Editor", 100),
            ("sculptor_of_specs", "Sculptor of Specs", 500),
            ("eternal_refiner", "Eternal Refiner", 1000),
        ),
    ),
    _SeriesSpec(
        series_slug="pack_architect_builder",
        category="milestone",
        icon_asset_path="/assets/meatloaf/05-pack-architect-builder.webp",
        metric_key="create.object.human",
        actor_channel="human",
        description_template=(
            "Author {threshold} human-created Issues, Comments, Docs, Stickies, Cycles, "
            "Modules, or Views."
        ),
        tier1_description=(
            "Author 1 human-created Issue, Comment, Doc, Sticky, Cycle, Module, or View."
        ),
        tiers=(
            ("first_dig_in_the_yard", "First Blueprint", 1),
            ("busy_puppy", "Steady Builder", 25),
            ("pack_architect", "Systems Architect", 100),
            ("bone_yard_baron", "Platform Forger", 500),
            ("grand_builder", "Grand Builder", 1000),
        ),
    ),
    _SeriesSpec(
        series_slug="puppy_wrangler_commander",
        category="agentic",
        icon_asset_path="/assets/meatloaf/06-puppy-wrangler-commander.webp",
        metric_key="agent.delegated.create",
        actor_channel="agent_delegated",
        description_template=(
            "Have delegated agents create {threshold} items under your personal_user MCP key "
            "or OAuth token."
        ),
        tier1_description=(
            "Have a delegated agent create 1 item under your personal_user MCP key or OAuth token."
        ),
        tiers=(
            ("first_fetch_command", "First Delegation", 1),
            ("puppy_wrangler", "Agent Coordinator", 50),
            ("pack_alpha", "Fleet Commander", 500),
            ("swarm_whisperer", "Swarm Whisperer", 2500),
            ("autonomous_empire", "Autonomous Empire", 10000),
        ),
    ),
    _SeriesSpec(
        series_slug="superdog_gate_dispatch",
        category="agentic",
        icon_asset_path="/assets/meatloaf/07-superdog-gate-dispatch.webp",
        metric_key="agent.delegated.transition_and_audit",
        actor_channel="agent_delegated",
        description_template=(
            "Execute {threshold} delegated agent workflow transitions, closures, and "
            "forensic QA comments."
        ),
        tier1_description=(
            "Execute 1 delegated agent workflow transition, closure, or forensic QA comment."
        ),
        tiers=(
            ("good_boy_dispatch", "Good Boy Dispatch", 1),
            ("automated_patrol", "Automated Patrol", 50),
            ("superdog_dispatch", "Autonomous Sentinel", 500),
            ("forensic_bloodhound", "Forensic Auditor", 2500),
            ("zero_touch_overlord", "Zero-Touch Overlord", 10000),
        ),
    ),
    _SeriesSpec(
        series_slug="agility_champion_flow",
        category="workflow",
        icon_asset_path="/assets/meatloaf/08-agility-champion-flow.webp",
        metric_key="workflow.triggered.any",
        actor_channel="all",
        description_template=(
            "Trigger {threshold} sync Wasm hooks, custom field scripts, CI/SLSA gates, or "
            "async agent gates."
        ),
        tier1_description=(
            "Trigger 1 sync Wasm hook, custom field script, CI/SLSA gate, or async agent gate."
        ),
        tiers=(
            ("onto_the_agility_mat", "First Hook Fired", 1),
            ("through_the_tunnel", "Pipeline Runner", 50),
            ("weave_pole_pro", "Gatekeeper Pro", 500),
            ("agility_champion", "Workflow Maestro", 2500),
            ("akc_grand_master_flow", "Grandmaster of Flow", 10000),
        ),
    ),
    _SeriesSpec(
        series_slug="sparkle_magnet_assist",
        category="agentic",
        icon_asset_path="/assets/meatloaf/09-sparkle-magnet-assist.webp",
        metric_key="ai.assist.accepted",
        actor_channel="human",
        description_template=(
            "Accept {threshold} inline AI completions or Sticky-to-Doc promotions."
        ),
        tier1_description="Accept 1 inline AI completion or Sticky-to-Doc promotion.",
        tiers=(
            ("caught_the_treat", "Quick Assist", 1),
            ("mind_reader_pup", "Thought Partner", 25),
            ("sparkle_magnet", "Autocomplete Pro", 100),
            ("sticky_alchemist", "Sticky Alchemist", 500),
            ("telepathic_bully", "Mind-Meld Architect", 1000),
        ),
    ),
    _SeriesSpec(
        series_slug="century_club_closer",
        category="milestone",
        icon_asset_path="/assets/meatloaf/10-century-club-closer.webp",
        metric_key="transition.issue.completed",
        actor_channel="all",
        description_template="Ship {threshold} unique issues to Done (WORK_COMPLETED).",
        tier1_description="Ship 1 unique issue to Done (WORK_COMPLETED).",
        tiers=(
            ("first_bone_buried", "First Ship", 1),
            ("steady_fetcher", "Steady Closer", 25),
            ("the_century_club", "The Century Club", 100),
            ("backlog_bulldozer", "Backlog Bulldozer", 500),
            ("hall_of_fame_hound", "Hall of Fame Shipper", 1000),
        ),
    ),
    _SeriesSpec(
        series_slug="belly_up_bliss_streak",
        category="quality",
        icon_asset_path="/assets/meatloaf/11-belly-up-bliss-streak.webp",
        metric_key="quality.zero_defect_streak",
        actor_channel="all",
        description_template=(
            "Achieve {threshold} consecutive GATE_APPROVED or Grade-A READY passes without "
            "gate rejection."
        ),
        tier1_description=("Achieve 1 GATE_APPROVED or Grade-A READY pass without gate rejection."),
        tiers=(
            ("clean_paws", "Clean Pass", 1),
            ("belly_up_bliss", "Flawless Ten", 10),
            ("teflon_coat", "Teflon Standard", 25),
            ("untouchable_bully", "Untouchable Streak", 50),
            ("the_mythic_hundred", "The Mythic Hundred", 100),
        ),
    ),
    _SeriesSpec(
        series_slug="graph_weaver_linker",
        category="collaboration",
        icon_asset_path="/assets/meatloaf/12-graph-weaver-linker.webp",
        metric_key="graph.link.created",
        actor_channel="all",
        description_template=(
            "Create {threshold} typed Universal Object Graph links or SCM PR/commit/branch links."
        ),
        tier1_description=(
            "Create 1 typed Universal Object Graph link or SCM PR/commit/branch link."
        ),
        tiers=(
            ("leash_clipped", "First Link Forged", 1),
            ("trail_tracker", "Trail Tracker", 25),
            ("graph_weaver", "Graph Weaver", 100),
            ("master_of_connections", "Master of Connections", 500),
            ("cosmic_web_hound", "Constellation Architect", 1000),
        ),
    ),
    _SeriesSpec(
        series_slug="morale_officer_vibes",
        category="collaboration",
        icon_asset_path="/assets/meatloaf/13-morale-officer-vibes.webp",
        metric_key="collab.touch.any",
        actor_channel="all",
        description_template=(
            "Record {threshold} emoji reactions, @mention acknowledgments, or explicit ACL shares."
        ),
        tier1_description=(
            "Record 1 emoji reaction, @mention acknowledgment, or explicit ACL share."
        ),
        tiers=(
            ("tail_wag", "Tail Wag", 1),
            ("friendly_sniff", "Team Signal", 25),
            ("morale_officer", "Morale Officer", 100),
            ("heart_of_the_pack", "Culture Pillar", 500),
            ("chief_good_vibes_bully", "Chief Morale Architect", 1000),
        ),
    ),
)

_PROGRESSIVE_ACHIEVEMENTS: tuple[AchievementSeed, ...] = tuple(
    item for spec in _PROGRESSIVE_SPECS for item in _build_series(spec)
)

_SINGLE_ACHIEVEMENTS: tuple[AchievementSeed, ...] = (
    AchievementSeed(
        slug="first_kanban_thrill",
        series_slug=None,
        tier=None,
        title="First Kanban Thrill",
        description="First card drag or board action on 👍kanban.",
        category="onboarding",
        rarity="common",
        icon_asset_path="/assets/meatloaf/01-first-kanban-thrill.webp",
        metric_key="onboarding.first_board_action",
        actor_channel="human",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "onboarding.first_board_action"},
    ),
    AchievementSeed(
        slug="rookie_on_the_couch",
        series_slug=None,
        tier=None,
        title="Rookie on the Couch",
        description="Complete initial profile, avatar, and timezone setup.",
        category="onboarding",
        rarity="common",
        icon_asset_path="/assets/meatloaf/14-rookie-on-the-couch.webp",
        metric_key="onboarding.profile_complete",
        actor_channel="human",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "onboarding.profile_complete"},
    ),
    AchievementSeed(
        slug="summa_cum_doggo",
        series_slug=None,
        tier=None,
        title="Workflow Graduate",
        description="Configure project workflow hooks and bind a Git repository.",
        category="onboarding",
        rarity="silver",
        icon_asset_path="/assets/meatloaf/15-summa-cum-doggo.webp",
        metric_key="onboarding.workflow_and_repo_bound",
        actor_channel="all",
        threshold_value=1,
        is_secret=False,
        criteria_rule={
            "kind": "single_shot",
            "metric_key": "onboarding.workflow_and_repo_bound",
        },
    ),
    AchievementSeed(
        slug="ironclad_bone",
        series_slug=None,
        tier=None,
        title="Hardware Vault",
        description="Register a hardware WebAuthn Passkey and elevate session to AAL2.",
        category="security",
        rarity="epic",
        icon_asset_path="/assets/meatloaf/16-ironclad-vault-bone.webp",
        metric_key="security.webauthn_aal2",
        actor_channel="human",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "security.webauthn_aal2"},
    ),
    AchievementSeed(
        slug="keyring_guardian",
        series_slug=None,
        tier=None,
        title="Keyring Guardian",
        description="Mint a least-privilege project/tool-scoped MCP key.",
        category="security",
        rarity="silver",
        icon_asset_path="/assets/meatloaf/17-keyring-guardian-collar.webp",
        metric_key="security.scoped_mcp_key",
        actor_channel="human",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "security.scoped_mcp_key"},
    ),
    AchievementSeed(
        slug="paste_jack_foiled",
        series_slug=None,
        tier=None,
        title="Paste-Jack Foiled!",
        description=(
            "Server sanitizer strips a hostile script, URI, or hidden prompt-injection DOM payload."
        ),
        category="security",
        rarity="gold",
        icon_asset_path="/assets/meatloaf/18-paste-jack-foiled.webp",
        metric_key="security.hostile_paste_blocked",
        actor_channel="all",
        threshold_value=1,
        is_secret=True,
        criteria_rule={"kind": "secret", "metric_key": "security.hostile_paste_blocked"},
    ),
    AchievementSeed(
        slug="snap_back_survivor",
        series_slug=None,
        tier=None,
        title="Snap-Back Survivor",
        description="Recover from a GATE_REJECTED snap-back, remediate defects, and pass cleanly.",
        category="quality",
        rarity="silver",
        icon_asset_path="/assets/meatloaf/19-snap-back-survivor.webp",
        metric_key="resilience.snapback_recovered",
        actor_channel="all",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "resilience.snapback_recovered"},
    ),
    AchievementSeed(
        slug="backlog_sweeper",
        series_slug=None,
        tier=None,
        title="Backlog Sweeper",
        description="Triage, close, or archive >= 10 stale (>30d) Backlog items in one day.",
        category="milestone",
        rarity="gold",
        icon_asset_path="/assets/meatloaf/20-backlog-sweeper-clean.webp",
        metric_key="triage.backlog_cleanup_10",
        actor_channel="all",
        threshold_value=10,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "triage.backlog_cleanup_10"},
    ),
    AchievementSeed(
        slug="cycle_finisher",
        series_slug=None,
        tier=None,
        title="Cycle Finisher",
        description="Complete a Cycle with 100% of scoped issues finished on or before end_date.",
        category="milestone",
        rarity="epic",
        icon_asset_path="/assets/meatloaf/21-cycle-finisher-ribbon.webp",
        metric_key="delivery.cycle_100_pct",
        actor_channel="all",
        threshold_value=100,
        is_secret=False,
        criteria_rule={
            "kind": "single_shot",
            "metric_key": "delivery.cycle_100_pct",
            "unit": "percent",
        },
    ),
    AchievementSeed(
        slug="crazy_idea_hatcher",
        series_slug=None,
        tier=None,
        title="Crazy Idea Hatcher",
        description="Safely park a brainstorm item inside the Crazy_Ideas state.",
        category="workflow",
        rarity="common",
        icon_asset_path="/assets/meatloaf/22-crazy-idea-hatcher.webp",
        metric_key="workflow.crazy_idea_parked",
        actor_channel="all",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "workflow.crazy_idea_parked"},
    ),
    AchievementSeed(
        slug="dash_hound_dispatcher",
        series_slug=None,
        tier=None,
        title="Dash Pipeline Linker",
        description="Bind a Module to Dash CI/CD and external resource URLs (KAN-47).",
        category="quality",
        rarity="silver",
        icon_asset_path="/assets/meatloaf/23-dash-hound-dispatcher.webp",
        metric_key="graph.module_dash_linked",
        actor_channel="all",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "graph.module_dash_linked"},
    ),
    AchievementSeed(
        slug="sticky_note_alchemist",
        series_slug=None,
        tier=None,
        title="Sticky Note Alchemist",
        description="First Project Sticky synthesized into a canonical Doc with inherited ACLs.",
        category="knowledge",
        rarity="silver",
        icon_asset_path="/assets/meatloaf/24-sticky-note-alchemist.webp",
        metric_key="knowledge.first_sticky_promoted",
        actor_channel="human",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "knowledge.first_sticky_promoted"},
    ),
    AchievementSeed(
        slug="night_vision_bully",
        series_slug=None,
        tier=None,
        title="Night Owl Mode",
        description="Switch workspace UI into Dark Mode.",
        category="ux",
        rarity="common",
        icon_asset_path="/assets/meatloaf/25-night-vision-bully.webp",
        metric_key="ux.dark_theme_enabled",
        actor_channel="human",
        threshold_value=1,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "ux.dark_theme_enabled"},
    ),
    AchievementSeed(
        slug="speed_paw_shortcuts",
        series_slug=None,
        tier=None,
        title="Keyboard Virtuoso",
        description="Execute 25 distinct keyboard shortcut commands.",
        category="ux",
        rarity="silver",
        icon_asset_path="/assets/meatloaf/26-speed-paw-shortcuts.webp",
        metric_key="ux.keyboard_shortcuts_25",
        actor_channel="human",
        threshold_value=25,
        is_secret=False,
        criteria_rule={"kind": "single_shot", "metric_key": "ux.keyboard_shortcuts_25"},
    ),
    AchievementSeed(
        slug="midnight_zoomies",
        series_slug=None,
        tier=None,
        title="Midnight Zoomies",
        description="Ship a ticket to Done between 00:00 and 04:00 local time.",
        category="milestone",
        rarity="gold",
        icon_asset_path="/assets/meatloaf/27-midnight-zoomies-shipper.webp",
        metric_key="secret.midnight_shipper",
        actor_channel="all",
        threshold_value=1,
        is_secret=True,
        criteria_rule={
            "kind": "secret",
            "metric_key": "secret.midnight_shipper",
            "local_hours": [0, 4],
        },
    ),
    AchievementSeed(
        slug="meatloaf_boop",
        series_slug=None,
        tier=None,
        title="Meatloaf Boop!",
        description=(
            "Boop Meatloaf 5 times within 10 seconds or 20 times within 1 minute "
            "in the Profile Trophy Yard"
        ),
        category="ux",
        rarity="common",
        icon_asset_path="/assets/meatloaf/28-meatloaf-nose-boop.webp",
        metric_key="secret.mascot_boop_5",
        actor_channel="human",
        threshold_value=5,
        is_secret=True,
        criteria_rule={
            "kind": "secret",
            "metric_key": "secret.mascot_boop_5",
            "windows": [
                {"count": 5, "seconds": 10},
                {"count": 20, "seconds": 60},
            ],
        },
    ),
)

ACHIEVEMENT_CATALOG: Final[tuple[AchievementSeed, ...]] = (
    *_PROGRESSIVE_ACHIEVEMENTS,
    *_SINGLE_ACHIEVEMENTS,
)


_DELETE_PREMATURE_PROGRESSIVE_SQL = text(
    """
    DELETE FROM public.user_achievements ua
    USING public.achievement_definitions ad
    WHERE ua.achievement_id = ad.id
      AND ad.series_slug IS NOT NULL
      AND ad.tier IS NOT NULL
      AND ad.is_active = TRUE
      AND ad.metric_key <> 'quality.zero_defect_streak'
      AND (
          CASE
              WHEN ad.actor_channel = 'all' THEN COALESCE(
                  (
                      SELECT SUM(umc.value)
                      FROM public.user_metric_counters umc
                      WHERE umc.workspace_id = ua.workspace_id
                        AND umc.principal_id = ua.principal_id
                        AND umc.metric_key = ad.metric_key
                  ),
                  0
              )
              ELSE COALESCE(
                  (
                      SELECT umc.value
                      FROM public.user_metric_counters umc
                      WHERE umc.workspace_id = ua.workspace_id
                        AND umc.principal_id = ua.principal_id
                        AND umc.metric_key = ad.metric_key
                        AND umc.actor_channel = ad.actor_channel
                  ),
                  0
              )
          END
      ) < ad.threshold_value
    """
)

_BACKFILL_EARNED_PROGRESSIVE_SQL = text(
    """
    WITH counter_totals AS (
        SELECT
            umc.workspace_id,
            umc.principal_id,
            umc.metric_key,
            umc.actor_channel,
            umc.value AS metric_value
        FROM public.user_metric_counters umc
        UNION ALL
        SELECT
            umc.workspace_id,
            umc.principal_id,
            umc.metric_key,
            'all'::text AS actor_channel,
            SUM(umc.value) AS metric_value
        FROM public.user_metric_counters umc
        GROUP BY umc.workspace_id, umc.principal_id, umc.metric_key
    ),
    fallback_channel AS (
        SELECT DISTINCT ON (umc.workspace_id, umc.principal_id, umc.metric_key)
            umc.workspace_id,
            umc.principal_id,
            umc.metric_key,
            umc.actor_channel
        FROM public.user_metric_counters umc
        ORDER BY
            umc.workspace_id,
            umc.principal_id,
            umc.metric_key,
            umc.value DESC,
            umc.actor_channel ASC
    )
    INSERT INTO public.user_achievements (
        workspace_id,
        principal_id,
        achievement_id,
        trigger_channel,
        metadata
    )
    SELECT
        ct.workspace_id,
        ct.principal_id,
        ad.id,
        CASE
            WHEN ad.actor_channel IN ('human', 'agent_delegated') THEN ad.actor_channel
            ELSE COALESCE(fc.actor_channel, 'human')
        END,
        '{"reconciled": true}'::jsonb
    FROM counter_totals ct
    JOIN public.achievement_definitions ad
      ON ad.metric_key = ct.metric_key
     AND ad.actor_channel = ct.actor_channel
    LEFT JOIN fallback_channel fc
      ON fc.workspace_id = ct.workspace_id
     AND fc.principal_id = ct.principal_id
     AND fc.metric_key = ct.metric_key
    WHERE ad.series_slug IS NOT NULL
      AND ad.tier IS NOT NULL
      AND ad.is_active = TRUE
      AND ad.metric_key <> 'quality.zero_defect_streak'
      AND ct.metric_value >= ad.threshold_value
    ON CONFLICT (workspace_id, principal_id, achievement_id) DO NOTHING
    """
)

_STRIP_LOCKED_PINS_SQL = text(
    """
    UPDATE public.user_preferences up
    SET pinned_achievement_ids = COALESCE(
        (
            SELECT jsonb_agg(elem.val ORDER BY elem.ord)
            FROM jsonb_array_elements_text(up.pinned_achievement_ids)
                WITH ORDINALITY AS elem(val, ord)
            WHERE EXISTS (
                SELECT 1
                FROM public.user_achievements ua
                WHERE ua.workspace_id = up.workspace_id
                  AND ua.principal_id = up.principal_id
                  AND ua.achievement_id::text = elem.val
            )
        ),
        '[]'::jsonb
    ),
    updated_at = clock_timestamp()
    WHERE jsonb_typeof(up.pinned_achievement_ids) = 'array'
      AND jsonb_array_length(up.pinned_achievement_ids) > 0
      AND EXISTS (
          SELECT 1
          FROM jsonb_array_elements_text(up.pinned_achievement_ids) AS elem(val)
          WHERE NOT EXISTS (
              SELECT 1
              FROM public.user_achievements ua
              WHERE ua.workspace_id = up.workspace_id
                AND ua.principal_id = up.principal_id
                AND ua.achievement_id::text = elem.val
          )
      )
    """
)


async def reconcile_progressive_unlocks(session: AsyncSession) -> None:
    """Reconcile progressive non-streak unlocks and pinned showcase IDs after threshold updates.

    Deletes premature ``user_achievements`` rows where the user's current metric counter is below
    the updated ``threshold_value``, backfills any earned lower tiers (``>= threshold_value``),
    and strips no-longer-unlocked IDs from ``user_preferences.pinned_achievement_ids``.
    """
    await session.execute(_DELETE_PREMATURE_PROGRESSIVE_SQL)
    await session.execute(_BACKFILL_EARNED_PROGRESSIVE_SQL)
    await session.execute(_STRIP_LOCKED_PINS_SQL)


async def seed_achievement_definitions(
    session: AsyncSession,
    *,
    catalog: tuple[AchievementSeed, ...] = ACHIEVEMENT_CATALOG,
    reconcile_unlocks: bool = True,
) -> int:
    """Idempotently upsert all achievement definitions via INSERT ... ON CONFLICT (slug) DO UPDATE.

    When ``reconcile_unlocks`` is True, reconciles ``user_achievements`` and
    ``user_preferences.pinned_achievement_ids`` for progressive non-streak series against
    ``user_metric_counters``. Returns the number of catalog entries processed.
    """
    if not catalog:
        return 0

    rows = [entry.to_db_params() for entry in catalog]
    await session.execute(_UPSERT_ACHIEVEMENT_SQL, rows)
    if reconcile_unlocks:
        await reconcile_progressive_unlocks(session)
    return len(rows)


async def seed_achievement_definitions_from_url(database_url: str) -> int:
    """Connect to database_url and idempotently seed all 76 achievement definitions."""
    engine = create_async_engine(database_url)
    try:
        session_maker = async_sessionmaker(engine, expire_on_commit=False)
        async with session_maker() as session:
            count = await seed_achievement_definitions(session)
            await session.commit()
            return count
    finally:
        await engine.dispose()


def main() -> int:
    """CLI entrypoint for seeding Meatloaf achievement definitions."""
    db_url = (
        os.environ.get("KANBAN_MIGRATOR_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or os.environ.get("KB_DATABASE_URL")
    )
    if not db_url:
        sys.stderr.write("Missing KANBAN_MIGRATOR_DATABASE_URL or DATABASE_URL\n")
        return 1
    seeded = asyncio.run(seed_achievement_definitions_from_url(db_url))
    sys.stdout.write(f"Seeded {seeded} Meatloaf achievement definitions.\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
