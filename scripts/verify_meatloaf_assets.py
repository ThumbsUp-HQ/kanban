"""Deterministic validator for Meatloaf achievement catalog and 1:1 WebP artwork assets."""

from __future__ import annotations

import re
import struct
import sys
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Final

from database.seeds.achievement_catalog import (
    ACHIEVEMENT_CATALOG,
    ALLOWED_ACTOR_CHANNELS,
    ALLOWED_RARITIES,
    PROGRESSIVE_SERIES_COUNT,
    SINGLE_MILESTONE_COUNT,
    TOTAL_ACHIEVEMENT_COUNT,
    AchievementSeed,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

MAX_WEBP_BYTES: Final[int] = 122_880
MIN_WEBP_DIMENSION: Final[int] = 512
EXPECTED_ASSET_COUNT: Final[int] = 28
_SLUG_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9_-]{1,64}$")
_ASSET_PATH_PREFIX: Final[str] = "/assets/meatloaf/"
_MIN_WEBP_CONTAINER_BYTES: Final[int] = 25
_MIN_RIFF_PAYLOAD_BYTES: Final[int] = 12
_MIN_VP8_BYTES: Final[int] = 30
_MIN_VP8L_BYTES: Final[int] = 25
_MIN_VP8X_BYTES: Final[int] = 30
_VP8_KEYFRAME_SIGNATURE: Final[bytes] = b"\x9d\x01\x2a"
_VP8L_SIGNATURE_BYTE: Final[int] = 0x2F
_MAX_TIER: Final[int] = 5
_CLI_PUBLIC_DIR_ARGC: Final[int] = 2


def default_public_dir() -> Path:
    """Return the default frontend public directory relative to repository root."""
    repo_root = Path(__file__).resolve().parent.parent
    return repo_root / "kanban" / "web" / "public"


def _parse_vp8(data: bytes) -> tuple[int, int]:
    """Parse lossy VP8 bitstream header dimensions."""
    if len(data) < _MIN_VP8_BYTES or data[23:26] != _VP8_KEYFRAME_SIGNATURE:
        msg = "Invalid VP8 keyframe start code"
        raise ValueError(msg)
    raw_w, raw_h = struct.unpack_from("<HH", data, 26)
    return (raw_w & 0x3FFF, raw_h & 0x3FFF)


def _parse_vp8l(data: bytes) -> tuple[int, int]:
    """Parse lossless VP8L bitstream header dimensions."""
    if len(data) < _MIN_VP8L_BYTES or data[20] != _VP8L_SIGNATURE_BYTE:
        msg = "Invalid VP8L lossless WebP header"
        raise ValueError(msg)
    packed = struct.unpack_from("<I", data, 21)[0]
    return ((packed & 0x3FFF) + 1, ((packed >> 14) & 0x3FFF) + 1)


def _parse_vp8x(data: bytes) -> tuple[int, int]:
    """Parse extended VP8X chunk canvas dimensions."""
    if len(data) < _MIN_VP8X_BYTES:
        msg = "Truncated VP8X extended WebP header"
        raise ValueError(msg)
    width = int.from_bytes(data[24:27], "little") + 1
    height = int.from_bytes(data[27:30], "little") + 1
    return (width, height)


def parse_webp_dimensions(data: bytes) -> tuple[int, int]:
    """Validate WebP RIFF magic header and extract (width, height) pixel dimensions."""
    if len(data) < _MIN_WEBP_CONTAINER_BYTES:
        msg = f"WebP payload too short ({len(data)} bytes)"
        raise ValueError(msg)

    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        msg = "Invalid WebP RIFF/WEBP magic header"
        raise ValueError(msg)

    riff_size = struct.unpack_from("<I", data, 4)[0]
    if riff_size + 8 > len(data) or riff_size < _MIN_RIFF_PAYLOAD_BYTES:
        msg = f"Corrupt RIFF chunk length ({riff_size} for {len(data)} file bytes)"
        raise ValueError(msg)

    chunk_fourcc = data[12:16]
    if chunk_fourcc == b"VP8 ":
        width, height = _parse_vp8(data)
    elif chunk_fourcc == b"VP8L":
        width, height = _parse_vp8l(data)
    elif chunk_fourcc == b"VP8X":
        width, height = _parse_vp8x(data)
    else:
        msg = f"Unsupported WebP chunk type: {chunk_fourcc!r}"
        raise ValueError(msg)

    if width <= 0 or height <= 0:
        msg = f"Invalid WebP dimensions: {width}x{height}"
        raise ValueError(msg)
    return (width, height)


