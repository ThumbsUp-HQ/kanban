# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PTH101, PTH108, PTH110, PLR0917, BLE001
"""Command-line interface for kanban-agent-runner: enroll & run subcommands (KB-P5-22b)."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import signal
import socket
import sys
import tempfile
import tomllib
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Final

import httpx
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from agent.remote_runner.config import (
    KeyPermissionsError,
    RunnerConfig,
    load_runner_config,
    validate_key_permissions,
)
from agent.remote_runner.daemon import (
    EXIT_CODE_REVOKED,
    RunnerDaemon,
    RunnerRevokedError,
)
from kanban.logging import configure_logging

__all__ = [
    "default_runner_config_path",
    "default_runner_state_dir",
    "enroll_runner",
    "main",
    "run_daemon",
]

_HTTP_CREATED: Final[int] = 201


def _generate_ecdsa_key_and_csr(hostname: str) -> tuple[bytes, str]:
    """Generate an ECDSA P-256 private key and PKCS#10 Certificate Signing Request."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(
            x509.Name(
                [
                    x509.NameAttribute(NameOID.COMMON_NAME, hostname),
                    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "👍kanban Remote Runner Node"),
                ]
            )
        )
        .sign(private_key, hashes.SHA256())
    )
    csr_pem = csr.public_bytes(serialization.Encoding.PEM).decode("ascii")
    return key_pem, csr_pem


def _toml_str(value: str) -> str:
    """Serialize a string safely as an escaped TOML basic string literal."""
    return json.dumps(value)


def _resolve_absolute_wss_url(server_url: str, raw_wss_url: str) -> str:
    """Validate and resolve a runner WebSocket URL strictly to an absolute wss:// URI."""
    candidate = RunnerConfig.validate_wss_url(raw_wss_url)
    if candidate is None or not candidate:
        msg = "Enrollment response missing valid wss_url"
        raise ValueError(msg)
    if candidate.startswith("/"):
        base = RunnerConfig._derive_ws_base(server_url)  # noqa: SLF001
        return f"{base}{candidate}"
    return candidate


def _parse_enrollment_response(data: object, server_url: str) -> tuple[str, str, str, str]:
    """Validate and normalize enrollment JSON fields before touching state_dir."""
    if not isinstance(data, dict):
        msg = "Enrollment response must be a JSON object"
        raise TypeError(msg)

    raw_runner_id = data.get("runner_id")
    if not isinstance(raw_runner_id, str) or not raw_runner_id.strip():
        msg = "Enrollment response missing valid runner_id UUID"
        raise ValueError(msg)
    try:
        runner_id = str(uuid.UUID(raw_runner_id.strip()))
    except (ValueError, TypeError, AttributeError) as exc:
        msg = f"Invalid runner_id in enrollment response: {exc}"
        raise ValueError(msg) from exc

    client_cert_pem = data.get("client_cert_pem")
    ca_cert_pem = data.get("ca_cert_pem")
    raw_wss_url = data.get("wss_url")
    if not isinstance(client_cert_pem, str) or not client_cert_pem.strip():
        msg = "Enrollment response missing valid client_cert_pem"
        raise ValueError(msg)
    if not isinstance(ca_cert_pem, str) or not ca_cert_pem.strip():
        msg = "Enrollment response missing valid ca_cert_pem"
        raise ValueError(msg)
    if not isinstance(raw_wss_url, str) or not raw_wss_url.strip():
        msg = "Enrollment response missing valid wss_url"
        raise ValueError(msg)
    wss_url = _resolve_absolute_wss_url(server_url, raw_wss_url)
    return runner_id, client_cert_pem, ca_cert_pem, wss_url


def _write_secure_file(path: Path, data: bytes | str, mode: int = 0o600) -> None:
    """Atomically write file with strict POSIX permissions using os.fchmod on fd."""
    if path.parent.is_symlink():
        msg = f"Refusing to write inside symlink directory: {path.parent}"
        raise KeyPermissionsError(msg)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix="tmp-key-", suffix=".tmp")
    fd_owned = True
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            fd_owned = False
            if isinstance(data, str):
                f.write(data.encode("utf-8"))
            else:
                f.write(data)
        Path(tmp_path).replace(path)
    except Exception:
        if fd_owned:
            with contextlib.suppress(OSError):
                os.close(fd)
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def default_runner_state_dir() -> Path:
    """Return default runner state directory with 0o700 permissions."""
    # CASCADING CONTRACT [STOR-08]: Persistent mTLS client keypair & runner.toml state root.
    env_override = os.environ.get("KB_RUNNER_STATE_DIR") or os.environ.get(
        "KANBAN_RUNNER_STATE_DIR"
    )
    if env_override:
        state_dir = Path(env_override)
    elif (hasattr(os, "geteuid") and os.geteuid() == 0) or str(Path.home()) == "/nonexistent":
        state_dir = Path("/var/lib/kanban-runner")
    else:
        state_dir = (
            Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "kanban-runner"
        )

    if state_dir.is_symlink():
        msg = f"Runner state directory must not be a symlink: {state_dir}"
        raise KeyPermissionsError(msg)
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    return state_dir


