# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Strict SemVer Git tag parser and multi-target Docker Hub tag planner (KAN-835)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[2]

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

SEMVER_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-rc\.([1-9]\d*))?\Z",
    re.ASCII,
)
NAMESPACE_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}\Z", re.ASCII)
MAX_TAG_LENGTH: Final[int] = 64
_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F

DEFAULT_DOCKERHUB_NAMESPACE: Final[str] = "adamoutler"
DEFAULT_REPOSITORY_NAME: Final[str] = "thumbs-up-kanban"
DOCKERFILE_STAGES: Final[tuple[str, ...]] = (
    "standalone",
    "runtime-slim",
    "agent-runner",
    "sandbox",
)
_REF_TAG_PREFIX: Final[str] = "refs/tags/"


class ReleaseTagError(ValueError):
    """Raised when a release Git tag or container namespace violates strict SemVer rules."""


@dataclass(frozen=True, slots=True)
class SemVerTag:
    """Validated SemVer Git tag (`vX.Y.Z` or `vX.Y.Z-rc.N`).

    Behavioral contract:
    - `raw` retains the leading `v` (e.g. `v1.2.0-rc.1`).
    - `version` strips the leading `v` (e.g. `1.2.0-rc.1`), matching `KAN-833` `KB_VERSION`.
    - Ordering implements SemVer 2.0.0 precedence (`1.2.0-rc.1 < 1.2.0`).
    """

    raw: str
    version: str
    major: int
    minor: int
    patch: int
    rc: int | None = None

    @property
    def prerelease(self) -> bool:
        """Return True when this tag represents a `-rc.N` pre-release."""
        return self.rc is not None

    @property
    def sort_key(self) -> tuple[int, int, int, int, int]:
        """Return SemVer 2.0.0 ordering key where pre-releases precede final releases."""
        return (self.major, self.minor, self.patch, 0 if self.rc is not None else 1, self.rc or 0)

    def __lt__(self, other: object) -> bool:
        """Compare SemVer precedence."""
        if not isinstance(other, SemVerTag):
            return NotImplemented
        return self.sort_key < other.sort_key

    def __le__(self, other: object) -> bool:
        """Compare SemVer precedence."""
        if not isinstance(other, SemVerTag):
            return NotImplemented
        return self.sort_key <= other.sort_key

    def __gt__(self, other: object) -> bool:
        """Compare SemVer precedence."""
        if not isinstance(other, SemVerTag):
            return NotImplemented
        return self.sort_key > other.sort_key

    def __ge__(self, other: object) -> bool:
        """Compare SemVer precedence."""
        if not isinstance(other, SemVerTag):
            return NotImplemented
        return self.sort_key >= other.sort_key


@dataclass(frozen=True, slots=True)
class ReleaseTagPlan:
    """Deterministic multi-target Docker Hub tag plan for a SemVer release tag."""

    tag: str
    version: str
    major: int
    minor: int
    patch: int
    rc: int | None
    prerelease: bool
    updates_latest: bool
    namespace: str
    repository: str
    image: str
    stage_tags: dict[str, tuple[str, ...]]
    short_stage_tags: dict[str, tuple[str, ...]]

    @property
    def all_tags(self) -> tuple[str, ...]:
        """Return flattened ordered tuple of all image tags across all 4 Dockerfile stages."""
        ordered: list[str] = []
        for stage in DOCKERFILE_STAGES:
            ordered.extend(self.stage_tags.get(stage, ()))
        return tuple(ordered)

    def to_dict(self) -> dict[str, Any]:
        """Serialize tag plan to a JSON-compatible dictionary."""
        return {
            "tag": self.tag,
            "version": self.version,
            "major": self.major,
            "minor": self.minor,
            "patch": self.patch,
            "rc": self.rc,
            "prerelease": self.prerelease,
            "updates_latest": self.updates_latest,
            "namespace": self.namespace,
            "repository": self.repository,
            "image": self.image,
            "stage_tags": {k: list(v) for k, v in self.stage_tags.items()},
            "short_stage_tags": {k: list(v) for k, v in self.short_stage_tags.items()},
            "all_tags": list(self.all_tags),
        }


