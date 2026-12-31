"""Local parallel pre-push CI gate matching Forgejo t=0 fan-out and coverage fan-in."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from database.testing.pg_harness import HarnessUnavailableError, prewarm_template

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

COV_MODULES: tuple[str, ...] = ("database", "kanban", "mcp", "agent", "scripts")
COVERAGE_SHARDS: tuple[str, ...] = (
    "py-unit-fast",
    "py-db-tests",
    "py-kanban-api",
    "py-kanban-core",
)


class CommandRunner(Protocol):
    """Protocol for subprocess command execution (injectable for unit tests)."""

    def __call__(
        self,
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
    ) -> subprocess.CompletedProcess[str]:
        """Execute command with given working directory and environment."""


def _default_runner(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # Commands originate strictly from GateShard definitions
        list(cmd),
        cwd=cwd,
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )


@dataclass(frozen=True, slots=True)
class GateShard:
    """Definition of a single parallel local verification shard."""

    name: str
    cmd: tuple[str, ...]
    needs_pg: bool = False
    db_prefix: str | None = None
    produces_coverage: bool = False
    category: str = "python"
    env_overrides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ShardResult:
    """Buffered execution result for a single shard."""

    name: str
    returncode: int
    duration_s: float
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class GateConfig:
    """Runtime execution configuration for local parallel gate orchestration."""

    repo_root: Path
    cov_dir: Path
    fail_under: int = 95
    max_workers: int = 4
    base_env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    runner: CommandRunner = _default_runner
    prewarm_fn: Callable[[], str] = prewarm_template


def _pytest_cov_flags() -> tuple[str, ...]:
    return (*(f"--cov={mod}" for mod in COV_MODULES), "--cov-branch", "--cov-report=", "-q")


def build_local_shards() -> tuple[GateShard, ...]:
    """Return all parallel local verification shards mirroring Forgejo CI."""
    cov_flags = _pytest_cov_flags()
    lint_cmd = (
        "uv run --no-sync ruff check . && "
        "uv run --no-sync ruff format --check . && "
        "uv run --no-sync mypy && "
        "uv run --no-sync lint-imports && "
        "uv run --no-sync python -m scripts.check_no_dashes --all && "
        "uv run --no-sync python -m scripts.check_docs_taxonomy && "
        "uv run --no-sync python -m database.migrations.cli check-migrations --static-only"
    )
    web_cmd = (
        "pnpm --dir kanban/web typecheck && "
        "pnpm --dir kanban/web lint && "
        "pnpm --dir kanban/web check:api && "
        "pnpm --dir kanban/web build"
    )
    return (
        GateShard(name="lint-type", cmd=("bash", "-c", lint_cmd), category="static"),
        GateShard(
            name="license-gate",
            cmd=("uv", "run", "--no-sync", "python", "-m", "scripts.license_gate"),
            category="license",
        ),
        GateShard(name="web-check-build", cmd=("bash", "-c", web_cmd), category="web"),
        GateShard(
            name="web-unit",
            cmd=("pnpm", "--dir", "kanban/web", "test:unit", "--coverage", "--maxWorkers=4"),
            category="web",
        ),
        GateShard(
            name="py-unit-fast",
            cmd=(
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "-n",
                "2",
                "--dist=loadscope",
                "scripts/tests",
                "mcp/tests",
                "--ignore=mcp/tests/admin",
                "--ignore=mcp/tests/agent",
                "--ignore=mcp/tests/docs/test_docs_tools.py",
                "--ignore=mcp/tests/test_ephemeral_auth.py",
                "--ignore=mcp/tests/test_ephemeral_docs_scoping.py",
                "--ignore=scripts/tests/test_workout_companions_security.py",
                "--ignore=mcp/tests/surfaces/test_manage_access_policies_lemmas.py",
                "tests/test_workspace_layout.py",
                "tests/unit",
                "tests/integration",
                "tests/deploy",
                "--ignore=tests/deploy/test_standalone_container.py",
                "kanban/tests/ci",
                "kanban/tests/content",
                "kanban/tests/docs",
                "kanban/tests/sandbox",
                "kanban/tests/util",
                *cov_flags,
            ),
            needs_pg=False,
            produces_coverage=True,
        ),
        GateShard(
            name="py-db-tests",
            cmd=(
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "-n",
                "2",
                "--dist=loadscope",
                "database/tests",
                "--ignore=database/tests/migrations",
                "--ignore=database/tests/test_migration_modules.py",
                "--ignore=database/tests/test_migration_wip_limits.py",
                "--ignore=database/tests/test_p3_17_search_migration.py",
                *cov_flags,
            ),
            needs_pg=True,
            db_prefix="kb_local_db",
            produces_coverage=True,
        ),
        GateShard(
            name="py-kanban-api",
            cmd=(
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "-n",
                "2",
                "--dist=loadscope",
                "kanban/tests/api",
                "kanban/tests/mcp",
                "mcp/tests/admin",
                "mcp/tests/agent",
                "mcp/tests/docs/test_docs_tools.py",
                "mcp/tests/test_ephemeral_auth.py",
                "mcp/tests/test_ephemeral_docs_scoping.py",
                "scripts/tests/test_workout_companions_security.py",
                "mcp/tests/surfaces/test_manage_access_policies_lemmas.py",
                *cov_flags,
            ),
            needs_pg=True,
            db_prefix="kb_local_api",
            produces_coverage=True,
        ),
        GateShard(
            name="py-kanban-core",
            cmd=(
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "-n",
                "2",
                "--dist=loadscope",
                "kanban/tests",
                "--ignore=kanban/tests/api",
                "--ignore=kanban/tests/mcp",
                "--ignore=kanban/tests/ci",
                "--ignore=kanban/tests/content",
                "--ignore=kanban/tests/docs",
                "--ignore=kanban/tests/sandbox",
                "--ignore=kanban/tests/util",
                "agent/tests",
                "tests/agent",
                "tests/mcp",
                "tests/workflows",
                *cov_flags,
            ),
            needs_pg=True,
            db_prefix="kb_local_core",
            produces_coverage=True,
        ),
        GateShard(
            name="stride-security-gate",
            cmd=(
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "-n",
                "2",
                "--dist=loadscope",
                "tests/security",
                "database/tests/migrations",
                "database/tests/test_migration_modules.py",
                "database/tests/test_migration_wip_limits.py",
                "database/tests/test_p3_17_search_migration.py",
                "-q",
            ),
            needs_pg=True,
            db_prefix="kb_local_stride",
            produces_coverage=False,
        ),
        GateShard(
            name="perf-budgets",
            cmd=(
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "tests/perf/test_perf_sparkle_sla.py",
                "tests/perf/test_perf_sync_hooks_sla.py",
                "tests/perf/test_perf_budget_gate_unit.py",
                "tests/perf/test_perf_clean_db_1000.py",
                "-q",
            ),
            needs_pg=True,
            db_prefix="kb_local_perf",
            produces_coverage=False,
        ),
    )


def build_shard_env(
    base_env: Mapping[str, str],
    shard: GateShard,
    cov_dir: Path,
) -> dict[str, str]:
    """Construct isolated environment variables for a shard execution."""
    env = dict(base_env)
    env["KB_TEST_SKIP_PG_CHECK"] = "1"
    if shard.db_prefix is not None:
        env["KB_TEST_DB_PREFIX"] = shard.db_prefix
    if shard.produces_coverage:
        env["COVERAGE_FILE"] = str(cov_dir / f".coverage.{shard.name}")
    else:
        env.pop("COVERAGE_FILE", None)
    env.update(shard.env_overrides)
    return env


def combine_and_check_coverage(
    cov_dir: Path,
    expected_shards: Sequence[str],
    *,
    config: GateConfig,
) -> tuple[bool, str]:
    """Combine shard coverage files and enforce minimum combined coverage threshold."""
    shard_files: list[Path] = []
    missing: list[str] = []
    for shard_name in expected_shards:
        cov_file = cov_dir / f".coverage.{shard_name}"
        if not cov_file.is_file() or cov_file.stat().st_size == 0:
            missing.append(shard_name)
        else:
            shard_files.append(cov_file)

    if missing:
        return (False, f"Missing or empty coverage shard(s): {', '.join(missing)}")

    # Use a distinct basename ("combined-coverage") so `coverage report` does not
    # auto-recombine and delete `.coverage.<shard>` files in the same directory.
    combined_file = cov_dir / "combined-coverage"
    combined_file.unlink(missing_ok=True)
    env = dict(config.base_env)
    env["COVERAGE_FILE"] = str(combined_file)

    combine_cmd = [
        "uv",
        "run",
        "--no-sync",
        "coverage",
        "combine",
        "--keep",
        *(str(p) for p in shard_files),
    ]
    combine_proc = config.runner(combine_cmd, cwd=config.repo_root, env=env)
    if combine_proc.returncode != 0:
        detail = (combine_proc.stdout + "\n" + combine_proc.stderr).strip()
        return (False, f"coverage combine failed (exit {combine_proc.returncode}):\n{detail}")

    report_cmd = [
        "uv",
        "run",
        "--no-sync",
        "coverage",
        "report",
        f"--fail-under={config.fail_under}",
    ]
    report_proc = config.runner(report_cmd, cwd=config.repo_root, env=env)
    output = (report_proc.stdout + "\n" + report_proc.stderr).strip()
    if report_proc.returncode != 0:
        return (False, f"coverage report --fail-under={config.fail_under} failed:\n{output}")

    return (True, output)


def select_shards(
    all_shards: Sequence[GateShard],
    *,
    skip_pg: bool = False,
    skip_web: bool = False,
    skip_license: bool = False,
    only: Sequence[str] | None = None,
) -> list[GateShard]:
    """Filter shards based on CLI options and validate explicit --only names."""
    if only is not None:
        known = {s.name for s in all_shards}
        unknown = [name for name in only if name not in known]
        if unknown:
            msg = f"Unknown shard name(s): {', '.join(unknown)}"
            raise ValueError(msg)
        only_set = set(only)
        return [s for s in all_shards if s.name in only_set]

    selected: list[GateShard] = []
    for shard in all_shards:
        if skip_pg and shard.needs_pg:
            continue
        if skip_web and shard.category == "web":
            continue
        if skip_license and shard.category == "license":
            continue
        selected.append(shard)
    return selected


def run_shards_parallel(
    shards: Sequence[GateShard],
    *,
    config: GateConfig,
) -> list[ShardResult]:
    """Pre-warm PostgreSQL template once (if needed) and run shards concurrently."""
    if any(s.needs_pg for s in shards):
        config.prewarm_fn()

    config.cov_dir.mkdir(parents=True, exist_ok=True)
    print_lock = threading.Lock()

    def _run_one(shard: GateShard) -> ShardResult:
        env = build_shard_env(config.base_env, shard, config.cov_dir)
        started = time.monotonic()
        proc = config.runner(shard.cmd, cwd=config.repo_root, env=env)
        elapsed = time.monotonic() - started
        status = "PASS" if proc.returncode == 0 else "FAIL"
        with print_lock:
            sys.stdout.write(f"[{status}] {shard.name} ({elapsed:.2f}s)\n")
            sys.stdout.flush()
        return ShardResult(
            name=shard.name,
            returncode=proc.returncode,
            duration_s=elapsed,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )

    worker_count = max(1, min(config.max_workers, len(shards)))
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = [pool.submit(_run_one, shard) for shard in shards]
        results = [fut.result() for fut in as_completed(futures)]

    order = {shard.name: idx for idx, shard in enumerate(shards)}
    results.sort(key=lambda r: order.get(r.name, 0))
    return results


def install_pre_push_hook(repo_root: Path) -> Path:
    """Install a git pre-push hook invoking make check-parallel."""
    git_bin = shutil.which("git") or "git"
    proc = subprocess.run(  # noqa: S603  # Fixed git rev-parse argv
        [git_bin, "rev-parse", "--git-path", "hooks"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        raw_hooks = Path(proc.stdout.strip())
        hooks_path = raw_hooks if raw_hooks.is_absolute() else repo_root / raw_hooks
    else:
        hooks_path = repo_root / ".git" / "hooks"

    hooks_path.mkdir(parents=True, exist_ok=True)
    hook_file = hooks_path / "pre-push"
    hook_file.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\nexec make check-parallel\n",
        encoding="utf-8",
    )
    hook_file.chmod(0o755)
    return hook_file


def _emit_failures(failures: Sequence[ShardResult]) -> None:
    """Print buffered stdout/stderr for all failed shards cleanly."""
    for res in failures:
        sys.stderr.write(f"\n=== FAILURE: {res.name} (exit {res.returncode}) ===\n")
        for stream in (res.stdout, res.stderr):
            if stream:
                sys.stderr.write(stream)
                if not stream.endswith("\n"):
                    sys.stderr.write("\n")


def _execute_gate(shards: Sequence[GateShard], config: GateConfig) -> int:
    """Execute selected shards, emit failures, and run coverage fan-in gate."""
    try:
        results = run_shards_parallel(shards, config=config)
    except HarnessUnavailableError as exc:
        sys.stderr.write(f"Pre-warm failed: {exc}\n")
        return 3

    failures = [res for res in results if res.returncode != 0]
    if failures:
        _emit_failures(failures)
        return 1

    selected_names = {s.name for s in shards}
    if set(COVERAGE_SHARDS).issubset(selected_names):
        ok, summary = combine_and_check_coverage(config.cov_dir, COVERAGE_SHARDS, config=config)
        if not ok:
            sys.stderr.write(f"{summary}\n")
            return 1
        sys.stdout.write(f"{summary}\n")

    return 0


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run local CI shards in parallel with pre-warmed template DB and coverage gate."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Repository root directory.",
    )
    parser.add_argument(
        "--cov-dir",
        type=Path,
        default=None,
        help="Directory for shard coverage files (defaults to temporary directory).",
    )
    parser.add_argument(
        "--keep-cov",
        action="store_true",
        help="Preserve temporary coverage directory after completion.",
    )
    parser.add_argument(
        "--skip-pg",
        action="store_true",
        help="Skip shards that require PostgreSQL.",
    )
    parser.add_argument(
        "--skip-web",
        action="store_true",
        help="Skip web-check-build and web-unit shards.",
    )
    parser.add_argument(
        "--skip-license",
        action="store_true",
        help="Skip license-gate shard.",
    )
    parser.add_argument(
        "--only",
        type=str,
        default=None,
        help="Comma-separated subset of shard names to run.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, max(2, os.cpu_count() or 4)),
        help="Maximum concurrent shards.",
    )
    parser.add_argument(
        "--fail-under",
        type=int,
        default=95,
        help="Minimum combined Python coverage percentage.",
    )
    parser.add_argument(
        "--install-hook",
        action="store_true",
        help="Install .git/hooks/pre-push to run make check-parallel and exit.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: CommandRunner = _default_runner,
    prewarm_fn: Callable[[], str] = prewarm_template,
) -> int:
    """CLI entry point for local parallel pre-push gate."""
    args = _parse_args(argv)
    repo_root: Path = args.repo_root.resolve()

    if args.install_hook:
        hook_path = install_pre_push_hook(repo_root)
        sys.stdout.write(f"Installed pre-push hook at {hook_path}\n")
        return 0

    only_list = (
        [s.strip() for s in args.only.split(",") if s.strip()] if args.only is not None else None
    )
    try:
        shards = select_shards(
            build_local_shards(),
            skip_pg=args.skip_pg,
            skip_web=args.skip_web,
            skip_license=args.skip_license,
            only=only_list,
        )
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2

    if not shards:
        sys.stderr.write("No shards selected.\n")
        return 2

    owns_cov_dir = args.cov_dir is None
    cov_dir = Path(tempfile.mkdtemp(prefix="kanban-local-cov-")) if owns_cov_dir else args.cov_dir
    config = GateConfig(
        repo_root=repo_root,
        cov_dir=cov_dir,
        fail_under=args.fail_under,
        max_workers=args.workers,
        runner=runner,
        prewarm_fn=prewarm_fn,
    )
    try:
        return _execute_gate(shards, config)
    finally:
        if owns_cov_dir and not args.keep_cov:
            shutil.rmtree(cov_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