def default_runner_config_path() -> Path:
    """Return default runner configuration file path."""
    env_config = os.environ.get("KB_RUNNER_CONFIG")
    if env_config:
        return Path(env_config)

    state_dir = default_runner_state_dir()
    for candidate in (
        state_dir / "runner.toml",
        state_dir / "config.yaml",
        Path("/etc/kanban-runner/runner.toml"),
        Path("/etc/kanban-runner/config.yaml"),
    ):
        if candidate.is_file():
            return candidate

    return state_dir / "runner.toml"


def _build_and_write_configs(
    state_dir: Path,
    enrollment_meta: dict[str, str],
    server_ca_src: Path | None,
) -> Path:
    """Validate and atomically write runner.toml and config.yaml with separated server CA."""
    cert_path = state_dir / "client.crt"
    key_path = state_dir / "client.key"
    ca_pem_path = state_dir / "ca.pem"
    runner_id = enrollment_meta["runner_id"]
    server_url = enrollment_meta["server_url"]
    wss_url = enrollment_meta["wss_url"]
    pool_slug = enrollment_meta["pool_slug"]

    if server_ca_src is not None:
        explicit_ca_path = state_dir / "server-ca.pem"
        _write_secure_file(explicit_ca_path, server_ca_src.read_bytes(), mode=0o600)
        server_ca_path: Path | None = explicit_ca_path
        tls_use_system_ca = False
    else:
        server_ca_path = None
        tls_use_system_ca = True

    toml_lines = [
        f"runner_id = {_toml_str(runner_id)}",
        f"server_url = {_toml_str(server_url)}",
        f"wss_url = {_toml_str(wss_url)}",
        f"cert_path = {_toml_str(str(cert_path))}",
        f"key_path = {_toml_str(str(key_path))}",
        f"ca_cert_path = {_toml_str(str(ca_pem_path))}",
        *(
            [f"tls_ca_cert_path = {_toml_str(str(server_ca_path))}"]
            if server_ca_path is not None
            else []
        ),
        f"tls_use_system_ca = {'true' if tls_use_system_ca else 'false'}",
        "allowed_repos = []",
        f"pool_slug = {_toml_str(pool_slug)}",
    ]
    toml_content = "\n".join(toml_lines) + "\n"
    RunnerConfig.model_validate(tomllib.loads(toml_content))

    runner_toml_path = state_dir / "runner.toml"
    _write_secure_file(runner_toml_path, toml_content, mode=0o600)

    config_dict: dict[str, Any] = {
        "runner_id": runner_id,
        "server_url": server_url,
        "pool_slug": pool_slug,
        "client_cert_path": str(cert_path),
        "client_key_path": str(key_path),
        "ca_cert_path": str(ca_pem_path),
        "tls_use_system_ca": tls_use_system_ca,
        "wss_url": wss_url,
        "state_dir": str(state_dir),
        "max_concurrency": 1,
        "capabilities": {},
        "repo_mounts": {},
    }
    if server_ca_path is not None:
        config_dict["tls_ca_cert_path"] = str(server_ca_path)
    _write_secure_file(state_dir / "config.yaml", yaml.safe_dump(config_dict), mode=0o600)
    return runner_toml_path


def enroll_runner(  # noqa: PLR0913
    server_url: str,
    enrollment_token: str,
    pool_slug: str,
    state_dir: Path,
    hostname: str | None = None,
    ca_cert_path: Path | None = None,
    client: httpx.Client | None = None,
) -> Path:
    """Execute single-use enrollment exchange and write certificates to state directory."""
    token = enrollment_token.strip()
    if not token:
        msg = "Enrollment token is empty"
        raise ValueError(msg)
    RunnerConfig.validate_pool_slug(pool_slug)
    validated_server_url = RunnerConfig.validate_server_url(server_url)
    if state_dir.is_symlink():
        msg = f"Runner state directory must not be a symlink: {state_dir}"
        raise KeyPermissionsError(msg)

    if ca_cert_path is not None:
        if not ca_cert_path.is_file():
            msg = f"Explicit CA certificate file not found: {ca_cert_path}"
            raise FileNotFoundError(msg)
        verify: Any = str(ca_cert_path)
    else:
        verify = True

    host = hostname or socket.gethostname()
    key_pem, csr_pem = _generate_ecdsa_key_and_csr(host)

    # Submit CSR to enrollment endpoint
    parsed_srv = urllib.parse.urlsplit(validated_server_url)
    base_path = parsed_srv.path.rstrip("/")
    enroll_url = urllib.parse.urlunsplit(
        (
            parsed_srv.scheme,
            parsed_srv.netloc,
            f"{base_path}/api/v1/agent-runners/enroll",
            "",
            "",
        )
    )
    payload = {
        "enrollment_token": token,
        "csr_pem": csr_pem,
        "hostname": host,
        "capabilities": {"os": sys.platform, "python": sys.version.split()[0]},
    }

    if client is not None:
        resp = client.post(enroll_url, json=payload)
    else:
        with httpx.Client(verify=verify, timeout=30.0, follow_redirects=False) as http_client:
            resp = http_client.post(enroll_url, json=payload)

    if resp.status_code != _HTTP_CREATED:
        msg = f"Enrollment failed with status {resp.status_code}: {resp.text}"
        raise RuntimeError(msg)

    runner_id, client_cert_pem, ca_cert_pem, wss_url = _parse_enrollment_response(
        resp.json(), validated_server_url
    )

    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    key_path = state_dir / "client.key"
    cert_path = state_dir / "client.crt"
    ca_pem_path = state_dir / "ca.pem"
    ca_crt_path = state_dir / "ca.crt"

    _write_secure_file(key_path, key_pem, mode=0o600)
    _write_secure_file(cert_path, client_cert_pem, mode=0o644)
    _write_secure_file(ca_pem_path, ca_cert_pem, mode=0o600)
    _write_secure_file(ca_crt_path, ca_cert_pem, mode=0o644)

    return _build_and_write_configs(
        state_dir,
        {
            "runner_id": runner_id,
            "server_url": validated_server_url,
            "wss_url": wss_url,
            "pool_slug": pool_slug,
        },
        ca_cert_path,
    )


