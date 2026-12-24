# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Shared workspace and project icon validation, upload sanitization, and serving helpers."""

from __future__ import annotations

import email
import email.message
import hashlib
from typing import TYPE_CHECKING, Final, Literal

from starlette.responses import Response

from kanban.api.problems import ProblemException
from kanban.attachments.raster import (
    MAX_ENTITY_ICON_BYTES,
    sanitize_and_reencode_entity_icon,
)
from kanban.attachments.sniff import MEDIA_TYPE_TO_DEFAULT_EXT, sniff_media_type
from kanban.attachments.storage import (
    LocalFilesystemBlobStore,
    acquire_cas_storage_key_lock,
    compute_storage_key,
)
from kanban.content.icon_validator import validate_icon_emoji
from kanban.storage_contracts import resolve_attachments_dir

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession
    from starlette.requests import Request

ICON_MAX_BYTES: Final[int] = MAX_ENTITY_ICON_BYTES  # 2 MiB exact
ICON_MAX_BODY_BYTES: Final[int] = ICON_MAX_BYTES + 65_536  # 2 MiB + 64 KiB multipart overhead
ALLOWED_ICON_CONTENT_TYPES: Final[frozenset[str]] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/svg+xml"}
)
_SNIFF_HEADER_BYTES: Final[int] = 4096


def get_blob_store(request: Request) -> LocalFilesystemBlobStore:
    """Resolve or construct ``LocalFilesystemBlobStore`` from application state."""
    blob_store: LocalFilesystemBlobStore | None = getattr(
        request.app.state, "attachment_blob_store", None
    )
    if blob_store is None:
        # CASCADING CONTRACT [STOR-02]: Entity icons share canonical content-addressed blob root.
        root_dir = resolve_attachments_dir(settings=getattr(request.app.state, "settings", None))
        blob_store = LocalFilesystemBlobStore(root_dir)
        request.app.state.attachment_blob_store = blob_store
    return blob_store


def coerce_icon_type(raw: object) -> Literal["letters", "emoji", "image"]:
    """Narrow a DB/row icon_type string into the canonical Literal union."""
    if raw == "emoji":
        return "emoji"
    if raw == "image":
        return "image"
    return "letters"


def build_entity_icon_url(
    entity_kind: Literal["workspaces", "projects"],
    entity_id: uuid.UUID,
    icon_type: str,
    icon_sha256: bytes | memoryview | None,
) -> str | None:
    """Build cache-busted icon endpoint URL when ``icon_type == 'image'``, else ``None``."""
    # CASCADING CONTRACT [URI-03]: Canonical entity icon serving route with ?v=<sha12> cache buster.
    if icon_type != "image":
        return None
    if icon_sha256 is not None:
        sha_hex = bytes(icon_sha256).hex()[:12]
        if sha_hex:
            return f"/api/v1/{entity_kind}/{entity_id}/icon?v={sha_hex}"
    return f"/api/v1/{entity_kind}/{entity_id}/icon"


def _resolve_emoji_icon(
    icon_emoji: str | None,
    *,
    emoji_set: bool,
    current_icon_type: str,
    current_icon_emoji: str | None,
) -> tuple[str, str | None, bool]:
    """Validate and resolve emoji-mode icon transition."""
    if emoji_set:
        if icon_emoji is None:
            raise ProblemException(
                code="INVALID_ICON_EMOJI",
                status=422,
                title="Invalid Icon Emoji",
                detail="icon_emoji is required when icon_type is 'emoji'.",
            )
        clean_emoji = validate_icon_emoji(icon_emoji)
    elif current_icon_emoji is not None:
        clean_emoji = current_icon_emoji
    else:
        raise ProblemException(
            code="INVALID_ICON_EMOJI",
            status=422,
            title="Invalid Icon Emoji",
            detail="icon_emoji is required when icon_type is 'emoji'.",
        )
    changed = current_icon_type != "emoji" or current_icon_emoji != clean_emoji
    return "emoji", clean_emoji, changed


def resolve_icon_fields(
    icon_type: str | None,
    icon_emoji: str | None,
    *,
    current_icon_type: str = "letters",
    current_icon_emoji: str | None = None,
    fields_set: set[str] | None = None,
) -> tuple[str, str | None, bool]:
    """Validate and resolve ``(icon_type, icon_emoji, changed)`` for create/update DTOs."""
    type_set = "icon_type" in fields_set if fields_set is not None else icon_type is not None
    emoji_set = "icon_emoji" in fields_set if fields_set is not None else icon_emoji is not None

    if not type_set and not emoji_set:
        return current_icon_type, current_icon_emoji, False

    if type_set and icon_type == "letters":
        if icon_emoji is not None:
            raise ProblemException(
                code="INVALID_ICON_EMOJI",
                status=422,
                title="Invalid Icon Emoji",
                detail="icon_emoji must be null when icon_type is 'letters'.",
            )
        changed = current_icon_type != "letters" or current_icon_emoji is not None
        return "letters", None, changed

    if type_set and icon_type == "emoji":
        return _resolve_emoji_icon(
            icon_emoji,
            emoji_set=emoji_set,
            current_icon_type=current_icon_type,
            current_icon_emoji=current_icon_emoji,
        )

    if not type_set or icon_type is None:
        if emoji_set and icon_emoji is not None:
            clean_emoji = validate_icon_emoji(icon_emoji)
            changed = current_icon_type != "emoji" or current_icon_emoji != clean_emoji
            return "emoji", clean_emoji, changed
        if emoji_set and icon_emoji is None and current_icon_type == "emoji":
            return "letters", None, True
        return current_icon_type, current_icon_emoji, False

    raise ProblemException(
        code="VALIDATION_FAILED",
        status=422,
        title="Validation Failed",
        detail="icon_type must be 'letters' or 'emoji'.",
    )


