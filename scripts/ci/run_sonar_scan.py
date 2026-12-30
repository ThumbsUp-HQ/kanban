# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardened zero-secret-leak SonarQube Cloud scanner runner and config validator (KAN-834)."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

SONAR_SCANNER_IMAGE: Final[str] = (
    "sonarsource/sonar-scanner-cli@sha256:"
    "46341f2c2dc560381414e90347885f5cddc716db080adcbafc1cac13e1473094"
)
SONAR_HOST_URL: Final[str] = "https://sonarcloud.io"
DEFAULT_CONFIG_PATH: Final[Path] = Path("sonar-project.properties")
DEFAULT_COVERAGE_XML: Final[str] = "coverage.xml"
DEFAULT_LCOV_INFO: Final[str] = "kanban/web/coverage/lcov.info"
DEFAULT_TIMEOUT_SECONDS: Final[int] = 600
MAX_TIMEOUT_SECONDS: Final[int] = 600
SKIP_MISSING_TOKEN_NOTICE: Final[str] = (
    "Notice: SONAR_TOKEN missing; skipping SonarQube Cloud upload"  # noqa: S105
)
REQUIRED_PROPERTIES: Final[tuple[str, ...]] = (
    "sonar.projectKey",
    "sonar.organization",
    "sonar.projectName",
    "sonar.sourceEncoding",
    "sonar.sources",
    "sonar.tests",
    "sonar.test.inclusions",
    "sonar.coverage.exclusions",
    "sonar.python.coverage.reportPaths",
    "sonar.javascript.lcov.reportPaths",
)

_IMAGE_DIGEST_RE: Final[re.Pattern[str]] = re.compile(
    r"^sonarsource/sonar-scanner-cli@sha256:[0-9a-f]{64}$"
)
_BEARER_RE: Final[re.Pattern[str]] = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_SAFE_REL_PATH_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_./-]+$")
_SAFE_SHA_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{7,64}$")
_COBERTURA_SOURCE_RE: Final[re.Pattern[str]] = re.compile(r"<source>[^<\r\n]*</source>")
_COBERTURA_FILENAME_RE: Final[re.Pattern[str]] = re.compile(r'filename=(["\'])([^"\'\r\n]+)\1')
_XML_UNSAFE_DECL_RE: Final[re.Pattern[str]] = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[2]


class SonarConfigError(ValueError):
    """Raised when sonar-project.properties or scanner inputs fail validation."""


@dataclass(frozen=True, slots=True)
class SonarDockerOptions:
    """Parameters controlling hardened docker invocation for sonar-scanner-cli."""

    coverage_xml: str = DEFAULT_COVERAGE_XML
    lcov_info: str = DEFAULT_LCOV_INFO
    commit_sha: str = ""
    scanner_image: str = SONAR_SCANNER_IMAGE
    use_volumes_from: bool | None = None
    docker_bin: str | None = None


class CommandRunner(Protocol):
    """Protocol for subprocess execution (injectable for deterministic unit tests)."""

    def __call__(
        self,
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        """Execute a command with bounded timeout and return its completed process."""


def _default_runner(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: int,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # Fixed argv built strictly from validated inputs
        list(cmd),
        cwd=cwd,
        env=dict(env),
        timeout=timeout,
        capture_output=True,
        text=True,
        check=False,
    )


def scrub_secrets(text: str, secrets: Iterable[str]) -> str:
    """Redact Bearer credentials and explicit secret values from captured output."""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", text)
    for secret in secrets:
        if secret:
            cleaned = "[REDACTED]".join(cleaned.split(secret))
    return cleaned


def _check_raw_path_text(raw: str, *, label: str) -> None:
    if not raw.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):  # noqa: PLR2004
        msg = f"Invalid {label} path: {raw!r}"
        raise SonarConfigError(msg)


