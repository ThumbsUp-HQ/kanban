# Copyright 2026 Kanban Platform Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Unit tests for Ollama stream_complete payload bounds and Sparkle provider-aware timeouts."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from agent.providers.base import CompletionRequest, StreamChunk
from agent.providers.errors import ProviderHTTPError, ProviderProtocolError
from agent.providers.ollama import OllamaProvider, OllamaSettings
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.sparkle.pipeline import (
    DEFAULT_CLOUD_TIMEOUT_MS,
    DEFAULT_FIXTURE_PIPELINE_TIMEOUT_SECONDS,
    DEFAULT_FIXTURE_TIMEOUT_MS,
    DEFAULT_OLLAMA_TIMEOUT_MS,
    SparkleRequest,
    resolve_sparkle_timeouts,
    run_sparkle_pipeline,
)
from agent.testing.fixtures import FixtureLLMProvider, load_cassette
from kanban.api.deps import PrincipalContext

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path


def _ollama_settings(*, num_ctx: int = 65_536) -> OllamaSettings:
    return OllamaSettings(
        base_url="http://127.0.0.1:11434",  # type: ignore[arg-type]
        allowed_ollama_cidrs=("127.0.0.0/8",),  # type: ignore[arg-type]
        model_allowlist=("qwen2.5-coder:7b",),
        num_ctx=num_ctx,
    )


class _DummyCloudProvider:
    kind = "openai"
    residency_tier = "openai-zdr-us"

    def __init__(self, delay_s: float = 0.0) -> None:
        self.requests: list[CompletionRequest] = []
        self._delay_s = delay_s

    async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        self.requests.append(req)
        if self._delay_s > 0:
            await asyncio.sleep(self._delay_s)
        yield StreamChunk(delta=" cloud_ok", index=0, finish_reason="stop", ttft_ms=5.0)


class _DummyKindlessProvider:
    def __init__(self, *, kind: str | None = None, residency_tier: str = "cloud-eu") -> None:
        if kind is not None:
            self.kind = kind
        self.residency_tier = residency_tier

    async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        del req
        yield StreamChunk(delta=" ok", index=0, finish_reason="stop", ttft_ms=1.0)


@pytest.mark.asyncio
async def test_ollama_stream_complete_passes_think_false_and_bounded_options() -> None:
    """Verify OllamaProvider.stream_complete sends think=False, num_ctx<=4096, and num_predict."""
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            content=b'{"response": "hello", "done": true}\n',
            headers={"content-type": "application/x-ndjson"},
        )

    provider = OllamaProvider(
        _ollama_settings(num_ctx=65_536),
        transport=httpx.MockTransport(handler),
    )
    req = CompletionRequest(
        model="qwen2.5-coder:7b",
        prompt="def greet():\n    ",
        suffix="\n",
        temperature=0.15,
        max_output_tokens=48,
        ttft_deadline_ms=3000,
    )
    chunks = [c async for c in provider.stream_complete(req)]
    assert [c.delta for c in chunks] == ["hello"]
    assert len(seen_bodies) == 1
    body = seen_bodies[0]
    assert body["think"] is False
    assert body["options"]["num_ctx"] == 4096
    assert body["options"]["num_predict"] == 48
    assert body["options"]["temperature"] == 0.15

    # Respects smaller configured num_ctx (2048 < 4096) and bounds huge max_output_tokens
    small_provider = OllamaProvider(
        _ollama_settings(num_ctx=2048),
        transport=httpx.MockTransport(handler),
    )
    req_big = CompletionRequest(
        model="qwen2.5-coder:7b",
        prompt="x",
        max_output_tokens=8192,
    )
    chunks_small = [c async for c in small_provider.stream_complete(req_big)]
    assert [c.delta for c in chunks_small] == ["hello"]
    assert seen_bodies[1]["think"] is False
    assert seen_bodies[1]["options"]["num_ctx"] == 2048
    assert seen_bodies[1]["options"]["num_predict"] == 2048


