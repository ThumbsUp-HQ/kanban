# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for KAN-762 (SEC-RUNNR-006): TLS, wss:// & CA separation."""

from __future__ import annotations

import ipaddress
import ssl
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import websockets
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from agent.remote_runner.cli import enroll_runner
from agent.remote_runner.config import RunnerConfig, load_runner_config
from agent.remote_runner.daemon import RunnerDaemon
from agent.testing.fixtures import FixtureCLIRunner, FixtureLLMProvider

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_ca_and_leaf(
    *,
    ca_cn: str,
    leaf_cn: str,
    san_localhost: bool = False,
    eku: x509.ObjectIdentifier,
) -> tuple[str, str, bytes]:
    """Generate a self-signed CA cert PEM and signed leaf cert/key PEMs."""
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ca_cn)])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, leaf_cn)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(leaf_name)
        .issuer_name(ca_cert.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
    )
    if san_localhost:
        builder = builder.add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
    leaf_cert = builder.sign(ca_key, hashes.SHA256())

    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    leaf_pem = leaf_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = leaf_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return ca_pem, leaf_pem, key_pem


def _mock_enroll_client(
    *,
    runner_id: str,
    client_cert_pem: str,
    client_ca_pem: str,
    wss_url: str = "/api/v1/agent-runners/ws",
) -> httpx.Client:
    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=201,
            json={
                "runner_id": runner_id,
                "client_cert_pem": client_cert_pem,
                "ca_cert_pem": client_ca_pem,
                "wss_url": wss_url,
            },
        )

    return httpx.Client(transport=httpx.MockTransport(_handler))


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_sec_runnr_006_positive_https_wss_and_ca_separation(
    tmp_path: Path,
) -> None:
    """enroll_runner separates server TLS CA from workspace client-auth CA end-to-end."""
    # Separate Server Ingress CA vs Workspace Client-Auth CA
    srv_ca_pem, srv_cert_pem, srv_key_pem = _make_ca_and_leaf(
        ca_cn="Ingress Server CA",
        leaf_cn="localhost",
        san_localhost=True,
        eku=ExtendedKeyUsageOID.SERVER_AUTH,
    )
    ws_ca_pem, cli_cert_pem, cli_key_pem = _make_ca_and_leaf(
        ca_cn="Workspace Client CA",
        leaf_cn="runner-leaf",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )

    srv_ca_file = tmp_path / "ingress-ca.pem"
    srv_ca_file.write_text(srv_ca_pem, encoding="utf-8")
    srv_cert_file = tmp_path / "srv.crt"
    srv_cert_file.write_text(srv_cert_pem, encoding="utf-8")
    srv_key_file = tmp_path / "srv.key"
    srv_key_file.write_bytes(srv_key_pem)

    # 1. Explicit --ca-cert persists server-ca.pem separately from workspace ca.pem
    state_explicit = tmp_path / "state-explicit"
    rid_1 = str(uuid.uuid4())
    toml_explicit = enroll_runner(
        server_url="https://localhost:8443",
        enrollment_token="kb_rnr_enroll_explicit_ca",  # noqa: S106
        pool_slug="tls-pool",
        state_dir=state_explicit,
        ca_cert_path=srv_ca_file,
        client=_mock_enroll_client(
            runner_id=rid_1,
            client_cert_pem=cli_cert_pem,
            client_ca_pem=ws_ca_pem,
        ),
    )

    cfg_explicit = load_runner_config(toml_explicit)
    assert cfg_explicit.ca_cert_path == state_explicit / "ca.pem"
    assert cfg_explicit.tls_ca_cert_path == state_explicit / "server-ca.pem"
    assert cfg_explicit.tls_use_system_ca is False
    assert (cfg_explicit.tls_ca_cert_path.stat().st_mode & 0o777) == 0o600

    # Replace enrolled dummy key/cert with leaf signed by Workspace Client CA
    (state_explicit / "client.crt").write_text(cli_cert_pem, encoding="utf-8")
    (state_explicit / "client.key").write_bytes(cli_key_pem)
    (state_explicit / "client.key").chmod(0o600)

    # Real TLS 1.3 server: presents Ingress Server CA chain, requires Workspace Client CA
    server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ssl.minimum_version = ssl.TLSVersion.TLSv1_3
    server_ssl.verify_mode = ssl.CERT_REQUIRED
    server_ssl.load_cert_chain(certfile=str(srv_cert_file), keyfile=str(srv_key_file))
    server_ssl.load_verify_locations(cafile=str(state_explicit / "ca.pem"))

    client_ssl = RunnerDaemon(cfg_explicit).build_ssl_context()
    assert client_ssl.minimum_version == ssl.TLSVersion.TLSv1_3

    server = await websockets.serve(
        lambda ws: ws.close(),
        "127.0.0.1",
        0,
        ssl=server_ssl,
    )
    port = server.sockets[0].getsockname()[1]
    try:
        async with websockets.connect(
            f"wss://127.0.0.1:{port}",
            ssl=client_ssl,
        ):
            pass
    finally:
        server.close()
        await server.wait_closed()


