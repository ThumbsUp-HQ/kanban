# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and security tests for SonarQube Cloud configuration and scanner runner (KAN-834)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from scripts.ci import run_sonar_scan

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
DUMMY_TOKEN = "unit-test-sonar-credential-99999"
DUMMY_SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"


def _seed_minimal_repo(root: Path, *, with_reports: bool = True) -> None:
    """Create minimal source/test tree, sonar-project.properties, and optional coverage files."""
    for rel_dir in (
        "database",
        "database/tests",
        "kanban",
        "kanban/tests",
        "mcp",
        "mcp/tests",
        "agent",
        "agent/tests",
        "scripts",
        "scripts/tests",
        "tests",
        "kanban/web/src",
    ):
        (root / rel_dir).mkdir(parents=True, exist_ok=True)

    (root / "sonar-project.properties").write_text(
        (REPO_ROOT / "sonar-project.properties").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    if with_reports:
        (root / "coverage.xml").write_text("<coverage line-rate='0.97'/>\n", encoding="utf-8")
        lcov_path = root / "kanban" / "web" / "coverage" / "lcov.info"
        lcov_path.parent.mkdir(parents=True, exist_ok=True)
        lcov_path.write_text("TN:\nSF:src/App.tsx\nend_of_record\n", encoding="utf-8")


# --- 1. Positive Tests ---


def test_validate_config_parses_repo_properties_and_verifies_paths(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: --validate-config verifies repo sonar-project.properties and all source dirs."""
    rc = run_sonar_scan.main(["--repo-root", str(REPO_ROOT), "--validate-config"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "ThumbsUp-HQ_kanban" in out
    assert "coverage.xml" in out
    assert "kanban/web/coverage/lcov.info" in out

    props = run_sonar_scan.validate_sonar_config(REPO_ROOT)
    assert props["sonar.projectKey"] == "ThumbsUp-HQ_kanban"
    assert props["sonar.organization"] == "thumbsup-hq"
    assert props["sonar.projectName"] == "thumbs-up-kanban"
    assert props["sonar.sourceEncoding"] == "UTF-8"
    assert props["sonar.python.coverage.reportPaths"] == "coverage.xml"
    assert props["sonar.javascript.lcov.reportPaths"] == "kanban/web/coverage/lcov.info"
    for src_dir in props["sonar.sources"].split(","):
        assert (REPO_ROOT / src_dir.strip()).is_dir(), src_dir


@pytest.mark.parametrize(
    ("ref_name", "use_volumes_from"),
    [
        ("refs/heads/main", False),
        ("refs/tags/v1.4.0", True),
    ],
)
def test_sonar_scan_constructs_sha256_pinned_docker_argv_without_leaking_token(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    ref_name: str,
    *,
    use_volumes_from: bool,
) -> None:
    """Positive: push to main/v* builds @sha256: docker argv with -e SONAR_TOKEN."""
    _seed_minimal_repo(tmp_path)
    recorded: dict[str, object] = {}

    def _fake_runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        recorded["cmd"] = list(cmd)
        recorded["cwd"] = cwd
        recorded["env"] = dict(env)
        recorded["timeout"] = timeout
        return subprocess.CompletedProcess(
            list(cmd),
            returncode=0,
            stdout="INFO: Analysis report uploaded\n",
            stderr="",
        )

    rc = run_sonar_scan.main(
        ["--repo-root", str(tmp_path)],
        env={
            "SONAR_TOKEN": DUMMY_TOKEN,
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": ref_name,
            "GITHUB_SHA": DUMMY_SHA,
        },
        runner=_fake_runner,
        use_volumes_from=use_volumes_from,
    )
    assert rc == 0
    cmd = recorded["cmd"]
    assert isinstance(cmd, list)
    assert cmd[1:3] == ["run", "--rm"]
    assert "-e" in cmd
    e_idx = cmd.index("-e")
    assert cmd[e_idx + 1] == "SONAR_TOKEN"
    assert all(DUMMY_TOKEN not in part for part in cmd)
    assert any(part.startswith("sonarsource/sonar-scanner-cli@sha256:") for part in cmd)
    assert f"-Dsonar.scm.revision={DUMMY_SHA}" in cmd
    assert "-Dsonar.python.coverage.reportPaths=coverage.xml" in cmd
    assert "-Dsonar.javascript.lcov.reportPaths=kanban/web/coverage/lcov.info" in cmd
    if use_volumes_from:
        assert "--volumes-from" in cmd
    else:
        assert "-v" in cmd
        assert f"{tmp_path.resolve()}:/usr/src" in cmd
    assert recorded["timeout"] == 600
    assert recorded["cwd"] == tmp_path.resolve()
    env_dict = recorded["env"]
    assert isinstance(env_dict, dict)
    assert env_dict["SONAR_TOKEN"] == DUMMY_TOKEN
    out = capsys.readouterr().out
    assert "Analysis report uploaded" in out


# --- 2. Negative & Security Tests ---


def test_sonar_scan_redacts_token_from_failure_output_and_rejects_cli_token_flag(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Security: scanner failure redacts SONAR_TOKEN; --token on argv raises SystemExit(2)."""
    with pytest.raises(SystemExit) as exc_info:
        run_sonar_scan.main(["--token", DUMMY_TOKEN])
    assert exc_info.value.code == 2
    capsys.readouterr()

    _seed_minimal_repo(tmp_path)

    def _failing_runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, timeout)
        return subprocess.CompletedProcess(
            list(cmd),
            returncode=1,
            stdout=f"Auth header Authorization: Bearer {DUMMY_TOKEN} failed",
            stderr=f"ERROR: Not authorized with token {DUMMY_TOKEN}",
        )

    rc = run_sonar_scan.main(
        ["--repo-root", str(tmp_path)],
        env={
            "SONAR_TOKEN": DUMMY_TOKEN,
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": "refs/heads/main",
        },
        runner=_failing_runner,
        use_volumes_from=False,
    )
    assert rc == 1
    captured = capsys.readouterr()
    assert DUMMY_TOKEN not in captured.out
    assert DUMMY_TOKEN not in captured.err
    assert "[REDACTED]" in captured.out
    assert "[REDACTED]" in captured.err


def test_sonar_scan_rejects_malformed_token_unpinned_image_and_path_traversal(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Security: control chars in SONAR_TOKEN, unpinned image, and path traversal fail closed."""
    _seed_minimal_repo(tmp_path)

    rc_bad_tok = run_sonar_scan.main(
        ["--repo-root", str(tmp_path)],
        env={
            "SONAR_TOKEN": "bad\ntoken",
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": "refs/heads/main",
        },
    )
    assert rc_bad_tok == 2
    assert "malformed SONAR_TOKEN" in capsys.readouterr().err

    with pytest.raises(run_sonar_scan.SonarConfigError, match="SHA256-pinned"):
        run_sonar_scan.build_docker_command(
            tmp_path,
            run_sonar_scan.SonarDockerOptions(
                scanner_image="sonarsource/sonar-scanner-cli:latest",
                use_volumes_from=False,
            ),
        )

    rc_traversal = run_sonar_scan.main(
        ["--repo-root", str(tmp_path), "--coverage-xml", "../escape.xml"],
        env={
            "SONAR_TOKEN": DUMMY_TOKEN,
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": "refs/heads/main",
        },
    )
    assert rc_traversal == 2
    assert "Invalid --coverage-xml" in capsys.readouterr().err


# --- 3. Boundary, Fallback & Timeout Tests ---


@pytest.mark.parametrize("token_value", ["", "   "])
def test_missing_or_empty_sonar_token_prints_notice_and_exits_zero(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    token_value: str,
) -> None:
    """Fallback: missing or empty SONAR_TOKEN logs notice and exits 0 without calling docker."""
    _seed_minimal_repo(tmp_path)

    def _boom_runner(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        msg = "docker runner must not be called when SONAR_TOKEN is absent"
        raise AssertionError(msg)

    rc = run_sonar_scan.main(
        ["--repo-root", str(tmp_path)],
        env={
            "SONAR_TOKEN": token_value,
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": "refs/heads/main",
        },
        runner=_boom_runner,
    )
    assert rc == 0
    assert run_sonar_scan.SKIP_MISSING_TOKEN_NOTICE in capsys.readouterr().out

    rc_unset = run_sonar_scan.main(
        ["--repo-root", str(tmp_path)],
        env={"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"},
        runner=_boom_runner,
    )
    assert rc_unset == 0
    assert run_sonar_scan.SKIP_MISSING_TOKEN_NOTICE in capsys.readouterr().out


def test_non_release_event_or_branch_skips_upload_cleanly(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Boundary: pull_request or feature branch push skips Sonar upload with exit 0."""
    _seed_minimal_repo(tmp_path)

    def _boom_runner(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        msg = "docker runner must not run on pull_request or non-main branch"
        raise AssertionError(msg)

    for event_name, ref_name in (
        ("pull_request", "refs/pull/42/merge"),
        ("push", "refs/heads/feat/kan-834"),
    ):
        rc = run_sonar_scan.main(
            ["--repo-root", str(tmp_path)],
            env={
                "SONAR_TOKEN": DUMMY_TOKEN,
                "GITHUB_EVENT_NAME": event_name,
                "GITHUB_REF": ref_name,
            },
            runner=_boom_runner,
        )
        assert rc == 0
        assert "skipping SonarQube Cloud upload" in capsys.readouterr().out


def test_invalid_sonar_properties_validation_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Boundary: missing, malformed, or invalid sonar-project.properties fails closed."""
    assert run_sonar_scan.main(["--repo-root", str(tmp_path), "--validate-config"]) == 2
    assert "not found" in capsys.readouterr().err

    bad_cfg = tmp_path / "bad.properties"
    bad_cfg.write_text("not-a-kv-line\n", encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="Malformed property"):
        run_sonar_scan.parse_sonar_properties(bad_cfg)

    bad_cfg.write_text("=value\n", encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="Empty property key"):
        run_sonar_scan.parse_sonar_properties(bad_cfg)

    bad_cfg.write_text("sonar.projectKey=ThumbsUp-HQ_kanban\n", encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="Missing required"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=bad_cfg)

    _seed_minimal_repo(tmp_path, with_reports=False)
    props_text = (tmp_path / "sonar-project.properties").read_text(encoding="utf-8")

    wrong_py = tmp_path / "wrong-py.properties"
    wrong_py.write_text(props_text.replace("coverage.xml", "other.xml"), encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match=r"sonar\.python\.coverage"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=wrong_py)

    wrong_js = tmp_path / "wrong-js.properties"
    wrong_js.write_text(
        props_text.replace("kanban/web/coverage/lcov.info", "other/lcov.info"),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match=r"sonar\.javascript\.lcov"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=wrong_js)

    src_key = "sonar.sources=database,kanban,mcp,agent,scripts,kanban/web/src"
    escape_cfg = tmp_path / "escape.properties"
    escape_cfg.write_text(
        props_text.replace(src_key, "sonar.sources=../outside"),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="escapes repository root"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=escape_cfg)

    empty_dir_cfg = tmp_path / "empty-dir.properties"
    empty_dir_cfg.write_text(props_text.replace(src_key, "sonar.sources=,"), encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="at least one directory"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=empty_dir_cfg)

    missing_dir_cfg = tmp_path / "missing-dir.properties"
    missing_dir_cfg.write_text(
        props_text.replace(src_key, "sonar.sources=does_not_exist"),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="does not exist"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=missing_dir_cfg)


def test_timeout_oserror_missing_reports_and_default_runner(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary: cover timeout scrubbing, OSError, missing coverage files, and default runner."""
    _seed_minimal_repo(tmp_path, with_reports=False)

    assert (
        run_sonar_scan.main(
            ["--repo-root", str(tmp_path), "--timeout", "999"],
            env={
                "SONAR_TOKEN": DUMMY_TOKEN,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
            },
        )
        == 2
    )
    assert "--timeout must be between" in capsys.readouterr().err

    assert (
        run_sonar_scan.main(
            ["--repo-root", str(tmp_path)],
            env={
                "SONAR_TOKEN": DUMMY_TOKEN,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
            },
        )
        == 2
    )
    assert "missing or empty Python coverage XML" in capsys.readouterr().err

    (tmp_path / "coverage.xml").write_text("<coverage/>\n", encoding="utf-8")
    assert (
        run_sonar_scan.main(
            ["--repo-root", str(tmp_path)],
            env={
                "SONAR_TOKEN": DUMMY_TOKEN,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
            },
        )
        == 2
    )
    assert "missing or empty frontend LCOV report" in capsys.readouterr().err

    lcov_path = tmp_path / "kanban" / "web" / "coverage" / "lcov.info"
    lcov_path.parent.mkdir(parents=True, exist_ok=True)
    lcov_path.write_text("TN:\n", encoding="utf-8")

    def _timeout_runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env)
        raise subprocess.TimeoutExpired(
            cmd=list(cmd),
            timeout=timeout,
            output=f"partial {DUMMY_TOKEN}".encode(),
            stderr=None,
        )

    assert (
        run_sonar_scan.main(
            ["--repo-root", str(tmp_path), "--timeout", "10"],
            env={
                "SONAR_TOKEN": DUMMY_TOKEN,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
            },
            runner=_timeout_runner,
            use_volumes_from=False,
        )
        == 1
    )
    timeout_cap = capsys.readouterr()
    assert DUMMY_TOKEN not in timeout_cap.out
    assert DUMMY_TOKEN not in timeout_cap.err
    assert "[REDACTED]" in timeout_cap.out
    assert "timed out after 10s" in timeout_cap.err

    def _oserror_runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cmd, cwd, env, timeout)
        msg = f"docker missing with {DUMMY_TOKEN}"
        raise FileNotFoundError(msg)

    assert (
        run_sonar_scan.main(
            ["--repo-root", str(tmp_path)],
            env={
                "SONAR_TOKEN": DUMMY_TOKEN,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
            },
            runner=_oserror_runner,
            use_volumes_from=False,
        )
        == 1
    )
    oserr_cap = capsys.readouterr()
    assert DUMMY_TOKEN not in oserr_cap.err
    assert "[REDACTED]" in oserr_cap.err

    def _fake_subprocess_run(
        cmd: list[str],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, "ok-no-newline", "")

    monkeypatch.setattr(subprocess, "run", _fake_subprocess_run)
    assert (
        run_sonar_scan.main(
            ["--repo-root", str(tmp_path)],
            env={
                "SONAR_TOKEN": DUMMY_TOKEN,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
            },
        )
        == 0
    )
    assert capsys.readouterr().out == "ok-no-newline\n"
