# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression tests for agent CodeQL remediation (surrogates & Gemini URL parsing)."""

from __future__ import annotations

from agent.harnesses.in_app_sdk import strip_invisible_and_surrogates
from agent.providers.gemini import (
    infer_gemini_mode,
    is_ai_studio_base_url,
    is_vertex_aiplatform_base_url,
)


def test_in_app_sdk_strip_invisible_and_surrogates() -> None:
    """strip_invisible_and_surrogates removes zero-width, tag chars, and lone surrogates."""
    raw = "safe\u200b\u202e\ufeff\U000e0041\ud800\udfff_end"
    assert strip_invisible_and_surrogates(raw) == "safe_end"
    assert strip_invisible_and_surrogates("clean ascii") == "clean ascii"


def test_gemini_url_host_validation_and_mode_inference() -> None:
    """Gemini URL helpers validate scheme and exact host without substring bypasses."""
    assert is_ai_studio_base_url("https://generativelanguage.googleapis.com/v1beta") is True
    assert is_ai_studio_base_url("https://generativelanguage.googleapis.com.evil.com") is False
    assert is_ai_studio_base_url("https://evil.com/generativelanguage.googleapis.com") is False
    assert is_ai_studio_base_url("ftp://generativelanguage.googleapis.com") is False
    assert is_ai_studio_base_url(None) is False
    assert is_ai_studio_base_url("") is False
    assert is_ai_studio_base_url("http://[::1") is False

    assert is_vertex_aiplatform_base_url("https://aiplatform.googleapis.com") is True
    assert is_vertex_aiplatform_base_url("https://us-central1-aiplatform.googleapis.com") is True
    assert is_vertex_aiplatform_base_url("https://aiplatform.googleapis.com.evil.com") is False
    assert is_vertex_aiplatform_base_url("https://evil.com/aiplatform.googleapis.com") is False
    assert is_vertex_aiplatform_base_url("javascript:aiplatform.googleapis.com") is False
    assert is_vertex_aiplatform_base_url(None) is False
    assert is_vertex_aiplatform_base_url("   ") is False
    assert is_vertex_aiplatform_base_url("http://[::1") is False

    assert (
        infer_gemini_mode("AQ.testkey", "https://us-central1-aiplatform.googleapis.com")
        == "vertex_express"
    )
    assert (
        infer_gemini_mode("AQ.testkey", "https://evil.com/aiplatform.googleapis.com")
        == "ai_studio_paid"
    )
    assert infer_gemini_mode("AIza123", "https://aiplatform.googleapis.com") == "ai_studio_paid"
