# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Thin `kanban.security` -> `database.rls` bridge preserving zero `database` imports in `lemmas/`.

Keeping `database.rls` imports in `kanban/security/rls_bridge.py` (alongside
`kanban/security/permissions.py`) preserves the strict AST invariant that no file inside
`kanban/security/lemmas/*.py` directly imports `database` or `mcp`.
"""

from __future__ import annotations

from database.rls.catalog_inspector import inspect_rls_catalog
from database.rls.context import RLSContext, bind_rls_context

__all__ = [
    "RLSContext",
    "bind_rls_context",
    "inspect_rls_catalog",
]