def strip_tag_ref_prefix(raw_ref: str) -> str:
    """Strip an optional single `refs/tags/` prefix before strict SemVer validation."""
    if raw_ref.startswith(_REF_TAG_PREFIX):
        return raw_ref[len(_REF_TAG_PREFIX) :]
    return raw_ref


def parse_semver_tag(raw_tag: str) -> SemVerTag:
    """Validate and parse a Git tag strictly against `vX.Y.Z` or `vX.Y.Z-rc.N`."""
    if not raw_tag or len(raw_tag) > MAX_TAG_LENGTH:
        msg = f"Invalid release tag length: must be 1..{MAX_TAG_LENGTH} characters."
        raise ReleaseTagError(msg)
    if any(ord(ch) < _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in raw_tag):
        msg = "Release tag must not contain control characters."
        raise ReleaseTagError(msg)

    match = SEMVER_TAG_RE.fullmatch(raw_tag)
    if match is None:
        msg = (
            f"Invalid SemVer release tag {raw_tag!r}: expected "
            "`v<major>.<minor>.<patch>` or `v<major>.<minor>.<patch>-rc.<N>`."
        )
        raise ReleaseTagError(msg)

    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3))
    rc_str = match.group(4)
    rc = int(rc_str) if rc_str is not None else None
    return SemVerTag(
        raw=raw_tag,
        version=raw_tag[1:],
        major=major,
        minor=minor,
        patch=patch,
        rc=rc,
    )


def validate_namespace(namespace: str) -> str:
    """Validate Docker Hub namespace slug against strict lowercase DNS/slug characters."""
    cleaned = namespace.strip()
    if not NAMESPACE_RE.fullmatch(cleaned):
        msg = (
            f"Invalid Docker Hub namespace {namespace!r}: "
            "must match ^[a-z0-9][a-z0-9._-]{{0,127}}$."
        )
        raise ReleaseTagError(msg)
    return cleaned


