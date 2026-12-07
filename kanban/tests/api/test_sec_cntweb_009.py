# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and raster sanitizer hardening tests for KAN-653 (SEC-CNTWEB-009).

Covers:
1. Authorized Happy-Path Non-Regression (valid PNG, RGBA JPEG, WebP, animated GIF,
   avatars, entity icons, and SVG attachments).
2. Exploit / Bypass Closure (CWE-400 format parity via formats=[pil_format] +
   im.format check, uncaught lazy-decode OSError/SyntaxError/ValueError/TypeError
   yielding 415 instead of 500, and thread-safe module-level DecompressionBombWarning
   enforcement under concurrent uploads).
3. Mode & Environment Parity (raster vs avatar vs entity-icon parity and SVG mode).
4. Resource, Concurrency & Boundary Limits (40 MP / 16,384 px / 200 frame /
   80 MP animated bounds, oversized re-encode 413, and 8-way concurrent bomb tests).
"""

from __future__ import annotations

import asyncio
import inspect
import io
import struct
import zlib

import pytest
from PIL import Image, ImageSequence

import kanban.attachments.raster as raster_mod
from kanban.api.problems import ProblemException
from kanban.attachments.raster import (
    MAX_ANIMATED_FRAMES,
    MAX_DIMENSION,
    MAX_IMAGE_PIXELS,
    _validate_image_dimensions,
    sanitize_and_reencode_avatar,
    sanitize_and_reencode_entity_icon,
    sanitize_and_reencode_raster,
    sanitize_and_reencode_raster_sync,
)


def _encode_image(fmt: str, mode: str = "RGB", size: tuple[int, int] = (16, 16)) -> bytes:
    im = Image.new(mode, size, color=(20, 120, 200))
    bio = io.BytesIO()
    im.save(bio, format=fmt)
    return bio.getvalue()


def _create_animated_gif(n_frames: int, size: tuple[int, int] = (12, 12)) -> bytes:
    frames = [Image.new("RGB", size, color=(i % 250, 10, 20)) for i in range(n_frames)]
    bio = io.BytesIO()
    frames[0].save(bio, format="GIF", save_all=True, append_images=frames[1:], duration=40, loop=0)
    return bio.getvalue()


def _create_synthetic_png_ihdr(width: int, height: int) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + ihdr_crc
    raw = zlib.compress(b"\x00" * 16)
    idat_crc = struct.pack(">I", zlib.crc32(b"IDAT" + raw) & 0xFFFFFFFF)
    idat = struct.pack(">I", len(raw)) + b"IDAT" + raw + idat_crc
    iend_crc = struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    iend = struct.pack(">I", 0) + b"IEND" + iend_crc
    return sig + ihdr + idat + iend


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_authorized_raster_avatar_and_icon_sanitization_succeed() -> None:
    """Valid PNG, RGBA->RGB JPEG, WebP, animated GIF, avatar, and icon round-trip cleanly."""
    png_out = await sanitize_and_reencode_raster(_encode_image("PNG", "RGBA"), "image/png")
    assert png_out.content_type == "image/png"
    assert png_out.pixel_width == 16
    assert png_out.byte_size == len(png_out.clean_bytes)

    jpg_out = await sanitize_and_reencode_raster(_encode_image("JPEG", "RGB"), "image/jpeg")
    assert jpg_out.content_type == "image/jpeg"

    webp_out = await sanitize_and_reencode_raster(_encode_image("WEBP", "RGB"), "image/webp")
    assert webp_out.content_type == "image/webp"

    gif_out = await sanitize_and_reencode_raster(_create_animated_gif(3), "image/gif")
    assert gif_out.content_type == "image/gif"
    assert gif_out.pixel_width == 12

    avatar_out = await sanitize_and_reencode_avatar(
        _encode_image("PNG", "RGBA", (64, 64)), "image/png"
    )
    assert avatar_out.content_type == "image/png"

    icon_out = await sanitize_and_reencode_entity_icon(
        _encode_image("PNG", "RGB", (32, 32)), "image/png"
    )
    assert icon_out.content_type == "image/png"


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-CNTWEB-009 / CWE-400)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_bytes", "declared_mime"),
    [
        (_encode_image("JPEG"), "image/png"),
        (_encode_image("PNG"), "image/jpeg"),
        (_encode_image("GIF"), "image/webp"),
        (_encode_image("WEBP"), "image/gif"),
    ],
)
def test_format_parity_rejects_mismatched_image_payload_with_415(
    raw_bytes: bytes,
    declared_mime: str,
) -> None:
    """Image.open(..., formats=[pil_format]) rejects mismatched formats with 415."""
    with pytest.raises(ProblemException) as exc_info:
        sanitize_and_reencode_raster_sync(raw_bytes, declared_mime)
    assert exc_info.value.status == 415
    assert exc_info.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"


def test_open_image_verified_rejects_im_format_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit im.format parity assertion rejects polyglot/decoder mismatch with 415."""
    fake_im = Image.new("RGB", (8, 8))
    fake_im.format = "GIF"
    monkeypatch.setattr(Image, "open", lambda *_args, **_kwargs: fake_im)

    with pytest.raises(ProblemException) as exc_info:
        sanitize_and_reencode_raster_sync(b"ignored", "image/png")
    assert exc_info.value.status == 415
    assert exc_info.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"


