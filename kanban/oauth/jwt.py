# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""OAuth 2.1 access token minting and verification using ES256 and joserfc (KB-P4-02b)."""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from joserfc import errors as joserfc_errors
from joserfc import jwt
from joserfc.jwk import ECKey

from kanban.security.keys import derive_subkey, load_key_material

if TYPE_CHECKING:
    from collections.abc import Sequence

ACCESS_TOKEN_TTL_SECONDS: Final[int] = 900
P256_ORDER: Final[int] = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_ALLOWED_MCP_SURFACES: Final[frozenset[str]] = frozenset({"agent", "docs", "admin"})

# Zero-MASTER_KEK verification limits (mcp-server JWKS mode).
MAX_JWKS_VERIFY_TOKEN_BYTES: Final[int] = 8192
MAX_JWT_KID_LENGTH: Final[int] = 128
_JWT_SEGMENT_COUNT: Final[int] = 3
_FORBIDDEN_JWT_KEY_SOURCE_HEADERS: Final[frozenset[str]] = frozenset({"jku", "x5u", "x5c", "jwk"})
_JWK_REQUIRED_FIELDS: Final[tuple[str, ...]] = ("kty", "crv", "x", "y")


class OAuthTokenError(Exception):
    """Base exception for OAuth access token validation failures."""

    def __init__(self, message: str, code: str = "invalid_token") -> None:
        """Initialize token error with description and error code."""
        super().__init__(message)
        self.code = code


def _get_signing_eckey() -> tuple[ECKey, str]:
    """Derive deterministic P-256 EC signing key from master KEK."""
    km = load_key_material()
    # CASCADING CONTRACT [CRYP-01]: Frozen MASTER_KEK HKDF purpose for P-256 OAuth JWT signing key.
    subkey = derive_subkey(km.master_kek, "oauth-jwt-signing-v1")
    val = int.from_bytes(subkey, "big")
    val = (val % (P256_ORDER - 1)) + 1
    priv_key = ec.derive_private_key(val, ec.SECP256R1())
    pem = priv_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    kid = f"oauth-{km.master_kek_kid}"
    key = ECKey.import_key(pem)
    return key, kid


