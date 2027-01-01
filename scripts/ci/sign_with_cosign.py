# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Sign immutable container digests and release manifests with Sigstore Cosign."""

from __future__ import annotations

import argparse
import base64
import binascii
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[2]

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

COSIGN_IMAGE: Final[str] = (
    "ghcr.io/sigstore/cosign/cosign:v2.4.1"
    "@sha256:b03690aa52bfe94054187142fba24dc54137650682810633901767d8a3e15b31"
)
REKOR_URL: Final[str] = "https://rekor.sigstore.dev"
DEFAULT_PUB_KEY_PATH: Final[Path] = Path("cosign.pub")
DEFAULT_TIMEOUT_SECONDS: Final[float] = 120.0
MAX_TIMEOUT_SECONDS: Final[float] = 120.0

_PEM_HEADER: Final[str] = "-----BEGIN PUBLIC KEY-----"
_PEM_FOOTER: Final[str] = "-----END PUBLIC KEY-----"
_DER_SEQUENCE_TAG: Final[int] = 0x30
_DER_BIT_STRING_TAG: Final[int] = 0x03
_DER_LONG_FORM_BIT: Final[int] = 0x80
_DER_HIGH_TAG_MASK: Final[int] = 0x1F
_DER_MAX_LEN_BYTES: Final[int] = 2
_DER_SHORT_LEN_MAX: Final[int] = 127
_EC_P256_UNCOMPRESSED_LEN: Final[int] = 65
_EC_P256_COMPRESSED_LEN: Final[int] = 33
_EC_UNCOMPRESSED_PREFIX: Final[int] = 0x04
_EC_COMPRESSED_PREFIXES: Final[frozenset[int]] = frozenset({0x02, 0x03})
_ED25519_KEY_LEN: Final[int] = 32
_MIN_SCRUB_LINE_LEN: Final[int] = 8
_EXIT_SUCCESS: Final[int] = 0
_EXIT_RUNTIME_ERROR: Final[int] = 1
_EXIT_VALIDATION_ERROR: Final[int] = 2

_OID_EC_PUBLIC_KEY: Final[bytes] = bytes.fromhex("06072a8648ce3d0201")
_OID_PRIME256V1: Final[bytes] = bytes.fromhex("06082a8648ce3d030107")
_OID_ED25519: Final[bytes] = bytes.fromhex("06032b6570")
_ASN1_NULL: Final[bytes] = bytes.fromhex("0500")

_IMAGE_DIGEST_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<repo>[a-z0-9][a-z0-9._-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)*)"
    r"(?::[A-Za-z0-9._-]+)?@sha256:(?P<hex>[0-9a-f]{64})$"
)
_FORBIDDEN_REF_CHARS_RE: Final[re.Pattern[str]] = re.compile(r"[\s;|&$`'\"\\<>()]|\.\.")
_CONTAINER_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
_BEARER_RE: Final[re.Pattern[str]] = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)


class CosignError(RuntimeError):
    """Raised when Cosign container execution fails or times out."""


class CommandRunner(Protocol):
    """Protocol for subprocess execution (injectable for unit testing)."""

    def __call__(
        self,
        cmd: Sequence[str],
        *,
        env: Mapping[str, str],
        timeout: float,
    ) -> subprocess.CompletedProcess[str]:
        """Execute a subprocess command with explicit environment and timeout."""


