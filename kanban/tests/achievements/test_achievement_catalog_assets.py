"""Tests for Meatloaf achievement catalog parity, DB seeding, and WebP asset validation."""

from __future__ import annotations

import argparse
import json
import shutil
import struct
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncEngine

from database.seeds import achievement_catalog as cat_mod
from database.seeds.achievement_catalog import (
    ACHIEVEMENT_CATALOG,
    ALLOWED_RARITIES,
    PROGRESSIVE_SERIES_COUNT,
    SINGLE_MILESTONE_COUNT,
    TOTAL_ACHIEVEMENT_COUNT,
    AchievementSeed,
    _build_series,
    _SeriesSpec,
    seed_achievement_definitions,
)
from kanban import app as app_mod
from kanban.achievements.rules import PROGRESSIVE_SERIES_METRICS
from kanban.cli import db as cli_db
from scripts import verify_meatloaf_assets as verifier


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _copy_valid_public_dir(tmp_path: Path) -> Path:
    src_assets = _repo_root() / "kanban" / "web" / "public" / "assets" / "meatloaf"
    dst_assets = tmp_path / "assets" / "meatloaf"
    shutil.copytree(src_assets, dst_assets)
    return tmp_path


def _make_vp8_webp(width: int, height: int) -> bytes:
    """Build a minimal valid lossy VP8 WebP payload."""
    vp8_payload = bytearray(10)
    vp8_payload[3:6] = b"\x9d\x01\x2a"
    struct.pack_into("<HH", vp8_payload, 6, width & 0x3FFF, height & 0x3FFF)
    riff_size = 4 + 8 + len(vp8_payload)
    return (
        b"RIFF"
        + struct.pack("<I", riff_size)
        + b"WEBP"
        + b"VP8 "
        + struct.pack("<I", len(vp8_payload))
        + bytes(vp8_payload)
    )


def _make_vp8l_webp(width: int, height: int) -> bytes:
    """Build a minimal valid lossless VP8L WebP payload."""
    packed = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    vp8l_payload = b"\x2f" + struct.pack("<I", packed) + b"\x00\x00\x00\x00"
    riff_size = 4 + 8 + len(vp8l_payload)
    return (
        b"RIFF"
        + struct.pack("<I", riff_size)
        + b"WEBP"
        + b"VP8L"
        + struct.pack("<I", len(vp8l_payload))
        + vp8l_payload
    )


def _make_vp8x_webp(width: int, height: int) -> bytes:
    """Build a minimal valid extended VP8X WebP payload."""
    w_bytes = (width - 1).to_bytes(3, "little")
    h_bytes = (height - 1).to_bytes(3, "little")
    vp8x_payload = b"\x00\x00\x00\x00" + w_bytes + h_bytes
    riff_size = 4 + 8 + len(vp8x_payload)
    return (
        b"RIFF"
        + struct.pack("<I", riff_size)
        + b"WEBP"
        + b"VP8X"
        + struct.pack("<I", len(vp8x_payload))
        + vp8x_payload
    )


def test_catalog_counts_and_uniqueness() -> None:
    """Verify 76 total achievements: 12 progressive 5-tier series + 16 single-shot/secret."""
    assert len(ACHIEVEMENT_CATALOG) == TOTAL_ACHIEVEMENT_COUNT == 76

    slugs = [entry.slug for entry in ACHIEVEMENT_CATALOG]
    assert len(set(slugs)) == 76

    series_entries = [entry for entry in ACHIEVEMENT_CATALOG if entry.series_slug is not None]
    single_entries = [entry for entry in ACHIEVEMENT_CATALOG if entry.series_slug is None]
    assert len(series_entries) == PROGRESSIVE_SERIES_COUNT * 5 == 60
    assert len(single_entries) == SINGLE_MILESTONE_COUNT == 16

    for series_slug in {entry.series_slug for entry in series_entries}:
        tiers = sorted(
            (entry for entry in series_entries if entry.series_slug == series_slug),
            key=lambda entry: entry.tier or 0,
        )
        assert [t.tier for t in tiers] == [1, 2, 3, 4, 5]
        assert tuple(t.rarity for t in tiers) == ALLOWED_RARITIES
        assert [t.threshold_value for t in tiers] == sorted(t.threshold_value for t in tiers)

    boop = next(entry for entry in single_entries if entry.slug == "meatloaf_boop")
    assert boop.description == (
        "Boop Meatloaf 5 times within 10 seconds or 20 times within 1 minute "
        "in the Profile Trophy Yard"
    )
    assert boop.criteria_rule["windows"] == [
        {"count": 5, "seconds": 10},
        {"count": 20, "seconds": 60},
    ]


