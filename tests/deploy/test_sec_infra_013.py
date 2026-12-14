# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-785 (SEC-INFRA-013).

Covers CWE-348 closure preventing app_net IP and scheme spoofing via Uvicorn
`--proxy-headers --forwarded-allow-ips=*` and overly broad `172.28.0.0/16`
proxy trust across Docker Compose topologies:
1. Both `docker-compose.yml` and `deploy/compose/docker-compose.yml` pin
   `app_net` IPAM to `172.28.0.0/16` and assign `reverse-proxy` static IP
   `172.28.0.10` (avoiding `.0` network and `.1` gateway).
2. Both `kanban-api` and `mcp-server` pass `--no-proxy-headers` (zero
   `--forwarded-allow-ips=*`, zero `--proxy-headers`) so Uvicorn never
   pre-overwrites `scope['client']` or `scope['scheme']`.
3. Both `kanban-api` and `mcp-server` pin `KB_TRUSTED_PROXIES` default strictly
   to `${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}`, preventing sibling
   `app_net` containers such as `agent-runtime` from spoofing `X-Forwarded-For`
   or `X-Forwarded-Proto`.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
import yaml
from starlette.datastructures import Headers
from starlette.requests import Request
from uvicorn.config import Config as UvicornConfig

from deploy.standalone.entrypoint import build_uvicorn_command
from kanban.app import create_app
from kanban.security.client_ip import _parse_trusted_networks, resolve_client_ip
from kanban.security.headers import _is_https_request
from kanban.settings import Settings
from mcp.metadata import _is_trusted_proxy_peer as mcp_is_trusted_proxy_peer
from scripts.check_compose_networks import validate_compose_dict

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILES = (
    REPO_ROOT / "docker-compose.yml",
    REPO_ROOT / "deploy" / "compose" / "docker-compose.yml",
)
EXPECTED_APP_NET_SUBNET = ipaddress.ip_network("172.28.0.0/16")
EXPECTED_PROXY_IP = "172.28.0.10"
EXPECTED_TRUSTED_PROXIES_DEFAULT = "172.28.0.10/32,127.0.0.1/32"


