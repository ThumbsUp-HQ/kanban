# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Forgejo Trivy lockfile and container vulnerability gate with OpenVEX validation."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

TRIVY_IMAGE: Final[str] = (
    "ghcr.io/aquasecurity/trivy@sha256:"
    "6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
)
LOCK_IMAGE: Final[str] = (
    "python:3.12-slim-bookworm@sha256:"
    "935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"
)
TRIVY_CACHE_VOLUME: Final[str] = "kanban-ci-trivy-cache"
TRIVY_LOCK_VOLUME: Final[str] = "kanban-ci-locks"
TRIVY_LOCK_DIR: Final[Path] = Path("/locks")
TRIVY_LOCK_FILENAME: Final[str] = "trivy-db.lock"
DOCKERENV_PATH: Path = Path("/.dockerenv")
DEFAULT_LOCK_TIMEOUT_SECONDS: Final[int] = 600

OPENVEX_CONTEXT: Final[str] = "https://openvex.dev/ns/v0.2.0"
OPENVEX_STATUSES: Final[frozenset[str]] = frozenset(
    {"not_affected", "affected", "fixed", "under_investigation"}
)
OPENVEX_JUSTIFICATIONS: Final[frozenset[str]] = frozenset(
    {
        "component_not_present",
        "vulnerable_code_not_present",
        "vulnerable_code_not_in_execute_path",
        "vulnerable_code_cannot_be_controlled_by_adversary",
        "inline_mitigations_already_exist",
    }
)

DEFAULT_OPENVEX_REL: Final[Path] = Path("security/openvex.json")
DEFAULT_LOCKFILES: Final[tuple[str, ...]] = ("uv.lock", "pnpm-lock.yaml")
CONTAINER_WORKSPACE_DIR: Final[str] = "/workspace"
CONTAINER_OPENVEX_PATH: Final[str] = "/workspace/security/openvex.json"
CONTAINER_TRIVY_CACHE_DIR: Final[str] = "/root/.cache/trivy"

_SHA256_PINNED_IMAGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^[a-z0-9][a-z0-9./_-]*@sha256:[0-9a-f]{64}$"
)
_SAFE_IMAGE_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._:/@-]{0,253}[A-Za-z0-9])?$"
)
_SAFE_LOCKFILE_REL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._/-]{0,253}[A-Za-z0-9])?$"
)


