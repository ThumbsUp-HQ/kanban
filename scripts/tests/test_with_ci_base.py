# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and hardening regression tests for scripts/ci/with_ci_base.sh (KAN-972)."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WITH_CI_BASE = REPO_ROOT / "scripts" / "ci" / "with_ci_base.sh"


def _make_workspace(base: Path, name: str = "ws") -> Path:
    ws = base / name
    (ws / "deploy" / "ci").mkdir(parents=True, exist_ok=True)
    (ws / "deploy" / "ci" / "Dockerfile.ci-base").write_text("FROM scratch\n", encoding="utf-8")
    (ws / "pyproject.toml").write_text('[project]\nname = "kanban-test"\n', encoding="utf-8")
    (ws / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (ws / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    return ws


def _install_fake_docker(
    tmp_path: Path,
    *,
    fail_build: bool = False,
    inspect_succeeds_after_build_attempt: bool = False,
) -> tuple[Path, Path]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    log_file = tmp_path / "docker.log"
    state_dir = tmp_path / "docker-state"
    state_dir.mkdir(parents=True, exist_ok=True)
    fake_docker = fake_bin / "docker"
    build_body = (
        f'  printf "build\\n" >> "{state_dir}/builds"\n'
        + (f'  touch "{state_dir}/built"\n' if inspect_succeeds_after_build_attempt else "")
        + ("  exit 17\n" if fail_build else f'  touch "{state_dir}/built"\n  exit 0\n')
    )
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'printf "%s\\n" "$*" >> "{log_file}"\n'
        'if [ "${1:-}" = "image" ] && [ "${2:-}" = "inspect" ]; then\n'
        f'  test -f "{state_dir}/built"\n'
        "  exit $?\n"
        "fi\n"
        'if [ "${1:-}" = "build" ]; then\n'
        "  sleep 0.05\n"
        f"{build_body}"
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake_docker.chmod(fake_docker.stat().st_mode | stat.S_IEXEC)
    return fake_bin, log_file


def _base_env(fake_bin: Path, **overrides: str) -> dict[str, str]:
    env = {
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "CI_LOCK_DIR": str(fake_bin.parent / "locks"),
    }
    env.update(overrides)
    return env


def test_unknown_sandbox_mode_fails_closed_to_ephemeral_pr(tmp_path: Path) -> None:
    """Unknown CI_RUNNER_SANDBOX_MODE must fail closed to _IS_UNTRUSTED_PR=1."""
    ws = _make_workspace(tmp_path)
    fake_bin, log_file = _install_fake_docker(tmp_path)

    for mode in ("unknown", "staging", "trusted", "PR"):
        log_file.unlink(missing_ok=True)
        proc = subprocess.run(
            [str(WITH_CI_BASE), "true"],
            cwd=ws,
            env=_base_env(fake_bin, CI_RUNNER_SANDBOX_MODE=mode, GITHUB_EVENT_NAME="push"),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"mode={mode}: {proc.stderr}"
        logged = log_file.read_text(encoding="utf-8")
        assert "kanban-ci-base-pr:" in logged, mode
        assert "kanban-ci-cov:/ci-cov" not in logged, mode
        assert "kanban-ci-locks:/locks" not in logged, mode
        assert "--volumes-from" not in logged, mode


def test_unset_sandbox_mode_in_ci_fails_closed_to_ephemeral_pr(tmp_path: Path) -> None:
    """Missing CI_RUNNER_SANDBOX_MODE with CI=true or GITHUB_ACTIONS=true fails closed."""
    ws = _make_workspace(tmp_path)
    fake_bin, log_file = _install_fake_docker(tmp_path)

    for ci_env in (
        {"CI": "true"},
        {"GITHUB_ACTIONS": "true"},
        {"GITHUB_EVENT_NAME": "push"},
    ):
        log_file.unlink(missing_ok=True)
        proc = subprocess.run(
            [str(WITH_CI_BASE), "true"],
            cwd=ws,
            env=_base_env(fake_bin, **ci_env),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        logged = log_file.read_text(encoding="utf-8")
        assert "kanban-ci-base-pr:" in logged, ci_env
        assert "kanban-ci-cov:/ci-cov" not in logged, ci_env


def test_pull_request_overrides_trusted_push_mode(tmp_path: Path) -> None:
    """GITHUB_EVENT_NAME=pull_request always forces ephemeral PR isolation."""
    ws = _make_workspace(tmp_path)
    fake_bin, log_file = _install_fake_docker(tmp_path)

    proc = subprocess.run(
        [str(WITH_CI_BASE), "true"],
        cwd=ws,
        env=_base_env(
            fake_bin,
            GITHUB_EVENT_NAME="pull_request",
            CI_RUNNER_SANDBOX_MODE="trusted-push",
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    logged = log_file.read_text(encoding="utf-8")
    assert "kanban-ci-base-pr:" in logged
    assert "kanban-ci-cov:/ci-cov" not in logged
    assert "--volumes-from" not in logged


def test_distinct_untrusted_pr_runs_do_not_share_image_tag(tmp_path: Path) -> None:
    """Different untrusted PR runs must receive distinct PR image tags on a shared daemon."""
    ws = _make_workspace(tmp_path)
    fake_bin, log_file = _install_fake_docker(tmp_path)
    tag_re = re.compile(r"kanban-ci-base-pr:[0-9a-f]{16}-[0-9a-f]{16}")

    tags: list[str] = []
    for run_id in ("1001", "1002"):
        log_file.unlink(missing_ok=True)
        proc = subprocess.run(
            [str(WITH_CI_BASE), "true"],
            cwd=ws,
            env=_base_env(
                fake_bin,
                GITHUB_EVENT_NAME="pull_request",
                CI_RUNNER_SANDBOX_MODE="ephemeral-pr",
                GITHUB_RUN_ID=run_id,
                GITHUB_RUN_ATTEMPT="1",
                GITHUB_SHA="deadbeef",
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        match = tag_re.search(log_file.read_text(encoding="utf-8"))
        assert match is not None
        tags.append(match.group(0))

    assert tags[0] != tags[1], f"PR runs unexpectedly shared tag: {tags}"


def test_do_build_does_not_mask_docker_build_failure(tmp_path: Path) -> None:
    """Build failure must exit non-zero even if an image tag exists after the failed build."""
    ws = _make_workspace(tmp_path)
    fake_bin, _ = _install_fake_docker(
        tmp_path,
        fail_build=True,
        inspect_succeeds_after_build_attempt=True,
    )
    proc = subprocess.run(
        [str(WITH_CI_BASE), "true"],
        cwd=ws,
        env=_base_env(fake_bin, CI_RUNNER_SANDBOX_MODE="ephemeral-pr"),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 17, f"Expected build exit 17, got {proc.returncode}: {proc.stderr}"


@pytest.mark.parametrize(
    ("var_name", "bad_value", "expected_msg"),
    [
        ("CI_RUNNER_SANDBOX_MODE", "trusted-push;id", "rejected unsafe CI_RUNNER_SANDBOX_MODE"),
        ("GITHUB_ACTIONS", "yes", "rejected unsafe GITHUB_ACTIONS"),
        ("GITHUB_ACTIONS", "true$(id)", "rejected unsafe GITHUB_ACTIONS"),
        ("GITHUB_RUN_ID", "123;rm", "rejected unsafe CI metadata value"),
        ("GITHUB_RUN_ATTEMPT", "1$(id)", "rejected unsafe CI metadata value"),
        ("KB_TEST_DB_PREFIX", "1bad", "rejected unsafe KB_TEST_DB_PREFIX"),
        ("KB_TEST_DB_PREFIX", "kb-bad", "rejected unsafe KB_TEST_DB_PREFIX"),
        ("KB_TEST_DB_PREFIX", "kb;drop", "rejected unsafe KB_TEST_DB_PREFIX"),
        ("KB_TEST_PGHOST", "/tmp/../escape", "rejected unsafe KB_TEST_PGHOST"),
        ("KB_TEST_PGHOST", "-e=evil", "rejected unsafe KB_TEST_PGHOST"),
        ("KB_TEST_PGSOCKET_DIR", "/tmp/bad sock", "rejected unsafe KB_TEST_PGSOCKET_DIR"),
        ("COVERAGE_FILE", "/ci-cov/../escape", "rejected unsafe COVERAGE_FILE"),
        ("COVERAGE_FILE", "-evil", "rejected unsafe COVERAGE_FILE"),
        ("CI_LOCK_DIR", "/tmp/../locks", "rejected unsafe CI_LOCK_DIR"),
        ("CI_LOCK_DIR", "/tmp/bad;id", "rejected unsafe CI_LOCK_DIR"),
    ],
)
def test_rejects_unsafe_env_vars_fail_closed(
    tmp_path: Path,
    var_name: str,
    bad_value: str,
    expected_msg: str,
) -> None:
    """All validated environment variables reject injection, traversal, and flags."""
    ws = _make_workspace(tmp_path)
    fake_bin, log_file = _install_fake_docker(tmp_path)
    env = _base_env(fake_bin)
    env[var_name] = bad_value

    proc = subprocess.run(
        [str(WITH_CI_BASE), "true"],
        cwd=ws,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert expected_msg in proc.stderr
    assert not log_file.exists()


def test_container_hardening_flags_and_no_ssh_keygen_overwrite(tmp_path: Path) -> None:
    """Docker run enforces --read-only, --cap-drop=ALL, --pids-limit, tmpfs, and PATH shim."""
    ws = _make_workspace(tmp_path)
    fake_bin, log_file = _install_fake_docker(tmp_path)

    proc = subprocess.run(
        [str(WITH_CI_BASE), "true"],
        cwd=ws,
        env=_base_env(
            fake_bin,
            CI_RUNNER_SANDBOX_MODE="trusted-push",
            GITHUB_EVENT_NAME="push",
            GITHUB_RUN_ID="42",
            GITHUB_RUN_ATTEMPT="2",
            KB_TEST_DB_PREFIX="kb_ci_unit",
            KB_TEST_SKIP_PG_CHECK="1",
            COVERAGE_FILE="/ci-cov/abc/42-2/.coverage.py-unit-fast",
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    logged = log_file.read_text(encoding="utf-8")
    for required in (
        "--read-only",
        "--cap-drop=ALL",
        "--cap-add=DAC_OVERRIDE",
        "--cap-add=CHOWN",
        "--cap-add=FOWNER",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=2048",
        "--tmpfs /tmp:rw,exec,nosuid,size=2g",
        "--tmpfs /run:rw,nosuid,size=64m",
        "--tmpfs /root:rw,nosuid,size=1g",
        "--tmpfs /var/tmp:rw,nosuid,size=128m",
        "--tmpfs /var/lib/kanban:rw,nosuid,size=512m",
        "-v /opt/ci-venv",
        "-v /opt/ci-cache/pnpm-store",
        "-e GITHUB_RUN_ID=42",
        "-e GITHUB_RUN_ATTEMPT=2",
        "-e KB_TEST_DB_PREFIX=kb_ci_unit",
        "-e KB_TEST_SKIP_PG_CHECK=1",
        "-e COVERAGE_FILE=/ci-cov/abc/42-2/.coverage.py-unit-fast",
        "kanban-ci-cov:/ci-cov",
        "kanban-ci-locks:/locks",
        'export PATH="${PATH}:${workdir}/scripts/ci/bin"',
    ):
        assert required in logged, f"Missing {required!r} in:\n{logged}"

    assert "/usr/bin/ssh-keygen" not in logged
    assert "chmod +x /usr/bin/ssh-keygen" not in logged


def test_concurrent_same_pr_run_builds_once_under_local_flock(tmp_path: Path) -> None:
    """Concurrent invocations of the same PR run share pr_scope and build once under flock."""
    ws = _make_workspace(tmp_path)
    fake_bin, _ = _install_fake_docker(tmp_path)

    def _run_one(_idx: int) -> int:
        proc = subprocess.run(
            [str(WITH_CI_BASE), "true"],
            cwd=ws,
            env=_base_env(
                fake_bin,
                GITHUB_EVENT_NAME="pull_request",
                CI_RUNNER_SANDBOX_MODE="ephemeral-pr",
                GITHUB_RUN_ID="777",
                GITHUB_RUN_ATTEMPT="1",
                GITHUB_SHA="cafebabe",
                PATH=f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode

    with ThreadPoolExecutor(max_workers=3) as pool:
        rcs = list(pool.map(_run_one, range(3)))

    assert rcs == [0, 0, 0]
    builds = (tmp_path / "docker-state" / "builds").read_text(encoding="utf-8").splitlines()
    assert len(builds) == 1
