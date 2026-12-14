# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: T201, C901, PLR0911, PLR0912, PLR0915, PLR2004, E501, BLE001, PTH101, TRY300
"""Authentication and configuration management for kanban-cli (KAN-48)."""

from __future__ import annotations

import base64
import errno
import hashlib
import ipaddress
import math
import os
import re
import secrets
import stat
import sys
import time
import tomllib
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import httpx

__all__ = [
    "ResolvedConfig",
    "auth_login",
    "auth_logout",
    "auth_status",
    "get_config_dir",
    "get_credentials_path",
    "load_config",
    "load_credentials",
    "resolve_config",
    "save_credentials",
    "validate_cli_url",
]

_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
_TOML_BARE_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF
_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F


def validate_cli_url(url: str) -> str:
    """Validate CLI base URL, enforcing HTTPS for all non-loopback hosts.

    Permits cleartext ``http://`` strictly for loopback hosts
    (``localhost``, ``127.0.0.1``, ``::1``), matching ``KanbanApiClient(mode="cli_remote")``.

    Raises:
        ValueError: If the URL is missing a scheme/host, uses an unsupported scheme,
            or uses plaintext ``http://`` for a non-loopback host.

    """
    raw = url.strip()
    if not raw:
        msg = "Invalid base URL (empty)"
        raise ValueError(msg)

    parsed = urllib.parse.urlparse(raw)
    if not parsed.scheme:
        msg = f"Invalid base URL (missing scheme): '{url}'"
        raise ValueError(msg)

    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme == "http":
        is_loopback = host in _LOOPBACK_HOSTS
        if not is_loopback and host:
            try:
                is_loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                is_loopback = False
        if not is_loopback:
            msg = (
                "Plaintext http:// base URL is strictly prohibited for remote hosts in "
                f"cli_remote mode: '{url}' "
                "(only loopback localhost, 127.0.0.1, [::1] permitted)"
            )
            raise ValueError(msg)
    elif scheme != "https":
        msg = (
            f"Unsupported base URL scheme '{parsed.scheme}' in cli_remote mode: "
            f"'{url}' (expected http:// for loopback or https:// for remote)"
        )
        raise ValueError(msg)

    if not host:
        msg = f"Invalid base URL (missing host): '{url}'"
        raise ValueError(msg)

    return raw.rstrip("/")


