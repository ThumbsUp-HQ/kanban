"""Verification suite enforcing zero GitHub Actions workflows and .github hygiene (KAN-627).

Verifies:
1. Zero `.yml` or `.yaml` workflow files exist under `.github/workflows/` so the public
   `github.com/ThumbsUp-HQ/kanban` mirror never executes GitHub Actions.
2. `.github/actionlint.yaml` remains valid YAML declaring the `inferrence1` Forgejo runner label.
3. Dash log upload scripts fail open and cleanly exit 0 when tokens or endpoints are missing.
4. Zero leakage of RFC 1918 private network addresses in `.github/` configuration files.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
GITHUB_DIR = REPO_ROOT / ".github"
WORKFLOWS_DIR = GITHUB_DIR / "workflows"
ACTIONLINT_CONFIG = GITHUB_DIR / "actionlint.yaml"
UPLOAD_DASH_SCRIPT = REPO_ROOT / "scripts" / "ci" / "upload_dash_log.sh"

RFC_1918_PATTERN = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3})\b"
)
DASH_NOTICE = "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"


def assert_zero_github_workflows(workflows_dir: Path) -> None:
    """Fail closed if any workflow file exists under .github/workflows/."""
    if not workflows_dir.exists():
        return
    found = sorted(p.name for p in workflows_dir.iterdir() if p.is_file())
    assert not found, (
        "GitHub Actions workflows are prohibited on the public GitHub mirror "
        f"(CI runs exclusively in .forgejo/workflows/); found in {workflows_dir}: {found}"
    )


def test_zero_github_actions_workflows_present() -> None:
    """Verifies .github/workflows/ contains zero workflow files in the repository."""
    assert_zero_github_workflows(WORKFLOWS_DIR)


def test_negative_github_workflow_detected_by_guard(tmp_path: Path) -> None:
    """Negative: adding any .yml/.yaml file under .github/workflows/ fails closed."""
    absent_dir = tmp_path / "absent-workflows"
    assert_zero_github_workflows(absent_dir)

    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    assert_zero_github_workflows(wf_dir)

    (wf_dir / "ci.yml").write_text("name: forbidden\non: push\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="GitHub Actions workflows are prohibited"):
        assert_zero_github_workflows(wf_dir)


def test_actionlint_config_declares_forgejo_runner() -> None:
    """Verifies .github/actionlint.yaml parses cleanly and declares inferrence1."""
    assert ACTIONLINT_CONFIG.is_file(), f"Missing {ACTIONLINT_CONFIG}"
    loaded = cast("dict[str, Any]", yaml.safe_load(ACTIONLINT_CONFIG.read_text(encoding="utf-8")))
    assert isinstance(loaded, dict)
    labels = loaded.get("self-hosted-runner", {}).get("labels", [])
    assert "inferrence1" in labels


@pytest.mark.parametrize(
    ("env_overrides", "expected_notice"),
    [
        ({"DASH_TOKEN": ""}, DASH_NOTICE),
        ({"DASH_ENDPOINT": ""}, DASH_NOTICE),
        (
            {"DASH_TOKEN": "", "DASH_ENDPOINT": ""},
            DASH_NOTICE,
        ),
    ],
)
def test_dash_upload_graceful_fallback(
    env_overrides: dict[str, str],
    expected_notice: str,
    tmp_path: Path,
) -> None:
    """Executes upload_dash_log.sh with empty or missing token/endpoint and asserts exit code 0."""
    assert UPLOAD_DASH_SCRIPT.is_file(), f"Script not found at {UPLOAD_DASH_SCRIPT}"

    env = dict(os.environ)
    env.update(env_overrides)
    env["CI_LOG_DIR"] = str(tmp_path)

    result = subprocess.run(
        ["bash", str(UPLOAD_DASH_SCRIPT), "lint-and-syntax"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, (
        f"upload_dash_log.sh must exit 0 on missing/empty tokens, got {result.returncode}.\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )
    assert expected_notice in result.stdout, (
        f"Expected notice '{expected_notice}' in stdout, got:\n{result.stdout}"
    )


def test_zero_private_network_leaks() -> None:
    """Scans all files under .github/ and asserts zero occurrences of RFC 1918 private IPs."""
    assert GITHUB_DIR.is_dir(), f".github directory not found at {GITHUB_DIR}"

    scanned_files = [p for p in GITHUB_DIR.rglob("*") if p.is_file()]
    assert scanned_files, f"No files found under {GITHUB_DIR} to scan"

    leaks: list[str] = []
    for file_path in scanned_files:
        content = file_path.read_text(encoding="utf-8")
        matches = RFC_1918_PATTERN.findall(content)
        if matches:
            leaks.append(f"{file_path.relative_to(REPO_ROOT)}: {matches}")

    msg = "RFC 1918 private network addresses detected in .github/:\n" + "\n".join(leaks)
    assert not leaks, msg