def test_sec_runnr_006_positive_system_ca_separation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without --ca-cert, enroll_runner verifies with system CA and keeps client CA separate."""
    ws_ca_pem, cli_cert_pem, cli_key_pem = _make_ca_and_leaf(
        ca_cn="Workspace Client CA",
        leaf_cn="runner-leaf",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    state_sys = tmp_path / "state-system"
    rid_2 = str(uuid.uuid4())
    captured_verify: list[object] = []
    orig_client_cls = httpx.Client

    def _capture_httpx(*_a: object, **kw: object) -> httpx.Client:
        captured_verify.append(kw.get("verify"))
        return orig_client_cls(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    201,
                    json={
                        "runner_id": rid_2,
                        "client_cert_pem": cli_cert_pem,
                        "ca_cert_pem": ws_ca_pem,
                        "wss_url": "/api/v1/agent-runners/ws",
                    },
                )
            )
        )

    monkeypatch.setattr(httpx, "Client", _capture_httpx)
    toml_sys = enroll_runner(
        server_url="https://kanban.internal",
        enrollment_token="kb_rnr_enroll_sys_ca",  # noqa: S106
        pool_slug="tls-pool",
        state_dir=state_sys,
    )
    assert captured_verify == [True]
    cfg_sys = load_runner_config(toml_sys)
    assert cfg_sys.tls_use_system_ca is True
    assert cfg_sys.tls_ca_cert_path is None
    assert cfg_sys.ca_cert_path == state_sys / "ca.pem"

    # Install matching leaf cert + key pair so load_cert_chain verifies cleanly
    (state_sys / "client.crt").write_text(cli_cert_pem, encoding="utf-8")
    (state_sys / "client.key").write_bytes(cli_key_pem)
    (state_sys / "client.key").chmod(0o600)

    default_cert_calls: list[ssl.Purpose] = []
    monkeypatch.setattr(
        ssl.SSLContext,
        "load_default_certs",
        lambda _self, purpose=ssl.Purpose.SERVER_AUTH: default_cert_calls.append(purpose),
    )
    RunnerDaemon(cfg_sys).build_ssl_context()
    assert default_cert_calls == [ssl.Purpose.SERVER_AUTH]


@pytest.mark.parametrize(
    "bad_server_url",
    [
        "http://kanban.internal",
        "http://127.0.0.1:8000",
        "ws://kanban.internal",
        "ftp://kanban.internal",
        "https://",
        "kanban.internal",
    ],
)
def test_sec_runnr_006_cleartext_server_url_rejected(
    tmp_path: Path,
    bad_server_url: str,
) -> None:
    """Cleartext http://, ws://, and non-https server URLs fail closed everywhere."""
    key_file = tmp_path / "client.key"
    key_file.write_text("key", encoding="utf-8")
    key_file.chmod(0o600)
    cert_file = tmp_path / "client.crt"
    cert_file.write_text("cert", encoding="utf-8")
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text("ca", encoding="utf-8")

    with pytest.raises(ValueError, match="https://"):
        RunnerConfig(
            server_url=bad_server_url,
            pool_slug="tls-pool",
            client_cert_path=cert_file,
            client_key_path=key_file,
            ca_cert_path=ca_file,
        )

    valid_cfg = RunnerConfig(
        server_url="https://kanban.internal",
        pool_slug="tls-pool",
        client_cert_path=cert_file,
        client_key_path=key_file,
        ca_cert_path=ca_file,
        tls_ca_cert_path=ca_file,
    )
    tampered = valid_cfg.model_copy(update={"server_url": bad_server_url})
    with pytest.raises(ValueError, match="https://"):
        tampered.resolve_wss_url()

    state_dir = tmp_path / "cleartext-enroll"
    with pytest.raises(ValueError, match="https://"):
        enroll_runner(
            server_url=bad_server_url,
            enrollment_token="kb_rnr_enroll_cleartext",  # noqa: S106
            pool_slug="tls-pool",
            state_dir=state_dir,
            client=_mock_enroll_client(
                runner_id=str(uuid.uuid4()),
                client_cert_pem="cert",
                client_ca_pem="ca",
            ),
        )
    assert not (state_dir / "client.key").exists()