@pytest.mark.asyncio
async def test_ollama_stream_complete_400_think_fallback_and_persistent_400() -> None:
    """Verify HTTP 400 strips 'think' and retries once; persistent 400 raises ProviderHTTPError."""
    seen_bodies: list[dict[str, Any]] = []

    def handler_fallback(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_bodies.append(body)
        if "think" in body:
            return httpx.Response(400, json={"error": "unknown field: think"})
        return httpx.Response(
            200,
            content=b'{"response": "fallback_ok", "done": true}\n',
            headers={"content-type": "application/x-ndjson"},
        )

    provider = OllamaProvider(
        _ollama_settings(),
        transport=httpx.MockTransport(handler_fallback),
    )
    req = CompletionRequest(model="qwen2.5-coder:7b", prompt="hi", max_output_tokens=48)
    chunks = [c async for c in provider.stream_complete(req)]
    assert [c.delta for c in chunks] == ["fallback_ok"]
    assert len(seen_bodies) == 2
    assert seen_bodies[0]["think"] is False
    assert "think" not in seen_bodies[1]

    def handler_always_400(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "bad model params"})

    failing_provider = OllamaProvider(
        _ollama_settings(),
        transport=httpx.MockTransport(handler_always_400),
    )
    with pytest.raises(ProviderHTTPError) as exc_info:
        async for _ in failing_provider.stream_complete(req):
            pass
    assert exc_info.value.status == 400

    def handler_req_err(request: httpx.Request) -> httpx.Response:
        msg = "transport protocol failure"
        raise httpx.DecodingError(msg, request=request)

    err_provider = OllamaProvider(
        _ollama_settings(),
        transport=httpx.MockTransport(handler_req_err),
    )
    with pytest.raises(ProviderProtocolError, match="Ollama HTTP request failed"):
        async for _ in err_provider.stream_complete(req):
            pass


