"""Decompression-bomb guards, EXIF/XMP/IPTC stripping, and raster re-encoding (S5.4)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterator

import anyio.to_thread
import defusedxml.ElementTree as DefusedET
from PIL import Image, ImageSequence

from kanban.api.problems import ProblemException
from kanban.attachments.sniff import MAX_ATTACHMENT_BYTES
from kanban.content.svg_dag import SvgSanitizeError
from kanban.content.svg_sanitizer import DEFAULT_MAX_SVG_BYTES, sanitize_svg

MAX_IMAGE_PIXELS: Final[int] = 40_000_000  # 40 MP exact
MAX_DIMENSION: Final[int] = 16_384  # 16,384 px max width or height
MAX_ANIMATED_FRAMES: Final[int] = 200  # 200 frames max
MAX_ANIMATED_TOTAL_PIXELS: Final[int] = 80_000_000  # 80 MP total area across frames

MAX_AVATAR_IMAGE_PIXELS: Final[int] = 16_000_000  # 16 MP exact
MAX_AVATAR_DIMENSION: Final[int] = 4096  # 4096 px max width or height
MAX_AVATAR_DOWNSCALE_DIMENSION: Final[int] = 1024  # 1024 px max downscale dimension
MAX_ENTITY_ICON_DIMENSION: Final[int] = 512  # 512 px max downscale dimension for entity icons
MAX_ENTITY_ICON_BYTES: Final[int] = 2 * 1024 * 1024  # 2 MiB exact
ALLOWED_AVATAR_PIL_FORMATS: Final[dict[str, str]] = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/webp": "WEBP",
}

# Set Pillow library cap and enforce DecompressionBombWarning as exception at import time
# (never mutate global warnings.filters inside thread pool workers; SEC-CNTWEB-009).
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
warnings.simplefilter("error", Image.DecompressionBombWarning)

_RASTER_SEMAPHORE = asyncio.Semaphore(4)

PIL_FORMAT_MAP: Final[dict[str, str]] = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/webp": "WEBP",
    "image/gif": "GIF",
    "image/avif": "AVIF",
}


@dataclass(frozen=True, slots=True)
class ProcessedAttachment:
    """Sanitized attachment metadata and clean byte payload."""

    clean_bytes: bytes
    byte_size: int
    pixel_width: int | None
    pixel_height: int | None
    content_type: str
    blob_sha256: bytes


_SVG_PX_DIM_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*$",
    re.IGNORECASE,
)


def _parse_svg_px_dimension(raw: str) -> int | None:
    """Parse numeric or px SVG dimension returning positive integer pixels."""
    match = _SVG_PX_DIM_RE.match(raw)
    if match is None:
        return None
    val = float(match.group(1))
    if val <= 0:
        return None
    return max(1, round(val))


def _process_svg(raw_bytes: bytes) -> ProcessedAttachment:
    """Sanitize SVG XML, enforce 2 MiB byte size, and extract px/viewBox dimensions."""
    if len(raw_bytes) > DEFAULT_MAX_SVG_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail=f"SVG attachment exceeds maximum {DEFAULT_MAX_SVG_BYTES} bytes",
        )

    try:
        clean_svg_str = sanitize_svg(raw_bytes, max_bytes=DEFAULT_MAX_SVG_BYTES)
    except SvgSanitizeError as exc:
        raise ProblemException(
            code="SVG_UNSAFE",
            status=422,
            title="Unsafe SVG Content",
            detail=str(exc),
        ) from exc

    clean_bytes = clean_svg_str.encode("utf-8")
    if len(clean_bytes) > DEFAULT_MAX_SVG_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail=f"Sanitized SVG exceeds maximum {DEFAULT_MAX_SVG_BYTES} bytes",
        )

    pixel_w: int | None = None
    pixel_h: int | None = None
    try:
        root = DefusedET.fromstring(clean_svg_str)
        pixel_w = _parse_svg_px_dimension(root.get("width", ""))
        pixel_h = _parse_svg_px_dimension(root.get("height", ""))
        if pixel_w is None or pixel_h is None:
            vb_parts = [p for p in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if p]
            viewbox_parts_count = 4
            if len(vb_parts) == viewbox_parts_count:
                vb_w = _parse_svg_px_dimension(vb_parts[2])
                vb_h = _parse_svg_px_dimension(vb_parts[3])
                if pixel_w is None and vb_w is not None:
                    pixel_w = vb_w
                if pixel_h is None and vb_h is not None:
                    pixel_h = vb_h
    except Exception:  # noqa: BLE001, S110
        pass

    return ProcessedAttachment(
        clean_bytes=clean_bytes,
        byte_size=len(clean_bytes),
        pixel_width=pixel_w,
        pixel_height=pixel_h,
        content_type="image/svg+xml",
        blob_sha256=hashlib.sha256(clean_bytes).digest(),
    )


def _validate_image_dimensions(im: Image.Image) -> None:
    """Enforce header dimension limits against decompression bombs."""
    width, height = im.size
    total_pixels = width * height

    if (
        total_pixels > MAX_IMAGE_PIXELS
        or width > MAX_DIMENSION
        or height > MAX_DIMENSION
        or width <= 0
        or height <= 0
    ):
        raise ProblemException(
            code="IMAGE_DIMENSIONS_EXCEEDED",
            status=422,
            title="Image Dimensions Exceeded",
            detail=(
                f"Image dimensions ({width}x{height} = {total_pixels} px) exceed limits "
                f"(max {MAX_IMAGE_PIXELS} px, max dimension {MAX_DIMENSION} px)"
            ),
        )


def _process_animated(
    im: Image.Image,
    pil_format: str,
    content_type: str,
) -> ProcessedAttachment:
    """Re-encode multi-frame animated media stripping all frame metadata."""
    n_frames = int(getattr(im, "n_frames", 1))
    if n_frames > MAX_ANIMATED_FRAMES:
        raise ProblemException(
            code="IMAGE_DIMENSIONS_EXCEEDED",
            status=422,
            title="Image Dimensions Exceeded",
            detail=f"Animated image contains {n_frames} frames (max {MAX_ANIMATED_FRAMES})",
        )

    total_anim_area = 0
    frames: list[Image.Image] = []
    durations: list[int] = []

    for idx, frame in enumerate(ImageSequence.Iterator(im)):
        if idx >= MAX_ANIMATED_FRAMES:
            raise ProblemException(
                code="IMAGE_DIMENSIONS_EXCEEDED",
                status=422,
                title="Image Dimensions Exceeded",
                detail=f"Animated image exceeds {MAX_ANIMATED_FRAMES} frames",
            )
        fw, fh = frame.size
        total_anim_area += fw * fh
        if total_anim_area > MAX_ANIMATED_TOTAL_PIXELS:
            raise ProblemException(
                code="IMAGE_DIMENSIONS_EXCEEDED",
                status=422,
                title="Image Dimensions Exceeded",
                detail=(
                    f"Total animated area ({total_anim_area} px) "
                    f"exceeds {MAX_ANIMATED_TOTAL_PIXELS} px"
                ),
            )

        clean_frame = Image.new(frame.mode, frame.size)
        palette = frame.getpalette()
        if frame.mode == "P" and palette is not None:
            clean_frame.putpalette(palette)
        clean_frame.paste(frame)
        frames.append(clean_frame)
        durations.append(int(frame.info.get("duration", 100)))

    out_bio = io.BytesIO()
    save_kwargs: dict[str, object] = {
        "save_all": True,
        "append_images": frames[1:] if len(frames) > 1 else [],
        "duration": durations,
        "loop": int(im.info.get("loop", 0)),
    }
    frames[0].save(out_bio, format=pil_format, **save_kwargs)
    clean_bytes = out_bio.getvalue()

    if len(clean_bytes) > MAX_ATTACHMENT_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail=f"Re-encoded image exceeds maximum {MAX_ATTACHMENT_BYTES} bytes",
        )

    return ProcessedAttachment(
        clean_bytes=clean_bytes,
        byte_size=len(clean_bytes),
        pixel_width=im.width,
        pixel_height=im.height,
        content_type=content_type,
        blob_sha256=hashlib.sha256(clean_bytes).digest(),
    )


def _process_static(
    im: Image.Image,
    pil_format: str,
    content_type: str,
) -> ProcessedAttachment:
    """Re-encode single-frame raster media into a pristine image matrix."""
    clean_mode = im.mode
    if pil_format == "JPEG" and clean_mode not in ("RGB", "L"):
        clean_mode = "RGB"

    clean_im = Image.new(clean_mode, im.size)
    palette = im.getpalette()
    if clean_mode == "P" and palette is not None:
        clean_im.putpalette(palette)

    clean_im.paste(im)

    out_bio = io.BytesIO()
    if pil_format == "JPEG":
        clean_im.save(out_bio, format="JPEG", quality=95, optimize=True)
    elif pil_format == "PNG":
        clean_im.save(out_bio, format="PNG", optimize=True)
    elif pil_format in ("WEBP", "AVIF"):
        clean_im.save(out_bio, format=pil_format, quality=95)
    elif pil_format == "GIF":
        clean_im.save(out_bio, format="GIF")
    else:
        clean_im.save(out_bio, format=pil_format)

    clean_bytes = out_bio.getvalue()

    if len(clean_bytes) > MAX_ATTACHMENT_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail=f"Re-encoded image exceeds maximum {MAX_ATTACHMENT_BYTES} bytes",
        )

    return ProcessedAttachment(
        clean_bytes=clean_bytes,
        byte_size=len(clean_bytes),
        pixel_width=im.width,
        pixel_height=im.height,
        content_type=content_type,
        blob_sha256=hashlib.sha256(clean_bytes).digest(),
    )


@contextmanager
def _pillow_error_guard() -> Iterator[None]:
    """Translate Pillow bomb and lazy-decode failures into 422/415 ProblemException."""
    try:
        yield
    except ProblemException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ProblemException(
            code="IMAGE_DIMENSIONS_EXCEEDED",
            status=422,
            title="Image Dimensions Exceeded",
            detail="Decompression bomb detected in image payload",
        ) from exc
    except (
        OSError,
        SyntaxError,
        ValueError,
        TypeError,
        EOFError,
        LookupError,
        ArithmeticError,
    ) as exc:
        raise ProblemException(
            code="MIME_MISMATCH_OR_UNSUPPORTED",
            status=415,
            title="Unsupported Media Type",
            detail=f"Corrupt or invalid image payload: {exc}",
        ) from exc


def _open_image_verified(raw_bytes: bytes, pil_format: str) -> Image.Image:
    """Open raw_bytes restricting decoder to pil_format and enforcing im.format parity."""
    bio = io.BytesIO(raw_bytes)
    im = Image.open(bio, formats=[pil_format])
    actual_format = (im.format or "").upper()
    if actual_format != pil_format.upper():
        im.close()
        raise ProblemException(
            code="MIME_MISMATCH_OR_UNSUPPORTED",
            status=415,
            title="Unsupported Media Type",
            detail=(
                f"Image format mismatch: expected {pil_format}, "
                f"decoded {actual_format or 'unknown'}"
            ),
        )
    return im


def sanitize_and_reencode_raster_sync(
    raw_bytes: bytes,
    content_type: str,
) -> ProcessedAttachment:
    """Re-encode and sanitize raster or SVG media dropping 100% of untrusted metadata."""
    if content_type == "image/svg+xml":
        return _process_svg(raw_bytes)

    pil_format = PIL_FORMAT_MAP.get(content_type)
    if not pil_format:
        raise ProblemException(
            code="MIME_MISMATCH_OR_UNSUPPORTED",
            status=415,
            title="Unsupported Media Type",
            detail=f"Unsupported raster media type: {content_type}",
        )

    with _pillow_error_guard(), _open_image_verified(raw_bytes, pil_format) as im:
        _validate_image_dimensions(im)

        is_animated = bool(getattr(im, "is_animated", False))
        n_frames = int(getattr(im, "n_frames", 1))

        if is_animated or n_frames > 1:
            return _process_animated(im, pil_format, content_type)

        return _process_static(im, pil_format, content_type)


async def sanitize_and_reencode_raster(
    raw_bytes: bytes,
    content_type: str,
) -> ProcessedAttachment:
    """Process and sanitize media behind worker thread pool and concurrency semaphore."""
    async with _RASTER_SEMAPHORE:
        return await anyio.to_thread.run_sync(
            sanitize_and_reencode_raster_sync,
            raw_bytes,
            content_type,
        )


def _open_verified_static_image(
    raw_bytes: bytes,
    pil_format: str,
    entity_label: str,
    animated_error_code: str,
    animated_error_title: str,
) -> Image.Image:
    """Open raster image, enforce decompression-bomb/dimension bounds, and reject animation."""
    with _pillow_error_guard():
        im = _open_image_verified(raw_bytes, pil_format)
        width, height = im.size
        total_pixels = width * height
        if (
            total_pixels > MAX_AVATAR_IMAGE_PIXELS
            or width > MAX_AVATAR_DIMENSION
            or height > MAX_AVATAR_DIMENSION
            or width <= 0
            or height <= 0
        ):
            im.close()
            raise ProblemException(
                code="IMAGE_DIMENSIONS_EXCEEDED",
                status=422,
                title="Image Dimensions Exceeded",
                detail=(
                    f"{entity_label} dimensions ({width}x{height} = {total_pixels} px) exceed "
                    f"limits (max {MAX_AVATAR_IMAGE_PIXELS} px, "
                    f"max dimension {MAX_AVATAR_DIMENSION} px)."
                ),
            )

        is_animated = bool(getattr(im, "is_animated", False))
        n_frames = int(getattr(im, "n_frames", 1))
        if is_animated or n_frames > 1:
            im.close()
            raise ProblemException(
                code=animated_error_code,
                status=422,
                title=animated_error_title,
                detail=(
                    f"Only single-frame static PNG, JPEG, and WebP "
                    f"{entity_label.lower()}s are allowed."
                ),
            )
        im.load()
        return im


def _sanitize_single_frame_raster_sync(  # noqa: PLR0913
    raw_bytes: bytes,
    content_type: str,
    *,
    max_downscale_dim: int,
    max_output_bytes: int | None,
    entity_label: str,
    animated_error_code: str,
    animated_error_title: str,
) -> ProcessedAttachment:
    """Re-encode single-frame raster dropping metadata, enforcing bounds, and downscaling."""
    pil_format = ALLOWED_AVATAR_PIL_FORMATS.get(content_type)
    if not pil_format:
        raise ProblemException(
            code="UNSUPPORTED_MEDIA_TYPE",
            status=415,
            title="Unsupported Media Type",
            detail=(
                f"Unsupported {entity_label.lower()} media type: {content_type}. "
                "Only PNG, JPEG, and WebP are allowed."
            ),
        )

    with (
        _pillow_error_guard(),
        _open_verified_static_image(
            raw_bytes,
            pil_format,
            entity_label,
            animated_error_code,
            animated_error_title,
        ) as im,
    ):
        width, height = im.size
        working_im: Image.Image = im
        if width > max_downscale_dim or height > max_downscale_dim:
            working_im = im.copy()
            working_im.thumbnail(
                (max_downscale_dim, max_downscale_dim),
                Image.Resampling.LANCZOS,
            )

        clean_mode = working_im.mode
        if pil_format == "JPEG" and clean_mode not in ("RGB", "L"):
            clean_mode = "RGB"

        clean_im = Image.new(clean_mode, working_im.size)
        palette = working_im.getpalette()
        if clean_mode == "P" and palette is not None:
            clean_im.putpalette(palette)

        clean_im.paste(working_im)

        out_bio = io.BytesIO()
        if pil_format == "JPEG":
            clean_im.save(out_bio, format="JPEG", quality=95, optimize=True)
        elif pil_format == "PNG":
            clean_im.save(out_bio, format="PNG", optimize=True)
        elif pil_format == "WEBP":
            clean_im.save(out_bio, format="WEBP", quality=95)
        else:
            clean_im.save(out_bio, format=pil_format)

        clean_bytes = out_bio.getvalue()
        if max_output_bytes is not None and len(clean_bytes) > max_output_bytes:
            limit_msg = (
                f"Re-encoded {entity_label.lower()} exceeds maximum {max_output_bytes} bytes."
            )
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail=limit_msg,
            )

        return ProcessedAttachment(
            clean_bytes=clean_bytes,
            byte_size=len(clean_bytes),
            pixel_width=clean_im.width,
            pixel_height=clean_im.height,
            content_type=content_type,
            blob_sha256=hashlib.sha256(clean_bytes).digest(),
        )


def sanitize_and_reencode_avatar_sync(
    raw_bytes: bytes,
    content_type: str,
) -> ProcessedAttachment:
    """Re-encode avatar raster dropping metadata, enforcing single-frame, and downscaling."""
    return _sanitize_single_frame_raster_sync(
        raw_bytes,
        content_type,
        max_downscale_dim=MAX_AVATAR_DOWNSCALE_DIMENSION,
        max_output_bytes=None,
        entity_label="Avatar",
        animated_error_code="ANIMATED_AVATAR_NOT_ALLOWED",
        animated_error_title="Animated Avatar Not Allowed",
    )


async def sanitize_and_reencode_avatar(
    raw_bytes: bytes,
    content_type: str,
) -> ProcessedAttachment:
    """Process and sanitize avatar media behind worker thread pool and concurrency semaphore."""
    async with _RASTER_SEMAPHORE:
        return await anyio.to_thread.run_sync(
            sanitize_and_reencode_avatar_sync,
            raw_bytes,
            content_type,
        )


def sanitize_and_reencode_entity_icon_sync(
    raw_bytes: bytes,
    content_type: str,
) -> ProcessedAttachment:
    """Sanitize and re-encode workspace/project icon (<=512x512 raster or sanitized SVG)."""
    if content_type == "image/svg+xml":
        return _process_svg(raw_bytes)
    return _sanitize_single_frame_raster_sync(
        raw_bytes,
        content_type,
        max_downscale_dim=MAX_ENTITY_ICON_DIMENSION,
        max_output_bytes=MAX_ENTITY_ICON_BYTES,
        entity_label="Icon",
        animated_error_code="ANIMATED_ICON_NOT_ALLOWED",
        animated_error_title="Animated Icon Not Allowed",
    )


async def sanitize_and_reencode_entity_icon(
    raw_bytes: bytes,
    content_type: str,
) -> ProcessedAttachment:
    """Process and sanitize entity icon behind worker thread pool and concurrency semaphore."""
    async with _RASTER_SEMAPHORE:
        return await anyio.to_thread.run_sync(
            sanitize_and_reencode_entity_icon_sync,
            raw_bytes,
            content_type,
        )
