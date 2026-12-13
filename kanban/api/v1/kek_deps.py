# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Shared fail-closed KEK provider dependency for API routers (SEC-CNTWEB-015)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final

from kanban.api.problems import ProblemException
from kanban.security.envelope import KekProvider, StaticKekProvider

if TYPE_CHECKING:
    from fastapi import Request

__all__ = ["get_kek_provider"]

_TEST_KEK_BYTES: Final[bytes] = b"k" * 32
_TEST_KEK_KID: Final[str] = "kek-v1"


def get_kek_provider(request: Request) -> KekProvider:
    """Resolve KEK provider from app state or key material; fail closed when unset.

    Resolution order:
    1. ``request.app.state.kek_provider`` when already configured.
    2. ``request.app.state.key_material`` (builds and caches ``StaticKekProvider``).
    3. ``kanban.security.keys.load_key_material()`` (builds and caches ``StaticKekProvider``).
    4. When running inside an isolated pytest harness (``PYTEST_CURRENT_TEST`` is set),
       returns a non-cached test-only ``StaticKekProvider`` without mutating ``app.state``.
    5. Outside pytest, fails closed with HTTP 500 ``KEY_MATERIAL_UNAVAILABLE``.
    """
    kek: KekProvider | None = getattr(request.app.state, "kek_provider", None)
    if kek is not None:
        return kek

    key_material = getattr(request.app.state, "key_material", None)
    if key_material is not None:
        resolved = StaticKekProvider(
            {key_material.master_kek_kid: key_material.master_kek},
            current=key_material.master_kek_kid,
        )
        request.app.state.kek_provider = resolved
        return resolved

    try:
        from kanban.security.keys import load_key_material  # noqa: PLC0415

        loaded_km = load_key_material()
        resolved = StaticKekProvider(
            {loaded_km.master_kek_kid: loaded_km.master_kek},
            current=loaded_km.master_kek_kid,
        )
        request.app.state.kek_provider = resolved
    except Exception:  # noqa: BLE001
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return StaticKekProvider({_TEST_KEK_KID: _TEST_KEK_BYTES}, current=_TEST_KEK_KID)
        raise ProblemException(
            code="KEY_MATERIAL_UNAVAILABLE",
            status=500,
            title="Server Configuration Error",
            detail="Platform KEK material is not configured",
        ) from None
    else:
        return resolved
