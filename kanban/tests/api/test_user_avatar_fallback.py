"""Unit tests for build_me_response() avatar existence guard (KAN-594)."""

from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from kanban.api.v1.user_settings import build_me_response
from kanban.attachments.storage import LocalFilesystemBlobStore

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path


class _FakeResult:
    def __init__(
        self,
        scalar: object = None,
        mapping: dict[str, object] | None = None,
    ) -> None:
        self._scalar = scalar
        self._mapping = mapping

    def scalar_one_or_none(self) -> object:
        return self._scalar

    def scalar_one(self) -> object:
        return self._scalar

    def mappings(self) -> _FakeResult:
        return self

    def first(self) -> dict[str, object] | None:
        return self._mapping


class _FakeSession:
    def __init__(self, pref_row: dict[str, object] | None) -> None:
        self._pref_row = pref_row

    @asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[_FakeSession]:
        yield self

    async def execute(
        self,
        stmt: object,
        _params: dict[str, object] | None = None,
    ) -> _FakeResult:
        sql = str(stmt)
        if "FROM principals" in sql:
            return _FakeResult(scalar="Adam Outler")
        if "FROM local_admin_credentials" in sql:
            return _FakeResult(scalar="adam")
        if "FROM users" in sql:
            return _FakeResult(scalar="adam@example.com")
        if "app_principal_has_role" in sql:
            return _FakeResult(scalar=False)
        if "FROM user_preferences" in sql:
            return _FakeResult(mapping=self._pref_row)
        return _FakeResult(scalar=None)


class _FakeSessionFactory:
    def __init__(self, pref_row: dict[str, object] | None) -> None:
        self._pref_row = pref_row

    @asynccontextmanager
    async def session(self, _ctx: object) -> AsyncIterator[_FakeSession]:
        yield _FakeSession(self._pref_row)


def _make_request(blob_store: object, pref_row: dict[str, object] | None) -> MagicMock:
    req = MagicMock()
    req.app.state = SimpleNamespace(
        session_factory=_FakeSessionFactory(pref_row),
        attachment_blob_store=blob_store,
    )
    return req


def _make_principal() -> SimpleNamespace:
    return SimpleNamespace(
        principal_id="00000000-0000-4000-8000-000000000042",
        workspace_id="00000000-0000-4000-8000-000000000001",
        token_scopes=(),
        aal_level=1,
    )


@pytest.mark.asyncio
async def test_build_me_response_returns_none_when_blob_missing_with_sha256(
    tmp_path: Path,
) -> None:
    """Return avatar_url=None when blob is missing even if avatar_sha256 is recorded."""
    blob_store = LocalFilesystemBlobStore(tmp_path / "attachments")
    missing_key = "sha256/aa/bb/" + ("a" * 64)
    req = _make_request(
        blob_store,
        {
            "timezone": "UTC",
            "avatar_storage_key": missing_key,
            "avatar_sha256": b"\xaa" * 32,
        },
    )
    resp = await build_me_response(req, _make_principal())  # type: ignore[arg-type]
    payload = json.loads(bytes(resp.body))
    assert payload["avatar_url"] is None


@pytest.mark.asyncio
async def test_build_me_response_returns_none_when_blob_missing_without_sha256(
    tmp_path: Path,
) -> None:
    """Return avatar_url=None when blob is missing and avatar_sha256 is None."""
    blob_store = LocalFilesystemBlobStore(tmp_path / "attachments")
    missing_key = "sha256/cc/dd/" + ("c" * 64)
    req = _make_request(
        blob_store,
        {
            "timezone": "UTC",
            "avatar_storage_key": missing_key,
            "avatar_sha256": None,
        },
    )
    resp = await build_me_response(req, _make_principal())  # type: ignore[arg-type]
    payload = json.loads(bytes(resp.body))
    assert payload["avatar_url"] is None


@pytest.mark.asyncio
async def test_build_me_response_returns_none_when_blob_read_raises() -> None:
    """Return avatar_url=None when blob_store.read raises during fallback sha256 read."""
    blob_store = MagicMock()
    blob_store.exists.return_value = True
    blob_store.read.side_effect = OSError("disk read failed")

    req = _make_request(
        blob_store,
        {
            "timezone": "UTC",
            "avatar_storage_key": "sha256/ee/ff/" + ("e" * 64),
            "avatar_sha256": None,
        },
    )
    resp = await build_me_response(req, _make_principal())  # type: ignore[arg-type]
    payload = json.loads(bytes(resp.body))
    assert payload["avatar_url"] is None


@pytest.mark.asyncio
async def test_build_me_response_returns_avatar_url_when_blob_exists_with_sha256(
    tmp_path: Path,
) -> None:
    """Return versioned /api/v1/users/{id}/avatar?v=... when blob exists and sha256 is stored."""
    blob_store = LocalFilesystemBlobStore(tmp_path / "attachments")
    raw = b"fake-png-bytes"
    stored_key, sha_bytes = blob_store.store(raw)
    expected_v = sha_bytes.hex()[:12]

    req = _make_request(
        blob_store,
        {
            "timezone": "America/New_York",
            "avatar_storage_key": stored_key,
            "avatar_sha256": sha_bytes,
        },
    )
    resp = await build_me_response(req, _make_principal())  # type: ignore[arg-type]
    payload = json.loads(bytes(resp.body))
    assert (
        payload["avatar_url"]
        == f"/api/v1/users/00000000-0000-4000-8000-000000000042/avatar?v={expected_v}"
    )


@pytest.mark.asyncio
async def test_build_me_response_returns_avatar_url_when_blob_exists_without_sha256(
    tmp_path: Path,
) -> None:
    """Compute sha256 from blob_store.read when blob exists and avatar_sha256 is None."""
    blob_store = LocalFilesystemBlobStore(tmp_path / "attachments")
    raw = b"fake-webp-bytes"
    stored_key, _ = blob_store.store(raw)
    expected_v = hashlib.sha256(raw).hexdigest()[:12]

    req = _make_request(
        blob_store,
        {
            "timezone": "UTC",
            "avatar_storage_key": stored_key,
            "avatar_sha256": None,
        },
    )
    resp = await build_me_response(req, _make_principal())  # type: ignore[arg-type]
    payload = json.loads(bytes(resp.body))
    assert (
        payload["avatar_url"]
        == f"/api/v1/users/00000000-0000-4000-8000-000000000042/avatar?v={expected_v}"
    )
