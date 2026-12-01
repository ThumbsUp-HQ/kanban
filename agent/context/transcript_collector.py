# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Re-export TranscriptCollector from kanban.workflows.transcript_collector."""

from kanban.workflows.transcript_collector import (
    MAX_PREVIEW_CHARS,
    MAX_SERIALIZED_ARRAY_BYTES,
    TranscriptCollector,
)

__all__ = [
    "MAX_PREVIEW_CHARS",
    "MAX_SERIALIZED_ARRAY_BYTES",
    "TranscriptCollector",
]