@pytest.mark.asyncio
async def test_sec_runnr_006_cleartext_ws_and_missing_tls_files_fail_closed(
    tmp_path: Path,
) -> None:
    """ws:// URLs, missing --ca-cert, and missing TLS files fail closed without fallback."""
    key_file = tmp_path / "client.key"
    key_file.write_text("key", encoding="utf-8")
    key_file.chmod(0o600)
    cert_file = tmp_path / "client.crt"
    cert_file.write_text("cert", encoding="utf-8")
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text("ca", encoding="utf-8")

    # 1. ws://, http://, and protocol-relative // in wss_url fail closed
    for bad_wss in (
        "ws://kanban.internal/api/v1/agent-runners/ws",
        "http://kanban.internal/api/v1/agent-runners/ws",
        "https://kanban.internal/api/v1/agent-runners/ws",
        "//evil.example/ws",
    ):
        with pytest.raises(ValueError, match="wss://"):
            RunnerConfig(
                server_url="https://kanban.internal",
                wss_url=bad_wss,
                pool_slug="tls-pool",
                client_cert_path=cert_file,
                client_key_path=key_file,
                ca_cert_path=ca_file,
            )

    valid_cfg = RunnerConfig(
        server_url="https://kanban.internal",
        pool_slug="tls-pool",
        client_cert_path=cert_file,
        client_key_path=key_file,
        ca_cert_path=ca_file,
        tls_ca_cert_path=ca_file,
    )
    tampered_wss = valid_cfg.model_copy(update={"wss_url": "ws://kanban.internal/ws"})
    with pytest.raises(ValueError, match="wss://"):
        tampered_wss.resolve_wss_url()

    # Enrollment rejecting server-returned ws:// response
    state_ws = tmp_path / "ws-enroll"
    with pytest.raises(ValueError, match="wss://"):
        enroll_runner(
            server_url="https://kanban.internal",
            enrollment_token="kb_rnr_enroll_ws_resp",  # noqa: S106
            pool_slug="tls-pool",
            state_dir=state_ws,
            client=_mock_enroll_client(
                runner_id=str(uuid.uuid4()),
                client_cert_pem="cert",
                client_ca_pem="ca",
                wss_url="ws://kanban.internal/api/v1/agent-runners/ws",
            ),
        )
    assert not (state_ws / "client.key").exists()

    # Direct _connect_and_run refuses ws:// even if called internally
    daemon = RunnerDaemon(valid_cfg)
    with pytest.raises(ValueError, match="non-wss"):
        await daemon._connect_and_run(  # noqa: SLF001
            "ws://kanban.internal/api/v1/agent-runners/ws",
            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        )

    # 2. Missing explicit --ca-cert raises FileNotFoundError before HTTP enrollment
    http_called = False

    def _no_http(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(201, json={})

    with pytest.raises(FileNotFoundError, match="Explicit CA certificate file not found"):
        enroll_runner(
            server_url="https://kanban.internal",
            enrollment_token="kb_rnr_enroll_missing_ca",  # noqa: S106
            pool_slug="tls-pool",
            state_dir=tmp_path / "missing-ca-enroll",
            ca_cert_path=tmp_path / "typo-ca.pem",
            client=httpx.Client(transport=httpx.MockTransport(_no_http)),
        )
    assert http_called is False

    # 3. RunnerDaemon.build_ssl_context fails closed with FileNotFoundError on every missing file
    for update, match_re in (
        ({"client_cert_path": tmp_path / "missing.crt"}, "Client certificate file not found"),
        ({"ca_cert_path": tmp_path / "missing-ca.pem"}, "CA certificate file not found"),
        ({"tls_ca_cert_path": tmp_path / "missing-tls-ca.pem"}, "Server TLS CA"),
    ):
        with pytest.raises(FileNotFoundError, match=match_re):
            RunnerDaemon(valid_cfg.model_copy(update=update)).build_ssl_context()

    # Missing key_path detected by build_ssl_context directly even if __init__ saw a deleted file
    temp_key = tmp_path / "ephemeral.key"
    temp_key.write_text("k", encoding="utf-8")
    temp_key.chmod(0o600)
    d_key_missing = RunnerDaemon(
        valid_cfg.model_copy(update={"client_key_path": temp_key, "key_path": temp_key})
    )
    temp_key.unlink()
    with pytest.raises(FileNotFoundError, match="Client private key file not found"):
        d_key_missing.build_ssl_context()


def test_sec_runnr_006_env_modes_and_offline_fixtures(tmp_path: Path) -> None:
    """System-CA, explicit tls_ca_cert_path, loopback single-CA & offline fixtures work."""
    ca_pem, cert_pem, key_pem = _make_ca_and_leaf(
        ca_cn="Compat CA",
        leaf_cn="runner-compat",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    cert_file = tmp_path / "client.crt"
    cert_file.write_text(cert_pem, encoding="utf-8")
    key_file = tmp_path / "client.key"
    key_file.write_bytes(key_pem)
    key_file.chmod(0o600)
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text(ca_pem, encoding="utf-8")

    # System-CA config without ca_cert_path satisfies RunnerConfig
    cfg_sys = RunnerConfig(
        server_url="https://kanban.example.com",
        pool_slug="compat-pool",
        client_cert_path=cert_file,
        client_key_path=key_file,
        tls_use_system_ca=True,
    )
    assert cfg_sys.resolve_wss_url() == "wss://kanban.example.com/api/v1/agent-runners/ws"
    ctx_sys = RunnerDaemon(cfg_sys).build_ssl_context()
    assert ctx_sys.minimum_version == ssl.TLSVersion.TLSv1_3

    # Explicit tls_ca_cert_path without ca_cert_path satisfies RunnerConfig
    cfg_tls = RunnerConfig(
        server_url="https://kanban.example.com",
        pool_slug="compat-pool",
        client_cert_path=cert_file,
        client_key_path=key_file,
        tls_ca_cert_path=ca_file,
    )
    assert RunnerDaemon(cfg_tls).build_ssl_context().verify_mode == ssl.CERT_REQUIRED

    # Explicit single-CA loopback fixture (non-workspace CN) succeeds when tls_ca_cert_path is set
    cfg_loopback = RunnerConfig(
        server_url="https://127.0.0.1:8443",
        pool_slug="compat-pool",
        client_cert_path=cert_file,
        client_key_path=key_file,
        ca_cert_path=ca_file,
        tls_ca_cert_path=ca_file,
    )
    assert RunnerDaemon(cfg_loopback).build_ssl_context().verify_mode == ssl.CERT_REQUIRED

    # Offline FixtureCLIRunner & FixtureLLMProvider remain deterministic
    cli_fixture = FixtureCLIRunner(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "cli_agy_approve.yaml"
    )
    llm_fixture = FixtureLLMProvider(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "gate_approve_simple.yaml"
    )
    assert cli_fixture is not None
    assert llm_fixture is not None


@pytest.mark.asyncio
async def test_sec_runnr_006_rejects_workspace_ca_fallback_for_server_tls(
    tmp_path: Path,
) -> None:
    """Workspace client-auth CA must never be used or accepted for server TLS verification."""
    ws_id = uuid.uuid4()
    ws_ca_pem, cli_cert_pem, cli_key_pem = _make_ca_and_leaf(
        ca_cn=f"👍kanban Runner CA {ws_id}",
        leaf_cn="runner-ws",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    ws_alias_ca_pem, _, _ = _make_ca_and_leaf(
        ca_cn="Workspace Client CA",
        leaf_cn="runner-alias",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    generic_ca_pem, _, _ = _make_ca_and_leaf(
        ca_cn="Test CA",
        leaf_cn="runner-generic",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )

    cert_file = tmp_path / "client.crt"
    cert_file.write_text(cli_cert_pem, encoding="utf-8")
    key_file = tmp_path / "client.key"
    key_file.write_bytes(cli_key_pem)
    key_file.chmod(0o600)

    ws_ca_file = tmp_path / "ws-ca.pem"
    ws_ca_file.write_text(ws_ca_pem, encoding="utf-8")
    ws_alias_ca_file = tmp_path / "ws-alias-ca.pem"
    ws_alias_ca_file.write_text(ws_alias_ca_pem, encoding="utf-8")
    generic_ca_file = tmp_path / "generic-ca.pem"
    generic_ca_file.write_text(generic_ca_pem, encoding="utf-8")

    sleeps: list[float] = []

    async def _no_sleep(sec: float) -> None:
        sleeps.append(sec)

    # 1. ca_cert_path-only config (tls_ca_cert_path=None, tls_use_system_ca=False) fails closed
    for candidate_ca in (ws_ca_file, ws_alias_ca_file, generic_ca_file):
        cfg_fallback = RunnerConfig(
            server_url="https://kanban.internal",
            pool_slug="ws-fallback-blocked",
            client_cert_path=cert_file,
            client_key_path=key_file,
            ca_cert_path=candidate_ca,
        )
        daemon = RunnerDaemon(cfg_fallback, sleep_func=_no_sleep)
        with pytest.raises(ValueError, match="CA_ROLE_CONFUSION"):
            daemon.build_ssl_context()
        with pytest.raises(ValueError, match="CA_ROLE_CONFUSION"):
            await daemon.run_forever()
    assert sleeps == []

    # 2. Explicitly passing a Kanban Workspace Runner Client-Auth CA as tls_ca_cert_path fails
    for ws_ca in (ws_ca_file, ws_alias_ca_file):
        for configured_ca_path in (ws_ca, None):
            cfg_confused = RunnerConfig(
                server_url="https://kanban.internal",
                pool_slug="ws-explicit-confused",
                client_cert_path=cert_file,
                client_key_path=key_file,
                ca_cert_path=configured_ca_path,
                tls_ca_cert_path=ws_ca,
            )
            with pytest.raises(ValueError, match="CA_ROLE_CONFUSION"):
                RunnerDaemon(cfg_confused).build_ssl_context()


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_sec_runnr_006_malformed_tls_ca_and_cross_ca_handshake_rejected(
    tmp_path: Path,
) -> None:
    """Malformed server CA fails closed and separated ingress CA rejects workspace-signed server."""
    ws_id = uuid.uuid4()
    ws_ca_pem, cli_cert_pem, cli_key_pem = _make_ca_and_leaf(
        ca_cn=f"👍kanban Runner CA {ws_id}",
        leaf_cn="runner-ws",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    srv_ca_pem, _, _ = _make_ca_and_leaf(
        ca_cn="Ingress Server CA",
        leaf_cn="localhost",
        san_localhost=True,
        eku=ExtendedKeyUsageOID.SERVER_AUTH,
    )
    _, bogus_srv_cert_pem, bogus_srv_key_pem = _make_ca_and_leaf(
        ca_cn=f"👍kanban Runner CA {ws_id}",
        leaf_cn="localhost",
        san_localhost=True,
        eku=ExtendedKeyUsageOID.SERVER_AUTH,
    )

    cert_file = tmp_path / "client.crt"
    cert_file.write_text(cli_cert_pem, encoding="utf-8")
    key_file = tmp_path / "client.key"
    key_file.write_bytes(cli_key_pem)
    key_file.chmod(0o600)
    ws_ca_file = tmp_path / "ws-ca.pem"
    ws_ca_file.write_text(ws_ca_pem, encoding="utf-8")
    srv_ca_file = tmp_path / "ingress-ca.pem"
    srv_ca_file.write_text(srv_ca_pem, encoding="utf-8")
    malformed_ca_file = tmp_path / "malformed-ca.pem"
    malformed_ca_file.write_text("not-a-valid-pem", encoding="utf-8")

    cfg_malformed = RunnerConfig(
        server_url="https://kanban.internal",
        pool_slug="malformed-tls-ca",
        client_cert_path=cert_file,
        client_key_path=key_file,
        ca_cert_path=ws_ca_file,
        tls_ca_cert_path=malformed_ca_file,
    )
    with pytest.raises(ssl.SSLError):
        RunnerDaemon(cfg_malformed).build_ssl_context()

    bogus_srv_cert_file = tmp_path / "bogus-srv.crt"
    bogus_srv_cert_file.write_text(bogus_srv_cert_pem, encoding="utf-8")
    bogus_srv_key_file = tmp_path / "bogus-srv.key"
    bogus_srv_key_file.write_bytes(bogus_srv_key_pem)

    server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ssl.minimum_version = ssl.TLSVersion.TLSv1_3
    server_ssl.verify_mode = ssl.CERT_REQUIRED
    server_ssl.load_cert_chain(certfile=str(bogus_srv_cert_file), keyfile=str(bogus_srv_key_file))
    server_ssl.load_verify_locations(cafile=str(ws_ca_file))

    cfg_separated = RunnerConfig(
        server_url="https://127.0.0.1:8443",
        pool_slug="separated-pool",
        client_cert_path=cert_file,
        client_key_path=key_file,
        ca_cert_path=ws_ca_file,
        tls_ca_cert_path=srv_ca_file,
    )
    client_ssl = RunnerDaemon(cfg_separated).build_ssl_context()

    server = await websockets.serve(lambda ws: ws.close(), "127.0.0.1", 0, ssl=server_ssl)
    port = server.sockets[0].getsockname()[1]
    try:
        with pytest.raises(ssl.SSLCertVerificationError):
            async with websockets.connect(f"wss://127.0.0.1:{port}", ssl=client_ssl):
                pass
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_sec_runnr_006_run_forever_fail_fast_and_concurrent_ssl_build(
    tmp_path: Path,
) -> None:
    """run_forever fails immediately on missing TLS/cleartext wss without reconnect sleeping."""
    ca_pem, cert_pem, key_pem = _make_ca_and_leaf(
        ca_cn="Boundary CA",
        leaf_cn="runner-boundary",
        eku=ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    cert_file = tmp_path / "client.crt"
    cert_file.write_text(cert_pem, encoding="utf-8")
    key_file = tmp_path / "client.key"
    key_file.write_bytes(key_pem)
    key_file.chmod(0o600)
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text(ca_pem, encoding="utf-8")

    sleeps: list[float] = []

    async def _no_sleep(sec: float) -> None:
        sleeps.append(sec)

    cfg = RunnerConfig(
        server_url="https://kanban.internal",
        pool_slug="boundary-pool",
        client_cert_path=cert_file,
        client_key_path=key_file,
        ca_cert_path=ca_file,
        tls_ca_cert_path=ca_file,
    )
    daemon_bad_ws = RunnerDaemon(
        cfg.model_copy(update={"wss_url": "ws://kanban.internal/ws"}),
        sleep_func=_no_sleep,
    )
    with pytest.raises(ValueError, match="wss://"):
        await daemon_bad_ws.run_forever()
    assert sleeps == []

    daemon_missing_ca = RunnerDaemon(
        cfg.model_copy(update={"ca_cert_path": tmp_path / "deleted.pem"}),
        sleep_func=_no_sleep,
    )
    with pytest.raises(FileNotFoundError):
        await daemon_missing_ca.run_forever()
    assert sleeps == []

    daemon_missing_tls_ca = RunnerDaemon(
        cfg.model_copy(update={"tls_ca_cert_path": tmp_path / "deleted-tls.pem"}),
        sleep_func=_no_sleep,
    )
    with pytest.raises(FileNotFoundError):
        await daemon_missing_tls_ca.run_forever()
    assert sleeps == []

    # Concurrent SSLContext builds across valid configs succeed cleanly
    def _build_one(_i: int) -> ssl.SSLContext:
        return RunnerDaemon(cfg).build_ssl_context()

    with ThreadPoolExecutor(max_workers=4) as pool:
        ctxs = list(pool.map(_build_one, range(4)))
    assert all(ctx.minimum_version == ssl.TLSVersion.TLSv1_3 for ctx in ctxs)
