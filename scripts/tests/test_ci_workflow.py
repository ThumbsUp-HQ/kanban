"""Structural, shard-mapping, locking, and coverage gate tests for CI workflows (KAN-597)."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import coverage
import pytest
import yaml

from database.testing.pg_harness import (
    HarnessConfigError,
    HarnessUnavailableError,
    prewarm_template,
    validate_db_identifier,
)
from scripts.ci.local_parallel_gate import (
    COVERAGE_SHARDS,
    GateConfig,
    GateShard,
    build_local_shards,
    build_shard_env,
    combine_and_check_coverage,
    install_pre_push_hook,
    run_shards_parallel,
    select_shards,
)
from scripts.ci.local_parallel_gate import (
    main as gate_main,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
GITHUB_WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
FORGEJO_WORKFLOW = REPO_ROOT / ".forgejo" / "workflows" / "ci.yml"
FORGEJO_RELEASE_WORKFLOW = REPO_ROOT / ".forgejo" / "workflows" / "release.yml"
UPLOAD_DASH_SCRIPT = REPO_ROOT / "scripts" / "ci" / "upload_dash_log.sh"
WITH_CI_BASE_SCRIPT = REPO_ROOT / "scripts" / "ci" / "with_ci_base.sh"

FORGEJO_T0_JOB_IDS = [
    "lint-type",
    "license-gate",
    "py-unit-fast",
    "web-check-build",
    "web-unit",
    "py-db-tests",
    "py-kanban-api",
    "py-kanban-core",
    "stride-security-gate",
    "perf-budgets",
    "secret-history-gate",
]
FORGEJO_JOB_IDS = [
    *FORGEJO_T0_JOB_IDS,
    "docker-build",
    "clear-stale-ci-approval",
    "coverage-gate",
    "docker-push",
]
FORGEJO_PY_TEST_SHARDS = [
    "py-unit-fast",
    "py-db-tests",
    "py-kanban-api",
    "py-kanban-core",
    "stride-security-gate",
    "perf-budgets",
]
FORGEJO_DB_SHARDS = [
    "py-db-tests",
    "py-kanban-api",
    "py-kanban-core",
    "stride-security-gate",
    "perf-budgets",
]
FORGEJO_COV_SHARDS = [
    "py-unit-fast",
    "py-db-tests",
    "py-kanban-api",
    "py-kanban-core",
]

CONTAINER_ONLY_TESTS = {
    "tests/deploy/test_standalone_container.py",
    "tests/perf/test_perf_standalone_boot.py",
}
IGNORED_WALK_DIRS = {".venv", "node_modules", ".git", ".kb-pgsock", "__pycache__", ".local"}

USES_PATTERN = re.compile(r"^[^@]+@[0-9a-f]{40}$")
JOB_NAME_PATTERN = re.compile(r"^[a-z0-9-]+$")
ALLOWED_SECRETS = {
    "DASH_TOKEN",
    "DOCKERHUB_USERNAME",
    "DOCKERHUB_TOKEN",
    "DOCKERHUB_README_TOKEN",
    "SONAR_TOKEN",
    "COSIGN_PRIVATE_KEY",
    "COSIGN_PASSWORD",
}
DOCKERHUB_SECRETS = {"DOCKERHUB_USERNAME", "DOCKERHUB_TOKEN", "DOCKERHUB_README_TOKEN"}
COSIGN_SECRETS = {"COSIGN_PRIVATE_KEY", "COSIGN_PASSWORD"}
RELEASE_ALLOWED_SECRETS = ALLOWED_SECRETS | {"GITHUB_RELEASE_TOKEN"}


def _load(path: Path) -> dict[str, Any]:
    """Parse a workflow with ``safe_load`` only (never ``yaml.load``)."""
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def forgejo_workflow() -> dict[str, Any]:
    """Return the parsed Forgejo workflow."""
    return _load(FORGEJO_WORKFLOW)


@pytest.fixture(scope="module")
def forgejo_jobs(forgejo_workflow: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the Forgejo job mapping."""
    return cast("dict[str, dict[str, Any]]", forgejo_workflow["jobs"])


def _run_text(job: dict[str, Any]) -> str:
    return "\n".join(str(s.get("run", "")) for s in job["steps"])


def _extract_pytest_tokens(run_script: str) -> list[str]:
    """Extract the argv tokens belonging to the `pytest ...` command inside a shell step."""
    match = re.search(r"pytest\s+(.*?)(?:&&|\n\s*[\"']?\s*$|\Z)", run_script, re.DOTALL)
    if not match:
        return []
    body = match.group(1).split("'")[0]
    return shlex.split(body)


def _split_pytest_targets_and_ignores(tokens: Sequence[str]) -> tuple[list[str], list[str]]:
    """Split pytest tokens into target paths and --ignore= exclusions."""
    targets: list[str] = []
    ignores: list[str] = []
    skip_next = False
    expect_ignore = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        if expect_ignore:
            ignores.append(tok.rstrip("/"))
            expect_ignore = False
        elif tok in {"-n", "--dist"}:
            skip_next = True
        elif tok == "--ignore":
            expect_ignore = True
        elif tok.startswith("--ignore="):
            ignores.append(tok.split("=", 1)[1].rstrip("/"))
        elif not tok.startswith("-"):
            targets.append(tok.rstrip("/"))
    return (targets, ignores)


def _resolve_pytest_files(repo_root: Path, tokens: Sequence[str]) -> set[str]:
    """Resolve pytest target paths and --ignore= exclusions to relative test_*.py paths."""
    targets, ignores = _split_pytest_targets_and_ignores(tokens)
    matched: set[str] = set()
    for target in targets:
        target_path = repo_root / target
        if target_path.is_file() and target_path.name.startswith("test_"):
            matched.add(target)
        elif target_path.is_dir():
            for py_file in target_path.rglob("test_*.py"):
                if not any(part in IGNORED_WALK_DIRS for part in py_file.parts):
                    matched.add(py_file.relative_to(repo_root).as_posix())

    return {
        rel
        for rel in matched
        if not any(rel == ign or rel.startswith(f"{ign}/") for ign in ignores)
    }