def _resolve_allowed_cli_path(path: Path, *, anchor_root: Path, label: str) -> Path:
    _check_raw_path_text(str(path), label=label)
    resolved = os.path.realpath(path)
    anchor_dir = os.path.realpath(anchor_root)
    if resolved == anchor_dir or resolved.startswith(anchor_dir + os.sep):
        return Path(resolved)
    cwd_dir = os.path.realpath(Path.cwd())
    if resolved == cwd_dir or resolved.startswith(cwd_dir + os.sep):
        return Path(resolved)
    tmp_dir = os.path.realpath(tempfile.gettempdir())
    if resolved != tmp_dir and not resolved.startswith(tmp_dir + os.sep):
        msg = f"{label} escapes allowed roots: {path}"
        raise SonarConfigError(msg)
    return Path(resolved)


def _resolve_within_repo(path: Path, *, repo_root: Path, label: str) -> Path:
    _check_raw_path_text(str(path), label=label)
    real_root = os.path.realpath(repo_root)
    real_target = os.path.realpath(path)
    if real_target != real_root and not real_target.startswith(real_root + os.sep):
        msg = f"{label} escapes repository root: {path}"
        raise SonarConfigError(msg)
    return Path(real_target)


def parse_sonar_properties(config_path: Path) -> dict[str, str]:
    """Parse a SonarQube key=value properties file."""
    safe_cfg = _resolve_allowed_cli_path(
        config_path, anchor_root=_REPO_ROOT_ANCHOR, label="Sonar config path"
    )
    if not safe_cfg.is_file():
        msg = f"Sonar config file not found: {config_path}"
        raise SonarConfigError(msg)

    properties: dict[str, str] = {}
    for line_no, raw_line in enumerate(
        safe_cfg.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            msg = f"Malformed property on line {line_no} of {config_path}"
            raise SonarConfigError(msg)
        key, value = stripped.split("=", 1)
        key_clean = key.strip()
        if not key_clean:
            msg = f"Empty property key on line {line_no} of {config_path}"
            raise SonarConfigError(msg)
        properties[key_clean] = value.strip()
    return properties


def _validate_declared_dirs(repo_root: Path, raw_dirs: str, prop_name: str) -> list[str]:
    resolved_root = repo_root.resolve()
    entries = [part.strip() for part in raw_dirs.split(",") if part.strip()]
    if not entries:
        msg = f"{prop_name} must declare at least one directory."
        raise SonarConfigError(msg)
    for rel_dir in entries:
        candidate = (repo_root / rel_dir).resolve()
        if not candidate.is_relative_to(resolved_root):
            msg = f"{prop_name} path escapes repository root: {rel_dir}"
            raise SonarConfigError(msg)
        if not candidate.is_dir():
            msg = f"{prop_name} directory does not exist: {rel_dir}"
            raise SonarConfigError(msg)
    return entries


def _validate_multicriteria(repo_root: Path, properties: Mapping[str, str]) -> None:
    raw_ids = properties.get("sonar.issue.ignore.multicriteria", "").strip()
    if not raw_ids:
        return
    resolved_root = repo_root.resolve()
    ids = [part.strip() for part in raw_ids.split(",") if part.strip()]
    for rule_id in ids:
        rule_key = properties.get(f"sonar.issue.ignore.multicriteria.{rule_id}.ruleKey", "").strip()
        resource_key = properties.get(
            f"sonar.issue.ignore.multicriteria.{rule_id}.resourceKey", ""
        ).strip()
        if not rule_key or not resource_key:
            msg = f"Incomplete multicriteria entry '{rule_id}': ruleKey and resourceKey required."
            raise SonarConfigError(msg)
        if any(ch in resource_key for ch in ("*", "?", "{", "}")):
            msg = f"Wildcard resourceKey forbidden in multicriteria '{rule_id}': {resource_key}"
            raise SonarConfigError(msg)
        rel_obj = Path(resource_key)
        if rel_obj.is_absolute() or ".." in rel_obj.parts:
            msg = f"Multicriteria '{rule_id}' resourceKey escapes repo root: {resource_key}"
            raise SonarConfigError(msg)
        target = (resolved_root / rel_obj).resolve()
        if not target.is_relative_to(resolved_root) or not target.is_file():
            msg = f"Multicriteria '{rule_id}' resourceKey missing on disk: {resource_key}"
            raise SonarConfigError(msg)


def validate_sonar_config(
    repo_root: Path,
    config_path: Path | None = None,
) -> dict[str, str]:
    """Validate sonar-project.properties required keys, source roots, and coverage paths."""
    resolved_config = config_path if config_path is not None else repo_root / DEFAULT_CONFIG_PATH
    properties = parse_sonar_properties(resolved_config)

    missing = [key for key in REQUIRED_PROPERTIES if not properties.get(key, "").strip()]
    if missing:
        msg = f"Missing required Sonar properties: {', '.join(missing)}"
        raise SonarConfigError(msg)

    if properties["sonar.python.coverage.reportPaths"] != DEFAULT_COVERAGE_XML:
        msg = (
            "sonar.python.coverage.reportPaths must be "
            f"'{DEFAULT_COVERAGE_XML}', got '{properties['sonar.python.coverage.reportPaths']}'"
        )
        raise SonarConfigError(msg)

    if properties["sonar.javascript.lcov.reportPaths"] != DEFAULT_LCOV_INFO:
        msg = (
            "sonar.javascript.lcov.reportPaths must be "
            f"'{DEFAULT_LCOV_INFO}', got '{properties['sonar.javascript.lcov.reportPaths']}'"
        )
        raise SonarConfigError(msg)

    exclusions = [
        part.strip().rstrip("/")
        for part in properties.get("sonar.exclusions", "").split(",")
        if part.strip()
    ]
    if any(
        pat in ("kanban/reports", "kanban/reports/*", "kanban/reports/**") for pat in exclusions
    ):
        msg = "kanban/reports must remain actively scanned in sonar.sources (not excluded)"
        raise SonarConfigError(msg)

    _validate_declared_dirs(repo_root, properties["sonar.sources"], "sonar.sources")
    _validate_declared_dirs(repo_root, properties["sonar.tests"], "sonar.tests")
    _validate_multicriteria(repo_root, properties)
    return properties


def normalize_coverage_xml(coverage_path: Path, repo_root: Path) -> None:
    """Normalize Cobertura XML <source> elements and absolute filenames to repo-relative."""
    real_root = os.path.realpath(repo_root)
    safe_cov = _resolve_within_repo(coverage_path, repo_root=repo_root, label="Coverage XML")
    raw_xml = safe_cov.read_text(encoding="utf-8")
    if _XML_UNSAFE_DECL_RE.search(raw_xml):
        msg = "Rejected XML DTD/ENTITY declaration in coverage XML."
        raise SonarConfigError(msg)

    root_posix = Path(real_root).as_posix().rstrip("/")
    prefix = f"{root_posix}/"

    updated = _COBERTURA_SOURCE_RE.sub("<source>.</source>", raw_xml)

    def _rewrite_filename(match: re.Match[str]) -> str:
        quote_ch = match.group(1)
        fn_val = match.group(2).replace("\\", "/")
        if fn_val.startswith(prefix):
            fn_val = fn_val[len(prefix) :]
        elif fn_val.startswith("./"):
            fn_val = fn_val[2:]
        if ".." in PurePosixPath(fn_val).parts:
            msg = f"Invalid traversal filename in coverage XML: {fn_val}"
            raise SonarConfigError(msg)
        return f"filename={quote_ch}{fn_val}{quote_ch}"

    updated = _COBERTURA_FILENAME_RE.sub(_rewrite_filename, updated)
    if updated != raw_xml:
        safe_cov.write_text(updated, encoding="utf-8")


def normalize_cobertura_sources(coverage_xml_path: Path, repo_root: Path) -> None:
    """Alias for normalize_coverage_xml normalizing Cobertura XML <source> elements."""
    normalize_coverage_xml(coverage_xml_path, repo_root)


def normalize_lcov_report(
    lcov_path: Path,
    repo_root: Path,
    *,
    web_prefix: str = "kanban/web",
) -> None:
    """Normalize Vite/Vitest LCOV SF paths so SonarScanner maps them from repo root."""
    real_root = os.path.realpath(repo_root)
    safe_lcov = _resolve_within_repo(lcov_path, repo_root=repo_root, label="LCOV report")
    raw_lcov = safe_lcov.read_text(encoding="utf-8")
    root_posix = Path(real_root).as_posix().rstrip("/")
    root_prefix = f"{root_posix}/"
    clean_web_prefix = web_prefix.strip("/")
    web_root = Path(real_root) / clean_web_prefix

    changed = False
    out_lines: list[str] = []
    for line in raw_lcov.splitlines(keepends=True):
        if not line.startswith("SF:"):
            out_lines.append(line)
            continue
        newline = "\n" if line.endswith("\n") else ""
        sf_raw = line[3:].rstrip("\r\n").replace("\\", "/")
        sf_norm = sf_raw.removeprefix(root_prefix).removeprefix("./")
        if ".." in PurePosixPath(sf_norm).parts:
            msg = f"Invalid traversal path in LCOV report: {sf_raw}"
            raise SonarConfigError(msg)
        if not sf_norm.startswith(f"{clean_web_prefix}/") and (
            sf_norm.startswith(("src/", "build/")) or (web_root / sf_norm).exists()
        ):
            sf_norm = f"{clean_web_prefix}/{sf_norm}"
        rebuilt = f"SF:{sf_norm}{newline}"
        if rebuilt != line:
            changed = True
        out_lines.append(rebuilt)

    if changed:
        safe_lcov.write_text("".join(out_lines), encoding="utf-8")


def is_trusted_sonar_event(event_name: str, ref_name: str) -> bool:
    """Allow SonarQube Cloud uploads strictly on push events for main or v* release tags."""
    return event_name == "push" and (
        ref_name == "refs/heads/main" or ref_name.startswith("refs/tags/v")
    )


def _validate_safe_rel_path(rel_path: str, flag_name: str) -> str:
    cleaned = rel_path.strip()
    if (
        not cleaned
        or cleaned.startswith(("/", "-"))
        or ".." in Path(cleaned).parts
        or not _SAFE_REL_PATH_RE.fullmatch(cleaned)
    ):
        msg = f"Invalid {flag_name} relative path: {rel_path}"
        raise SonarConfigError(msg)
    return cleaned


def build_docker_command(
    repo_root: Path,
    options: SonarDockerOptions | None = None,
) -> list[str]:
    """Build a hardened docker run argv passing SONAR_TOKEN solely via -e SONAR_TOKEN."""
    opts = options if options is not None else SonarDockerOptions()
    if not _IMAGE_DIGEST_RE.fullmatch(opts.scanner_image):
        msg = f"Scanner image must be SHA256-pinned: {opts.scanner_image}"
        raise SonarConfigError(msg)

    safe_cov_xml = _validate_safe_rel_path(opts.coverage_xml, "--coverage-xml")
    safe_lcov = _validate_safe_rel_path(opts.lcov_info, "--lcov-info")
    resolved_docker = opts.docker_bin or shutil.which("docker") or "docker"
    resolved_root = str(repo_root.resolve())

    use_volumes_from = (
        opts.use_volumes_from
        if opts.use_volumes_from is not None
        else Path("/.dockerenv").is_file()
        and os.environ.get("CI") == "true"
        and os.environ.get("CI_RUNNER_SANDBOX_MODE") == "trusted-push"
    )

    cmd: list[str] = [
        resolved_docker,
        "run",
        "--rm",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=512",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev",  # noqa: S108
        "-e",
        "SONAR_TOKEN",
    ]
    if use_volumes_from:
        cmd.extend(["--volumes-from", f"{socket.gethostname()}:ro", "-w", resolved_root])
    else:
        cmd.extend(["-v", f"{resolved_root}:/usr/src:ro", "-w", "/usr/src"])

    cmd.extend(
        [
            opts.scanner_image,
            f"-Dsonar.host.url={SONAR_HOST_URL}",
            "-Dsonar.working.directory=/tmp/scannerwork",
            "-Dsonar.userHome=/tmp/.sonar",
            f"-Dsonar.python.coverage.reportPaths={safe_cov_xml}",
            f"-Dsonar.javascript.lcov.reportPaths={safe_lcov}",
        ]
    )

    sha_clean = opts.commit_sha.strip()
    if sha_clean and _SAFE_SHA_RE.fullmatch(sha_clean):
        cmd.append(f"-Dsonar.scm.revision={sha_clean}")

    return cmd


def _emit_scrubbed_streams(
    stdout_text: str,
    stderr_text: str,
    secrets: tuple[str, ...],
) -> None:
    if stdout_text:
        cleaned_out = scrub_secrets(stdout_text, secrets)
        sys.stdout.write(cleaned_out)
        if not cleaned_out.endswith("\n"):
            sys.stdout.write("\n")
    if stderr_text:
        cleaned_err = scrub_secrets(stderr_text, secrets)
        sys.stderr.write(cleaned_err)
        if not cleaned_err.endswith("\n"):
            sys.stderr.write("\n")


def _coerce_output_text(raw: str | bytes | None) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return raw


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Validate sonar-project.properties and run SHA256-pinned SonarQube Cloud scanner."
        )
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Repository root directory.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional override path to sonar-project.properties.",
    )
    parser.add_argument(
        "--validate-config",
        action="store_true",
        help="Validate sonar-project.properties locally and exit without running scanner.",
    )
    parser.add_argument(
        "--normalize-coverage-xml",
        action="store_true",
        help="Normalize coverage.xml and lcov.info paths in-place and exit.",
    )
    parser.add_argument(
        "--coverage-xml",
        default=DEFAULT_COVERAGE_XML,
        help=f"Relative path to Python Cobertura XML report (default: {DEFAULT_COVERAGE_XML}).",
    )
    parser.add_argument(
        "--lcov-info",
        default=DEFAULT_LCOV_INFO,
        help=f"Relative path to frontend LCOV report (default: {DEFAULT_LCOV_INFO}).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Bounded scanner timeout in seconds (1..{MAX_TIMEOUT_SECONDS}).",
    )
    return parser