def _default_runner(
    cmd: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # Argv is strictly constructed without shell
        list(cmd),
        env=dict(env),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


@dataclass(frozen=True, slots=True)
class SigningConfig:
    """Configuration for Cosign image and blob signing."""

    cosign_image: str = COSIGN_IMAGE
    rekor_url: str = REKOR_URL
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    docker_config_dir: Path | None = None
    volumes_from_cid: str | None = None


def _read_der_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    """Read one ASN.1 DER tag-length-value element starting at offset."""
    if offset >= len(data):
        msg = "Truncated ASN.1 DER structure in public key."
        raise ValueError(msg)
    tag = data[offset]
    if (tag & _DER_HIGH_TAG_MASK) == _DER_HIGH_TAG_MASK:
        msg = "Unsupported high-tag ASN.1 DER element in public key."
        raise ValueError(msg)
    pos = offset + 1
    if pos >= len(data):
        msg = "Truncated ASN.1 DER length in public key."
        raise ValueError(msg)
    first_len = data[pos]
    pos += 1
    if first_len < _DER_LONG_FORM_BIT:
        length = first_len
    else:
        num_bytes = first_len & 0x7F
        if num_bytes == 0 or num_bytes > _DER_MAX_LEN_BYTES or pos + num_bytes > len(data):
            msg = "Invalid ASN.1 DER length encoding in public key."
            raise ValueError(msg)
        length = int.from_bytes(data[pos : pos + num_bytes], "big")
        if length <= _DER_SHORT_LEN_MAX:
            msg = "Non-canonical ASN.1 DER length encoding in public key."
            raise ValueError(msg)
        pos += num_bytes
    end = pos + length
    if end > len(data):
        msg = "ASN.1 DER value exceeds buffer length in public key."
        raise ValueError(msg)
    return tag, data[pos:end], end


def _validate_spki_algorithm(alg_bytes: bytes, key_bytes: bytes) -> str:
    """Validate SubjectPublicKeyInfo algorithm parameters and key byte length."""
    if not key_bytes or key_bytes[0] != 0:
        msg = "Public key BIT STRING must have zero unused bits."
        raise ValueError(msg)
    raw_key = key_bytes[1:]
    if alg_bytes == _OID_EC_PUBLIC_KEY + _OID_PRIME256V1:
        is_uncompressed = (
            len(raw_key) == _EC_P256_UNCOMPRESSED_LEN and raw_key[0] == _EC_UNCOMPRESSED_PREFIX
        )
        is_compressed = (
            len(raw_key) == _EC_P256_COMPRESSED_LEN and raw_key[0] in _EC_COMPRESSED_PREFIXES
        )
        if not (is_uncompressed or is_compressed):
            msg = "Invalid ECDSA P-256 public key point length or prefix."
            raise ValueError(msg)
        return "ECDSA-P256"
    if alg_bytes in {_OID_ED25519, _OID_ED25519 + _ASN1_NULL}:
        if len(raw_key) != _ED25519_KEY_LEN:
            msg = "Invalid Ed25519 public key length."
            raise ValueError(msg)
        return "Ed25519"
    msg = "Unsupported public key algorithm or curve (expected ECDSA-P256 or Ed25519)."
    raise ValueError(msg)


def validate_public_key_pem(pem_text: str) -> str:
    """Validate Cosign SubjectPublicKeyInfo PEM syntax and ECDSA-P256/Ed25519 parameters."""
    if "PRIVATE KEY" in pem_text.upper():
        msg = "Private key material is forbidden in public key file."
        raise ValueError(msg)
    lines = [line.strip() for line in pem_text.strip().splitlines() if line.strip()]
    if len(lines) < 3 or lines[0] != _PEM_HEADER or lines[-1] != _PEM_FOOTER:  # noqa: PLR2004
        msg = "Public key must be a single PEM block delimited by BEGIN/END PUBLIC KEY."
        raise ValueError(msg)
    body = "".join(lines[1:-1])
    if "-----" in body:
        msg = "Multiple PEM blocks or unexpected headers found in public key."
        raise ValueError(msg)
    try:
        der = base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError) as exc:
        msg = f"Invalid base64 encoding in public key PEM: {exc}"
        raise ValueError(msg) from exc

    outer_tag, spki_body, end = _read_der_tlv(der, 0)
    if outer_tag != _DER_SEQUENCE_TAG or end != len(der):
        msg = "Public key DER must be a single outer SEQUENCE."
        raise ValueError(msg)
    alg_tag, alg_bytes, next_offset = _read_der_tlv(spki_body, 0)
    key_tag, key_bytes, final_offset = _read_der_tlv(spki_body, next_offset)
    if alg_tag != _DER_SEQUENCE_TAG or key_tag != _DER_BIT_STRING_TAG:
        msg = "Public key DER does not match SubjectPublicKeyInfo layout."
        raise ValueError(msg)
    if final_offset != len(spki_body):
        msg = "Unexpected trailing bytes in SubjectPublicKeyInfo."
        raise ValueError(msg)
    return _validate_spki_algorithm(alg_bytes, key_bytes)


def _check_raw_path_text(raw: str, *, label: str) -> None:
    if not raw.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):  # noqa: PLR2004
        msg = f"Invalid {label} path: {raw!r}"
        raise ValueError(msg)


def _resolve_allowed_path(path: Path, *, label: str) -> Path:
    _check_raw_path_text(str(path), label=label)
    if path.is_symlink():
        msg = f"Symlink refused for {label}: {path}"
        raise ValueError(msg)
    real_target = os.path.realpath(path)
    repo_dir = os.path.realpath(_REPO_ROOT_ANCHOR)
    if real_target == repo_dir or real_target.startswith(repo_dir + os.sep):
        return Path(real_target)
    cwd_dir = os.path.realpath(Path.cwd())
    if real_target == cwd_dir or real_target.startswith(cwd_dir + os.sep):
        return Path(real_target)
    tmp_dir = os.path.realpath(tempfile.gettempdir())
    if real_target != tmp_dir and not real_target.startswith(tmp_dir + os.sep):
        msg = f"{label} escapes allowed roots: {path}"
        raise ValueError(msg)
    return Path(real_target)