def test_catalog_and_rules_thresholds_100_pct_in_sync() -> None:
    """Verify all 12 progressive series thresholds match rules.py and scale agent/flow to 10k."""
    by_series: dict[str, list[AchievementSeed]] = {}
    for entry in ACHIEVEMENT_CATALOG:
        if entry.series_slug is not None:
            by_series.setdefault(entry.series_slug, []).append(entry)

    assert len(by_series) == len(PROGRESSIVE_SERIES_METRICS) == 12
    for series_slug, items in by_series.items():
        ordered = sorted(items, key=lambda item: item.tier or 0)
        metric_key = ordered[0].metric_key
        assert metric_key in PROGRESSIVE_SERIES_METRICS, f"Missing rule for {metric_key}"
        catalog_thresholds = tuple(item.threshold_value for item in ordered)
        rule_thresholds = PROGRESSIVE_SERIES_METRICS[metric_key].thresholds
        assert catalog_thresholds == rule_thresholds, (
            f"Threshold mismatch for {series_slug} ({metric_key}): "
            f"{catalog_thresholds} != {rule_thresholds}"
        )

    expected_streak = (1, 10, 25, 50, 100)
    streak_ordered = sorted(by_series["belly_up_bliss_streak"], key=lambda item: item.tier or 0)
    assert tuple(item.threshold_value for item in streak_ordered) == expected_streak

    expected_10k = (1, 50, 500, 2500, 10000)
    for target_slug in (
        "puppy_wrangler_commander",
        "superdog_gate_dispatch",
        "agility_champion_flow",
    ):
        ordered = sorted(by_series[target_slug], key=lambda item: item.tier or 0)
        assert tuple(item.threshold_value for item in ordered) == expected_10k

    clean_paws = next(e for e in ACHIEVEMENT_CATALOG if e.slug == "clean_paws")
    assert clean_paws.title == "Clean Pass"
    assert clean_paws.threshold_value == 1
    assert clean_paws.description == (
        "Achieve 1 GATE_APPROVED or Grade-A READY pass without gate rejection."
    )