def _prepare_coverage_reports(args: argparse.Namespace, repo_root: Path) -> str | None:
    cov_file = _resolve_within_repo(
        repo_root / args.coverage_xml, repo_root=repo_root, label="Python coverage XML"
    )
    if not cov_file.is_file() or cov_file.stat().st_size == 0:
        return f"Error: missing or empty Python coverage XML: {args.coverage_xml}\n"

    lcov_file = _resolve_within_repo(
        repo_root / args.lcov_info, repo_root=repo_root, label="frontend LCOV report"
    )
    if not lcov_file.is_file() or lcov_file.stat().st_size == 0:
        return f"Error: missing or empty frontend LCOV report: {args.lcov_info}\n"

    normalize_coverage_xml(cov_file, repo_root)
    normalize_lcov_report(lcov_file, repo_root)
    return None


def _prepare_scan_command(
    args: argparse.Namespace,
    *,
    repo_root: Path,
    env: Mapping[str, str],
    use_volumes_from: bool | None,
) -> tuple[int | None, list[str], str]:
    """Validate token, event/ref gate, timeout, and coverage artifacts before docker run."""
    sonar_token = env.get("SONAR_TOKEN", "").strip()
    if not sonar_token:
        sys.stdout.write(f"{SKIP_MISSING_TOKEN_NOTICE}\n")
        return (0, [], "")

    if any(ord(ch) < 32 or ch == '"' for ch in sonar_token):  # noqa: PLR2004
        sys.stderr.write("Error: rejected malformed SONAR_TOKEN.\n")
        return (2, [], "")

    event_name = env.get("GITHUB_EVENT_NAME", "").strip()
    ref_name = env.get("GITHUB_REF", "").strip()
    if not is_trusted_sonar_event(event_name, ref_name):
        sys.stdout.write(
            "Notice: skipping SonarQube Cloud upload for non-release event/ref "
            f"(event={event_name or '<unset>'}, ref={ref_name or '<unset>'}).\n"
        )
        return (0, [], "")

    if args.timeout < 1 or args.timeout > MAX_TIMEOUT_SECONDS:
        sys.stderr.write(f"Error: --timeout must be between 1 and {MAX_TIMEOUT_SECONDS} seconds.\n")
        return (2, [], "")

    cmd = build_docker_command(
        repo_root,
        SonarDockerOptions(
            coverage_xml=args.coverage_xml,
            lcov_info=args.lcov_info,
            commit_sha=env.get("GITHUB_SHA", ""),
            use_volumes_from=use_volumes_from,
        ),
    )

    report_err = _prepare_coverage_reports(args, repo_root)
    if report_err is not None:
        sys.stderr.write(report_err)
        return (2, [], "")

    return (None, cmd, sonar_token)