def _validate_entry_fields(entry: AchievementSeed, errors: list[str]) -> str | None:
    """Validate scalar fields of a single AchievementSeed and return valid asset path."""
    if not _SLUG_PATTERN.match(entry.slug):
        errors.append(f"Invalid slug format: {entry.slug!r}")
    if entry.rarity not in ALLOWED_RARITIES:
        errors.append(f"Invalid rarity for {entry.slug}: {entry.rarity!r}")
    if entry.actor_channel not in ALLOWED_ACTOR_CHANNELS:
        errors.append(f"Invalid actor_channel for {entry.slug}: {entry.actor_channel!r}")
    if entry.threshold_value <= 0:
        errors.append(f"Threshold must be > 0 for {entry.slug}: {entry.threshold_value}")
    if not entry.title.strip():
        errors.append(f"Blank title for {entry.slug}")
    if not entry.description.strip():
        errors.append(f"Blank description for {entry.slug}")
    if not entry.icon_asset_path.startswith(_ASSET_PATH_PREFIX) or not (
        entry.icon_asset_path.endswith(".webp")
    ):
        errors.append(f"Invalid icon_asset_path for {entry.slug}: {entry.icon_asset_path!r}")
        return None
    return entry.icon_asset_path


def _validate_tier_membership(
    entry: AchievementSeed,
    seen_series_tiers: set[tuple[str, int]],
    errors: list[str],
) -> None:
    """Validate series_slug and tier pairing constraints for one catalog entry."""
    if entry.series_slug is None:
        if entry.tier is not None:
            errors.append(f"Single-shot milestone {entry.slug} must have tier=None")
        return

    if entry.tier is None or not (1 <= entry.tier <= _MAX_TIER):
        errors.append(f"Invalid tier for series {entry.slug}: {entry.tier!r}")
        return

    pair = (entry.series_slug, entry.tier)
    if pair in seen_series_tiers:
        errors.append(f"Duplicate (series_slug, tier) pair: {pair}")
    seen_series_tiers.add(pair)


def _validate_catalog_entries(
    catalog: Sequence[AchievementSeed],
    errors: list[str],
) -> set[str]:
    """Validate all 76 catalog definitions and return referenced asset paths."""
    if len(catalog) != TOTAL_ACHIEVEMENT_COUNT:
        errors.append(f"Expected {TOTAL_ACHIEVEMENT_COUNT} catalog entries, found {len(catalog)}")

    slug_counts = Counter(entry.slug for entry in catalog)
    duplicate_slugs = sorted(slug for slug, count in slug_counts.items() if count > 1)
    if duplicate_slugs:
        errors.append(f"Duplicate achievement slugs: {', '.join(duplicate_slugs)}")

    series_keys = {entry.series_slug for entry in catalog if entry.series_slug is not None}
    single_count = sum(1 for entry in catalog if entry.series_slug is None)
    if len(series_keys) != PROGRESSIVE_SERIES_COUNT:
        errors.append(
            f"Expected {PROGRESSIVE_SERIES_COUNT} progressive series, found {len(series_keys)}"
        )
    if single_count != SINGLE_MILESTONE_COUNT:
        errors.append(
            f"Expected {SINGLE_MILESTONE_COUNT} single-shot/secret entries, found {single_count}"
        )

    seen_series_tiers: set[tuple[str, int]] = set()
    referenced_assets: set[str] = set()

    for entry in catalog:
        asset_path = _validate_entry_fields(entry, errors)
        if asset_path is not None:
            referenced_assets.add(asset_path)
        _validate_tier_membership(entry, seen_series_tiers, errors)

    return referenced_assets