def _load_compose(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


def _make_dummy_dist(tmp_path: Path) -> Path:
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir(exist_ok=True)
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    return dist_dir


def _extract_default_env_value(raw_value: str) -> str:
    match = re.fullmatch(r"\$\{[^:}]+:-([^}]+)\}", raw_value.strip())
    return match.group(1) if match else raw_value.strip()


def _uvicorn_proxy_headers_enabled(command: list[str]) -> bool:
    """Evaluate Uvicorn CLI flags from a Compose service command."""
    proxy_headers = True
    for arg in command:
        if arg == "--no-proxy-headers":
            proxy_headers = False
        elif arg == "--proxy-headers":
            proxy_headers = True
    cfg = UvicornConfig(command[1], factory=("--factory" in command), proxy_headers=proxy_headers)
    return bool(cfg.proxy_headers)


async def _run_raw_asgi(
    app: ASGIApp,
    *,
    scheme: str = "http",
    client: tuple[str, int] = (EXPECTED_PROXY_IP, 44321),
    headers: list[tuple[bytes, bytes]] | None = None,
    route: tuple[str, str] = ("GET", "/api/v1/health"),
) -> int:
    method, path = route
    status_code = 0

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "scheme": scheme,
        "client": client,
        "headers": headers or [],
    }
    await app(scope, receive, send)
    return status_code


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sec_infra_013_pinned_proxy_and_trusted_forwarding_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Compose pins Caddy to 172.28.0.10 and resolves client IP/scheme across single & multi-hop."""
    for compose_path in COMPOSE_FILES:
        data = _load_compose(compose_path)
        assert validate_compose_dict(data) == [], f"{compose_path} failed network policy"

        app_net = data["networks"]["app_net"]
        assert app_net.get("internal") is True
        subnets = [cfg.get("subnet") for cfg in app_net["ipam"]["config"]]
        assert str(EXPECTED_APP_NET_SUBNET) in subnets

        proxy_nets = data["services"]["reverse-proxy"]["networks"]
        assert isinstance(proxy_nets, dict)
        assert set(proxy_nets.keys()) == {"edge_net", "app_net"}
        assert proxy_nets["app_net"]["ipv4_address"] == EXPECTED_PROXY_IP

        for svc_name in ("kanban-api", "mcp-server"):
            svc = data["services"][svc_name]
            cmd = [str(item) for item in svc["command"]]
            assert "--no-proxy-headers" in cmd
            assert not _uvicorn_proxy_headers_enabled(cmd)

            raw_trusted = str(svc["environment"].get("KB_TRUSTED_PROXIES", ""))
            assert _extract_default_env_value(raw_trusted) == EXPECTED_TRUSTED_PROXIES_DEFAULT

    # Simulate runtime with Compose default KB_TRUSTED_PROXIES
    monkeypatch.setenv("KB_TRUSTED_PROXIES", EXPECTED_TRUSTED_PROXIES_DEFAULT)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)

    # Single-hop via Caddy (172.28.0.10)
    single_scope: dict[str, Any] = {
        "type": "http",
        "scheme": "http",
        "client": (EXPECTED_PROXY_IP, 51000),
        "headers": [
            (b"host", b"board.example.com"),
            (b"x-forwarded-for", b"203.0.113.42"),
            (b"x-forwarded-proto", b"https"),
        ],
    }
    assert resolve_client_ip(single_scope) == "203.0.113.42"
    assert _is_https_request(single_scope, Headers(scope=single_scope)) is True
    assert mcp_is_trusted_proxy_peer(Request(single_scope)) is True

    # Multi-hop right-to-left traversal when scope['client'] remains true peer 172.28.0.10
    multi_scope: dict[str, Any] = {
        "type": "http",
        "scheme": "http",
        "client": (EXPECTED_PROXY_IP, 51001),
        "headers": [
            (b"host", b"board.example.com"),
            (b"x-forwarded-for", b"198.51.100.77, 127.0.0.1, 172.28.0.10"),
            (b"x-forwarded-proto", b"http"),
            (b"x-forwarded-proto", b"https"),
        ],
    }
    assert resolve_client_ip(multi_scope) == "198.51.100.77"
    assert _is_https_request(multi_scope, Headers(scope=multi_scope)) is True

    # Full ASGI SecurityHeadersMiddleware passes HTTPS requests from Caddy 172.28.0.10
    app = create_app(
        Settings(
            web_dist=_make_dummy_dist(tmp_path),
            deployment_mode="standalone",
            block_cleartext_http=True,
        )
    )
    status = await _run_raw_asgi(
        app,
        scheme="http",
        client=(EXPECTED_PROXY_IP, 51002),
        headers=[(b"host", b"board.example.com"), (b"x-forwarded-proto", b"https")],
    )
    assert status == 200


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-013 Negative Security Invariant)
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sec_infra_013_blocks_uvicorn_wildcard_and_app_net_sibling_spoofing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zero wildcard proxy flags remain and app_net sibling containers cannot spoof IP/scheme."""
    for compose_path in COMPOSE_FILES:
        raw_text = compose_path.read_text(encoding="utf-8")
        assert "--forwarded-allow-ips=*" not in raw_text
        assert "--proxy-headers" not in raw_text

        data = _load_compose(compose_path)
        for svc_name, svc_cfg in data["services"].items():
            cmd_str = " ".join(str(x) for x in (svc_cfg.get("command") or []))
            assert "--forwarded-allow-ips=*" not in cmd_str, f"{compose_path} {svc_name}"
            assert not re.search(r"(?:^|\s)--proxy-headers(?:\s|$)", cmd_str), (
                f"{compose_path} {svc_name} still enables --proxy-headers"
            )
            env_map = svc_cfg.get("environment") or {}
            if isinstance(env_map, dict):
                trusted_val = str(env_map.get("KB_TRUSTED_PROXIES", ""))
                assert "*" not in trusted_val, f"{compose_path} {svc_name} uses wildcard proxy"
                assert "172.28.0.0/16" not in trusted_val, (
                    f"{compose_path} {svc_name} trusts whole app_net 172.28.0.0/16"
                )

    # Compromised sibling container on app_net (e.g. agent-runtime at 172.28.0.50)
    monkeypatch.setenv("KB_TRUSTED_PROXIES", EXPECTED_TRUSTED_PROXIES_DEFAULT)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)

    spoofed_sibling_scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": "/api/v1/health",
        "raw_path": b"/api/v1/health",
        "query_string": b"",
        "scheme": "http",
        "client": ("172.28.0.50", 54321),
        "headers": [
            (b"host", b"board.example.com"),
            (b"x-forwarded-for", b"1.2.3.4"),
            (b"x-real-ip", b"1.2.3.4"),
            (b"x-forwarded-proto", b"https"),
            (b"x-forwarded-scheme", b"https"),
            (b"forwarded", b"for=1.2.3.4;proto=https"),
        ],
    }
    assert resolve_client_ip(spoofed_sibling_scope) == "172.28.0.50"
    assert _is_https_request(spoofed_sibling_scope, Headers(scope=spoofed_sibling_scope)) is False
    assert mcp_is_trusted_proxy_peer(Request(spoofed_sibling_scope)) is False

    app = create_app(
        Settings(
            web_dist=_make_dummy_dist(tmp_path),
            deployment_mode="standalone",
            block_cleartext_http=True,
        )
    )
    spoofed_status = await _run_raw_asgi(
        app,
        scheme="http",
        client=("172.28.0.50", 54321),
        headers=spoofed_sibling_scope["headers"],
    )
    assert spoofed_status == 403

    # Verify scope['client'] is NOT pre-overwritten by ProxyHeadersMiddleware:
    # if Uvicorn had mutated scope['client'] to ('198.51.100.77', 0), resolve_client_ip would
    # fail to traverse multi-hop trusted proxies when multiple XFF headers exist.
    unmutated_multi_hdr_scope: dict[str, Any] = {
        "type": "http",
        "scheme": "http",
        "client": (EXPECTED_PROXY_IP, 54322),
        "headers": [
            (b"x-forwarded-for", b"1.2.3.4"),
            (b"x-forwarded-for", b"198.51.100.77, 127.0.0.1"),
        ],
    }
    assert resolve_client_ip(unmutated_multi_hdr_scope) == "198.51.100.77"


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_013_compose_and_standalone_mode_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Root and deploy/compose files stay in parity; standalone entrypoint avoids wildcard '*'."""
    root_compose = _load_compose(COMPOSE_FILES[0])
    deploy_compose = _load_compose(COMPOSE_FILES[1])

    assert root_compose["networks"]["app_net"] == deploy_compose["networks"]["app_net"]
    assert (
        root_compose["services"]["reverse-proxy"]["networks"]
        == deploy_compose["services"]["reverse-proxy"]["networks"]
    )
    for svc_name in ("kanban-api", "mcp-server"):
        assert (
            root_compose["services"][svc_name]["command"]
            == deploy_compose["services"][svc_name]["command"]
        )
        assert (
            root_compose["services"][svc_name]["environment"]["KB_TRUSTED_PROXIES"]
            == deploy_compose["services"][svc_name]["environment"]["KB_TRUSTED_PROXIES"]
        )

    # Standalone mode keeps non-wildcard Uvicorn command and respects KB_TRUSTED_PROXIES
    monkeypatch.delenv("KB_FORWARDED_ALLOW_IPS", raising=False)
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    standalone_cmd = build_uvicorn_command()
    assert "--forwarded-allow-ips=*" not in standalone_cmd
    assert "--forwarded-allow-ips=" in standalone_cmd

    # Local loopback 127.0.0.1 remains trusted under Compose default
    monkeypatch.setenv("KB_TRUSTED_PROXIES", EXPECTED_TRUSTED_PROXIES_DEFAULT)
    loopback_scope: dict[str, Any] = {
        "type": "http",
        "scheme": "http",
        "client": ("127.0.0.1", 40000),
        "headers": [(b"x-forwarded-for", b"198.51.100.20")],
    }
    assert resolve_client_ip(loopback_scope) == "198.51.100.20"

    # Wildcard '*' passed to client_ip trusted_proxies parser is ignored (fail-closed)
    assert _parse_trusted_networks("*") == ()


# -----------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits
# -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sec_infra_013_static_ip_bounds_and_concurrent_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pinned IP stays valid within app_net CIDR and 60-task burst shows zero cross-leakage."""
    proxy_ip = ipaddress.ip_address(EXPECTED_PROXY_IP)
    assert proxy_ip in EXPECTED_APP_NET_SUBNET
    assert proxy_ip != EXPECTED_APP_NET_SUBNET.network_address
    assert proxy_ip != EXPECTED_APP_NET_SUBNET[1]  # gateway .1
    assert proxy_ip != EXPECTED_APP_NET_SUBNET.broadcast_address

    monkeypatch.setenv("KB_TRUSTED_PROXIES", EXPECTED_TRUSTED_PROXIES_DEFAULT)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)

    async def _worker(idx: int) -> tuple[str, bool, str, bool]:
        if idx % 2 == 0:
            peer = EXPECTED_PROXY_IP
            client_octet = 10 + (idx % 200)
            scope: dict[str, Any] = {
                "type": "http",
                "scheme": "http",
                "client": (peer, 50000 + idx),
                "headers": [
                    (b"x-forwarded-for", f"203.0.113.{client_octet}".encode("ascii")),
                    (b"x-forwarded-proto", b"https"),
                ],
            }
            expected_ip = f"203.0.113.{client_octet}"
            expected_https = True
        else:
            peer = f"172.28.0.{20 + (idx % 200)}"
            scope = {
                "type": "http",
                "scheme": "http",
                "client": (peer, 50000 + idx),
                "headers": [
                    (b"x-forwarded-for", b"1.2.3.4"),
                    (b"x-forwarded-proto", b"https"),
                ],
            }
            expected_ip = peer
            expected_https = False

        actual_ip = resolve_client_ip(scope)
        actual_https = _is_https_request(scope, Headers(scope=scope))
        return actual_ip, actual_https, expected_ip, expected_https

    results = await asyncio.gather(*[_worker(i) for i in range(60)])
    for actual_ip, actual_https, expected_ip, expected_https in results:
        assert actual_ip == expected_ip
        assert actual_https is expected_https