def verify_public_key_file(pub_key_path: Path) -> str:
    """Read and validate a Cosign public key PEM file from disk."""
    safe_pub_key = _resolve_allowed_path(pub_key_path, label="--pub-key")
    if not safe_pub_key.is_file():
        msg = f"Public key file not found: {pub_key_path}"
        raise ValueError(msg)
    pem_text = safe_pub_key.read_text(encoding="utf-8")
    return validate_public_key_pem(pem_text)


def validate_image_digest(image_ref: str) -> str:
    """Validate an immutable OCI image digest reference (<repo>@sha256:<64-hex>)."""
    cleaned = image_ref.strip()
    if not cleaned or _FORBIDDEN_REF_CHARS_RE.search(cleaned):
        msg = f"refusing to sign invalid image reference: {image_ref!r}"
        raise ValueError(msg)
    if "@sha256:" not in cleaned:
        msg = f"refusing to sign mutable tag without @sha256 digest: {cleaned}"
        raise ValueError(msg)
    if not _IMAGE_DIGEST_RE.fullmatch(cleaned):
        msg = f"Invalid image digest reference (expected <repo>@sha256:<64-hex>): {cleaned}"
        raise ValueError(msg)
    return cleaned


def scrub_secrets(text: str, secrets: Iterable[str]) -> str:
    """Redact Cosign private key, password, and Bearer tokens from output."""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", text)
    tokens: set[str] = set()
    for secret in secrets:
        if not secret:
            continue
        tokens.add(secret)
        for line in secret.splitlines():
            stripped = line.strip()
            if len(stripped) >= _MIN_SCRUB_LINE_LEN:
                tokens.add(stripped)
    for token in sorted(tokens, key=len, reverse=True):
        cleaned = "[REDACTED]".join(cleaned.split(token))
    return cleaned


def _resolve_docker_config_dir(explicit: Path | None) -> Path | None:
    if explicit is not None:
        if explicit.is_symlink():
            msg = f"Symlink refused for docker config directory: {explicit}"
            raise ValueError(msg)
        cfg_file = explicit / "config.json"
        if cfg_file.is_symlink():
            msg = f"Symlink refused for docker config file: {cfg_file}"
            raise ValueError(msg)
        return explicit if cfg_file.is_file() else None
    env_cfg = os.environ.get("DOCKER_CONFIG", "").strip()
    candidate = Path(env_cfg) if env_cfg else (Path.home() / ".docker")
    if candidate.is_symlink():
        msg = f"Symlink refused for docker config directory: {candidate}"
        raise ValueError(msg)
    cfg_file = candidate / "config.json"
    if cfg_file.is_symlink():
        msg = f"Symlink refused for docker config file: {cfg_file}"
        raise ValueError(msg)
    if cfg_file.is_file():
        return candidate
    return None


def _validate_container_id(cid: str) -> str:
    cleaned = cid.strip()
    if not cleaned or not _CONTAINER_ID_RE.fullmatch(cleaned):
        msg = f"Invalid container ID for --volumes-from-self: {cid!r}"
        raise ValueError(msg)
    return cleaned


def _base_docker_args(
    docker_config_dir: Path | None,
    *,
    volumes_from_cid: str | None = None,
) -> list[str]:
    args = [
        "docker",
        "run",
        "--rm",
        "--security-opt=no-new-privileges:true",
        "--cap-drop=ALL",
        "--pids-limit=128",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=64m",  # noqa: S108  # Isolated container tmpfs
        "-e",
        "COSIGN_PRIVATE_KEY",
        "-e",
        "COSIGN_PASSWORD",
    ]
    if docker_config_dir is not None:
        cfg_file = docker_config_dir / "config.json"
        cfg_stat = os.lstat(cfg_file)
        if not stat.S_ISREG(cfg_stat.st_mode):
            msg = f"Docker config file must be a regular file: {cfg_file}"
            raise ValueError(msg)
        args.extend(["--user", f"{cfg_stat.st_uid}:{cfg_stat.st_gid}"])
        if volumes_from_cid is not None:
            safe_cid = _validate_container_id(volumes_from_cid)
            safe_cfg = _resolve_allowed_path(docker_config_dir, label="DOCKER_CONFIG")
            args.extend(
                [
                    "--volumes-from",
                    f"{safe_cid}:ro",
                    "-e",
                    f"DOCKER_CONFIG={safe_cfg}",
                ]
            )
        else:
            args.extend(
                [
                    "-e",
                    "DOCKER_CONFIG=/docker-config",
                    "-v",
                    f"{docker_config_dir}:/docker-config:ro",
                ]
            )
    return args


