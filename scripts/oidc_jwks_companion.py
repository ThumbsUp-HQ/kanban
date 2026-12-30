# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Local HTTPS OIDC JWKS companion server on 127.0.0.1:18083 for RFC 8693 workout (KAN-418)."""

from __future__ import annotations

import base64
import datetime
import hmac
import ipaddress
import json
import os
import secrets
import shutil
import ssl
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import joserfc.jwk
import joserfc.jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

COMPANION_PORT = 18083
COMPANION_HOST = "127.0.0.1"
ISSUER_URL = f"https://{COMPANION_HOST}:{COMPANION_PORT}"
KEY_ID = "companion-key-1"

MAX_MINT_BODY_BYTES = 16 * 1024
MAX_TTL_SECONDS = 86_400
MAX_CLAIM_STR_LEN = 512

ALLOWED_MINT_KEYS = frozenset({"sub", "aud", "iss", "ttl_seconds", "exp_in", "extra_claims"})
RESERVED_JWT_CLAIMS = frozenset({"iss", "sub", "aud", "exp", "nbf", "iat", "jti"})


def _ensure_private_dir(path: Path) -> Path:
    """Create or validate a non-symlink directory with mode 0o700."""
    if path.is_symlink():
        msg = "certificate directory must not be a symlink"
        raise ValueError(msg)
    if not path.exists():
        path.mkdir(parents=True, mode=0o700)
    if not path.is_dir():
        msg = "certificate path is not a directory"
        raise ValueError(msg)
    os.chmod(path, 0o700)
    return path


def _write_file_atomic(path: Path, data: bytes, mode: int) -> None:
    """Atomically write a file without following symlinks and with strict permissions."""
    if path.is_symlink():
        msg = f"refusing to overwrite symlink: {path.name}"
        raise ValueError(msg)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            msg = f"refusing to replace symlink: {path.name}"
            raise ValueError(msg)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def generate_ca_and_server_certs(
    out_dir: Path,
) -> tuple[Path, Path, Path]:
    """Generate self-signed CA and server certificates for 127.0.0.1."""
    _ensure_private_dir(out_dir)
    ca_key_path = out_dir / "ca.key"
    ca_crt_path = out_dir / "ca.crt"
    server_key_path = out_dir / "server.key"
    server_crt_path = out_dir / "server.crt"

    # 1. Generate CA
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "Kanban Workout Test CA"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Kanban Platform Test"),
        ]
    )
    now = datetime.datetime.now(datetime.UTC)
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )

    _write_file_atomic(
        ca_key_path,
        ca_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ),
        mode=0o600,
    )
    _write_file_atomic(ca_crt_path, ca_cert.public_bytes(serialization.Encoding.PEM), mode=0o644)

    # 2. Generate Server Certificate
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_name = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, COMPANION_HOST),
        ]
    )
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_name)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.IPAddress(ipaddress.ip_address(COMPANION_HOST)),
                    x509.DNSName("localhost"),
                ]
            ),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    _write_file_atomic(
        server_key_path,
        server_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ),
        mode=0o600,
    )
    _write_file_atomic(
        server_crt_path,
        server_cert.public_bytes(serialization.Encoding.PEM),
        mode=0o644,
    )

    return ca_crt_path, server_key_path, server_crt_path


def _validate_mint_payload(payload: Any) -> dict[str, Any]:
    """Validate and allowlist kwargs for POST /mint-token."""
    if not isinstance(payload, dict):
        msg = "invalid payload"
        raise ValueError(msg)

    unknown = set(payload.keys()) - ALLOWED_MINT_KEYS
    if unknown:
        msg = "disallowed request fields"
        raise ValueError(msg)

    kwargs: dict[str, Any] = {}
    for key in ("sub", "aud", "iss"):
        if key in payload:
            val = payload[key]
            if not isinstance(val, str) or not val or len(val) > MAX_CLAIM_STR_LEN:
                msg = "invalid claim value"
                raise ValueError(msg)
            kwargs[key] = val

    if "ttl_seconds" in payload and "exp_in" in payload:
        msg = "conflicting ttl fields"
        raise ValueError(msg)
    raw_ttl = payload.get("ttl_seconds", payload.get("exp_in"))
    if raw_ttl is not None:
        if isinstance(raw_ttl, bool) or not isinstance(raw_ttl, int):
            msg = "invalid ttl"
            raise ValueError(msg)
        if raw_ttl < 1 or raw_ttl > MAX_TTL_SECONDS:
            msg = "ttl out of bounds"
            raise ValueError(msg)
        kwargs["ttl_seconds"] = raw_ttl

    if "extra_claims" in payload:
        extra = payload["extra_claims"]
        if extra is not None:
            if not isinstance(extra, dict):
                msg = "invalid extra_claims"
                raise ValueError(msg)
            if set(extra.keys()) & RESERVED_JWT_CLAIMS:
                msg = "reserved claim override forbidden"
                raise ValueError(msg)
            kwargs["extra_claims"] = extra

    return kwargs