def _run_docker_process(
    cmd: Sequence[str],
    *,
    repo_root: Path,
    child_env: Mapping[str, str],
    timeout: int,
    runner: CommandRunner,
) -> int:
    sonar_token = child_env.get("SONAR_TOKEN", "")
    try:
        proc = runner(cmd, cwd=repo_root, env=child_env, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _emit_scrubbed_streams(
            _coerce_output_text(exc.stdout),
            _coerce_output_text(exc.stderr),
            (sonar_token,),
        )
        sys.stderr.write(f"Error: SonarQube scanner timed out after {timeout}s.\n")
        return 1
    except OSError as exc:
        scrubbed_exc = scrub_secrets(str(exc), (sonar_token,))
        sys.stderr.write(f"Error: failed to invoke SonarQube scanner: {scrubbed_exc}\n")
        return 1

    _emit_scrubbed_streams(proc.stdout, proc.stderr, (sonar_token,))
    return 0 if proc.returncode == 0 else proc.returncode


def _run_normalize_only(args: argparse.Namespace, repo_root: Path) -> int:
    try:
        cov_path = _resolve_within_repo(
            repo_root / args.coverage_xml,
            repo_root=repo_root,
            label="--coverage-xml",
        )
        lcov_path = _resolve_within_repo(
            repo_root / args.lcov_info,
            repo_root=repo_root,
            label="--lcov-info",
        )
        if cov_path.is_file():
            normalize_coverage_xml(cov_path, repo_root)
        if lcov_path.is_file():
            normalize_lcov_report(lcov_path, repo_root)
    except SonarConfigError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    return 0


def _execute_sonar_scan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    runner: CommandRunner,
    use_volumes_from: bool | None = None,
) -> int:
    try:
        repo_root = _resolve_allowed_cli_path(
            args.repo_root,
            anchor_root=_REPO_ROOT_ANCHOR,
            label="--repo-root",
        )
        safe_config = (
            _resolve_allowed_cli_path(
                args.config,
                anchor_root=repo_root,
                label="--config",
            )
            if args.config is not None
            else None
        )
        props = validate_sonar_config(repo_root, config_path=safe_config)
    except SonarConfigError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    if args.normalize_coverage_xml:
        return _run_normalize_only(args, repo_root)

    if args.validate_config:
        sys.stdout.write(
            f"Validated sonar-project.properties for {props['sonar.projectKey']} "
            f"(sources={props['sonar.sources']}, "
            f"py={props['sonar.python.coverage.reportPaths']}, "
            f"js={props['sonar.javascript.lcov.reportPaths']}).\n"
        )
        return 0

    try:
        early_exit, cmd, sonar_token = _prepare_scan_command(
            args,
            repo_root=repo_root,
            env=env,
            use_volumes_from=use_volumes_from,
        )
    except SonarConfigError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    if early_exit is not None:
        return early_exit

    child_env = dict(env)
    child_env["SONAR_TOKEN"] = sonar_token
    return _run_docker_process(
        cmd,
        repo_root=repo_root,
        child_env=child_env,
        timeout=args.timeout,
        runner=runner,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    runner: CommandRunner = _default_runner,
    use_volumes_from: bool | None = None,
) -> int:
    """CLI entrypoint for SonarQube Cloud configuration check and container scan."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    effective_env = os.environ if env is None else env
    return _execute_sonar_scan(
        args,
        env=effective_env,
        runner=runner,
        use_volumes_from=use_volumes_from,
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