def _validate_single_asset(
    asset_path: str,
    assets_dir: Path,
    max_bytes: int,
    errors: list[str],
) -> None:
    """Validate existence, byte cap, WebP header, and 1:1 square aspect ratio for one asset."""
    rel_name = asset_path.removeprefix(_ASSET_PATH_PREFIX)
    if "/" in rel_name or "\\" in rel_name or ".." in rel_name:
        errors.append(f"Unsafe asset path traversal detected: {asset_path}")
        return

    file_path = assets_dir / rel_name
    if not file_path.is_file():
        errors.append(f"Missing referenced WebP asset: {file_path}")
        return

    file_size = file_path.stat().st_size
    if file_size > max_bytes:
        errors.append(
            f"WebP asset exceeds {max_bytes} byte cap: {file_path.name} ({file_size} bytes)"
        )

    try:
        width, height = parse_webp_dimensions(file_path.read_bytes())
    except ValueError as exc:
        errors.append(f"Corrupt WebP asset {file_path.name}: {exc}")
        return

    if width != height:
        errors.append(f"WebP asset is not 1:1 square ({width}x{height}): {file_path.name}")
    elif width < MIN_WEBP_DIMENSION:
        errors.append(
            f"WebP asset resolution below {MIN_WEBP_DIMENSION}px ({width}x{height}): "
            f"{file_path.name}"
        )


def verify_catalog_and_assets(
    *,
    public_dir: Path | None = None,
    catalog: Sequence[AchievementSeed] | None = None,
    max_bytes: int = MAX_WEBP_BYTES,
) -> list[str]:
    """Validate achievement catalog parity and WebP artwork integrity.

    Returns a list of error strings; an empty list indicates full pass.
    """
    resolved_public_dir = default_public_dir() if public_dir is None else public_dir
    resolved_catalog = ACHIEVEMENT_CATALOG if catalog is None else catalog
    errors: list[str] = []

    referenced_assets = _validate_catalog_entries(resolved_catalog, errors)

    assets_dir = resolved_public_dir / "assets" / "meatloaf"
    if not assets_dir.is_dir():
        errors.append(f"Meatloaf assets directory missing: {assets_dir}")
        return errors

    webp_files = sorted(assets_dir.glob("*.webp"))
    if len(webp_files) != EXPECTED_ASSET_COUNT:
        errors.append(
            f"Expected {EXPECTED_ASSET_COUNT} WebP files in {assets_dir}, found {len(webp_files)}"
        )

    asset_paths_to_check = set(referenced_assets)
    for webp_file in webp_files:
        asset_paths_to_check.add(f"{_ASSET_PATH_PREFIX}{webp_file.name}")

    for asset_path in sorted(asset_paths_to_check):
        _validate_single_asset(asset_path, assets_dir, max_bytes, errors)

    return errors


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for verifying Meatloaf catalog and WebP assets."""
    args = list(sys.argv[1:] if argv is None else argv)
    public_dir: Path | None = None
    if args:
        if len(args) == _CLI_PUBLIC_DIR_ARGC and args[0] == "--public-dir":
            public_dir = Path(args[1])
        else:
            sys.stderr.write(
                "Usage: python -m scripts.verify_meatloaf_assets [--public-dir PATH]\n"
            )
            return 2

    errors = verify_catalog_and_assets(public_dir=public_dir)
    if errors:
        for err in errors:
            sys.stderr.write(f"ERROR: {err}\n")
        return 1

    sys.stdout.write(
        f"OK: verified {TOTAL_ACHIEVEMENT_COUNT} achievement definitions and "
        f"{EXPECTED_ASSET_COUNT} 1:1 WebP assets (<= {MAX_WEBP_BYTES} bytes).\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