def _discover_repo_test_files(repo_root: Path) -> set[str]:
    """Discover 100% of test_*.py files in the repository."""
    found: set[str] = set()
    for path in repo_root.rglob("test_*.py"):
        rel = path.relative_to(repo_root)
        if any(part in IGNORED_WALK_DIRS for part in rel.parts):
            continue
        found.add(rel.as_posix())
    return found


def assert_all_tests_mapped(
    discovered: set[str],
    mapped_by_shard: Mapping[str, set[str]],
    *,
    allowed_container_only: set[str],
) -> None:
    """Assert every discovered test_*.py file is mapped to at least one shard."""
    all_mapped: set[str] = set()
    for shard_files in mapped_by_shard.values():
        all_mapped.update(shard_files)

    unmapped = sorted(discovered - all_mapped - allowed_container_only)
    assert not unmapped, f"Unmapped test_*.py files not assigned to any CI shard: {unmapped}"


# --- Forgejo (Self-Hosted Runner) Tests ---


def test_forgejo_jobs_t0_fanout_and_unique_job_names(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Positive: 11 t=0 jobs start with needs: [], unique valid CI_JOB_NAME, isolated PR runner."""
    assert list(forgejo_jobs) == FORGEJO_JOB_IDS
    seen_names: set[str] = set()
    for name, job in forgejo_jobs.items():
        if name in {"coverage-gate", "docker-push"}:
            assert job["runs-on"] == ["inferrence1"], name
        elif name == "clear-stale-ci-approval":
            assert job["runs-on"] == ["ephemeral-pr-sandbox"], name
            assert (
                job["if"] == "github.event_name == 'pull_request' && "
                "github.event.action == 'synchronize'"
            )
            assert all(
                not str(s.get("uses", "")).startswith("actions/checkout@") for s in job["steps"]
            )
        else:
            runs_on = str(job["runs-on"])
            assert "ephemeral-pr-sandbox" in runs_on, name
            assert "inferrence1" in runs_on, name
            assert "github.ref == 'refs/heads/main'" in runs_on, name
        ci_job_name = job.get("env", {}).get("CI_JOB_NAME")
        assert ci_job_name == name, name
        assert JOB_NAME_PATTERN.fullmatch(ci_job_name), ci_job_name
        assert ci_job_name not in seen_names
        seen_names.add(ci_job_name)

    for job_id in FORGEJO_T0_JOB_IDS:
        assert forgejo_jobs[job_id].get("needs", []) == [], f"{job_id} must start at t=0"


def test_forgejo_enforces_minimal_read_permissions(
    forgejo_workflow: dict[str, Any],
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Security: top-level workflow declares minimal permissions: {contents: read}."""
    assert forgejo_workflow.get("permissions") == {"contents": "read"}
    for name, job in forgejo_jobs.items():
        assert "permissions" not in job, name


def test_forgejo_every_job_has_bounded_timeout(forgejo_jobs: dict[str, dict[str, Any]]) -> None:
    """Boundary: every Forgejo job has timeout-minutes <= 20."""
    for name, job in forgejo_jobs.items():
        assert 0 < job["timeout-minutes"] <= 20, name


def test_forgejo_concurrency_cancels_superseded_runs(forgejo_workflow: dict[str, Any]) -> None:
    """Positive: superseded runs on the same ref are cancelled."""
    assert forgejo_workflow["concurrency"] == {
        "group": "ci-${{ github.ref }}",
        "cancel-in-progress": True,
    }


def test_forgejo_triggers_exclude_pull_request_target(forgejo_workflow: dict[str, Any]) -> None:
    """Security: no pull_request_target and push triggers all branches while skipping tags."""
    raw = cast("dict[Any, Any]", forgejo_workflow)
    triggers = raw.get("on", raw.get(True))
    assert triggers is not None
    assert "pull_request_target" not in triggers
    # Setting branches without tags fires on every branch push and skips all tag pushes (incl. v*).
    # Using tags-ignore without branches breaks Forgejo push triggers silently on branch pushes.
    assert triggers["push"] == {"branches": ["**"]}
    assert "tags" not in triggers["push"]
    assert "pull_request" in triggers


def test_forgejo_every_uses_is_pinned_to_a_full_commit_sha(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Security: every `uses:` is owner/repo@<40 hex> with a trailing version comment."""
    text = FORGEJO_WORKFLOW.read_text(encoding="utf-8")
    for job in forgejo_jobs.values():
        for step in job["steps"]:
            if "uses" in step:
                assert USES_PATTERN.match(step["uses"]), step["uses"]
    for line in text.splitlines():
        if "uses:" in line:
            assert re.search(r"@[0-9a-f]{40} # v\d+\.\d+\.\d+$", line.strip()), line


def test_forgejo_secrets_are_scoped_to_their_jobs(forgejo_jobs: dict[str, dict[str, Any]]) -> None:
    """Security: Docker Hub and Cosign secrets exist only in docker-push; none in `run:` bodies."""
    text = FORGEJO_WORKFLOW.read_text(encoding="utf-8")
    refs = {part.split("}}")[0].strip() for part in text.split("secrets.")[1:]}
    assert refs == ALLOWED_SECRETS
    for name, job in forgejo_jobs.items():
        job_text = yaml.safe_dump(job)
        for secret in DOCKERHUB_SECRETS | COSIGN_SECRETS:
            assert (secret in job_text) == (name == "docker-push"), (name, secret)
        assert ("SONAR_TOKEN" in job_text) == (name == "coverage-gate"), name
        if "ephemeral-pr-sandbox" in str(job.get("runs-on", "")):
            for secret in COSIGN_SECRETS:
                assert secret not in job_text, (name, secret)
        for step in job["steps"]:
            assert "secrets." not in str(step.get("run", "")), (name, step["name"])


def test_forgejo_coverage_gate_and_docker_push_fanin(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Positive: coverage-gate and docker-push fan in properly and enforce >=95% coverage."""
    cov_job = forgejo_jobs["coverage-gate"]
    assert cov_job["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    assert cov_job["needs"] == [*FORGEJO_COV_SHARDS, "web-unit"]
    cov_run = _run_text(cov_job)
    run_cov_dir = "/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
    assert "coverage combine" in cov_run
    assert "coverage report --fail-under=95" in cov_run
    assert f'coverage xml -o "{run_cov_dir}/coverage.xml"' in cov_run
    assert "scripts/ci/run_sonar_scan.py" in cov_run
    assert f'rm -rf "{run_cov_dir}"' in cov_run
    sonar_step = next(
        s
        for s in cov_job["steps"]
        if s.get("name") == "Publish coverage and code certification to SonarQube Cloud"
    )
    assert sonar_step["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    assert sonar_step["env"] == {"SONAR_TOKEN": "${{ secrets.SONAR_TOKEN }}"}
    cleanup_step = next(
        s for s in cov_job["steps"] if s.get("name") == "Cleanup shared coverage directory"
    )
    assert cleanup_step["if"] == "always()"
    assert cov_job["steps"][-1]["name"] == "Upload logs to Dash"

    assert forgejo_jobs["docker-build"]["needs"] == ["secret-history-gate"]

    push_job = forgejo_jobs["docker-push"]
    assert push_job["needs"] == [*FORGEJO_T0_JOB_IDS, "docker-build", "coverage-gate"]
    assert push_job["if"] == "github.ref == 'refs/heads/main' && github.event_name == 'push'"
    uses = [s["uses"].split("@")[0] for s in push_job["steps"] if "uses" in s]
    assert uses == [
        "actions/checkout",
        "docker/setup-buildx-action",
        "docker/login-action",
        "docker/build-push-action",
    ]
    push = next(
        s for s in push_job["steps"] if s.get("name") == "Build and push candidate Docker image"
    )
    assert push["id"] == "build_push"
    assert push["with"]["push"] is True
    assert (
        push["with"]["tags"]
        == "${{ secrets.DOCKERHUB_USERNAME }}/thumbs-up-kanban:sha-${{ github.sha }}"
    )
    push_run_text = _run_text(push_job)
    assert "docker run --rm --entrypoint /bin/sh" in push_run_text
    assert "test ! -e /opt/kanban/deploy/secrets" in push_run_text
    assert "run_trivy_gate.py" in push_run_text
    assert "docker buildx imagetools create" in push_run_text
    assert "thumbs-up-kanban:latest" in push_run_text

    cosign_step = next(
        s for s in push_job["steps"] if s.get("name") == "Sign pushed container digest with Cosign"
    )
    assert cosign_step["env"]["COSIGN_PRIVATE_KEY"] == "${{ secrets.COSIGN_PRIVATE_KEY }}"
    assert cosign_step["env"]["COSIGN_PASSWORD"] == "${{ secrets.COSIGN_PASSWORD }}"
    assert cosign_step["env"]["IMAGE_DIGEST"] == "${{ steps.build_push.outputs.digest }}"
    assert "scripts/ci/run_and_log.sh cosign-sign --" in cosign_step["run"]
    assert "scripts/ci/sign_with_cosign.py" in cosign_step["run"]
    assert "--require-key" in cosign_step["run"]
    assert "--image-digest" in cosign_step["run"]
    assert "secrets." not in cosign_step["run"]

    sync_step = next(s for s in push_job["steps"] if s.get("name") == "Sync Docker Hub README")
    assert "--allow-insufficient-scope" not in sync_step["run"]


def test_forgejo_release_workflow_cosign_and_security_contract() -> None:  # noqa: PLR0915
    """Positive & Security: release.yml signs digests and SHA256SUMS.txt with strict scoping."""
    raw = cast("dict[Any, Any]", _load(FORGEJO_RELEASE_WORKFLOW))
    triggers = cast("dict[Any, Any]", raw.get("on", raw.get(True)))
    assert triggers is not None
    assert "pull_request" not in triggers
    assert "pull_request_target" not in triggers
    assert triggers["push"]["tags"] == ["v*"]
    assert "workflow_dispatch" in triggers
    assert raw.get("permissions") == {"contents": "read"}

    text = FORGEJO_RELEASE_WORKFLOW.read_text(encoding="utf-8")
    refs = {part.split("}}")[0].strip() for part in text.split("secrets.")[1:]}
    assert refs <= RELEASE_ALLOWED_SECRETS
    assert refs >= COSIGN_SECRETS | {"DOCKERHUB_README_TOKEN"}

    expected_ref_expr = (
        "${{ github.event_name == 'workflow_dispatch' && "
        "format('refs/tags/{0}', inputs.tag) || github.ref }}"
    )
    assert raw["concurrency"]["group"] == f"release-{expected_ref_expr}"

    for line in text.splitlines():
        if "uses:" in line:
            assert re.search(r"@[0-9a-f]{40} # v\d+\.\d+\.\d+$", line.strip()), line

    jobs = cast("dict[str, dict[str, Any]]", raw["jobs"])
    assert len(jobs) == 11
    all_runs: list[str] = []
    for name, job in jobs.items():
        assert job["runs-on"] == ["inferrence1"], name
        assert 0 < job["timeout-minutes"] <= 20, name
        assert "permissions" not in job, name
        assert job["env"]["CI_JOB_NAME"] == name
        checkout = next(
            s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")
        )
        assert checkout["with"]["ref"] == expected_ref_expr, name
        assert checkout["with"]["fetch-depth"] == 0, name
        dash = job["steps"][-1]
        assert dash["name"] == "Upload logs to Dash", name
        assert dash["if"] == "always()", name
        assert dash["run"] == f"scripts/ci/upload_dash_log.sh {name}", name
        for step in job["steps"]:
            if "uses" in step:
                assert USES_PATTERN.match(step["uses"]), step["uses"]
            assert "secrets." not in str(step.get("run", "")), (name, step["name"])
            assert "inputs.tag" not in str(step.get("run", "")), (name, step["name"])
            all_runs.append(str(step.get("run", "")))

    combined_run = "\n".join(all_runs)
    assert "sign_with_cosign.py" in combined_run
    assert "--image-digest" in combined_run
    assert "--blob" in combined_run
    assert "SHA256SUMS.txt.sigstore.json" in combined_run
    assert "--require-key" in combined_run
    assert "--allow-insufficient-scope" not in combined_run
    assert ":-adamoutler" not in combined_run
    assert "git tag -v" in combined_run
    assert "secret_scan_gate.py" in combined_run
    assert "python_dep_audit.py" in combined_run
    assert "run_trivy_gate.py" in combined_run
    assert "coverage combine --keep" in combined_run
    assert "coverage report --fail-under=95" in combined_run
    assert ".coverage.py-unit-fast" in combined_run
    assert ".coverage.release-db-gate" in combined_run


def test_forgejo_omits_unsupported_upload_artifact(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Forgejo does not support upload-artifact@v4 (GHESNotSupportedError); Dash is used instead."""
    for name, job in forgejo_jobs.items():
        for step in job["steps"]:
            assert not str(step.get("uses", "")).startswith("actions/upload-artifact@"), name


def test_forgejo_dash_upload_runs_always_as_last_step(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Positive & Security: Dash upload runs only on main pushes (never PR/non-main)."""
    for name, job in forgejo_jobs.items():
        if name == "clear-stale-ci-approval":
            job_text = yaml.safe_dump(job)
            assert "DASH_TOKEN" not in job_text
            assert "upload_dash_log.sh" not in job_text
            continue
        dash = job["steps"][-1]
        assert dash["name"] == "Upload logs to Dash", name
        if name in {"coverage-gate", "docker-push"}:
            assert dash["if"] == "always()", name
        else:
            assert (
                dash["if"] == "always() && github.event_name == 'push' && "
                "github.ref == 'refs/heads/main'"
            ), name
        assert dash["env"] == {"DASH_TOKEN": "${{ secrets.DASH_TOKEN }}"}, name
        assert dash["run"] == f"scripts/ci/upload_dash_log.sh {name}", name


def test_forgejo_shard_worker_bounds_and_db_isolation(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Boundary: shards use -n 2 --dist=loadscope, --maxWorkers=4, and PG lifecycle."""
    fast_job = forgejo_jobs["py-unit-fast"]
    assert fast_job["env"]["KB_TEST_SKIP_PG_CHECK"] == "1"
    fast_run = _run_text(fast_job)
    assert "make testdb-up" not in fast_run
    assert "-n 2 --dist=loadscope" in fast_run

    run_cov_dir = "/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
    web_unit_run = _run_text(forgejo_jobs["web-unit"])
    assert "--maxWorkers=4" in web_unit_run
    assert "--coverage" in web_unit_run
    assert f'cp kanban/web/coverage/lcov.info "{run_cov_dir}/lcov.info"' in web_unit_run

    for cov_shard in FORGEJO_COV_SHARDS:
        run = _run_text(forgejo_jobs[cov_shard])
        assert f"{run_cov_dir}/.coverage.${{CI_JOB_NAME}}" in run
        assert "--cov-branch" in run
        assert "--cov-fail-under" not in run

    xdist_shards = [
        "py-unit-fast",
        "py-db-tests",
        "py-kanban-api",
        "py-kanban-core",
        "stride-security-gate",
    ]
    for xdist_shard in xdist_shards:
        run = _run_text(forgejo_jobs[xdist_shard])
        assert "-n 2 --dist=loadscope" in run
        assert "-n auto" not in run
        assert "-n 4" not in run

    for db_shard in FORGEJO_DB_SHARDS:
        run = _run_text(forgejo_jobs[db_shard])
        assert "make testdb-up" in run
        assert "make testdb-down" in run
        teardown = next(
            s for s in forgejo_jobs[db_shard]["steps"] if s.get("name") == "Stop test database"
        )
        assert teardown["if"] == "always()", db_shard


# --- 100% test_*.py Shard Mapping & Negative Orphan Tests ---


def test_all_repo_test_files_mapped_to_ci_shards(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Positive: 100% of **/test_*.py files are mapped to at least one Forgejo CI shard."""
    for rel in CONTAINER_ONLY_TESTS:
        content = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "@pytest.mark.container" in content, rel

    discovered = _discover_repo_test_files(REPO_ROOT)
    assert discovered

    mapped_by_shard: dict[str, set[str]] = {}
    for shard_id in FORGEJO_PY_TEST_SHARDS:
        tokens = _extract_pytest_tokens(_run_text(forgejo_jobs[shard_id]))
        files = _resolve_pytest_files(REPO_ROOT, tokens)
        assert files, f"Shard {shard_id} resolved zero test files"
        mapped_by_shard[shard_id] = files

    assert_all_tests_mapped(
        discovered,
        mapped_by_shard,
        allowed_container_only=CONTAINER_ONLY_TESTS,
    )

    local_mapped: dict[str, set[str]] = {}
    for shard in build_local_shards():
        if "pytest" in shard.cmd:
            idx = shard.cmd.index("pytest")
            local_mapped[shard.name] = _resolve_pytest_files(REPO_ROOT, shard.cmd[idx + 1 :])
    assert_all_tests_mapped(
        discovered,
        local_mapped,
        allowed_container_only=CONTAINER_ONLY_TESTS,
    )


def test_negative_orphan_test_file_detected(forgejo_jobs: dict[str, dict[str, Any]]) -> None:
    """Negative: an unmapped orphan test_*.py file triggers a shard-mapping failure."""
    discovered = _discover_repo_test_files(REPO_ROOT) | {"new_feature/tests/test_orphan_gate.py"}
    mapped_by_shard = {
        shard_id: _resolve_pytest_files(
            REPO_ROOT,
            _extract_pytest_tokens(_run_text(forgejo_jobs[shard_id])),
        )
        for shard_id in FORGEJO_PY_TEST_SHARDS
    }
    with pytest.raises(AssertionError, match=r"test_orphan_gate\.py"):
        assert_all_tests_mapped(
            discovered,
            mapped_by_shard,
            allowed_container_only=CONTAINER_ONLY_TESTS,
        )


# --- GitHub Mirror Zero-Actions & Local Tooling Separation Tests (KAN-627) ---


def test_github_workflows_absent_and_local_tooling_gitignored() -> None:
    """Ensure .github/workflows has zero workflows and TOOLS.md/.local are gitignored."""
    if GITHUB_WORKFLOWS_DIR.exists():
        found = [p.name for p in GITHUB_WORKFLOWS_DIR.iterdir() if p.is_file()]
        assert not found, f"Unexpected GitHub workflow files: {found}"

    gitignore_text = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "/TOOLS.md" in gitignore_text
    assert "/.local/" in gitignore_text

    dockerignore_text = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "TOOLS.md" in dockerignore_text
    assert ".local" in dockerignore_text

    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "TOOLS.md" in agents_text
    assert "\u2014" not in agents_text
    assert "\u2013" not in agents_text


# --- flock Concurrency & Shell Volume Tests ---


def test_ci_scripts_declare_shared_lock_and_cov_volumes() -> None:
    """Positive: CI helper scripts declare kanban-ci-locks:/locks and kanban-ci-cov:/ci-cov."""
    upload_text = UPLOAD_DASH_SCRIPT.read_text(encoding="utf-8")
    assert "-v kanban-ci-locks:/locks" in upload_text
    assert "flock" in upload_text

    base_text = WITH_CI_BASE_SCRIPT.read_text(encoding="utf-8")
    assert "-v kanban-ci-locks:/locks" in base_text
    assert "kanban-ci-cov:/ci-cov" in base_text
    assert "KB_TEST_SKIP_PG_CHECK" in base_text
    assert "KB_TEST_DB_PREFIX" in base_text
    assert "flock" in base_text


@pytest.fixture
def concurrent_dash_server(socket_enabled: None) -> Iterator[tuple[str, dict[str, Any]]]:  # noqa: ARG001
    """Run a fake Dash HTTP server with GET-to-POST delay to detect race conditions."""
    state: dict[str, Any] = {"log": "", "lock": threading.Lock(), "posts": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            with state["lock"]:
                current = state["log"]
            time.sleep(0.04)
            payload = json.dumps({"log": current}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode()
            with state["lock"]:
                state["log"] = body
                state["posts"] += 1
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield (f"http://127.0.0.1:{server.server_port}", state)
    finally:
        server.shutdown()
        server.server_close()


def test_upload_dash_log_flock_serializes_concurrent_uploads(
    tmp_path: Path,
    concurrent_dash_server: tuple[str, dict[str, Any]],
) -> None:
    """Concurrency: parallel upload_dash_log.sh runs preserve all 6 logs under flock."""
    url, state = concurrent_dash_server
    lock_dir = tmp_path / "locks"
    jobs = [f"job-{i}" for i in range(6)]
    for job in jobs:
        log_dir = tmp_path / "logs" / job
        log_dir.mkdir(parents=True)
        (log_dir / "step.log").write_text(f"output for {job}\n", encoding="utf-8")
        (log_dir / "step.exit").write_text("0\n", encoding="utf-8")

    def _invoke(job: str) -> int:
        env = {
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "DASH_TOKEN": "tok-concurrency",
            "DASH_URL": url,
            "GITHUB_SHA": "sha-concurrent-597",
            "CI_LOG_DIR": str(tmp_path / "logs" / job),
            "CI_LOCK_DIR": str(lock_dir),
        }
        proc = subprocess.run(
            [str(UPLOAD_DASH_SCRIPT), job],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode

    with ThreadPoolExecutor(max_workers=6) as pool:
        rcs = list(pool.map(_invoke, jobs))

    assert rcs == [0] * 6
    assert state["posts"] == 6
    for job in jobs:
        assert f"##### job: {job} #####" in state["log"]
        assert f"output for {job}" in state["log"]


def test_with_ci_base_flock_serializes_cold_image_build(tmp_path: Path) -> None:
    """Concurrency: parallel with_ci_base.sh invocations build the cold image only once."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    state_dir = tmp_path / "docker-state"
    state_dir.mkdir()
    lock_dir = tmp_path / "locks"

    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'STATE="{state_dir}"\n'
        'cmd="${1:-}"\n'
        'if [ "$cmd" = "image" ] && [ "${2:-}" = "inspect" ]; then\n'
        '  test -f "${STATE}/built"\n'
        "  exit $?\n"
        "fi\n"
        'if [ "$cmd" = "build" ]; then\n'
        "  sleep 0.1\n"
        '  printf "1\\n" >> "${STATE}/build-count"\n'
        '  touch "${STATE}/built"\n'
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(fake_docker.stat().st_mode | stat.S_IEXEC)

    def _invoke(_idx: int) -> int:
        env = dict(os.environ)
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
        env["CI_LOCK_DIR"] = str(lock_dir)
        proc = subprocess.run(
            [str(WITH_CI_BASE_SCRIPT), "true"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode

    with ThreadPoolExecutor(max_workers=3) as pool:
        rcs = list(pool.map(_invoke, range(3)))

    assert rcs == [0, 0, 0]
    build_lines = (state_dir / "build-count").read_text(encoding="utf-8").splitlines()
    assert len(build_lines) == 1, f"Expected single cold build under flock, got {len(build_lines)}"


# --- coverage combine Fail-Closed & local_parallel_gate Tests ---


def _write_cov_file(target_file: Path, source_file: Path, executed_lines: list[int]) -> None:
    cov = coverage.Coverage(data_file=str(target_file), branch=False)
    data = cov.get_data()
    data.add_lines({str(source_file.resolve()): executed_lines})
    cov.save()


def test_combine_and_check_coverage_fail_closed_cases(tmp_path: Path) -> None:
    """Negative & Positive: combine_and_check_coverage fails closed on missing or <95% coverage."""
    cfg = GateConfig(repo_root=tmp_path, cov_dir=tmp_path, fail_under=95)

    # 1. Missing shard file + empty shard file fail closed
    empty_file = tmp_path / ".coverage.shard-b"
    empty_file.write_bytes(b"")
    ok_missing, msg_missing = combine_and_check_coverage(
        tmp_path, ["shard-a", "shard-b"], config=cfg
    )
    assert ok_missing is False
    assert "Missing or empty coverage shard(s): shard-a, shard-b" in msg_missing

    # 2. Real coverage combine with <95% fails closed
    src = tmp_path / "sample_mod.py"
    src.write_text(
        "def fn(flag: bool) -> int:\n"
        "    if flag:\n"
        "        return 1\n"
        "    a = 2\n"
        "    b = 3\n"
        "    return a + b\n",
        encoding="utf-8",
    )
    cov_dir_low = tmp_path / "cov-low"
    cov_dir_low.mkdir()
    _write_cov_file(cov_dir_low / ".coverage.s1", src, [1, 2, 3])
    _write_cov_file(cov_dir_low / ".coverage.s2", src, [1])
    ok_low, msg_low = combine_and_check_coverage(
        cov_dir_low,
        ["s1", "s2"],
        config=GateConfig(repo_root=tmp_path, cov_dir=cov_dir_low, fail_under=95),
    )
    assert ok_low is False
    assert "coverage report --fail-under=95 failed" in msg_low

    # 3. Real coverage combine hitting 100% passes and keeps shard files
    cov_dir_high = tmp_path / "cov-high"
    cov_dir_high.mkdir()
    _write_cov_file(cov_dir_high / ".coverage.s1", src, [1, 2, 3])
    _write_cov_file(cov_dir_high / ".coverage.s2", src, [1, 2, 4, 5, 6])
    ok_high, msg_high = combine_and_check_coverage(
        cov_dir_high,
        ["s1", "s2"],
        config=GateConfig(repo_root=tmp_path, cov_dir=cov_dir_high, fail_under=95),
    )
    assert ok_high is True
    assert "sample_mod.py" in msg_high

    # 4. Failed combine subprocess fails closed
    def _fail_combine(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env)
        return subprocess.CompletedProcess(list(cmd), returncode=2, stdout="", stderr="corrupt db")

    ok_err, msg_err = combine_and_check_coverage(
        cov_dir_high,
        ["s1", "s2"],
        config=GateConfig(
            repo_root=tmp_path, cov_dir=cov_dir_high, fail_under=95, runner=_fail_combine
        ),
    )
    assert ok_err is False
    assert "coverage combine failed" in msg_err


def test_local_parallel_gate_prewarms_once_and_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Positive & Negative: local_parallel_gate pre-warms once, isolates prefixes, fails closed."""
    prewarm_calls = 0

    def _fake_prewarm() -> str:
        nonlocal prewarm_calls
        prewarm_calls += 1
        return "fp-123"

    recorded_envs: dict[str, Mapping[str, str]] = {}

    def _fake_runner(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        _ = cwd
        if "coverage" in cmd:
            return subprocess.CompletedProcess(list(cmd), 0, "TOTAL 98%", "")
        cov_file = env.get("COVERAGE_FILE", "")
        if cov_file:
            shard_name = Path(cov_file).name.removeprefix(".coverage.")
            Path(cov_file).parent.mkdir(parents=True, exist_ok=True)
            Path(cov_file).write_text("dummy", encoding="utf-8")
            recorded_envs[shard_name] = dict(env)
        elif len(cmd) > 2 and "ruff" in cmd[2]:
            recorded_envs["lint-type"] = dict(env)
        return subprocess.CompletedProcess(list(cmd), 0, "ok", "")

    rc = gate_main(
        ["--repo-root", str(tmp_path), "--cov-dir", str(tmp_path / "cov"), "--workers", "4"],
        runner=_fake_runner,
        prewarm_fn=_fake_prewarm,
    )
    assert rc == 0
    assert prewarm_calls == 1
    assert recorded_envs["py-unit-fast"]["KB_TEST_SKIP_PG_CHECK"] == "1"
    assert recorded_envs["py-db-tests"]["KB_TEST_DB_PREFIX"] == "kb_local_db"
    assert recorded_envs["py-kanban-api"]["KB_TEST_DB_PREFIX"] == "kb_local_api"
    assert recorded_envs["py-kanban-core"]["KB_TEST_DB_PREFIX"] == "kb_local_core"

    # Failing shard buffers failure output (including streams without trailing newline)
    def _failing_runner(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env)
        if "scripts.license_gate" in cmd:
            return subprocess.CompletedProcess(list(cmd), 1, "bad license", "gpl found")
        return subprocess.CompletedProcess(list(cmd), 0, "", "")

    rc_fail = gate_main(
        ["--repo-root", str(tmp_path), "--only", "lint-type,license-gate"],
        runner=_failing_runner,
        prewarm_fn=_fake_prewarm,
    )
    assert rc_fail == 1
    captured = capsys.readouterr()
    assert "=== FAILURE: license-gate (exit 1) ===" in captured.err
    assert "bad license\n" in captured.err
    assert "gpl found\n" in captured.err

    # Failing shard with empty stdout/stderr still exits 1 cleanly
    def _empty_fail_runner(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env)
        return subprocess.CompletedProcess(list(cmd), 1, "", "")

    assert (
        gate_main(
            ["--repo-root", str(tmp_path), "--only", "license-gate"],
            runner=_empty_fail_runner,
            prewarm_fn=_fake_prewarm,
        )
        == 1
    )


def test_local_parallel_gate_cli_branches_and_hook_install(tmp_path: Path) -> None:
    """Boundary: cover shard selection filters, PG error exit, cov fail, and pre-push hook."""
    shards = build_local_shards()
    no_pg = select_shards(shards, skip_pg=True, skip_web=True, skip_license=True)
    assert all(not s.needs_pg and s.category not in {"web", "license"} for s in no_pg)

    with pytest.raises(ValueError, match="Unknown shard"):
        select_shards(shards, only=["does-not-exist"])

    def _no_cov_writer(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env)
        return subprocess.CompletedProcess(list(cmd), 0, "ok", "")

    assert (
        gate_main(
            ["--repo-root", str(tmp_path), "--only", "nope"],
            runner=_no_cov_writer,
        )
        == 2
    )
    assert (
        gate_main(
            ["--repo-root", str(tmp_path), "--only", ""],
            runner=_no_cov_writer,
        )
        == 2
    )

    def _unavailable_prewarm() -> str:
        msg = "PG offline"
        raise HarnessUnavailableError(msg)

    assert (
        gate_main(
            ["--repo-root", str(tmp_path), "--only", "py-db-tests"],
            runner=_no_cov_writer,
            prewarm_fn=_unavailable_prewarm,
        )
        == 3
    )

    cov_dir = tmp_path / "cov-keep"
    assert (
        gate_main(
            [
                "--repo-root",
                str(tmp_path),
                "--cov-dir",
                str(cov_dir),
                "--keep-cov",
                "--only",
                ",".join(COVERAGE_SHARDS),
            ],
            runner=_no_cov_writer,
            prewarm_fn=lambda: "fp",
        )
        == 1
    )

    custom = GateShard(name="x", cmd=("true",), env_overrides={"EXTRA": "1"})
    built_env = build_shard_env({"BASE": "0"}, custom, tmp_path)
    assert built_env["KB_TEST_SKIP_PG_CHECK"] == "1"
    assert built_env["EXTRA"] == "1"

    called = False

    def _should_not_prewarm() -> str:
        nonlocal called
        called = True
        return "fp"

    res = run_shards_parallel(
        [custom],
        config=GateConfig(
            repo_root=tmp_path,
            cov_dir=tmp_path,
            max_workers=2,
            base_env={},
            runner=_no_cov_writer,
            prewarm_fn=_should_not_prewarm,
        ),
    )
    assert not called
    assert len(res) == 1

    # install_pre_push_hook inside a git repo (including subdirectory relative git-path)
    git_repo = tmp_path / "git-repo"
    git_repo.mkdir()
    subprocess.run(["git", "init"], cwd=git_repo, check=True, capture_output=True)
    assert gate_main(["--repo-root", str(git_repo), "--install-hook"]) == 0
    hook_file = git_repo / ".git" / "hooks" / "pre-push"
    assert hook_file.is_file()
    assert "exec make check-parallel" in hook_file.read_text(encoding="utf-8")
    assert hook_file.stat().st_mode & stat.S_IXUSR

    # Non-git isolated directory fallback (not nested under git_repo)
    non_git = Path("/tmp") / f"kanban-non-git-{os.getpid()}"
    non_git.mkdir(parents=True, exist_ok=True)
    try:
        fallback_hook = install_pre_push_hook(non_git)
        assert fallback_hook == non_git / ".git" / "hooks" / "pre-push"
    finally:
        shutil.rmtree(non_git, ignore_errors=True)


def test_pg_harness_identifier_validation_and_prewarm_guards() -> None:
    """Security & Boundary: validate_db_identifier and prewarm_template enforce strict guards."""
    assert validate_db_identifier("kb_local_db") == "kb_local_db"
    for bad in ("kb-local", "1bad", "bad; DROP", ""):
        with pytest.raises(HarnessConfigError, match="Invalid"):
            validate_db_identifier(bad)

    with pytest.raises(HarnessConfigError, match="TCP test hosts are forbidden"):
        prewarm_template(socket_dir="127.0.0.1")

    with pytest.raises(HarnessUnavailableError, match="PG test server unavailable"):
        prewarm_template(socket_dir="/tmp/non_existent_kan597_sock", timeout_seconds=0.1)


def test_ci_doc_has_required_sections() -> None:
    """Positive: docs/CI.md documents parallel jobs, pre-push gate, locks, and Dash verification."""
    text = (REPO_ROOT / "docs" / "CI.md").read_text(encoding="utf-8")
    for heading in (
        "## Jobs",
        "## Pre-Push Local Gate",
        "## Reading Logs",
        "## Dash Verification",
    ):
        assert heading in text
    for job_id in FORGEJO_JOB_IDS:
        assert job_id in text, job_id
    for token in (
        "make check-parallel",
        "make install-hooks",
        "pre-push",
        "kanban-ci-cov",
        "kanban-ci-locks",
        "https://dash.hackedyour.info/llms.txt",
        "GitHub Actions",
        "TOOLS.md",
        "sonar-project.properties",
        "coverage.xml",
        "lcov.info",
        "SONAR_TOKEN",
    ):
        assert token in text, token


def test_forgejo_license_gate_wires_python_dep_audit_and_cleanup(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Positive & Security: license-gate exports requirements, runs OSV audit, and cleans up."""
    steps = forgejo_jobs["license-gate"]["steps"]
    names = [str(s.get("name", "")) for s in steps]
    lic_idx = names.index("License gate (cached ci-base)")
    audit_idx = names.index("Python dependency vulnerability audit (OSV-Scanner)")
    cleanup_idx = names.index("Cleanup py-dep-audit temporary directory")
    dash_idx = names.index("Upload logs to Dash")

    assert lic_idx < audit_idx < cleanup_idx < dash_idx
    assert dash_idx == len(steps) - 1

    lic_run = str(steps[lic_idx]["run"])
    assert (
        "uv export --frozen --no-dev --no-emit-workspace --format=requirements-txt "
        "--no-header --no-annotate -o .ci-tmp/py-dep-audit/requirements.txt"
    ) in lic_run

    audit_run = str(steps[audit_idx]["run"])
    assert "scripts/ci/run_and_log.sh py-dep-audit --" in audit_run
    assert "python3 scripts/ci/python_dep_audit.py" in audit_run
    assert "--requirements .ci-tmp/py-dep-audit/requirements.txt" in audit_run

    cleanup_step = steps[cleanup_idx]
    assert cleanup_step["if"] == "always()"
    assert "rm -rf .ci-tmp/py-dep-audit" in str(cleanup_step["run"])


def test_forgejo_kan972_main_only_sandbox_sha_approval_and_trusted_gates(
    forgejo_workflow: dict[str, Any],
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Security (KAN-972): main-only trusted-push, SHA-bound approval, trusted base gates."""
    env = forgejo_workflow["env"]
    assert (
        env["CI_RUNNER_SANDBOX_MODE"]
        == "${{ (github.event_name == 'push' && github.ref == 'refs/heads/main') "
        "&& 'trusted-push' || 'ephemeral-pr' }}"
    )
    assert env["GITHUB_RUN_ID"] == "${{ github.run_id }}"
    assert env["GITHUB_RUN_ATTEMPT"] == "${{ github.run_attempt }}"

    for name in [*FORGEJO_T0_JOB_IDS, "docker-build"]:
        job_if = str(forgejo_jobs[name]["if"])
        assert "format('ci:ok:{0}', github.event.pull_request.head.sha)" in job_if, name
        assert "github.event.action != 'synchronize'" in job_if, name
        assert "'ci:approved'" not in job_if, name

    for job_id, script_name in (
        ("license-gate", "python_dep_audit.py"),
        ("secret-history-gate", "secret_scan_gate.py"),
        ("docker-build", "run_trivy_gate.py"),
    ):
        job_run_text = _run_text(forgejo_jobs[job_id])
        job_text = yaml.safe_dump(forgejo_jobs[job_id])
        assert "PR_BASE_SHA" in job_text, job_id
        assert (
            'git show "${PR_BASE_SHA}:scripts/ci/run_and_log.sh" '
            '> "${TRUSTED_DIR}/scripts/ci/run_and_log.sh"'
        ) in job_run_text, job_id
        assert 'chmod 0755 "${TRUSTED_DIR}/scripts/ci/run_and_log.sh"' in job_run_text, job_id
        assert '"${TRUSTED_DIR}/scripts/ci/run_and_log.sh"' in job_run_text, job_id
        assert f'git show "${{PR_BASE_SHA}}:scripts/ci/{script_name}"' in job_run_text, job_id
        assert f'python3 -I -B "${{TRUSTED_DIR}}/scripts/ci/{script_name}"' in job_run_text, job_id
        assert 'if ! [[ "${PR_BASE_SHA:-}" =~ ^[0-9a-f]{40}$ ]]' in job_run_text, job_id

    clear_run = _run_text(forgejo_jobs["clear-stale-ci-approval"])
    assert 'if [[ "${GH_TOKEN}" =~ [[:cntrl:]] ]]' in clear_run
    assert 'escaped_token="${escaped_token//\\"/\\\\\\"}"' in clear_run

    docker_build_text = _run_text(forgejo_jobs["docker-build"])
    assert (
        "kanban:runtime-slim-${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}"
        in docker_build_text
    )
    assert (
        "kanban:standalone-${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}"
        in docker_build_text
    )
    assert "--runtime-image" in docker_build_text
    assert "${GITHUB_SHA}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}" in docker_build_text

    # KAN-974: secret-history-gate unconditionally extracts and passes trusted baseline.
    secret_job_run = _run_text(forgejo_jobs["secret-history-gate"])
    assert (
        'git show "${PR_BASE_SHA}:.secret-scan-baseline.json" '
        '> "${TRUSTED_DIR}/.secret-scan-baseline.json"'
    ) in secret_job_run
    assert '--baseline "${TRUSTED_DIR}/.secret-scan-baseline.json"' in secret_job_run
    assert "BASELINE_ARGS" not in secret_job_run
    assert '--baseline "${PWD}/.secret-scan-baseline.json"' in secret_job_run
    assert forgejo_jobs["docker-build"]["needs"] == ["secret-history-gate"]

    actionlint = _load(REPO_ROOT / ".github" / "actionlint.yaml")
    labels = actionlint["self-hosted-runner"]["labels"]
    assert "inferrence1" in labels
    assert "ephemeral-pr-sandbox" in labels


def test_local_parallel_gate_syncs_py_unit_fast_ignores_with_ci(
    forgejo_jobs: dict[str, dict[str, Any]],
) -> None:
    """Parity (KAN-972): local_parallel_gate py-unit-fast ignores match Forgejo ci.yml."""
    _, ci_ignores = _split_pytest_targets_and_ignores(
        _extract_pytest_tokens(_run_text(forgejo_jobs["py-unit-fast"]))
    )
    local_fast = next(s for s in build_local_shards() if s.name == "py-unit-fast")
    idx = local_fast.cmd.index("pytest")
    _, local_ignores = _split_pytest_targets_and_ignores(local_fast.cmd[idx + 1 :])
    assert sorted(local_ignores) == sorted(ci_ignores)