def run_daemon(config_path: Path) -> int:
    """Run RunnerDaemon from config file, handling graceful shutdown."""
    config = load_runner_config(config_path)
    key_path = config.client_key_path or config.key_path
    if key_path is not None:
        validate_key_permissions(key_path)

    daemon = RunnerDaemon(config)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def _sig_handler() -> None:
        daemon.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, _sig_handler)

    try:
        loop.run_until_complete(daemon.run_forever())
    except RunnerRevokedError:
        return EXIT_CODE_REVOKED
    except KeyboardInterrupt:
        daemon.stop()
        return 0
    else:
        return 0
    finally:
        loop.close()


def main(argv: list[str] | None = None) -> int:
    """Execute the main CLI entrypoint for kanban-agent-runner."""
    configure_logging()
    raw_args = list(argv if argv is not None else sys.argv[1:])

    # Security check: reject passing --token on CLI arguments to protect /proc/cmdline
    for arg in raw_args:
        if arg == "--token" or arg.startswith("--token="):
            sys.stderr.write(
                "ERROR: Passing --token on CLI arguments is rejected for security. "
                "Use --token-stdin to provide single-use enrollment tokens.\n"
            )
            return 2

    parser = argparse.ArgumentParser(
        prog="kanban-agent-runner",
        description="Outbound mTLS WSS agent runner daemon for 👍kanban",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Enroll subcommand
    enroll_parser = subparsers.add_parser("enroll", help="Enroll runner with server using token")
    enroll_parser.add_argument(
        "--server-url",
        "--url",
        dest="server_url",
        required=True,
        help="Base HTTPS URL of 👍kanban server",
    )
    enroll_parser.add_argument(
        "--token-stdin",
        action="store_true",
        required=True,
        help="Read single-use enrollment token from stdin",
    )
    enroll_parser.add_argument("--pool", required=True, dest="pool_slug", help="Pool slug")
    enroll_parser.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="Directory to store certificates and config (defaults to system or user state dir)",
    )
    enroll_parser.add_argument("--hostname", help="Node hostname for CSR common name")
    enroll_parser.add_argument(
        "--ca-cert", type=Path, dest="ca_cert_path", help="Server CA bundle path"
    )

    # Run subcommand
    run_parser = subparsers.add_parser("run", help="Start agent runner daemon")
    run_parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to runner config.yaml or runner.toml (defaults to auto-detected runner config)",
    )

    args = parser.parse_args(raw_args)

    if args.subcommand == "enroll":
        state_dir = args.state_dir if args.state_dir is not None else default_runner_state_dir()
        token = sys.stdin.read().strip()
        try:
            cfg_path = enroll_runner(
                server_url=args.server_url,
                enrollment_token=token,
                pool_slug=args.pool_slug,
                state_dir=state_dir,
                hostname=args.hostname,
                ca_cert_path=args.ca_cert_path,
            )
        except Exception as exc:
            sys.stderr.write(f"Enrollment error: {exc}\n")
            return 1
        else:
            sys.stdout.write(f"Enrollment successful. Config written to {cfg_path}\n")
            return 0

    if args.subcommand == "run":
        config_path = args.config if args.config is not None else default_runner_config_path()
        try:
            return run_daemon(config_path)
        except KeyPermissionsError as exc:
            sys.stderr.write(f"Security error: {exc}\n")
        except Exception as exc:
            sys.stderr.write(f"Runner error: {exc}\n")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