def build_image_sign_command(
    image_digest: str,
    *,
    config: SigningConfig | None = None,
) -> list[str]:
    """Construct the SHA256-pinned docker run command for Cosign image signing."""
    cfg = config or SigningConfig()
    validated = validate_image_digest(image_digest)
    docker_cfg = _resolve_docker_config_dir(cfg.docker_config_dir)
    return [
        *_base_docker_args(docker_cfg, volumes_from_cid=cfg.volumes_from_cid),
        cfg.cosign_image,
        "sign",
        "--yes",
        "--key",
        "env://COSIGN_PRIVATE_KEY",
        "--tlog-upload=true",
        "--rekor-url",
        cfg.rekor_url,
        validated,
    ]


def build_blob_sign_command(
    blob_path: Path,
    bundle_out: Path,
    *,
    config: SigningConfig | None = None,
) -> list[str]:
    """Construct the SHA256-pinned docker run command for Cosign blob signing."""
    cfg = config or SigningConfig()
    blob_abs = blob_path.resolve()
    bundle_abs = bundle_out.resolve()
    if blob_abs.parent == bundle_abs.parent:
        mounts = ["-v", f"{blob_abs.parent}:/work", "-w", "/work"]
        in_arg = f"/work/{blob_abs.name}"
        out_arg = f"/work/{bundle_abs.name}"
    else:
        mounts = [
            "-v",
            f"{blob_abs.parent}:/in:ro",
            "-v",
            f"{bundle_abs.parent}:/out",
        ]
        in_arg = f"/in/{blob_abs.name}"
        out_arg = f"/out/{bundle_abs.name}"
    return [
        *_base_docker_args(None),
        *mounts,
        cfg.cosign_image,
        "sign-blob",
        "--yes",
        "--key",
        "env://COSIGN_PRIVATE_KEY",
        "--tlog-upload=true",
        "--rekor-url",
        cfg.rekor_url,
        "--bundle",
        out_arg,
        in_arg,
    ]


def _decode_timeout_stream(stream: str | bytes | None) -> str:
    if stream is None:
        return ""
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    return stream


def run_cosign_command(
    cmd: Sequence[str],
    *,
    env: Mapping[str, str],
    secrets: Sequence[str],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    runner: CommandRunner = _default_runner,
) -> str:
    """Execute a Cosign docker command with timeout enforcement and secret redaction."""
    try:
        proc = runner(cmd, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        partial = _decode_timeout_stream(exc.stderr) or _decode_timeout_stream(exc.stdout)
        scrubbed = scrub_secrets(partial, secrets).strip()
        detail = f": {scrubbed}" if scrubbed else ""
        msg = f"Cosign signing timed out after {timeout:.0f}s{detail}"
        raise CosignError(msg) from None
    except OSError as exc:
        scrubbed = scrub_secrets(str(exc), secrets)
        msg = f"Failed to execute Cosign container: {scrubbed}"
        raise CosignError(msg) from None

    scrubbed_out = scrub_secrets(proc.stdout, secrets)
    scrubbed_err = scrub_secrets(proc.stderr, secrets)
    if proc.returncode != 0:
        detail = scrubbed_err.strip() or scrubbed_out.strip() or f"exit code {proc.returncode}"
        msg = f"Cosign signing failed (exit {proc.returncode}): {detail}"
        raise CosignError(msg)
    return scrubbed_out


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sign immutable container digests and release blobs using Sigstore Cosign."
    )
    parser.add_argument(
        "--image-digest",
        default="",
        help="Immutable OCI image digest (<repo>@sha256:<64-hex>) to sign.",
    )
    parser.add_argument(
        "--blob",
        type=Path,
        default=None,
        help="Path to release artifact (e.g., SHA256SUMS.txt) to sign with sign-blob.",
    )
    parser.add_argument(
        "--bundle-out",
        type=Path,
        default=None,
        help="Output Sigstore bundle path (default: <blob>.sigstore.json).",
    )
    parser.add_argument(
        "--pub-key",
        type=Path,
        default=DEFAULT_PUB_KEY_PATH,
        help=f"Path to committed Cosign public key (default: {DEFAULT_PUB_KEY_PATH}).",
    )
    parser.add_argument(
        "--verify-pub-only",
        action="store_true",
        help="Validate cosign.pub PEM syntax and key parameters offline without signing.",
    )
    parser.add_argument(
        "--require-key",
        action="store_true",
        help="Fail with exit code 2 instead of skipping when COSIGN_PRIVATE_KEY is missing.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Signing subprocess timeout in seconds (1..{int(MAX_TIMEOUT_SECONDS)}).",
    )
    parser.add_argument(
        "--rekor-url",
        default=REKOR_URL,
        help=f"Rekor transparency log URL (default: {REKOR_URL}).",
    )
    parser.add_argument(
        "--volumes-from-self",
        action="store_true",
        help="Mount DOCKER_CONFIG from the current container via --volumes-from <hostname>:ro.",
    )
    return parser