def list_existing_semver_tags(cwd: Path | None = None) -> list[SemVerTag]:
    """Return all valid SemVer tags present in local Git history, sorted ascending."""
    git_bin = shutil.which("git") or "/usr/bin/git"
    repo_dir = cwd or Path(__file__).resolve().parents[2]
    try:
        proc = subprocess.run(  # noqa: S603
            [git_bin, "tag", "--list", "v*"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        msg = f"Failed to list Git tags: {exc}"
        raise ReleaseTagError(msg) from exc

    if proc.returncode != 0:
        msg = f"git tag --list failed with exit {proc.returncode}: {proc.stderr.strip()}"
        raise ReleaseTagError(msg)

    parsed: list[SemVerTag] = []
    for line in proc.stdout.splitlines():
        candidate = line.strip()
        if not candidate:
            continue
        try:
            parsed.append(parse_semver_tag(candidate))
        except ReleaseTagError:
            # Non-SemVer operational tags (e.g. pentest baselines) are ignored.
            continue
    parsed.sort()
    return parsed


def _normalize_existing_tags(
    existing_tags: Iterable[str | SemVerTag] | None,
    *,
    cwd: Path | None,
) -> list[SemVerTag]:
    if existing_tags is None:
        return list_existing_semver_tags(cwd=cwd)

    normalized: list[SemVerTag] = []
    for item in existing_tags:
        if isinstance(item, SemVerTag):
            normalized.append(item)
        else:
            try:
                normalized.append(parse_semver_tag(item.strip()))
            except ReleaseTagError:
                continue
    normalized.sort()
    return normalized


def compute_release_tags(
    raw_tag: str,
    *,
    namespace: str = DEFAULT_DOCKERHUB_NAMESPACE,
    repository: str = DEFAULT_REPOSITORY_NAME,
    existing_tags: Iterable[str | SemVerTag] | None = None,
    cwd: Path | None = None,
) -> ReleaseTagPlan:
    """Compute multi-target Docker Hub tags for all 4 Dockerfile stages.

    Rules:
    - Pre-releases (`vX.Y.Z-rc.N`): emits `<ver>`, `<ver>-runtime-slim`,
      `<ver>-agent-runner`, `<ver>-sandbox`; `prerelease=True`, `updates_latest=False`.
    - Stable (`vX.Y.Z`): emits `<ver>`, `<major>.<minor>` (if highest stable in that
      minor line), `<major>` (if `major > 0` and highest stable in that major line),
      `<ver>-runtime-slim`, `<ver>-agent-runner`, `<ver>-sandbox`, plus floating
      `latest`, `runtime-slim`, `agent-runner`, `sandbox` **only** when `parsed >= max(existing)`.
    """
    parsed = parse_semver_tag(raw_tag)
    clean_ns = validate_namespace(namespace)
    clean_repo = validate_namespace(repository)
    image = f"{clean_ns}/{clean_repo}"
    history = _normalize_existing_tags(existing_tags, cwd=cwd)

    if parsed.prerelease:
        short_stage_tags: dict[str, tuple[str, ...]] = {
            "standalone": (parsed.version,),
            "runtime-slim": (f"{parsed.version}-runtime-slim",),
            "agent-runner": (f"{parsed.version}-agent-runner",),
            "sandbox": (f"{parsed.version}-sandbox",),
        }
        updates_latest = False
    else:
        highest_overall = max(history) if history else None
        updates_latest = highest_overall is None or parsed >= highest_overall

        same_major_stable = [t for t in history if not t.prerelease and t.major == parsed.major]
        is_highest_major = not same_major_stable or parsed >= max(same_major_stable)

        same_minor_stable = [
            t
            for t in history
            if not t.prerelease and t.major == parsed.major and t.minor == parsed.minor
        ]
        is_highest_minor = not same_minor_stable or parsed >= max(same_minor_stable)

        standalone_list: list[str] = [parsed.version]
        if is_highest_minor:
            standalone_list.append(f"{parsed.major}.{parsed.minor}")
        if parsed.major > 0 and is_highest_major:
            standalone_list.append(str(parsed.major))
        if updates_latest:
            standalone_list.append("latest")

        slim_list = [f"{parsed.version}-runtime-slim"]
        runner_list = [f"{parsed.version}-agent-runner"]
        sandbox_list = [f"{parsed.version}-sandbox"]
        if updates_latest:
            slim_list.append("runtime-slim")
            runner_list.append("agent-runner")
            sandbox_list.append("sandbox")

        short_stage_tags = {
            "standalone": tuple(standalone_list),
            "runtime-slim": tuple(slim_list),
            "agent-runner": tuple(runner_list),
            "sandbox": tuple(sandbox_list),
        }

    stage_tags = {
        stage: tuple(f"{image}:{tag}" for tag in tags) for stage, tags in short_stage_tags.items()
    }
    return ReleaseTagPlan(
        tag=parsed.raw,
        version=parsed.version,
        major=parsed.major,
        minor=parsed.minor,
        patch=parsed.patch,
        rc=parsed.rc,
        prerelease=parsed.prerelease,
        updates_latest=updates_latest,
        namespace=clean_ns,
        repository=clean_repo,
        image=image,
        stage_tags=stage_tags,
        short_stage_tags=short_stage_tags,
    )


def _write_github_output(output_path: Path, plan: ReleaseTagPlan) -> None:
    lines = [
        f"tag={plan.tag}",
        f"version={plan.version}",
        f"prerelease={'true' if plan.prerelease else 'false'}",
        f"updates_latest={'true' if plan.updates_latest else 'false'}",
        f"image={plan.image}",
        f"standalone_tags={','.join(plan.stage_tags['standalone'])}",
        f"runtime_slim_tags={','.join(plan.stage_tags['runtime-slim'])}",
        f"agent_runner_tags={','.join(plan.stage_tags['agent-runner'])}",
        f"sandbox_tags={','.join(plan.stage_tags['sandbox'])}",
    ]
    with output_path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for release tag calculation."""
    parser = argparse.ArgumentParser(
        prog="scripts.release.compute_release_tags",
        description="Validate SemVer release tag and plan multi-target Docker Hub tags.",
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="Strict SemVer tag (vX.Y.Z or vX.Y.Z-rc.N).",
    )
    parser.add_argument(
        "--ref",
        default=None,
        help="Git tag ref (accepts optional refs/tags/ prefix before strict SemVer check).",
    )
    parser.add_argument(
        "--namespace",
        default=os.environ.get("DOCKERHUB_NAMESPACE")
        or os.environ.get("DOCKERHUB_USERNAME")
        or DEFAULT_DOCKERHUB_NAMESPACE,
        help=f"Docker Hub namespace (default: {DEFAULT_DOCKERHUB_NAMESPACE}).",
    )
    parser.add_argument(
        "--existing-tags-json",
        default=None,
        help="Optional JSON array of existing tags to evaluate against instead of git tag --list.",
    )
    parser.add_argument(
        "--github-output",
        default=None,
        help="Optional path to append GitHub/Forgejo Actions step outputs.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON tag plan to stdout.",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Optional file path to write JSON tag plan.",
    )
    return parser


def _check_raw_output_text(raw_path: str, *, label: str) -> None:
    if not raw_path.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):  # noqa: PLR2004
        msg = f"Invalid {label} path: {raw_path!r}"
        raise ReleaseTagError(msg)


def _resolve_allowed_output_path(
    raw_path: str,
    *,
    label: str,
    extra_root: Path | None = None,
) -> Path:
    _check_raw_output_text(raw_path, label=label)
    real_target = os.path.realpath(raw_path)
    repo_dir = os.path.realpath(_REPO_ROOT_ANCHOR)
    if real_target == repo_dir or real_target.startswith(repo_dir + os.sep):
        return Path(real_target)
    cwd_dir = os.path.realpath(Path.cwd())
    if real_target == cwd_dir or real_target.startswith(cwd_dir + os.sep):
        return Path(real_target)
    if extra_root is not None:
        extra_dir = os.path.realpath(extra_root)
        if real_target == extra_dir or real_target.startswith(extra_dir + os.sep):
            return Path(real_target)
    tmp_dir = os.path.realpath(tempfile.gettempdir())
    if real_target != tmp_dir and not real_target.startswith(tmp_dir + os.sep):
        msg = f"{label} escapes allowed roots: {raw_path}"
        raise ReleaseTagError(msg)
    return Path(real_target)


def _resolve_raw_tag(args: argparse.Namespace) -> str | None:
    if args.tag is not None:
        return str(args.tag)
    if args.ref is not None:
        return strip_tag_ref_prefix(str(args.ref))
    env_ref = os.environ.get("GITHUB_REF_NAME") or os.environ.get("GITHUB_REF") or ""
    if not env_ref:
        return None
    return strip_tag_ref_prefix(env_ref)


def _write_plan_outputs(
    github_output: str | None,
    json_out: str | None,
    rendered_json: str,
    plan: ReleaseTagPlan,
) -> None:
    if github_output:
        env_gh_out = os.environ.get("GITHUB_OUTPUT", "").strip()
        extra_root = Path(env_gh_out).parent if env_gh_out else None
        safe_gh_out = _resolve_allowed_output_path(
            github_output, label="--github-output", extra_root=extra_root
        )
        _write_github_output(safe_gh_out, plan)

    if json_out:
        safe_json_out = _resolve_allowed_output_path(json_out, label="--json-out")
        safe_json_out.write_text(rendered_json, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """Execute CLI entrypoint for release tag planning."""
    parser = build_parser()
    args = parser.parse_args(argv)

    raw_tag = _resolve_raw_tag(args)
    if raw_tag is None:
        sys.stderr.write("Error: --tag, --ref, or GITHUB_REF_NAME must be provided.\n")
        return 2

    existing_tags: list[str] | None = None
    if args.existing_tags_json is not None:
        loaded = json.loads(args.existing_tags_json)
        if not isinstance(loaded, list) or not all(isinstance(x, str) for x in loaded):
            sys.stderr.write("Error: --existing-tags-json must be a JSON array of strings.\n")
            return 2
        existing_tags = loaded

    try:
        plan = compute_release_tags(
            raw_tag,
            namespace=args.namespace,
            existing_tags=existing_tags,
        )
        rendered_json = json.dumps(plan.to_dict(), indent=2, sort_keys=True) + "\n"
        _write_plan_outputs(args.github_output, args.json_out, rendered_json, plan)
    except ReleaseTagError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    if args.json or (not args.github_output and not args.json_out):
        sys.stdout.write(rendered_json)

    return 0


if __name__ == "__main__":
    sys.exit(main())
