# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and security tests for SonarQube Cloud configuration and scanner runner (KAN-834)."""

from __future__ import annotations

import re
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
    props_text = (REPO_ROOT / "sonar-project.properties").read_text(encoding="utf-8")
    (root / "sonar-project.properties").write_text(props_text, encoding="utf-8")
    props = run_sonar_scan.parse_sonar_properties(root / "sonar-project.properties")

    for prop_key in ("sonar.sources", "sonar.tests"):
        for rel_dir in props.get(prop_key, "").split(","):
            cleaned = rel_dir.strip()
            if cleaned:
                (root / cleaned).mkdir(parents=True, exist_ok=True)

    for rule_id in props.get("sonar.issue.ignore.multicriteria", "").split(","):
        cleaned_id = rule_id.strip()
        if not cleaned_id:
            continue
        res_key = props.get(
            f"sonar.issue.ignore.multicriteria.{cleaned_id}.resourceKey", ""
        ).strip()
        if res_key and not any(ch in res_key for ch in ("*", "?", "{", "}")):
            target = root / res_key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# stub\n", encoding="utf-8")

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
    assert props["sonar.organization"] == "adamoutler"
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
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges:true" in cmd
    assert "--pids-limit=512" in cmd
    assert "--read-only" in cmd
    assert "/tmp:rw,noexec,nosuid,nodev" in cmd
    assert "-e" in cmd
    e_idx = cmd.index("-e")
    assert cmd[e_idx + 1] == "SONAR_TOKEN"
    assert all(DUMMY_TOKEN not in part for part in cmd)
    assert any(part.startswith("sonarsource/sonar-scanner-cli@sha256:") for part in cmd)
    assert "-Dsonar.working.directory=/tmp/scannerwork" in cmd
    assert "-Dsonar.userHome=/tmp/.sonar" in cmd
    assert f"-Dsonar.scm.revision={DUMMY_SHA}" in cmd
    assert "-Dsonar.python.coverage.reportPaths=coverage.xml" in cmd
    assert "-Dsonar.javascript.lcov.reportPaths=kanban/web/coverage/lcov.info" in cmd
    if use_volumes_from:
        assert "--volumes-from" in cmd
        vf_idx = cmd.index("--volumes-from")
        assert cmd[vf_idx + 1].endswith(":ro")
    else:
        assert "-v" in cmd
        assert f"{tmp_path.resolve()}:/usr/src:ro" in cmd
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

    escape_cfg = tmp_path / "escape.properties"
    escape_cfg.write_text(
        re.sub(
            r"^sonar\.sources=.*$",
            "sonar.sources=../outside",
            props_text,
            count=1,
            flags=re.MULTILINE,
        ),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="escapes repository root"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=escape_cfg)

    empty_dir_cfg = tmp_path / "empty-dir.properties"
    empty_dir_cfg.write_text(
        re.sub(r"^sonar\.sources=.*$", "sonar.sources=,", props_text, count=1, flags=re.MULTILINE),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="at least one directory"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=empty_dir_cfg)

    missing_dir_cfg = tmp_path / "missing-dir.properties"
    missing_dir_cfg.write_text(
        re.sub(
            r"^sonar\.sources=.*$",
            "sonar.sources=does_not_exist",
            props_text,
            count=1,
            flags=re.MULTILINE,
        ),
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


def test_sonar_scope_exclusions_multicriteria_and_coverage_normalization(tmp_path: Path) -> None:
    """Verify scope hygiene, multicriteria guardrails, and portable coverage normalization."""
    props = run_sonar_scan.validate_sonar_config(REPO_ROOT)
    exclusions = {p.strip() for p in props["sonar.exclusions"].split(",") if p.strip()}
    assert "scripts/run_*.py" in exclusions
    assert "scripts/capture_*.mjs" in exclusions
    assert "database/migrations/sql/**" in exclusions
    assert "database/testing/**" in exclusions
    assert "kanban/web/e2e/**" in exclusions
    assert "kanban/reports/**" not in exclusions
    assert "database/testing" in props["sonar.tests"]
    assert "kanban/web/e2e" in props["sonar.tests"]

    _seed_minimal_repo(tmp_path, with_reports=False)
    props_text = (tmp_path / "sonar-project.properties").read_text(encoding="utf-8")

    # Reject kanban/reports exclusion
    bad_reports_cfg = tmp_path / "bad-reports.properties"
    bad_reports_cfg.write_text(
        props_text.replace("docs/tickets/**", "kanban/reports/**"),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="kanban/reports"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=bad_reports_cfg)

    # Reject wildcard multicriteria resourceKey
    bad_wild_cfg = tmp_path / "bad-wild.properties"
    bad_wild_cfg.write_text(
        props_text.replace("kanban/auth/mfa/totp.py", "kanban/auth/**/*.py"),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="Wildcard resourceKey"):
        run_sonar_scan.validate_sonar_config(tmp_path, config_path=bad_wild_cfg)

    # Cobertura XML normalization + XXE rejection
    cov_xml = tmp_path / "coverage.xml"
    root_posix = tmp_path.resolve().as_posix()
    cov_xml.write_text(
        f"<coverage><sources><source>{root_posix}</source></sources>"
        f'<packages><package><classes><class filename="{root_posix}/kanban/app.py"/>'
        "</classes></package></packages></coverage>\n",
        encoding="utf-8",
    )
    lcov_file = tmp_path / "kanban" / "web" / "coverage" / "lcov.info"
    lcov_file.parent.mkdir(parents=True, exist_ok=True)
    lcov_file.write_text(
        f"TN:\nSF:src/App.tsx\nSF:{root_posix}/kanban/web/src/main.tsx\nend_of_record\n",
        encoding="utf-8",
    )

    assert run_sonar_scan.main(["--repo-root", str(tmp_path), "--normalize-coverage-xml"]) == 0
    cov_after = cov_xml.read_text(encoding="utf-8")
    assert "<source>.</source>" in cov_after
    assert root_posix not in cov_after
    assert 'filename="kanban/app.py"' in cov_after

    lcov_after = lcov_file.read_text(encoding="utf-8")
    assert "SF:kanban/web/src/App.tsx\n" in lcov_after
    assert "SF:kanban/web/src/main.tsx\n" in lcov_after
    assert root_posix not in lcov_after

    # XXE DOCTYPE rejection
    cov_xml.write_text(
        "<!DOCTYPE foo><coverage><source>/abs</source></coverage>\n",
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="DTD/ENTITY"):
        run_sonar_scan.normalize_coverage_xml(cov_xml, tmp_path)


def test_sonar_scan_multicriteria_error_paths(tmp_path: Path) -> None:
    """Verify parse root containment and multicriteria validation error rejections."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _seed_minimal_repo(repo, with_reports=True)
    props_text = (repo / "sonar-project.properties").read_text(encoding="utf-8")

    with pytest.raises(run_sonar_scan.SonarConfigError, match="escapes allowed roots"):
        run_sonar_scan.parse_sonar_properties(Path("/etc/passwd"))

    no_mc = repo / "no-mc.properties"
    lines = [
        ln
        for ln in props_text.splitlines()
        if not ln.startswith("sonar.issue.ignore.multicriteria")
    ]
    no_mc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert run_sonar_scan.validate_sonar_config(repo, config_path=no_mc)["sonar.projectKey"]

    inc_cfg = repo / "inc-mc.properties"
    inc_cfg.write_text(
        props_text + "\nsonar.issue.ignore.multicriteria=onlyone\n",
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="Incomplete multicriteria"):
        run_sonar_scan.validate_sonar_config(repo, config_path=inc_cfg)

    trav_cfg = repo / "trav-mc.properties"
    trav_cfg.write_text(
        props_text.replace("kanban/auth/mfa/totp.py", "../outside.py"),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="escapes repo root"):
        run_sonar_scan.validate_sonar_config(repo, config_path=trav_cfg)

    miss_cfg = repo / "miss-mc.properties"
    miss_cfg.write_text(
        props_text.replace("kanban/auth/mfa/totp.py", "kanban/does_not_exist_123.py"),
        encoding="utf-8",
    )
    with pytest.raises(run_sonar_scan.SonarConfigError, match="missing on disk"):
        run_sonar_scan.validate_sonar_config(repo, config_path=miss_cfg)


def test_sonar_scan_normalization_error_paths(tmp_path: Path) -> None:
    """Verify coverage XML and LCOV boundary, traversal, and CLI error handling."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _seed_minimal_repo(repo, with_reports=True)

    outside_cov = tmp_path / "escape_cov.xml"
    outside_cov.write_text("<coverage/>\n", encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="escapes repository root"):
        run_sonar_scan.normalize_coverage_xml(outside_cov, repo)

    rel_cov = repo / "coverage.xml"
    rel_cov.write_text('<coverage><class filename="./kanban/a.py"/></coverage>\n', encoding="utf-8")
    run_sonar_scan.normalize_coverage_xml(rel_cov, repo)
    assert 'filename="kanban/a.py"' in rel_cov.read_text(encoding="utf-8")

    bad_cov = repo / "bad_cov.xml"
    bad_cov.write_text('<coverage><class filename="../secret.py"/></coverage>\n', encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="Invalid traversal filename"):
        run_sonar_scan.normalize_coverage_xml(bad_cov, repo)

    outside_lcov = tmp_path / "escape.info"
    outside_lcov.write_text("SF:src/a.ts\n", encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="escapes repository root"):
        run_sonar_scan.normalize_lcov_report(outside_lcov, repo)

    clean_lcov = repo / "clean.info"
    clean_lcov.write_text("TN:\nSF:kanban/web/src/a.ts\nend_of_record\n", encoding="utf-8")
    run_sonar_scan.normalize_lcov_report(clean_lcov, repo)
    assert "SF:kanban/web/src/a.ts\n" in clean_lcov.read_text(encoding="utf-8")

    bad_lcov = repo / "bad.info"
    bad_lcov.write_text("SF:../../secret.ts\nend_of_record\n", encoding="utf-8")
    with pytest.raises(run_sonar_scan.SonarConfigError, match="Invalid traversal path"):
        run_sonar_scan.normalize_lcov_report(bad_lcov, repo)

    assert (
        run_sonar_scan.main(
            [
                "--repo-root",
                str(repo),
                "--normalize-coverage-xml",
                "--coverage-xml",
                "../escape_cov.xml",
            ]
        )
        == 2
    )
    assert run_sonar_scan.main(["--repo-root", str(repo), "--normalize-coverage-xml"]) == 0
    assert run_sonar_scan._coerce_output_text(b"bytes-out") == "bytes-out"  # noqa: SLF001