def _format_toml_basic_string(value: str) -> str:
    """Escape a Python string into a safe single-line TOML basic string."""
    out: list[str] = ['"']
    for ch in value:
        cp = ord(ch)
        if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
            msg = "Credentials value contains invalid UTF-16 lone surrogate"
            raise ValueError(msg)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        elif cp < _ASCII_CTRL_MAX or cp == _ASCII_DEL:
            out.append(f"\\u{cp:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _format_toml_key(key: str) -> str:
    """Format a TOML key safely, quoting non-bare keys with full escaping."""
    if not key:
        msg = "Credential key must be a non-empty string"
        raise ValueError(msg)
    if _TOML_BARE_KEY_RE.match(key):
        return key
    return _format_toml_basic_string(key)


@dataclass(frozen=True)
class ResolvedConfig:
    """Resolved runtime configuration according to strict precedence rules."""

    url: str
    workspace: str | None
    project: str | None
    token: str | None


def get_config_dir() -> Path:
    """Return path to Kanban CLI configuration directory."""
    custom_dir = os.environ.get("KANBAN_CONFIG_DIR")
    if custom_dir:
        return Path(custom_dir)
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        return Path(xdg_config) / "kanban"
    return Path.home() / ".config" / "kanban"


def get_config_path() -> Path:
    """Return path to config.toml."""
    return get_config_dir() / "config.toml"


def get_credentials_path() -> Path:
    """Return path to credentials.toml."""
    return get_config_dir() / "credentials.toml"


def load_config() -> dict[str, Any]:
    """Load configuration from config.toml if it exists."""
    cfg_path = get_config_path()
    if not cfg_path.exists():
        return {}
    try:
        content = cfg_path.read_text(encoding="utf-8")
        return tomllib.loads(content)
    except Exception:
        return {}


def load_credentials() -> dict[str, Any]:
    """Load credentials from credentials.toml enforcing 0600 permissions and rejecting symlinks.

    Raises:
        ValueError: If credentials.toml is a symlink, not a regular file,
            has looser permissions than 0600, or cannot be parsed as TOML.

    """
    cred_path = get_credentials_path()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(cred_path, flags)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"Security error: credentials file '{cred_path}' must not be a symlink"
            raise ValueError(msg) from exc
        msg = f"Failed to open credentials file '{cred_path}': {exc}"
        raise ValueError(msg) from exc

    def _validate_open_cred_fd(open_fd: int) -> int:
        file_stat = os.fstat(open_fd)
        if not stat.S_ISREG(file_stat.st_mode):
            msg = f"Security error: credentials file '{cred_path}' must be a regular file"
            raise ValueError(msg)
        file_mode = file_stat.st_mode & 0o777
        if file_mode & 0o077 != 0:
            msg = (
                f"Security error: credentials file '{cred_path}' has insecure permissions "
                f"{oct(file_mode)}; expected 0600"
            )
            raise ValueError(msg)
        return file_mode

    try:
        _validate_open_cred_fd(fd)
    except Exception:
        os.close(fd)
        raise

    try:
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            content = f.read()
        return tomllib.loads(content)
    except Exception as exc:
        msg = f"Failed to parse credentials file: {exc}"
        raise ValueError(msg) from exc


def save_credentials(data: dict[str, Any]) -> None:
    """Write credentials atomically to credentials.toml with 0600 permissions and no symlinks."""
    cfg_dir = get_config_dir()
    if cfg_dir.is_symlink():
        msg = f"Security error: config directory '{cfg_dir}' must not be a symlink"
        raise ValueError(msg)
    cfg_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(cfg_dir, 0o700)
    cred_path = get_credentials_path()

    content_lines: list[str] = []
    for k, v in data.items():
        toml_key = _format_toml_key(k)
        if isinstance(v, str):
            content_lines.append(f"{toml_key} = {_format_toml_basic_string(v)}")
        elif isinstance(v, bool):
            content_lines.append(f"{toml_key} = {str(v).lower()}")
        elif isinstance(v, int):
            content_lines.append(f"{toml_key} = {v}")
        elif isinstance(v, float):
            if not math.isfinite(v):
                msg = f"Credential '{k}' contains non-finite float value"
                raise ValueError(msg)
            content_lines.append(f"{toml_key} = {v}")
    content = ("\n".join(content_lines) + "\n") if content_lines else ""

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(cred_path, flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"Security error: credentials file '{cred_path}' must not be a symlink"
            raise ValueError(msg) from exc
        raise

    def _lock_written_cred_fd(open_fd: int) -> None:
        file_stat = os.fstat(open_fd)
        if not stat.S_ISREG(file_stat.st_mode):
            msg = f"Security error: credentials file '{cred_path}' must be a regular file"
            raise ValueError(msg)
        os.fchmod(open_fd, 0o600)

    try:
        _lock_written_cred_fd(fd)
    except Exception:
        os.close(fd)
        raise

    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)


def resolve_config(
    cli_url: str | None = None,
    cli_workspace: str | None = None,
    cli_project: str | None = None,
    cli_token: str | None = None,
) -> ResolvedConfig:
    """Resolve active configuration in strict precedence order.

    Precedence:
    1. CLI flags (--url, --workspace, --project, --token / --api-key)
    2. Environment variables (KANBAN_URL, KANBAN_WORKSPACE, KANBAN_PROJECT, KANBAN_API_KEY / KANBAN_TOKEN)
    3. Configuration files (~/.config/kanban/config.toml, ~/.config/kanban/credentials.toml)
    4. Default fallback (http://localhost:8080)
    """
    file_cfg = load_config()
    file_creds: dict[str, Any] = {}
    try:
        file_creds = load_credentials()
    except ValueError as err:
        print(f"Warning: {err}", file=sys.stderr)

    url = cli_url or os.environ.get("KANBAN_URL") or file_cfg.get("url") or "http://localhost:8080"
    workspace = (
        cli_workspace or os.environ.get("KANBAN_WORKSPACE") or file_cfg.get("workspace") or None
    )
    project = cli_project or os.environ.get("KANBAN_PROJECT") or file_cfg.get("project") or None
    token = (
        cli_token
        or os.environ.get("KANBAN_API_KEY")
        or os.environ.get("KANBAN_TOKEN")
        or file_creds.get("api_key")
        or file_creds.get("token")
        or None
    )

    return ResolvedConfig(
        url=url.rstrip("/"),
        workspace=workspace,
        project=project,
        token=token,
    )


def auth_login(
    url: str,
    *,
    device: bool = False,
    token: str | None = None,
    client: httpx.Client | None = None,
) -> int:
    """Execute auth login command via manual token, RFC 8628 device flow, or PKCE."""
    validated_url = validate_cli_url(url)
    if client is not None and str(client.base_url):
        validate_cli_url(str(client.base_url))

    if token:
        save_credentials({"api_key": token})
        print(f"Authentication token saved successfully to {get_credentials_path()}")
        return 0

    http_client = client or httpx.Client(
        base_url=validated_url,
        timeout=30.0,
        follow_redirects=False,
    )
    try:
        if device:
            # RFC 8628 Device Authorization Flow
            dev_resp = http_client.post(
                "/oauth/device/authorize",
                data={"client_id": "kanban-cli", "scope": "mcp:all"},
            )
            if dev_resp.status_code >= 400:
                print(f"Device authorization failed: {dev_resp.text}", file=sys.stderr)
                return 1
            data = dev_resp.json()
            user_code = data.get("user_code")
            verification_uri = data.get("verification_uri_complete") or data.get("verification_uri")
            if isinstance(verification_uri, str) and verification_uri:
                validate_cli_url(verification_uri)
            device_code = data.get("device_code")
            interval = int(data.get("interval", 5))

            print("=== Kanban CLI Device Login ===")
            print(f"Please open the following URL in your browser: {verification_uri}")
            print(f"Enter user code if prompted: {user_code}")
            print("Waiting for authorization...")

            # Poll for token
            start_time = time.time()
            expires_in = int(data.get("expires_in", 300))
            while time.time() - start_time < expires_in:
                time.sleep(interval)
                tok_resp = http_client.post(
                    "/oauth/token",
                    data={
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                        "device_code": device_code,
                        "client_id": "kanban-cli",
                    },
                )
                if tok_resp.status_code == 200:
                    tok_data = tok_resp.json()
                    access_token = tok_data.get("access_token")
                    if access_token:
                        save_credentials({"api_key": access_token})
                        print(
                            f"Authentication successful! Credentials saved to {get_credentials_path()}"
                        )
                        return 0
                tok_err = (
                    tok_resp.json().get("error")
                    if tok_resp.headers.get("content-type", "").startswith("application/json")
                    else ""
                )
                if tok_err and tok_err not in ("authorization_pending", "slow_down"):
                    print(f"Device authorization error: {tok_err}", file=sys.stderr)
                    return 1

            print("Device authorization timed out.", file=sys.stderr)
            return 1

        # Standard OAuth 2.1 PKCE Flow with mandatory CSRF state generation & verification
        code_verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        oauth_state = secrets.token_urlsafe(32)

        auth_url = (
            f"{validated_url}/oauth/authorize?response_type=code&client_id=kanban-cli"
            f"&code_challenge={code_challenge}&code_challenge_method=S256"
            f"&state={oauth_state}&scope=mcp:all"
        )
        print("=== Kanban CLI Login ===")
        print(f"Please visit the following URL to authenticate:\n{auth_url}\n")
        print("After approving, enter the authorization code (or full callback URL) below:")
        try:
            raw_auth_input = input("Authorization Code: ").strip()
        except EOFError:
            raw_auth_input = ""

        if not raw_auth_input:
            print("Login cancelled (no authorization code provided).", file=sys.stderr)
            return 1

        auth_code = raw_auth_input
        if any(
            marker in raw_auth_input for marker in ("://", "?", "&", "code=", "state=", "error=")
        ):
            query_str = (
                urllib.parse.urlparse(raw_auth_input).query
                if ("://" in raw_auth_input or "?" in raw_auth_input)
                else raw_auth_input
            )
            params = urllib.parse.parse_qs(query_str, keep_blank_values=True)
            if "error" in params:
                err_val = params["error"][0]
                print(f"Login failed: OAuth authorization error ({err_val}).", file=sys.stderr)
                return 1
            state_vals = params.get("state")
            if not state_vals or not state_vals[0]:
                print("Login failed: missing OAuth state parameter in callback.", file=sys.stderr)
                return 1
            if not secrets.compare_digest(state_vals[0], oauth_state):
                print("Login failed: OAuth state mismatch.", file=sys.stderr)
                return 1
            code_vals = params.get("code")
            if not code_vals or not code_vals[0].strip():
                print("Login failed: missing authorization code in callback.", file=sys.stderr)
                return 1
            auth_code = code_vals[0].strip()

        tok_resp = http_client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": auth_code,
                "code_verifier": code_verifier,
                "client_id": "kanban-cli",
            },
        )
        if tok_resp.status_code != 200:
            print(f"Token exchange failed: {tok_resp.text}", file=sys.stderr)
            return 1

        tok_data = tok_resp.json()
        if "state" in tok_data and not secrets.compare_digest(str(tok_data["state"]), oauth_state):
            print("Login failed: OAuth state mismatch in token response.", file=sys.stderr)
            return 1
        access_token = tok_data.get("access_token")
        if access_token:
            save_credentials({"api_key": access_token})
            print(f"Authentication successful! Credentials saved to {get_credentials_path()}")
            return 0

        print("Login failed: no access token returned in response.", file=sys.stderr)
        return 1
    finally:
        if client is None:
            http_client.close()


