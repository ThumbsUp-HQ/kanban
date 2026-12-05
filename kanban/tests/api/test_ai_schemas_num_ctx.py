# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D103
"""Unit tests for num_ctx validation in admin AI provider schemas."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from kanban.api.v1.admin.ai_schemas import (
    ProviderConfigCreate,
    ProviderConfigUpdate,
    ProviderProbeRequest,
    SavedProviderProbeRequest,
)


def test_admin_ai_schemas_num_ctx_validation() -> None:
    for cls in (ProviderConfigCreate, ProviderConfigUpdate):
        base: dict[str, Any] = (
            {"provider_kind": "ollama", "display_name": "Local Ollama"}
            if cls is ProviderConfigCreate
            else {}
        )
        ok = cls(
            **base,
            settings={"timeout_ms": 60000, "num_ctx": 65_536, "max_context_tokens": 1_048_576},
            api_key=SecretStr("ok"),
        )
        assert ok.settings is not None
        assert ok.settings["num_ctx"] == 65_536
        assert ok.settings["max_context_tokens"] == 1_048_576
        for bad_ctx in (True, False, 1024, 3_000_000, "65536"):
            with pytest.raises(ValidationError):
                cls(**base, settings={"num_ctx": bad_ctx})
            with pytest.raises(ValidationError):
                cls(**base, settings={"max_context_tokens": bad_ctx})
        with pytest.raises(ValidationError):
            cls(**base, settings={"timeout_ms": 10})
        with pytest.raises(ValidationError):
            cls(**base, api_key=SecretStr("k" * 513))

    assert ProviderConfigUpdate(settings=None).settings is None

    for probe_cls in (ProviderProbeRequest, SavedProviderProbeRequest):
        base_p: dict[str, Any] = (
            {"provider_kind": "ollama"} if probe_cls is ProviderProbeRequest else {}
        )
        ok_p = probe_cls(
            **base_p,
            settings_json={"num_ctx": 32_768},
            api_key=SecretStr("ok"),
        )
        assert ok_p.settings_json is not None
        assert ok_p.settings_json["num_ctx"] == 32_768
        assert probe_cls(**base_p, settings_json=None).settings_json is None
        with pytest.raises(ValidationError):
            probe_cls(**base_p, settings_json={"num_ctx": True})
        with pytest.raises(ValidationError):
            probe_cls(**base_p, api_key=SecretStr("k" * 513))