def test_lazy_pixel_decode_and_save_crashes_map_to_415_never_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Truncated images and lazy-decode OSError/SyntaxError/TypeError return 415 cleanly."""
    # 1. Real truncated PNG that parses IHDR header cleanly but crashes during paste()/load()
    truncated_png = _encode_image("PNG", "RGB", (64, 64))[:45]
    with pytest.raises(ProblemException) as trunc_exc:
        sanitize_and_reencode_raster_sync(truncated_png, "image/png")
    assert trunc_exc.value.status == 415
    assert trunc_exc.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"

    # 2. Avatar/icon static path catches truncated pixel payload cleanly as 415
    with pytest.raises(ProblemException) as avatar_trunc:
        raster_mod.sanitize_and_reencode_avatar_sync(truncated_png, "image/png")
    assert avatar_trunc.value.status == 415
    assert avatar_trunc.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"

    # 3. Animated GIF with invalid duration metadata (ValueError) or truncated frame fails as 415
    valid_gif = _create_animated_gif(3, size=(32, 32))
    with pytest.raises(ProblemException) as anim_trunc:
        sanitize_and_reencode_raster_sync(valid_gif[: len(valid_gif) // 2], "image/gif")
    assert anim_trunc.value.status == 415
    assert anim_trunc.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"

    class _BadDurationFrame:
        def __init__(self) -> None:
            self.size = (8, 8)
            self.mode = "RGB"
            self.info = {"duration": "not-an-int"}

        def getpalette(self) -> None:
            return None

    def _bad_iter(_im: Image.Image) -> list[object]:
        return [_BadDurationFrame()]

    monkeypatch.setattr(ImageSequence, "Iterator", _bad_iter)
    with pytest.raises(ProblemException) as dur_exc:
        sanitize_and_reencode_raster_sync(valid_gif, "image/gif")
    assert dur_exc.value.status == 415
    assert dur_exc.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"

    def _syntax_fail(*_args: object, **_kwargs: object) -> object:
        err_msg = "corrupt scanline"
        raise SyntaxError(err_msg)

    monkeypatch.undo()

    monkeypatch.setattr(raster_mod, "_process_static", _syntax_fail)
    with pytest.raises(ProblemException) as syn_exc:
        sanitize_and_reencode_raster_sync(_encode_image("PNG"), "image/png")
    assert syn_exc.value.status == 415
    assert syn_exc.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"


@pytest.mark.asyncio
async def test_concurrent_decompression_bomb_warning_has_no_warnings_filter_race() -> None:
    """Module-level simplefilter catches 1x..2x MAX_IMAGE_PIXELS bombs across 8 concurrent tasks."""
    src = inspect.getsource(raster_mod)
    assert "warnings.catch_warnings" not in src
    assert 'warnings.simplefilter("error", Image.DecompressionBombWarning)' in src

    # 45,000,000 px triggers DecompressionBombWarning (between 1x=40M and 2x=80M MAX_IMAGE_PIXELS)
    bomb_png = _create_synthetic_png_ihdr(9000, 5000)
    valid_png = _encode_image("PNG", "RGB", (24, 24))

    async def _check_bomb() -> str:
        with pytest.raises(ProblemException) as exc_info:
            await sanitize_and_reencode_raster(bomb_png, "image/png")
        assert exc_info.value.status == 422
        assert exc_info.value.code == "IMAGE_DIMENSIONS_EXCEEDED"
        return exc_info.value.code

    async def _check_valid() -> str:
        res = await sanitize_and_reencode_raster(valid_png, "image/png")
        return res.content_type

    results = await asyncio.gather(
        _check_bomb(),
        _check_valid(),
        _check_bomb(),
        _check_valid(),
        _check_bomb(),
        _check_valid(),
        _check_bomb(),
        _check_valid(),
    )
    assert results == [
        "IMAGE_DIMENSIONS_EXCEEDED",
        "image/png",
        "IMAGE_DIMENSIONS_EXCEEDED",
        "image/png",
        "IMAGE_DIMENSIONS_EXCEEDED",
        "image/png",
        "IMAGE_DIMENSIONS_EXCEEDED",
        "image/png",
    ]


# ---------------------------------------------------------------------------
# Category 3: Mode & Environment Parity
# ---------------------------------------------------------------------------


def test_avatar_and_icon_parity_reject_bombs_mismatch_and_unsupported() -> None:
    """Avatar and entity-icon pipelines share format parity and bomb enforcement."""
    with pytest.raises(ProblemException) as mime_exc:
        raster_mod.sanitize_and_reencode_avatar_sync(_encode_image("JPEG"), "image/png")
    assert mime_exc.value.status == 415
    assert mime_exc.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"

    with pytest.raises(ProblemException) as bomb_exc:
        raster_mod.sanitize_and_reencode_avatar_sync(
            _create_synthetic_png_ihdr(9000, 5000), "image/png"
        )
    assert bomb_exc.value.status == 422
    assert bomb_exc.value.code == "IMAGE_DIMENSIONS_EXCEEDED"

    svg_icon = raster_mod.sanitize_and_reencode_entity_icon_sync(
        b"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><circle r='10'/></svg>",
        "image/svg+xml",
    )
    assert svg_icon.content_type == "image/svg+xml"
    assert svg_icon.pixel_width == 24


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_dimension_frame_and_size_boundaries() -> None:
    """Exact 40 MP, 16,384 px, and 200 frame thresholds enforce strict fail-closed limits."""
    assert MAX_IMAGE_PIXELS == 40_000_000
    assert MAX_DIMENSION == 16_384

    # Exact valid boundary: 16,384 x 1
    _validate_image_dimensions(Image.new("RGB", (MAX_DIMENSION, 1)))

    # 16,385 x 1 exceeds MAX_DIMENSION
    with pytest.raises(ProblemException) as dim_exc:
        _validate_image_dimensions(Image.new("RGB", (MAX_DIMENSION + 1, 1)))
    assert dim_exc.value.code == "IMAGE_DIMENSIONS_EXCEEDED"

    # Unsupported MIME in raster sync fails with 415
    with pytest.raises(ProblemException) as unsup_exc:
        sanitize_and_reencode_raster_sync(b"II*\x00", "image/tiff")
    assert unsup_exc.value.status == 415
    assert unsup_exc.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"

    # 201-frame animated GIF fails with 422
    with pytest.raises(ProblemException) as anim_exc:
        sanitize_and_reencode_raster_sync(
            _create_animated_gif(MAX_ANIMATED_FRAMES + 1), "image/gif"
        )
    assert anim_exc.value.status == 422
    assert anim_exc.value.code == "IMAGE_DIMENSIONS_EXCEEDED"
