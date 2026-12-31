"""Behavior tests for scripts/ci/run_and_log.sh (KB-P0-06 / KANBA-28 / KAN-973)."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "ci" / "run_and_log.sh"


def _run(
    tmp_path: Path,
    *args: str,
    job: str | None = None,
    log_dir: str | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "CI_LOG_DIR": log_dir or str(tmp_path / "logs")}
    if job is not None:
        env.pop("CI_LOG_DIR")
        env["CI_JOB_NAME"] = job
    return subprocess.run(
        [str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=tmp_path,
    )


def test_success_writes_log_and_zero_exit(tmp_path: Path) -> None:
    """Positive: a passing command exits 0 and records exit code 0."""
    result = _run(tmp_path, "ok", "--", "true")
    assert result.returncode == 0
    assert (tmp_path / "logs" / "ok.exit").read_text() == "0\n"
    assert (tmp_path / "logs" / "ok.log").exists()


def test_failure_propagates_exit_code(tmp_path: Path) -> None:
    """Positive: a failing command exits 1 and records exit code 1."""
    result = _run(tmp_path, "bad", "--", "false")
    assert result.returncode == 1
    assert (tmp_path / "logs" / "bad.exit").read_text() == "1\n"


def test_output_is_teed_to_stdout_and_log(tmp_path: Path) -> None:
    """Positive: combined stdout and stderr are captured and still echoed."""
    result = _run(tmp_path, "tee-check", "--", "bash", "-c", "echo out; echo err >&2; exit 3")
    assert result.returncode == 3
    log = (tmp_path / "logs" / "tee-check.log").read_text()
    assert "out" in log
    assert "err" in log
    assert "out" in result.stdout
    assert (tmp_path / "logs" / "tee-check.exit").read_text() == "3\n"


def test_path_traversal_log_name_rejected(tmp_path: Path) -> None:
    """Security: '../x' exits 64 and writes nothing outside the log dir."""
    result = _run(tmp_path, "../x", "--", "true")
    assert result.returncode == 64
    assert not (tmp_path / "x.log").exists()
    assert not (tmp_path / "x.exit").exists()
    assert not (tmp_path / "logs").exists()


def test_uppercase_and_slash_names_rejected(tmp_path: Path) -> None:
    """Boundary: only ^[a-z0-9-]+$ is accepted."""
    for bad in ("Bad", "a/b", "a b", "a_b", ""):
        assert _run(tmp_path, bad, "--", "true").returncode == 64


def test_missing_separator_is_usage_error(tmp_path: Path) -> None:
    """Negative: omitting '--' is a usage error (64)."""
    assert _run(tmp_path, "ok", "true", "x").returncode == 64
    assert _run(tmp_path, "ok").returncode == 64


def test_arguments_are_not_shell_expanded(tmp_path: Path) -> None:
    """Security: arguments are passed as an argv vector, never eval'd."""
    result = _run(tmp_path, "argv", "--", "printf", "%s", "$(touch pwned); `id`")
    assert result.returncode == 0
    assert not (tmp_path / "pwned").exists()
    assert "$(touch pwned)" in (tmp_path / "logs" / "argv.log").read_text()


def test_default_dir_uses_job_name(tmp_path: Path) -> None:
    """Positive: without CI_LOG_DIR logs land in ci-logs/<CI_JOB_NAME>/."""
    result = _run(tmp_path, "ok", "--", "true", job="my-job")
    assert result.returncode == 0
    assert (tmp_path / "ci-logs" / "my-job" / "ok.exit").read_text() == "0\n"


def test_creates_log_and_exit_with_mode_0600_without_changing_cmd_umask(tmp_path: Path) -> None:
    """Security: .log and .exit are mode 0600 while wrapped command keeps caller umask."""
    logs = tmp_path / "logs"
    logs.mkdir()
    pre_log = logs / "perm.log"
    pre_exit = logs / "perm.exit"
    pre_log.write_text("old\n", encoding="utf-8")
    pre_exit.write_text("9\n", encoding="utf-8")
    pre_log.chmod(0o644)
    pre_exit.chmod(0o644)

    expected_umask = os.umask(0o022)
    os.umask(expected_umask)
    try:
        old_umask = os.umask(0o022)
        result = _run(tmp_path, "perm", "--", "bash", "-c", "umask")
    finally:
        os.umask(old_umask)

    assert result.returncode == 0
    assert stat.S_IMODE(pre_log.stat().st_mode) == 0o600
    assert stat.S_IMODE(pre_exit.stat().st_mode) == 0o600
    assert result.stdout.strip() == "0022"


def test_rejects_traversal_and_symlinked_log_dir(tmp_path: Path) -> None:
    """Security: traversal, root, control chars, symlink dir/parent, or file CI_LOG_DIR fail 64."""
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    sym_dir = tmp_path / "symdir"
    sym_dir.symlink_to(real_dir)
    dangling_dir = tmp_path / "dangling"
    dangling_dir.symlink_to(tmp_path / "missing")
    not_a_dir = tmp_path / "regular-file"
    not_a_dir.write_text("x", encoding="utf-8")

    for bad_dir in (
        "../escape",
        "sub/../other",
        f"{tmp_path}/sub/../escape",
        "/",
        "bad\ndir",
        str(sym_dir),
        str(sym_dir / "nested"),
        str(dangling_dir),
        str(not_a_dir),
    ):
        res = _run(tmp_path, "ok", "--", "true", log_dir=bad_dir)
        assert res.returncode == 64, bad_dir
    assert not list(real_dir.iterdir())


def test_refuses_symlink_and_non_regular_log_and_exit_targets(tmp_path: Path) -> None:
    """Security: symlink or FIFO targets for .log/.exit fail 64 before running command."""
    logs = tmp_path / "logs"
    logs.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("untouched\n", encoding="utf-8")
    marker = tmp_path / "should-not-exist"

    (logs / "sym-log.log").symlink_to(victim)
    res_log = _run(tmp_path, "sym-log", "--", "touch", str(marker))
    assert res_log.returncode == 64
    assert victim.read_text(encoding="utf-8") == "untouched\n"
    assert not marker.exists()

    (logs / "sym-exit.exit").symlink_to(victim)
    res_exit = _run(tmp_path, "sym-exit", "--", "touch", str(marker))
    assert res_exit.returncode == 64
    assert victim.read_text(encoding="utf-8") == "untouched\n"
    assert not marker.exists()

    (logs / "dangling-log.log").symlink_to(tmp_path / "no-such-file")
    assert _run(tmp_path, "dangling-log", "--", "true").returncode == 64
    assert not (tmp_path / "no-such-file").exists()

    os.mkfifo(logs / "fifo-log.log")
    assert _run(tmp_path, "fifo-log", "--", "true").returncode == 64