def _validate_args(args: argparse.Namespace) -> tuple[str | None, Path | None, Path | None]:
    if not (0 < args.timeout <= MAX_TIMEOUT_SECONDS):
        msg = f"--timeout must be between 0 and {MAX_TIMEOUT_SECONDS} seconds."
        raise ValueError(msg)
    if not str(args.rekor_url).startswith("https://"):
        msg = "--rekor-url must use https://."
        raise ValueError(msg)

    validated_digest: str | None = None
    if args.image_digest:
        validated_digest = validate_image_digest(args.image_digest)

    blob_path: Path | None = None
    bundle_out: Path | None = None
    if args.blob is not None:
        blob_path = _resolve_allowed_path(args.blob, label="--blob")
        if not blob_path.is_file():
            msg = f"Blob file not found: {args.blob}"
            raise ValueError(msg)
        raw_bundle = args.bundle_out or Path(f"{blob_path}.sigstore.json")
        bundle_out = _resolve_allowed_path(raw_bundle, label="--bundle-out")
    elif args.bundle_out is not None:
        msg = "--bundle-out requires --blob."
        raise ValueError(msg)

    if not args.verify_pub_only and validated_digest is None and blob_path is None:
        msg = "Specify --verify-pub-only, --image-digest, and/or --blob."
        raise ValueError(msg)

    return validated_digest, blob_path, bundle_out


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = _default_runner,
) -> int:
    """CLI entrypoint for Cosign public key verification and digest/blob signing."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        validated_digest, blob_path, bundle_out = _validate_args(args)
        if args.verify_pub_only:
            safe_pub_key = _resolve_allowed_path(args.pub_key, label="--pub-key")
            key_algo = verify_public_key_file(safe_pub_key)
            sys.stdout.write(f"Verified public key {args.pub_key} ({key_algo}).\n")
            return _EXIT_SUCCESS
        volumes_from_cid = (
            _validate_container_id(socket.gethostname()) if args.volumes_from_self else None
        )
    except ValueError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return _EXIT_VALIDATION_ERROR

    private_key = os.environ.get("COSIGN_PRIVATE_KEY", "")
    password = os.environ.get("COSIGN_PASSWORD", "")
    if not private_key.strip():
        if args.require_key:
            sys.stderr.write("Error: COSIGN_PRIVATE_KEY is required when --require-key is set.\n")
            return _EXIT_VALIDATION_ERROR
        sys.stdout.write("Notice: COSIGN_PRIVATE_KEY missing; skipping Cosign signing\n")
        return _EXIT_SUCCESS

    cfg = SigningConfig(
        rekor_url=args.rekor_url,
        timeout=args.timeout,
        volumes_from_cid=volumes_from_cid,
    )
    sub_env = dict(os.environ)
    sub_env["COSIGN_PRIVATE_KEY"] = private_key
    sub_env["COSIGN_PASSWORD"] = password
    secrets = (private_key, password)

    try:
        if validated_digest is not None:
            img_cmd = build_image_sign_command(validated_digest, config=cfg)
            run_cosign_command(
                img_cmd, env=sub_env, secrets=secrets, timeout=cfg.timeout, runner=runner
            )
            sys.stdout.write(f"Signed container digest with Cosign (Rekor): {validated_digest}\n")
        if blob_path is not None and bundle_out is not None:
            bundle_out.parent.mkdir(parents=True, exist_ok=True)
            blob_cmd = build_blob_sign_command(blob_path, bundle_out, config=cfg)
            run_cosign_command(
                blob_cmd, env=sub_env, secrets=secrets, timeout=cfg.timeout, runner=runner
            )
            sys.stdout.write(f"Signed blob {blob_path} -> {bundle_out}\n")
    except CosignError as exc:
        sys.stderr.write(f"Error: {scrub_secrets(str(exc), secrets)}\n")
        return _EXIT_RUNTIME_ERROR

    return _EXIT_SUCCESS


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
