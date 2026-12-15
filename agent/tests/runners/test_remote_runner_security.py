# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security unit tests for remote runner URL policy and enrollment redirect controls."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Self

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from agent.remote_runner.cli import enroll_runner
from agent.remote_runner.config import RunnerConfig


def _dummy_runner_kwargs(server_url: str) -> dict[str, Any]:
    return {
        "server_url": server_url,
        "client_cert_path": Path("/etc/kanban/client.crt"),
        "client_key_path": Path("/etc/kanban/client.key"),
        "tls_use_system_ca": True,
    }


def test_runner_config_allows_clean_https_url() -> None:
    """Accept clean https:// server URL without query, fragment, userinfo, or metadata IP."""
    cfg = RunnerConfig(**_dummy_runner_kwargs("https://kanban.example.com/subpath"))
    assert cfg.server_url == "https://kanban.example.com/subpath"
    assert cfg.resolve_wss_url() == "wss://kanban.example.com/subpath/api/v1/agent-runners/ws"


@pytest.mark.parametrize(
    ("bad_url", "expected_fragment"),
    [
        ("http://kanban.example.com", "strict TLS requires an absolute https://"),
        ("https://user:pass@kanban.example.com", "embedded credentials"),
        ("https://kanban.example.com?token=1", "query parameters or fragments"),
        ("https://kanban.example.com#frag", "query parameters or fragments"),
        ("https://kanban.example.com\r\n", "control characters"),
        ("https://169.254.169.254/latest/meta-data", "link-local/metadata"),
        ("https://[fe80::1]/metadata", "link-local/metadata"),
        ("https://[fd00:ec2::254]/latest", "link-local/metadata"),
        ("https://metadata.google.internal", "link-local/metadata"),
    ],
)
def test_runner_config_rejects_unsafe_server_urls(bad_url: str, expected_fragment: str) -> None:
    """Reject cleartext, embedded userinfo, query/fragment, control chars, and metadata hosts."""
    with pytest.raises(ValueError, match=expected_fragment):
        RunnerConfig(**_dummy_runner_kwargs(bad_url))


def _dummy_self_signed_cert_pem() -> str:
    import datetime as dt  # noqa: PLC0415

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-runner")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def test_enroll_runner_disables_http_redirects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Construct httpx.Client with follow_redirects=False during runner enrollment."""
    captured_kwargs: dict[str, Any] = {}
    captured_urls: list[str] = []
    cert_pem = _dummy_self_signed_cert_pem()

    class _SpyHttpxClient:
        def __init__(self, **kwargs: object) -> None:
            captured_kwargs.update(kwargs)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def post(self, url: str, json: dict[str, Any]) -> httpx.Response:
            captured_urls.append(url)
            assert json["enrollment_token"] == token_val
            return httpx.Response(
                201,
                json={
                    "runner_id": "11111111-1111-4111-8111-111111111111",
                    "client_cert_pem": cert_pem,
                    "ca_cert_pem": cert_pem,
                    "wss_url": "wss://kanban.example.com/api/v1/agent-runners/ws",
                },
            )

    token_val = "enroll-sample-01"
    monkeypatch.setattr("agent.remote_runner.cli.httpx.Client", _SpyHttpxClient)
    state_dir = tmp_path / "runner-state"
    runner_toml = enroll_runner(
        server_url="https://kanban.example.com/",
        enrollment_token=token_val,
        pool_slug="pool-a",
        state_dir=state_dir,
        hostname="runner-01.example",
    )
    assert runner_toml.is_file()
    assert captured_kwargs.get("follow_redirects") is False
    assert captured_urls == ["https://kanban.example.com/api/v1/agent-runners/enroll"]