def peek_unverified_jwt_kid(token: str) -> str:
    """Return the ``kid`` of an ES256 JWT header WITHOUT trusting or verifying the token.

    Fails closed (OAuthTokenError) on oversize tokens (> 8192 bytes), malformed structure,
    ``alg != "ES256"``, a missing/oversized ``kid``, or any attacker-controlled key source
    header (``jku``, ``x5u``, ``x5c``, embedded ``jwk``), none of which are ever honored.
    """
    if len(token.encode("utf-8", errors="replace")) > (MAX_JWKS_VERIFY_TOKEN_BYTES):
        msg = "Token exceeds maximum permitted size"
        raise OAuthTokenError(msg, code="invalid_token")
    segments = token.split(".")
    if len(segments) != _JWT_SEGMENT_COUNT:
        msg = "Malformed JWT structure"
        raise OAuthTokenError(msg, code="invalid_token")
    try:
        header_raw = base64.urlsafe_b64decode(segments[0] + "=" * (-len(segments[0]) % 4))
        header = json.loads(header_raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as err:
        msg = "Malformed JWT header"
        raise OAuthTokenError(msg, code="invalid_token") from err
    if not isinstance(header, dict):
        msg = "Malformed JWT header"
        raise OAuthTokenError(msg, code="invalid_token")
    if header.get("alg") != "ES256":
        msg = "Forbidden algorithm, ES256 required"
        raise OAuthTokenError(msg, code="invalid_token")
    if _FORBIDDEN_JWT_KEY_SOURCE_HEADERS.intersection(header):
        msg = "Untrusted key source headers are forbidden"
        raise OAuthTokenError(msg, code="invalid_token")
    kid = header.get("kid")
    if (
        not isinstance(kid, str)
        or not kid
        or len(kid) > MAX_JWT_KID_LENGTH
        or not kid.isprintable()
    ):
        msg = "Token header missing valid kid"
        raise OAuthTokenError(msg, code="invalid_token")
    return kid


def import_public_jwks_key(jwk: object) -> ECKey:
    """Validate one remote JWKS entry and import it as a public-only P-256 ES256 key.

    Rejects anything that is not ``kty == "EC"``, ``crv == "P-256"``, ``alg`` ES256 (when
    present), ``use`` sig (when present), or that carries private material (``d``).
    """
    if not isinstance(jwk, dict):
        msg = "JWKS entry must be an object"
        raise OAuthTokenError(msg, code="invalid_token")
    if "d" in jwk:
        msg = "JWKS entry contains private key material"
        raise OAuthTokenError(msg, code="invalid_token")
    if jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        msg = "JWKS entry must be an EC P-256 key"
        raise OAuthTokenError(msg, code="invalid_token")
    if jwk.get("alg", "ES256") != "ES256" or jwk.get("use", "sig") != "sig":
        msg = "JWKS entry is not an ES256 signature key"
        raise OAuthTokenError(msg, code="invalid_token")
    if not all(isinstance(jwk.get(f), str) and jwk.get(f) for f in _JWK_REQUIRED_FIELDS):
        msg = "JWKS entry is missing required EC fields"
        raise OAuthTokenError(msg, code="invalid_token")
    clean = {f: jwk[f] for f in _JWK_REQUIRED_FIELDS}
    try:
        return ECKey.import_key(clean)
    except (joserfc_errors.JoseError, ValueError, TypeError) as err:
        msg = "JWKS entry could not be imported"
        raise OAuthTokenError(msg, code="invalid_token") from err


def get_jwks() -> dict[str, Any]:
    """Return public JWKS for OAuth authorization server (/oauth/jwks.json)."""
    key, kid = _get_signing_eckey()
    pub_dict = key.as_dict(private=False)
    pub_dict["use"] = "sig"
    pub_dict["alg"] = "ES256"
    pub_dict["kid"] = kid
    return {"keys": [pub_dict]}


def mint_access_token(  # noqa: PLR0913, PLR0917
    issuer: str,
    subject: str | uuid.UUID,
    audience: str,
    surface: str,
    scopes: Sequence[str],
    client_id: str,
    grant_id: uuid.UUID,
    workspace_id: uuid.UUID,
    allowed_projects: Sequence[uuid.UUID] | None = None,
    ttl_seconds: int = ACCESS_TOKEN_TTL_SECONDS,
    now: float | None = None,
    scope_tier: str | None = None,
) -> str:
    """Mint a signed ES256 JWT access token bound to a single surface audience."""
    current_time = int(time.time() if now is None else now)
    key, kid = _get_signing_eckey()

    header = {
        "alg": "ES256",
        "typ": "JWT",
        "kid": kid,
    }
    jti = str(uuid.uuid4())
    claims: dict[str, Any] = {
        "iss": issuer,
        "sub": str(subject),
        "aud": audience,
        "surface": surface,
        "scope": " ".join(scopes),
        "client_id": client_id,
        "grant_id": str(grant_id),
        "ws": str(workspace_id),
        "jti": jti,
        "iat": current_time,
        "exp": current_time + ttl_seconds,
    }
    if scope_tier is not None:
        claims["scope_tier"] = scope_tier
    if allowed_projects:
        claims["allowed_projects"] = [str(p) for p in allowed_projects]

    return jwt.encode(header, claims, key)


def _is_canonical_mcp_rel_path(rel_path: str) -> bool:
    """Return True if rel_path is a canonical /mcp resource path."""
    if rel_path == "/mcp":
        return True
    if not rel_path.startswith("/mcp/"):
        return False

    segments = [s for s in rel_path[len("/mcp") :].strip("/").split("/") if s]
    if segments and segments[0] in _ALLOWED_MCP_SURFACES:
        segments = segments[1:]
    if not segments:
        return True
    if len(segments) == 2 and segments[0] == "w":  # noqa: PLR2004
        return True
    return len(segments) == 4 and segments[0] == "w" and segments[2] == "p"  # noqa: PLR2004


def _is_canonical_audience(aud: str, expected_issuer: str) -> bool:
    """Return True if aud matches a canonical server surface or API URL under expected_issuer."""
    clean_aud = aud.strip().rstrip("/")
    clean_iss = expected_issuer.strip().rstrip("/")
    if not clean_aud or not clean_iss:
        return False

    parsed_aud = urlsplit(clean_aud)
    parsed_iss = urlsplit(clean_iss)
    same_origin = (
        bool(parsed_aud.scheme)
        and bool(parsed_aud.netloc)
        and parsed_aud.scheme.lower() == parsed_iss.scheme.lower()
        and parsed_aud.netloc.lower() == parsed_iss.netloc.lower()
        and parsed_aud.username is None
        and parsed_aud.password is None
        and not parsed_aud.query
        and not parsed_aud.fragment
    )
    if not same_origin:
        return False

    iss_base_path = parsed_iss.path.rstrip("/")
    aud_path = parsed_aud.path.rstrip("/")
    if iss_base_path:
        if aud_path == iss_base_path:
            rel_path = ""
        elif aud_path.startswith(f"{iss_base_path}/"):
            rel_path = aud_path[len(iss_base_path) :]
        else:
            return False
    else:
        rel_path = aud_path

    return rel_path in ("", "/api") or _is_canonical_mcp_rel_path(rel_path)


def _validate_issuer_and_audience(  # noqa: C901, PLR0912, PLR0913
    claims: dict[str, Any],
    *,
    expected_surface_url: str | None,
    expected_issuer: str | None,
    require_issuer: bool,
    require_audience: bool,
    expected_audiences: Sequence[str] | None = None,
) -> None:
    """Validate optional/required issuer and surface/canonical audience URL claims."""
    if require_issuer and (expected_issuer is None or not expected_issuer.strip()):
        msg = "Expected issuer is required for token verification"
        raise OAuthTokenError(msg, code="invalid_token")

    if expected_issuer is not None:
        clean_expected_iss = expected_issuer.strip().rstrip("/")
        if not clean_expected_iss:
            msg = "Expected issuer must not be empty"
            raise OAuthTokenError(msg, code="invalid_token")
        iss = claims.get("iss")
        if not isinstance(iss, str) or iss.strip().rstrip("/") != clean_expected_iss:
            msg = f"Issuer mismatch: expected {expected_issuer}, got {iss}"
            raise OAuthTokenError(msg, code="invalid_token")

    if require_audience:
        raw_aud = claims.get("aud")
        if not isinstance(raw_aud, str) or not raw_aud.strip():
            msg = "Token missing valid aud claim"
            raise OAuthTokenError(msg, code="SURFACE_KEY_MISMATCH")

    if expected_surface_url is not None:
        clean_expected_aud = expected_surface_url.strip().rstrip("/")
        if not clean_expected_aud:
            msg = "Expected surface URL must not be empty"
            raise OAuthTokenError(msg, code="SURFACE_KEY_MISMATCH")
        aud = claims.get("aud")
        if not isinstance(aud, str) or aud.strip().rstrip("/") != clean_expected_aud:
            msg = f"Audience mismatch: expected {expected_surface_url}, got {aud}"
            raise OAuthTokenError(msg, code="SURFACE_KEY_MISMATCH")
    elif expected_audiences is not None:
        allowed = {a.strip().rstrip("/") for a in expected_audiences if a.strip()}
        aud = claims.get("aud")
        if not allowed or not isinstance(aud, str) or aud.strip().rstrip("/") not in allowed:
            msg = f"Audience {aud!r} not in expected server audiences"
            raise OAuthTokenError(msg, code="SURFACE_KEY_MISMATCH")
    elif require_audience and expected_issuer is not None:
        aud = claims.get("aud")
        if not isinstance(aud, str) or not _is_canonical_audience(aud, expected_issuer):
            msg = f"Audience {aud!r} is not a canonical surface/API audience for {expected_issuer}"
            raise OAuthTokenError(msg, code="SURFACE_KEY_MISMATCH")


def verify_access_token(  # noqa: PLR0913
    token: str,
    expected_surface_url: str | None = None,
    expected_issuer: str | None = None,
    now: float | None = None,
    *,
    require_issuer: bool = False,
    require_audience: bool = False,
    expected_audiences: Sequence[str] | None = None,
    verification_key: ECKey | None = None,
) -> dict[str, Any]:
    """Verify an ES256 JWT access token and return validated claims dict.

    When ``verification_key`` is supplied (a public key resolved from the kanban-api JWKS
    endpoint by ``kid``), MASTER_KEK is never loaded and the 8192-byte token cap plus
    ``kid``/``alg`` header hardening are enforced before signature verification.
    """
    current_time = time.time() if now is None else now
    if verification_key is not None:
        peek_unverified_jwt_kid(token)
        pub_key = ECKey.import_key(verification_key.as_dict(private=False))
    else:
        key, _ = _get_signing_eckey()
        pub_key = ECKey.import_key(key.as_dict(private=False))

    try:
        token_obj = jwt.decode(token, pub_key)
    except (joserfc_errors.JoseError, ValueError) as err:
        msg = f"Invalid token signature or encoding: {err}"
        raise OAuthTokenError(msg, code="invalid_token") from err

    header = token_obj.header
    if header.get("alg") != "ES256":
        msg = f"Forbidden algorithm {header.get('alg')}, ES256 required"
        raise OAuthTokenError(msg, code="invalid_token")

    claims = dict(token_obj.claims)
    exp = claims.get("exp")
    if exp is None or not isinstance(exp, (int, float)):
        msg = "Token missing valid exp claim"
        raise OAuthTokenError(msg, code="invalid_token")

    if current_time >= float(exp):
        msg = "Token has expired"
        raise OAuthTokenError(msg, code="invalid_token")

    _validate_issuer_and_audience(
        claims,
        expected_surface_url=expected_surface_url,
        expected_issuer=expected_issuer,
        require_issuer=require_issuer,
        require_audience=require_audience,
        expected_audiences=expected_audiences,
    )
    return claims
