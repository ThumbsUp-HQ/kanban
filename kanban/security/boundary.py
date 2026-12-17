# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Immutable CredentialBoundary across REST Bearer auth (KB-SEC-04, KAN-854).

Re-exports unified zero-database CredentialBoundary and EmptyCapabilitySet
from kanban.security.lemmas.primitives so REST and MCP share one fail-closed
implementation.
"""

from __future__ import annotations

from kanban.security.lemmas.primitives import CredentialBoundary, EmptyCapabilitySet

__all__ = ["CredentialBoundary", "EmptyCapabilitySet"]