def test_resolve_sparkle_timeouts_provider_aware_and_env_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify cloud=1500ms, ollama=3000ms, fixture=115ms, explicit overrides, and env config."""
    ws_id = uuid.uuid4()

    # 1. Cloud provider via .kind
    cloud_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=_DummyCloudProvider(),  # type: ignore[arg-type]
                residency_tier="openai-zdr-us",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    assert resolve_sparkle_timeouts(cloud_router) == (DEFAULT_CLOUD_TIMEOUT_MS, 1.75)

    # 2. Ollama provider via OllamaProvider instance
    ollama_prov = OllamaProvider(_ollama_settings())
    ollama_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=ollama_prov,
                residency_tier="ollama",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    assert resolve_sparkle_timeouts(ollama_router) == (DEFAULT_OLLAMA_TIMEOUT_MS, 3.25)

    # 3. Fixture provider
    from pathlib import Path  # noqa: PLC0415

    cas_path: Path = Path(__file__).parents[3] / "tests" / "fixtures" / "ai" / "sparkle_fim_ok.yaml"
    fix_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=FixtureLLMProvider([load_cassette(cas_path)]),
                residency_tier="fixture",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    assert resolve_sparkle_timeouts(fix_router) == (
        DEFAULT_FIXTURE_TIMEOUT_MS,
        DEFAULT_FIXTURE_PIPELINE_TIMEOUT_SECONDS,
    )

    # 4. Kind attribute variations + mock router without _candidates
    ollama_kind_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=_DummyKindlessProvider(kind="ollama"),  # type: ignore[arg-type]
                residency_tier="custom",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    assert resolve_sparkle_timeouts(ollama_kind_router) == (3000, 3.25)

    fix_kind_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=_DummyKindlessProvider(kind="fixture"),  # type: ignore[arg-type]
                residency_tier="custom",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    assert resolve_sparkle_timeouts(fix_kind_router) == (115, 0.130)

    generic_cloud_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=_DummyKindlessProvider(residency_tier="eu-west"),  # type: ignore[arg-type]
                residency_tier="eu-west",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    assert resolve_sparkle_timeouts(generic_cloud_router) == (1500, 1.75)

    class _MockTierRouter:
        def __init__(self, tier: str) -> None:
            self.residency_tier = tier

    assert resolve_sparkle_timeouts(_MockTierRouter("ollama")) == (3000, 3.25)
    assert resolve_sparkle_timeouts(_MockTierRouter("fixture")) == (115, 0.130)
    assert resolve_sparkle_timeouts(_MockTierRouter("gemini-us")) == (1500, 1.75)

    # 5. Explicit overrides (both, ttft only, pipeline only)
    explicit_both = resolve_sparkle_timeouts(
        ollama_router, ttft_deadline_ms=115, pipeline_timeout_s=0.130
    )
    assert explicit_both == (115, 0.130)
    assert resolve_sparkle_timeouts(ollama_router, ttft_deadline_ms=200) == (200, 0.215)
    assert resolve_sparkle_timeouts(ollama_router, ttft_deadline_ms=900) == (900, 1.15)
    assert resolve_sparkle_timeouts(ollama_router, pipeline_timeout_s=2.0) == (3000, 2.0)

    # 6. Env overrides (valid, non-integer, out-of-range)
    monkeypatch.setenv("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", "2200")
    monkeypatch.setenv("KANBAN_SPARKLE_OLLAMA_TIMEOUT_MS", "4500")
    assert resolve_sparkle_timeouts(cloud_router) == (2200, 2.45)
    assert resolve_sparkle_timeouts(ollama_router) == (4500, 4.75)

    monkeypatch.setenv("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", "not-an-int")
    monkeypatch.setenv("KANBAN_SPARKLE_OLLAMA_TIMEOUT_MS", "10")
    assert resolve_sparkle_timeouts(cloud_router) == (1500, 1.75)
    assert resolve_sparkle_timeouts(ollama_router) == (3000, 3.25)


@pytest.mark.asyncio
async def test_run_sparkle_pipeline_with_ollama_and_cloud_timeout_overrides() -> None:
    """Verify end-to-end Sparkle pipeline with OllamaProvider and fast-timeout override hooks."""
    ws_id = uuid.uuid4()
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            content=b'{"response": "return True", "done": true}\n',
            headers={"content-type": "application/x-ndjson"},
        )

    ollama_prov = OllamaProvider(_ollama_settings(), transport=httpx.MockTransport(handler))
    ollama_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=ollama_prov,
                residency_tier="ollama",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )

    req = SparkleRequest(
        project_id=uuid.uuid4(),
        surface="doc",
        prefix="def check():\n    ",
        suffix="",
        client_request_id=uuid.uuid4(),
    )
    res = await run_sparkle_pipeline(
        req,
        principal_ctx=principal,
        router=ollama_router,
        embedder=None,
        session_factory=None,
    )
    assert res.status == "ok"
    assert res.text == "return True"
    assert seen_bodies[0]["think"] is False
    assert seen_bodies[0]["options"]["num_ctx"] == 4096
    assert seen_bodies[0]["options"]["num_predict"] == 48

    # Cloud provider receives 1500ms ttft_deadline_ms by default
    cloud_prov = _DummyCloudProvider(delay_s=0.0)
    cloud_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=cloud_prov,  # type: ignore[arg-type]
                residency_tier="openai-zdr-us",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    res_cloud = await run_sparkle_pipeline(
        req,
        principal_ctx=principal,
        router=cloud_router,
        embedder=None,
        session_factory=None,
    )
    assert res_cloud.status == "ok"
    assert cloud_prov.requests[0].ttft_deadline_ms == 1500

    # Fast-timeout override hook causes slow cloud provider (150ms) to time out at 50ms
    slow_cloud = _DummyCloudProvider(delay_s=0.15)
    slow_router = ProviderRouter(
        workspace_id=ws_id,
        candidates=[
            RouteCandidate(
                provider_config_id=uuid.uuid4(),
                provider=slow_cloud,  # type: ignore[arg-type]
                residency_tier="openai-zdr-us",
                priority=1,
            )
        ],
        air_gap_mode=False,
    )
    res_fast_timeout = await run_sparkle_pipeline(
        req,
        principal_ctx=principal,
        router=slow_router,
        embedder=None,
        session_factory=None,
        ttft_deadline_ms=50,
        pipeline_timeout_s=0.06,
    )
    assert res_fast_timeout.status == "timeout"