def auth_status(
    config: ResolvedConfig,
    *,
    client: httpx.Client | None = None,
) -> int:
    """Print current configuration status and probe remote API connectivity."""
    validated_url = validate_cli_url(config.url)
    if client is not None and str(client.base_url):
        validate_cli_url(str(client.base_url))

    print("=== Kanban CLI Status ===")
    print(f"URL:       {validated_url}")
    print(f"Workspace: {config.workspace or '(not configured)'}")
    print(f"Project:   {config.project or '(not configured)'}")
    token = config.token
    if token:
        token_preview = f"configured ({token[:6]}...)" if len(token) >= 6 else "configured"
    else:
        token_preview = "none"  # noqa: S105
    print(f"Auth Token: {token_preview}")

    if not config.token:
        print("Status: Unauthenticated (run 'kanban-cli auth login' to authenticate)")
        return 0

    http_client = client or httpx.Client(
        base_url=validated_url,
        headers={"Authorization": f"Bearer {config.token}"},
        timeout=10.0,
        follow_redirects=False,
    )
    try:
        resp = http_client.get("/api/v1/auth/session")
        if resp.status_code == 200:
            sess_data = resp.json()
            user_info = sess_data.get("user") or {}
            handle = user_info.get("handle") or user_info.get("email") or "authenticated user"
            print(f"Connection: Active (Logged in as {handle})")
            return 0
        print(f"Connection: Unauthorized (HTTP {resp.status_code})", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Connection: Failed to reach server ({exc})", file=sys.stderr)
        return 1
    finally:
        if client is None:
            http_client.close()


def auth_logout() -> int:
    """Clear credentials from credentials.toml."""
    cred_path = get_credentials_path()
    if cred_path.exists():
        try:
            cred_path.unlink()
            print(f"Credentials removed from {cred_path}. Logged out successfully.")
            return 0
        except Exception as exc:
            print(f"Failed to remove credentials file: {exc}", file=sys.stderr)
            return 1
    print("No credentials found. Already logged out.")
    return 0