async def read_icon_stream(request: Request) -> bytes:
    """Stream icon upload payload while enforcing ``ICON_MAX_BODY_BYTES``."""
    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > ICON_MAX_BODY_BYTES:
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail="Icon image exceeds maximum 2 MiB limit.",
            )
        chunks.append(chunk)

    body_bytes = b"".join(chunks)
    if not body_bytes:
        raise ProblemException(
            code="EMPTY_PAYLOAD",
            status=400,
            title="Empty Payload",
            detail="Uploaded icon image file is empty.",
        )
    return body_bytes


def parse_icon_upload(request: Request, body_bytes: bytes) -> tuple[str, str | None, bytes]:
    """Parse multipart form-data or raw binary icon upload without synthetic PNG filenames."""
    content_type_header = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type_header.lower():
        msg_bytes = (
            b"Content-Type: " + content_type_header.encode("latin-1") + b"\r\n\r\n" + body_bytes
        )
        parsed_msg = email.message_from_bytes(msg_bytes)
        if parsed_msg.is_multipart():
            parts = parsed_msg.get_payload()
            if isinstance(parts, list):
                fallback_part: tuple[str, str | None, bytes] | None = None
                for part in parts:
                    if not isinstance(part, email.message.Message):
                        continue
                    payload_raw = part.get_payload(decode=True)
                    if not isinstance(payload_raw, bytes):
                        continue
                    part_name = part.get_param("name", header="content-disposition")
                    part_fn = part.get_filename() or ""
                    part_ct = part.get_content_type() if part.get("content-type") else None
                    if part_name in ("file", "icon", "attachment") or part_fn:
                        return part_fn, part_ct, payload_raw
                    if fallback_part is None:
                        fallback_part = (part_fn, part_ct, payload_raw)
                if fallback_part is not None:
                    return fallback_part

    fn = request.headers.get("x-filename") or ""
    ct: str | None = content_type_header.split(";")[0].strip() or None
    return fn, ct, body_bytes


async def process_and_store_icon(
    request: Request,
    *,
    filename: str,
    declared_ct: str | None,
    raw_bytes: bytes,
    session: AsyncSession | None = None,
) -> tuple[str, str, bytes]:
    """Sniff, sanitize/re-encode, and store an entity icon returning ``(key, ct, sha256)``."""
    if len(raw_bytes) > ICON_MAX_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail="Icon image exceeds maximum 2 MiB limit.",
        )
    if not raw_bytes:
        raise ProblemException(
            code="EMPTY_PAYLOAD",
            status=400,
            title="Empty Payload",
            detail="Uploaded icon image file is empty.",
        )

    detected = sniff_media_type(raw_bytes[:_SNIFF_HEADER_BYTES], declared_ct, filename)
    if detected not in ALLOWED_ICON_CONTENT_TYPES:
        raise ProblemException(
            code="UNSUPPORTED_MEDIA_TYPE",
            status=415,
            title="Unsupported Media Type",
            detail="Only PNG, JPEG, WebP, and SVG icons are supported.",
        )

    processed = await sanitize_and_reencode_entity_icon(raw_bytes, detected)
    blob_store = get_blob_store(request)
    if session is not None:
        storage_key, _ = compute_storage_key(processed.clean_bytes)
        await acquire_cas_storage_key_lock(session, storage_key)
    storage_key, raw_sha = blob_store.store(processed.clean_bytes)
    return storage_key, processed.content_type, raw_sha


def build_icon_response(
    request: Request,
    *,
    data: bytes,
    content_type: str,
    sha256_bytes: bytes | memoryview | None = None,
) -> Response:
    """Build hardened icon HTTP response with private cache, sandbox CSP, and ETag/304."""
    sha_hex = (
        bytes(sha256_bytes).hex() if sha256_bytes is not None else hashlib.sha256(data).hexdigest()
    )
    etag = f'"{sha_hex}"'
    ext = MEDIA_TYPE_TO_DEFAULT_EXT.get(content_type, ".bin")
    safe_filename = f"icon{ext}"
    is_download_requested = request.query_params.get("download") == "1"

    headers: dict[str, str] = {
        "Cache-Control": "private, max-age=3600",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Vary": "Sec-Fetch-Dest",
        "ETag": etag,
    }

    if content_type == "image/svg+xml":
        sec_dest = (request.headers.get("sec-fetch-dest") or "").strip().lower()
        if sec_dest == "image" and not is_download_requested:
            headers["Content-Disposition"] = f'inline; filename="{safe_filename}"'
        else:
            headers["Content-Disposition"] = f'attachment; filename="{safe_filename}"'
    elif is_download_requested:
        headers["Content-Disposition"] = f'attachment; filename="{safe_filename}"'
    else:
        headers["Content-Disposition"] = f'inline; filename="{safe_filename}"'

    if_none_match = request.headers.get("if-none-match")
    if if_none_match:
        candidates = {etag, etag.strip('"'), f"W/{etag}"}
        client_tags = [t.strip() for t in if_none_match.split(",")]
        if any(c in candidates for c in client_tags) or "*" in client_tags:
            return Response(status_code=304, headers=headers)

    return Response(
        content=data,
        media_type=content_type,
        headers=headers,
    )