class OidcCompanionState:
    def __init__(self, cert_dir: Path, *, mint_auth_token: str | None = None) -> None:
        self.cert_dir = cert_dir
        self.mint_auth_token = mint_auth_token or secrets.token_urlsafe(32)
        self.ca_crt_path, self.server_key_path, self.server_crt_path = generate_ca_and_server_certs(
            cert_dir
        )
        self.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.jwk_dict = self._build_jwk()
        self.jwks_dict = {"keys": [self.jwk_dict]}

    def _build_jwk(self) -> dict[str, Any]:
        pub_numbers = self.signing_key.public_key().public_numbers()
        n_bytes = pub_numbers.n.to_bytes((pub_numbers.n.bit_length() + 7) // 8, byteorder="big")
        e_bytes = pub_numbers.e.to_bytes((pub_numbers.e.bit_length() + 7) // 8, byteorder="big")

        def b64url(b: bytes) -> str:
            return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")

        return {
            "kty": "RSA",
            "kid": KEY_ID,
            "use": "sig",
            "alg": "RS256",
            "n": b64url(n_bytes),
            "e": b64url(e_bytes),
        }

    def verify_mint_auth(self, auth_header: str | None, token_header: str | None) -> bool:
        """Verify bearer or X-Mint-Token header in constant time."""
        provided = ""
        if auth_header and auth_header.startswith("Bearer "):
            provided = auth_header[7:].strip()
        elif token_header:
            provided = token_header.strip()
        if not provided:
            return False
        return hmac.compare_digest(provided, self.mint_auth_token)

    def mint_jwt(
        self,
        sub: str = "repo:ThumbsUp-HQ/kanban:ref:refs/heads/main",
        aud: str = "kanban-workload-aud",
        iss: str = ISSUER_URL,
        ttl_seconds: int = 300,
        extra_claims: dict[str, Any] | None = None,
    ) -> str:
        if isinstance(ttl_seconds, bool) or not (1 <= ttl_seconds <= MAX_TTL_SECONDS):
            msg = "ttl_seconds out of bounds"
            raise ValueError(msg)
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": iss,
            "sub": sub,
            "aud": aud,
            "exp": now + ttl_seconds,
            "nbf": now - 10,
            "iat": now,
            "jti": f"workload-jti-{time.time_ns()}",
        }
        if extra_claims:
            if set(extra_claims.keys()) & RESERVED_JWT_CLAIMS:
                msg = "reserved claim override forbidden"
                raise ValueError(msg)
            claims.update(extra_claims)

        priv_pem = self.signing_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        rsa_key = joserfc.jwk.RSAKey.import_key(priv_pem, {"kid": KEY_ID})
        return joserfc.jwt.encode({"alg": "RS256", "kid": KEY_ID, "typ": "JWT"}, claims, rsa_key)


_GLOBAL_STATE: OidcCompanionState | None = None


class OidcHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        state = _GLOBAL_STATE
        if not state:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "server_unavailable"})
            return

        path = self.path.split("?")[0]
        if path == "/.well-known/openid-configuration":
            doc = {
                "issuer": ISSUER_URL,
                "authorization_endpoint": f"{ISSUER_URL}/oauth/authorize",
                "token_endpoint": f"{ISSUER_URL}/oauth/token",
                "jwks_uri": f"{ISSUER_URL}/.well-known/jwks.json",
                "id_token_signing_alg_values_supported": ["RS256"],
            }
            self._send_json(HTTPStatus.OK, doc)
            return

        if path == "/.well-known/jwks.json":
            self._send_json(HTTPStatus.OK, state.jwks_dict)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        state = _GLOBAL_STATE
        if not state:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "server_unavailable"})
            return

        path = self.path.split("?")[0]
        if path != "/mint-token":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return

        if not state.verify_mint_auth(
            self.headers.get("Authorization"),
            self.headers.get("X-Mint-Token"),
        ):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return

        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_request"})
            return
        if length < 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_request"})
            return
        if length > MAX_MINT_BODY_BYTES:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "payload_too_large"})
            return

        try:
            raw_body = self.rfile.read(length) if length else b""
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            kwargs = _validate_mint_payload(payload)
            token = state.mint_jwt(**kwargs)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_request"})
            return
        except Exception:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal_error"})
            return

        self._send_json(HTTPStatus.OK, {"token": token})


class OidcCompanionServer:
    def __init__(
        self,
        cert_dir: Path | None = None,
        *,
        mint_auth_token: str | None = None,
        port: int = COMPANION_PORT,
    ) -> None:
        global _GLOBAL_STATE
        self._owns_cert_dir = cert_dir is None
        if cert_dir is None:
            resolved_dir = Path(tempfile.mkdtemp(prefix="kan418-oidc-certs-"))
            os.chmod(resolved_dir, 0o700)
        else:
            resolved_dir = cert_dir
        self.cert_dir = resolved_dir
        self.state = OidcCompanionState(resolved_dir, mint_auth_token=mint_auth_token)
        _GLOBAL_STATE = self.state

        self.httpd = HTTPServer((COMPANION_HOST, port), OidcHandler)
        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ssl_ctx.load_cert_chain(
            certfile=str(self.state.server_crt_path),
            keyfile=str(self.state.server_key_path),
        )
        self.httpd.socket = ssl_ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=2.0)
        if self._owns_cert_dir:
            shutil.rmtree(self.cert_dir, ignore_errors=True)

    def mint_token(self, **kwargs: Any) -> str:
        return self.state.mint_jwt(**kwargs)


if __name__ == "__main__":
    configured_token = os.environ.get("KB_OIDC_MINT_TOKEN") or None
    server = OidcCompanionServer(mint_auth_token=configured_token)
    server.start()
    print(f"OIDC Companion running at {ISSUER_URL}")
    print(f"CA Cert: {server.state.ca_crt_path}")
    token = server.mint_token()
    print(f"Sample Token: {token[:25]}...")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.stop()