def test_catalog_dog_theme_ratio_and_forbidden_terms() -> None:
    """Verify hardcore kennel jargon is eliminated and light dog nods stay ~10% (6..8 of 76)."""
    forbidden_terms = (
        "akc",
        "bully",
        "paws",
        "leash",
        "bone",
        "groomer",
        "doggo",
        "dash-hound",
        "retriever",
        "bloodhound",
        "agility mat",
        "weave pole",
        "belly-up",
        "caught the treat",
        "nudge with the nose",
        "puppy",
        "bark",
    )
    for entry in ACHIEVEMENT_CATALOG:
        combined = f"{entry.title} {entry.description}".lower()
        for term in forbidden_terms:
            assert term not in combined, f"Forbidden kennel term {term!r} found in {entry.slug}"
        if entry.series_slug == "sparkle_magnet_assist":
            assert "sparkle" not in entry.description.lower()

    dog_nod_tokens = (
        "hound",
        "good boy",
        "tail wag",
        "couch",
        "zoomies",
        "meatloaf",
        "top dog",
        "pack leader",
    )
    dog_nod_titles = [
        entry.title
        for entry in ACHIEVEMENT_CATALOG
        if any(tok in entry.title.lower() for tok in dog_nod_tokens)
    ]
    assert 6 <= len(dog_nod_titles) <= 8, (
        f"Expected 6..8 (~10%) light dog nods, got {len(dog_nod_titles)}: {dog_nod_titles}"
    )
    assert dog_nod_titles == [
        "Context Hound",
        "Good Boy Dispatch",
        "Tail Wag",
        "Rookie on the Couch",
        "Midnight Zoomies",
        "Meatloaf Boop!",
    ]

    by_slug = {entry.slug: entry for entry in ACHIEVEMENT_CATALOG}
    assert [
        by_slug[s].title
        for s in (
            "first_fetch_command",
            "puppy_wrangler",
            "pack_alpha",
            "swarm_whisperer",
            "autonomous_empire",
        )
    ] == [
        "First Delegation",
        "Agent Coordinator",
        "Fleet Commander",
        "Swarm Whisperer",
        "Autonomous Empire",
    ]
    assert [
        by_slug[s].title
        for s in (
            "good_boy_dispatch",
            "automated_patrol",
            "superdog_dispatch",
            "forensic_bloodhound",
            "zero_touch_overlord",
        )
    ] == [
        "Good Boy Dispatch",
        "Automated Patrol",
        "Autonomous Sentinel",
        "Forensic Auditor",
        "Zero-Touch Overlord",
    ]
    assert [
        by_slug[s].title
        for s in (
            "onto_the_agility_mat",
            "through_the_tunnel",
            "weave_pole_pro",
            "agility_champion",
            "akc_grand_master_flow",
        )
    ] == [
        "First Hook Fired",
        "Pipeline Runner",
        "Gatekeeper Pro",
        "Workflow Maestro",
        "Grandmaster of Flow",
    ]


def test_catalog_parity_with_external_manifest_when_available() -> None:
    """Verify metric keys, card WebP filenames, and titles align with curated MANIFEST.json."""
    manifest_path = Path("/home/adamoutler/meatloaf-kanban-achievements/MANIFEST.json")
    if not manifest_path.is_file():
        pytest.skip("External MANIFEST.json staging pack not mounted on this runner")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["total_cards"] == 28
    assert manifest["total_unlockable_accomplishments"] == 76

    catalog_by_metric: dict[str, list[AchievementSeed]] = {}
    for entry in ACHIEVEMENT_CATALOG:
        catalog_by_metric.setdefault(entry.metric_key, []).append(entry)

    for card in manifest["cards"]:
        metric_key = card["metric_or_rule_key"]
        expected_asset = f"/assets/meatloaf/{Path(card['filename']).with_suffix('.webp').name}"
        entries = catalog_by_metric.get(metric_key, [])
        assert entries, f"Missing catalog entries for manifest metric {metric_key}"
        assert all(e.icon_asset_path == expected_asset for e in entries)
        expected_titles = [
            part.strip() for part in card["achievement_titles"].split("->") if part.strip()
        ]
        assert len(entries) == len(expected_titles)