class SubprocessRunner(Protocol):
    """Protocol for subprocess execution (injectable for unit tests)."""

    def __call__(
        self,
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[Any]:
        """Execute a command and return a CompletedProcess."""


class TrivyGateError(RuntimeError):
    """Raised when Trivy gate configuration, sandbox isolation, or execution fails."""


class OpenVexValidationError(ValueError):
    """Raised when an OpenVEX v0.2.0 document fails strict schema validation."""


@dataclass(frozen=True, slots=True)
class TrivyGateConfig:
    """Validated runtime configuration for a Trivy gate run."""

    repo_root: Path
    openvex_path: Path
    trivy_image: str
    sandbox_mode: str
    lockfiles: tuple[str, ...]
    images: tuple[str, ...]
    lock_dir: Path | None = None
    lock_timeout_seconds: int = DEFAULT_LOCK_TIMEOUT_SECONDS
    use_volumes_from: bool | None = None


@dataclass(frozen=True, slots=True)
class TrivyScanContext:
    """Shared Docker mount and Trivy flag context for fs and image scans."""

    repo_root: Path
    trivy_image: str
    cache_source: str
    openvex_container_path: str = CONTAINER_OPENVEX_PATH
    skip_db_update: bool = False
    use_volumes_from: bool = False
    container_workspace_dir: str = CONTAINER_WORKSPACE_DIR
    ephemeral_cache: bool = False


def _default_runner(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    check: bool = False,
) -> subprocess.CompletedProcess[Any]:
    return subprocess.run(  # noqa: S603
        list(cmd),
        cwd=cwd,
        env=dict(env),
        check=check,
    )


def _validate_iso8601_timestamp(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        msg = f"OpenVEX {field} must be a non-empty RFC 3339 / ISO-8601 timestamp string."
        raise OpenVexValidationError(msg)
    normalized = value.strip()
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        msg = f"OpenVEX {field} is not a valid ISO-8601 timestamp: {normalized!r}"
        raise OpenVexValidationError(msg) from exc
    if parsed.tzinfo is None:
        msg = f"OpenVEX {field} must include an explicit UTC or timezone offset: {normalized!r}"
        raise OpenVexValidationError(msg)
    return normalized


def _validate_openvex_product(product: object, *, stmt_idx: int, prod_idx: int) -> None:
    if isinstance(product, dict):
        prod_id = product.get("@id")
        identifiers = product.get("identifiers")
        has_id = isinstance(prod_id, str) and bool(prod_id.strip())
        has_identifiers = isinstance(identifiers, dict) and any(
            isinstance(k, str) and bool(k.strip()) and isinstance(v, str) and bool(v.strip())
            for k, v in identifiers.items()
        )
        if has_id or has_identifiers:
            return
    msg = (
        f"OpenVEX statement[{stmt_idx}].products[{prod_idx}] must be an object with "
        "non-empty '@id' or 'identifiers'."
    )
    raise OpenVexValidationError(msg)


def _validate_openvex_statement(statement: object, *, index: int) -> None:
    if not isinstance(statement, dict):
        msg = f"OpenVEX statement[{index}] must be a JSON object."
        raise OpenVexValidationError(msg)

    vuln = statement.get("vulnerability")
    if (
        not isinstance(vuln, dict)
        or not isinstance(vuln.get("name"), str)
        or not vuln["name"].strip()
    ):
        msg = f"OpenVEX statement[{index}].vulnerability.name must be a non-empty string."
        raise OpenVexValidationError(msg)

    products = statement.get("products")
    if not isinstance(products, list) or not products:
        msg = f"OpenVEX statement[{index}].products must be a non-empty array."
        raise OpenVexValidationError(msg)
    for prod_idx, product in enumerate(products):
        _validate_openvex_product(product, stmt_idx=index, prod_idx=prod_idx)

    status = statement.get("status")
    if not isinstance(status, str) or status not in OPENVEX_STATUSES:
        allowed = ", ".join(sorted(OPENVEX_STATUSES))
        msg = f"OpenVEX statement[{index}].status must be one of ({allowed}); got {status!r}."
        raise OpenVexValidationError(msg)

    if status == "not_affected":
        _validate_iso8601_timestamp(
            statement.get("timestamp"),
            field=f"statement[{index}].timestamp",
        )
        justification = statement.get("justification")
        if not isinstance(justification, str) or justification not in OPENVEX_JUSTIFICATIONS:
            allowed_j = ", ".join(sorted(OPENVEX_JUSTIFICATIONS))
            msg = (
                f"OpenVEX statement[{index}] with status 'not_affected' must declare a valid "
                f"justification ({allowed_j}); got {justification!r}."
            )
            raise OpenVexValidationError(msg)

        impact_statement = statement.get("impact_statement")
        if not isinstance(impact_statement, str) or not impact_statement.strip():
            msg = (
                f"OpenVEX statement[{index}] with status 'not_affected' must include a "
                "non-empty 'impact_statement'."
            )
            raise OpenVexValidationError(msg)
    elif "timestamp" in statement:
        _validate_iso8601_timestamp(
            statement.get("timestamp"),
            field=f"statement[{index}].timestamp",
        )


def validate_openvex_document(data: object) -> dict[str, Any]:
    """Validate an in-memory OpenVEX v0.2.0 JSON-LD document fail-closed."""
    if not isinstance(data, dict):
        msg = "OpenVEX document root must be a JSON object."
        raise OpenVexValidationError(msg)

    context = data.get("@context")
    if context != OPENVEX_CONTEXT:
        msg = f"OpenVEX '@context' must equal {OPENVEX_CONTEXT!r}; got {context!r}."
        raise OpenVexValidationError(msg)

    author = data.get("author")
    if not isinstance(author, str) or not author.strip():
        msg = "OpenVEX 'author' must be a non-empty string."
        raise OpenVexValidationError(msg)

    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        msg = f"OpenVEX 'version' must be a positive integer >= 1; got {version!r}."
        raise OpenVexValidationError(msg)

    if "@id" in data:
        doc_id = data["@id"]
        if not isinstance(doc_id, str) or not doc_id.strip():
            msg = "OpenVEX '@id' must be a non-empty string when present."
            raise OpenVexValidationError(msg)

    if "timestamp" in data:
        _validate_iso8601_timestamp(data["timestamp"], field="timestamp")

    statements = data.get("statements")
    if not isinstance(statements, list):
        msg = "OpenVEX 'statements' must be a JSON array."
        raise OpenVexValidationError(msg)

    for idx, statement in enumerate(statements):
        _validate_openvex_statement(statement, index=idx)

    return cast("dict[str, Any]", data)


def validate_openvex_file(path: Path) -> dict[str, Any]:
    """Read and strictly validate an OpenVEX v0.2.0 JSON-LD file from disk."""
    if not path.is_file():
        msg = f"OpenVEX document not found: {path}"
        raise OpenVexValidationError(msg)
    try:
        raw = path.read_text(encoding="utf-8")
        parsed = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = f"Failed to parse OpenVEX JSON document {path}: {exc}"
        raise OpenVexValidationError(msg) from exc
    return validate_openvex_document(parsed)


def validate_pinned_trivy_image(image: str) -> str:
    """Verify the Trivy image reference is pinned to a 64-char SHA256 digest."""
    normalized = image.strip()
    if not _SHA256_PINNED_IMAGE_RE.fullmatch(normalized):
        msg = (
            f"Trivy image must be SHA256-pinned (<registry>/<repo>@sha256:<64-hex>); got {image!r}"
        )
        raise TrivyGateError(msg)
    return normalized


def validate_target_image_ref(image: str) -> str:
    """Verify a built container image reference is non-empty and safe for argv passing."""
    normalized = image.strip()
    if not _SAFE_IMAGE_REF_RE.fullmatch(normalized) or ".." in normalized:
        msg = f"Invalid container image reference: {image!r}"
        raise TrivyGateError(msg)
    return normalized


def validate_lockfile_rel(rel_path: str, *, repo_root: Path) -> str:
    """Validate a relative lockfile path stays inside repo_root and exists."""
    normalized = rel_path.strip()
    if (
        not _SAFE_LOCKFILE_REL_RE.fullmatch(normalized)
        or normalized.startswith("/")
        or ".." in Path(normalized).parts
    ):
        msg = f"Unsafe lockfile relative path: {rel_path!r}"
        raise TrivyGateError(msg)
    resolved_root = repo_root.resolve()
    candidate = (resolved_root / normalized).resolve()
    if not candidate.is_relative_to(resolved_root) or not candidate.is_file():
        msg = f"Lockfile not found inside repository root: {normalized}"
        raise TrivyGateError(msg)
    return normalized


def resolve_sandbox_mode(env: Mapping[str, str]) -> str:
    """Determine cache isolation mode from CI_RUNNER_SANDBOX_MODE fail-closed."""
    mode = env.get("CI_RUNNER_SANDBOX_MODE", "").strip()
    event_name = env.get("GITHUB_EVENT_NAME", "").strip()
    if mode == "trusted-push":
        if event_name == "pull_request":
            msg = "Refusing trusted-push Trivy cache mode during a pull_request event."
            raise TrivyGateError(msg)
        return "trusted-push"
    if mode in {"", "ephemeral-pr"}:
        return "ephemeral-pr"
    msg = f"Unsupported CI_RUNNER_SANDBOX_MODE value: {mode!r}"
    raise TrivyGateError(msg)


def _should_use_volumes_from(env: Mapping[str, str], *, override: bool | None = None) -> bool:
    if override is not None:
        return override
    return DOCKERENV_PATH.is_file() and env.get("CI", "").strip() == "true"


def _container_openvex_flag(
    repo_root: Path,
    openvex_path: Path,
    *,
    workspace_dir: str = CONTAINER_WORKSPACE_DIR,
) -> str:
    resolved_root = repo_root.resolve()
    resolved_vex = openvex_path.resolve()
    if not resolved_vex.is_relative_to(resolved_root):
        msg = f"OpenVEX path {openvex_path} must live inside repo_root {repo_root}."
        raise TrivyGateError(msg)
    rel_vex = resolved_vex.relative_to(resolved_root).as_posix()
    return f"{workspace_dir}/{rel_vex}"


def build_trivy_db_refresh_cmd(
    *,
    trivy_image: str,
    cache_source: str,
) -> list[str]:
    """Build the Docker command to refresh Trivy's vulnerability DB."""
    return [
        "docker",
        "run",
        "--rm",
        "--security-opt=no-new-privileges:true",
        "-v",
        f"{cache_source}:{CONTAINER_TRIVY_CACHE_DIR}",
        trivy_image,
        "image",
        "--download-db-only",
    ]


def _build_trivy_scan_cmd(
    subcommand: str,
    target: str,
    *,
    ctx: TrivyScanContext,
    extra_volumes: Sequence[str] = (),
) -> list[str]:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--security-opt=no-new-privileges:true",
    ]
    for volume in extra_volumes:
        cmd.extend(["-v", volume])
    if ctx.use_volumes_from:
        cmd.extend(["--volumes-from", socket.gethostname(), "-w", ctx.container_workspace_dir])
    else:
        cmd.extend(["-v", f"{ctx.repo_root.resolve()}:{CONTAINER_WORKSPACE_DIR}:ro"])
    if not (ctx.use_volumes_from and ctx.ephemeral_cache):
        cmd.extend(["-v", f"{ctx.cache_source}:{CONTAINER_TRIVY_CACHE_DIR}"])
    cmd.extend(
        [
            ctx.trivy_image,
            subcommand,
            "--scanners",
            "vuln",
            "--severity",
            "CRITICAL,HIGH",
            "--ignore-unfixed",
            "--exit-code",
            "1",
            "--vex",
            ctx.openvex_container_path,
        ]
    )
    if ctx.use_volumes_from and ctx.ephemeral_cache:
        cmd.extend(["--cache-dir", ctx.cache_source])
    if ctx.skip_db_update:
        cmd.append("--skip-db-update")
    cmd.append(target)
    return cmd


def build_trivy_fs_cmd(*, lockfile_rel: str, ctx: TrivyScanContext) -> list[str]:
    """Build the Docker command to scan a single lockfile with Trivy fs mode."""
    return _build_trivy_scan_cmd(
        "fs",
        f"{ctx.container_workspace_dir}/{lockfile_rel}",
        ctx=ctx,
    )


def build_trivy_image_cmd(*, target_image: str, ctx: TrivyScanContext) -> list[str]:
    """Build the Docker command to scan a built container image with Trivy image mode."""
    return _build_trivy_scan_cmd(
        "image",
        target_image,
        ctx=ctx,
        extra_volumes=("/var/run/docker.sock:/var/run/docker.sock",),
    )


@contextlib.contextmanager
def _trusted_db_lock(
    *,
    lock_dir: Path | None,
    lock_timeout_seconds: int,
    cwd: Path,
    env: Mapping[str, str],
) -> Iterator[None]:
    """Serialize shared Trivy DB refresh via flock on /locks/trivy-db.lock."""
    resolved_lock_dir: Path | None = None
    env_lock_dir = env.get("CI_LOCK_DIR", "").strip()
    if lock_dir is not None:
        resolved_lock_dir = lock_dir
    elif env_lock_dir:
        resolved_lock_dir = Path(env_lock_dir)
    elif TRIVY_LOCK_DIR.is_dir():
        resolved_lock_dir = TRIVY_LOCK_DIR

    if resolved_lock_dir is not None:
        resolved_lock_dir.mkdir(parents=True, exist_ok=True)
        lock_file = resolved_lock_dir / TRIVY_LOCK_FILENAME
        with lock_file.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return

    lock_cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "-v",
        f"{TRIVY_LOCK_VOLUME}:{TRIVY_LOCK_DIR}",
        LOCK_IMAGE,
        "bash",
        "-c",
        'exec 9>"/locks/$1" && flock -w "$2" 9 && printf "READY\\n" && read -r _',
        "_",
        TRIVY_LOCK_FILENAME,
        str(lock_timeout_seconds),
    ]
    with subprocess.Popen(  # noqa: S603
        lock_cmd,
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        if proc.stdout is None or proc.stdin is None:
            msg = "Failed to open lock container stdio pipes."
            raise TrivyGateError(msg)
        try:
            ready = proc.stdout.readline().strip()
            if ready != "READY":
                msg = f"Failed to acquire {TRIVY_LOCK_VOLUME}:/locks/{TRIVY_LOCK_FILENAME}"
                raise TrivyGateError(msg)
            yield
        finally:
            with contextlib.suppress(OSError, BrokenPipeError):
                proc.stdin.write("\n")
                proc.stdin.flush()
                proc.stdin.close()
            proc.wait(timeout=10)


@contextlib.contextmanager
def _ephemeral_workspace_cache(repo_root: Path) -> Iterator[str]:
    """Create and clean up an isolated PR Trivy cache directory inside the workspace."""
    ephemeral_parent = repo_root.resolve() / ".ci-tmp"
    ephemeral_parent.mkdir(parents=True, exist_ok=True)
    tmp_cache = tempfile.mkdtemp(prefix="trivy-cache-", dir=ephemeral_parent)
    try:
        yield tmp_cache
    finally:
        shutil.rmtree(tmp_cache, ignore_errors=True)
        with contextlib.suppress(OSError):
            ephemeral_parent.rmdir()


def run_trivy_gate(
    config: TrivyGateConfig,
    *,
    env: Mapping[str, str] | None = None,
    runner: SubprocessRunner | None = None,
) -> int:
    """Validate OpenVEX and execute lockfile + container Trivy vulnerability scans."""
    validate_openvex_file(config.openvex_path)
    trivy_image = validate_pinned_trivy_image(config.trivy_image)
    active_env = dict(os.environ if env is None else env)
    use_volumes_from = _should_use_volumes_from(active_env, override=config.use_volumes_from)
    ws_dir = str(config.repo_root.resolve()) if use_volumes_from else CONTAINER_WORKSPACE_DIR
    openvex_flag = _container_openvex_flag(
        config.repo_root,
        config.openvex_path,
        workspace_dir=ws_dir,
    )
    active_runner = _default_runner if runner is None else runner

    for lockfile_rel in config.lockfiles:
        validate_lockfile_rel(lockfile_rel, repo_root=config.repo_root)
    for image_ref in config.images:
        validate_target_image_ref(image_ref)

    if config.sandbox_mode == "trusted-push":
        with _trusted_db_lock(
            lock_dir=config.lock_dir,
            lock_timeout_seconds=config.lock_timeout_seconds,
            cwd=config.repo_root,
            env=active_env,
        ):
            refresh_cmd = build_trivy_db_refresh_cmd(
                trivy_image=trivy_image,
                cache_source=TRIVY_CACHE_VOLUME,
            )
            refresh_proc = active_runner(refresh_cmd, cwd=config.repo_root, env=active_env)
            if refresh_proc.returncode != 0:
                return int(refresh_proc.returncode)

        return _execute_scans(
            config=config,
            scan_ctx=TrivyScanContext(
                repo_root=config.repo_root,
                trivy_image=trivy_image,
                cache_source=TRIVY_CACHE_VOLUME,
                openvex_container_path=openvex_flag,
                skip_db_update=True,
                use_volumes_from=use_volumes_from,
                container_workspace_dir=ws_dir,
                ephemeral_cache=False,
            ),
            env=active_env,
            runner=active_runner,
        )

    with _ephemeral_workspace_cache(config.repo_root) as ephemeral_cache:
        return _execute_scans(
            config=config,
            scan_ctx=TrivyScanContext(
                repo_root=config.repo_root,
                trivy_image=trivy_image,
                cache_source=ephemeral_cache,
                openvex_container_path=openvex_flag,
                skip_db_update=False,
                use_volumes_from=use_volumes_from,
                container_workspace_dir=ws_dir,
                ephemeral_cache=True,
            ),
            env=active_env,
            runner=active_runner,
        )


def _execute_scans(
    *,
    config: TrivyGateConfig,
    scan_ctx: TrivyScanContext,
    env: Mapping[str, str],
    runner: SubprocessRunner,
) -> int:
    for idx, lockfile_rel in enumerate(config.lockfiles):
        step_ctx = replace(scan_ctx, skip_db_update=scan_ctx.skip_db_update or idx > 0)
        cmd = build_trivy_fs_cmd(lockfile_rel=lockfile_rel, ctx=step_ctx)
        proc = runner(cmd, cwd=config.repo_root, env=env)
        if proc.returncode != 0:
            return int(proc.returncode)

    for idx, target_image in enumerate(config.images):
        step_ctx = replace(
            scan_ctx,
            skip_db_update=scan_ctx.skip_db_update or bool(config.lockfiles) or idx > 0,
        )
        cmd = build_trivy_image_cmd(target_image=target_image, ctx=step_ctx)
        proc = runner(cmd, cwd=config.repo_root, env=env)
        if proc.returncode != 0:
            return int(proc.returncode)

    return 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for scripts/ci/run_trivy_gate.py."""
    parser = argparse.ArgumentParser(
        description="Run SHA256-pinned Trivy lockfile and container vulnerability gates.",
    )
    parser.add_argument(
        "--validate-openvex",
        action="store_true",
        help="Validate OpenVEX v0.2.0 schema offline and exit without running Trivy.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root directory (defaults to current working directory).",
    )
    parser.add_argument(
        "--openvex",
        type=Path,
        default=None,
        help="Path to OpenVEX JSON-LD document (defaults to <repo-root>/security/openvex.json).",
    )
    parser.add_argument(
        "--trivy-image",
        default=TRIVY_IMAGE,
        help="SHA256-pinned Trivy container image reference.",
    )
    parser.add_argument(
        "--runtime-image",
        default="",
        help="Built runtime-slim Docker image tag to scan.",
    )
    parser.add_argument(
        "--standalone-image",
        default="",
        help="Built standalone Docker image tag to scan.",
    )
    parser.add_argument(
        "--image",
        action="append",
        default=[],
        help="Additional container image tag to scan (repeatable).",
    )
    parser.add_argument(
        "--lockfile",
        action="append",
        default=[],
        help="Relative lockfile path to scan (defaults to uv.lock and pnpm-lock.yaml).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    runner: SubprocessRunner | None = None,
) -> int:
    """CLI entrypoint for Forgejo Trivy lockfile and container vulnerability gate."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    openvex_path = (
        args.openvex if args.openvex is not None else repo_root / DEFAULT_OPENVEX_REL
    ).resolve()

    try:
        doc = validate_openvex_file(openvex_path)
        if args.validate_openvex:
            stmt_count = len(doc["statements"])
            sys.stdout.write(
                f"OpenVEX v0.2.0 validation passed: {openvex_path} ({stmt_count} statements)\n"
            )
            return 0

        active_env = dict(os.environ if env is None else env)
        sandbox_mode = resolve_sandbox_mode(active_env)
        images: list[str] = []
        if args.runtime_image:
            images.append(args.runtime_image)
        if args.standalone_image:
            images.append(args.standalone_image)
        images.extend(args.image)
        lockfiles = tuple(args.lockfile) if args.lockfile else DEFAULT_LOCKFILES

        config = TrivyGateConfig(
            repo_root=repo_root,
            openvex_path=openvex_path,
            trivy_image=args.trivy_image,
            sandbox_mode=sandbox_mode,
            lockfiles=lockfiles,
            images=tuple(images),
        )
        return run_trivy_gate(config, env=active_env, runner=runner)
    except (OpenVexValidationError, TrivyGateError) as exc:
        sys.stderr.write(f"run_trivy_gate: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