def test_verify_meatloaf_assets_passes_on_repo_assets(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify production catalog and 28 WebP assets pass all checks cleanly."""
    errors = verifier.verify_catalog_and_assets()
    assert errors == []
    assert verifier.main([]) == 0
    captured = capsys.readouterr()
    assert "OK: verified 76 achievement definitions and 28 1:1 WebP assets" in captured.out


def test_verify_cli_usage_and_custom_public_dir(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify CLI handles custom --public-dir and invalid arguments."""
    public_dir = _copy_valid_public_dir(tmp_path)
    assert verifier.main(["--public-dir", str(public_dir)]) == 0
    assert verifier.main(["--bad-flag"]) == 2
    captured = capsys.readouterr()
    assert "Usage:" in captured.err


async def test_seed_achievement_definitions_idempotent_upsert() -> None:
    """Verify seed helper upserts all 76 rows and runs progressive unlock reconciliation."""
    fake_session = AsyncMock()
    count = await seed_achievement_definitions(fake_session)
    assert count == 76
    assert fake_session.execute.await_count == 4

    upsert_call = fake_session.execute.await_args_list[0]
    sql_stmt = str(upsert_call.args[0])
    params_list: list[dict[str, Any]] = upsert_call.args[1]
    assert "INSERT INTO achievement_definitions" in sql_stmt
    assert "ON CONFLICT (slug) DO UPDATE" in sql_stmt
    assert len(params_list) == 76
    assert len({row["slug"] for row in params_list}) == 76
    assert all(isinstance(row["criteria_rule"], str) for row in params_list)

    delete_stmt = str(fake_session.execute.await_args_list[1].args[0])
    backfill_stmt = str(fake_session.execute.await_args_list[2].args[0])
    strip_pins_stmt = str(fake_session.execute.await_args_list[3].args[0])
    assert "DELETE FROM public.user_achievements" in delete_stmt
    assert "INSERT INTO public.user_achievements" in backfill_stmt
    assert "UPDATE public.user_preferences" in strip_pins_stmt

    no_reconcile_session = AsyncMock()
    assert await seed_achievement_definitions(no_reconcile_session, reconcile_unlocks=False) == 76
    no_reconcile_session.execute.assert_awaited_once()

    empty_session = AsyncMock()
    assert await seed_achievement_definitions(empty_session, catalog=()) == 0
    empty_session.execute.assert_not_called()


def test_parse_webp_dimensions_formats_and_errors() -> None:
    """Verify VP8, VP8L, and VP8X parsing plus rejection of corrupt headers."""
    assert verifier.parse_webp_dimensions(_make_vp8_webp(512, 512)) == (512, 512)
    assert verifier.parse_webp_dimensions(_make_vp8l_webp(256, 256)) == (256, 256)
    assert verifier.parse_webp_dimensions(_make_vp8x_webp(128, 128)) == (128, 128)

    with pytest.raises(ValueError, match="too short"):
        verifier.parse_webp_dimensions(b"RIFF")

    with pytest.raises(ValueError, match="magic header"):
        verifier.parse_webp_dimensions(b"NOT_A_WEBP_HEADER_00000000000000")

    bad_riff = b"RIFF" + struct.pack("<I", 999999) + b"WEBP" + b"VP8 " + b"\x00" * 20
    with pytest.raises(ValueError, match="Corrupt RIFF"):
        verifier.parse_webp_dimensions(bad_riff)

    bad_vp8 = b"RIFF" + struct.pack("<I", 20) + b"WEBP" + b"VP8 " + b"\x00" * 18
    with pytest.raises(ValueError, match="VP8 keyframe"):
        verifier.parse_webp_dimensions(bad_vp8)

    bad_vp8l = b"RIFF" + struct.pack("<I", 20) + b"WEBP" + b"VP8L" + b"\x00" * 18
    with pytest.raises(ValueError, match="VP8L"):
        verifier.parse_webp_dimensions(bad_vp8l)

    bad_vp8x = b"RIFF" + struct.pack("<I", 17) + b"WEBP" + b"VP8X" + b"\x00" * 9
    with pytest.raises(ValueError, match="VP8X"):
        verifier.parse_webp_dimensions(bad_vp8x)

    bad_chunk = b"RIFF" + struct.pack("<I", 20) + b"WEBP" + b"ANIM" + b"\x00" * 18
    with pytest.raises(ValueError, match="Unsupported WebP chunk"):
        verifier.parse_webp_dimensions(bad_chunk)

    zero_dim = _make_vp8_webp(0, 512)
    with pytest.raises(ValueError, match="Invalid WebP dimensions"):
        verifier.parse_webp_dimensions(zero_dim)


def test_negative_missing_corrupt_oversize_and_non_square_assets(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify negative detection for missing, corrupt, oversize, and non-square assets."""
    # 1. Missing assets directory
    errors_missing_dir = verifier.verify_catalog_and_assets(public_dir=tmp_path)
    assert any("assets directory missing" in e for e in errors_missing_dir)

    # 2. Missing single file
    public_dir = _copy_valid_public_dir(tmp_path)
    target = public_dir / "assets" / "meatloaf" / "01-first-kanban-thrill.webp"
    target.unlink()
    errors_missing = verifier.verify_catalog_and_assets(public_dir=public_dir)
    assert any("Expected 28 WebP files" in e for e in errors_missing)
    assert any("Missing referenced WebP asset" in e for e in errors_missing)

    # 3. Corrupt WebP payload
    target.write_bytes(b"corrupt non-webp bytes" * 4)
    errors_corrupt = verifier.verify_catalog_and_assets(public_dir=public_dir)
    assert any("Corrupt WebP asset" in e for e in errors_corrupt)
    assert verifier.main(["--public-dir", str(public_dir)]) == 1
    assert "ERROR:" in capsys.readouterr().err

    # 4. Non-square WebP (128x64)
    with Image.new("RGB", (128, 64), color=(20, 40, 60)) as non_sq:
        non_sq.save(target, format="WEBP", quality=80)
    errors_nonsquare = verifier.verify_catalog_and_assets(public_dir=public_dir)
    assert any("not 1:1 square" in e for e in errors_nonsquare)

    # 4b. Below 512px square WebP (256x256)
    with Image.new("RGB", (256, 256), color=(20, 40, 60)) as small_sq:
        small_sq.save(target, format="WEBP", quality=80)
    errors_too_small = verifier.verify_catalog_and_assets(public_dir=public_dir)
    assert any("resolution below 512px" in e for e in errors_too_small)

    # 5. Oversize WebP (> 122880 bytes)
    with Image.new("RGB", (512, 512), color=(20, 40, 60)) as sq:
        sq.save(target, format="WEBP", quality=80)
    oversize_errors = verifier.verify_catalog_and_assets(public_dir=public_dir, max_bytes=100)
    assert any("exceeds 100 byte cap" in e for e in oversize_errors)


def test_negative_catalog_entry_validation(tmp_path: Path) -> None:
    """Verify catalog validator catches duplicate slugs, bad rarities, and invalid tiers."""
    public_dir = _copy_valid_public_dir(tmp_path)

    with pytest.raises(ValueError, match="exactly 5 tiers"):
        _build_series(
            _SeriesSpec(
                series_slug="bad_series",
                category="milestone",
                icon_asset_path="/assets/meatloaf/02-sniff-test-reader.webp",
                metric_key="m",
                actor_channel="human",
                description_template="{threshold}",
                tiers=(("only_one", "Only One", 1),),
            )
        )

    bad_entry = AchievementSeed(
        slug="BAD SLUG!",
        series_slug="dup_series",
        tier=9,
        title="   ",
        description="",
        category="milestone",
        rarity="mythic",  # type: ignore[arg-type]
        icon_asset_path="/assets/meatloaf/../escape.webp",
        metric_key="x",
        actor_channel="bot",  # type: ignore[arg-type]
        threshold_value=0,
    )
    dup_series = AchievementSeed(
        slug="valid_slug",
        series_slug="dup_series",
        tier=1,
        title="Valid",
        description="Valid desc",
        category="milestone",
        rarity="common",
        icon_asset_path="/assets/meatloaf/01-first-kanban-thrill.webp",
        metric_key="x",
        actor_channel="human",
        threshold_value=1,
    )
    bad_single = AchievementSeed(
        slug="valid_slug",
        series_slug=None,
        tier=2,
        title="Valid 2",
        description="Valid desc 2",
        category="milestone",
        rarity="common",
        icon_asset_path="/wrong/path.png",
        metric_key="x",
        actor_channel="human",
        threshold_value=1,
    )

    errors = verifier.verify_catalog_and_assets(
        public_dir=public_dir,
        catalog=[bad_entry, dup_series, dup_series, bad_single],
    )
    joined = "\n".join(errors)
    assert "Expected 76 catalog entries" in joined
    assert "Duplicate achievement slugs" in joined
    assert "Invalid slug format" in joined
    assert "Invalid rarity" in joined
    assert "Invalid actor_channel" in joined
    assert "Threshold must be > 0" in joined
    assert "Blank title" in joined
    assert "Blank description" in joined
    assert "Unsafe asset path traversal" in joined
    assert "Invalid tier for series" in joined
    assert "Duplicate (series_slug, tier) pair" in joined
    assert "Single-shot milestone" in joined
    assert "Invalid icon_asset_path" in joined


def test_seed_cli_entrypoints(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify CLI seed-achievements and catalog main() using real asyncio.run."""
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    cli_db.register_db_subparsers(sub)

    for var in ("KANBAN_MIGRATOR_DATABASE_URL", "DATABASE_URL", "KB_DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    assert cat_mod.main() == 1
    assert "Missing" in capsys.readouterr().err

    parsed_missing = parser.parse_args(["db", "seed-achievements"])
    assert parsed_missing.func(parsed_missing) == 1
    assert "Missing" in capsys.readouterr().err

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u@h/d")
    with patch.object(cat_mod, "seed_achievement_definitions_from_url", AsyncMock(return_value=76)):
        assert cat_mod.main() == 0
        assert "Seeded 76" in capsys.readouterr().out

    with patch.object(cli_db, "seed_achievement_definitions_from_url", AsyncMock(return_value=76)):
        parsed_json = parser.parse_args(
            ["db", "seed-achievements", "--db-url", "pg://x", "--json-out"]
        )
        assert parsed_json.func(parsed_json) == 0
        assert json.loads(capsys.readouterr().out) == {"seeded": 76}
        parsed_text = parser.parse_args(["db", "seed-achievements", "--db-url", "pg://x"])
        assert parsed_text.func(parsed_text) == 0
        assert "Seeded 76" in capsys.readouterr().out


async def test_seed_from_url_and_startup_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify seed_achievement_definitions_from_url and startup catalog seeder."""
    fake_session = AsyncMock()
    fake_session_ctx = MagicMock()
    fake_session_ctx.__aenter__ = AsyncMock(return_value=fake_session)
    fake_session_ctx.__aexit__ = AsyncMock(return_value=False)
    fake_engine = MagicMock(spec=AsyncEngine)
    fake_engine.dispose = AsyncMock()

    with (
        patch.object(cat_mod, "create_async_engine", return_value=fake_engine),
        patch.object(cat_mod, "async_sessionmaker", return_value=lambda: fake_session_ctx),
    ):
        count = await cat_mod.seed_achievement_definitions_from_url("postgresql+asyncpg://u@h/d")
        assert count == 76
        fake_session.commit.assert_awaited_once()
        fake_engine.dispose.assert_awaited_once()

    await app_mod._seed_achievement_catalog_on_startup(MagicMock(_engine=MagicMock()))  # noqa: SLF001

    mock_engine = MagicMock(spec=AsyncEngine)
    monkeypatch.setenv("KANBAN_MIGRATOR_DATABASE_URL", "postgresql+asyncpg://mig@h/d")
    migrator_seed = AsyncMock(return_value=76)
    with patch.object(app_mod, "seed_achievement_definitions_from_url", migrator_seed):
        await app_mod._seed_achievement_catalog_on_startup(MagicMock(_engine=mock_engine))  # noqa: SLF001
        migrator_seed.assert_awaited_once_with("postgresql+asyncpg://mig@h/d")

    monkeypatch.delenv("KANBAN_MIGRATOR_DATABASE_URL", raising=False)
    fallback_session = AsyncMock()
    fallback_ctx = MagicMock()
    fallback_ctx.__aenter__ = AsyncMock(return_value=fallback_session)
    fallback_ctx.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(app_mod, "AsyncSession", return_value=fallback_ctx),
        patch.object(app_mod, "seed_achievement_definitions", AsyncMock(return_value=76)),
    ):
        await app_mod._seed_achievement_catalog_on_startup(MagicMock(_engine=mock_engine))  # noqa: SLF001
        fallback_session.commit.assert_awaited_once()
