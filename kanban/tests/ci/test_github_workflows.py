"""Verification suite enforcing GitHub CI-isolation, security policy, and .github hygiene.

Verifies:
1. `.github/workflows` and `.github/actions` do not exist (neither as directories nor symlinks)
   so the public `github.com/ThumbsUp-HQ/kanban` mirror never executes custom GitHub Actions CI/CD.
2. Default-deny allowlist on `.github/` files so unauthorized workflows or actions cannot sneak in.
3. `.github/actionlint.yaml` remains valid YAML declaring the `inferrence1` Forgejo runner label.
4. `.github/dependabot.yml` covers all project ecosystems (`uv`, `npm`, `docker`, `docker-compose`),
   resolves only existing directories, forbids `github-actions` and external code execution,
   and keeps `open-pull-requests-limit: 0` (security alerts & security updates only on GitHub).
5. `.github/CODEOWNERS` and `SECURITY.md` back up our Private Vulnerability Reporting and
   CI-boundary policies.
6. Dash log upload scripts fail open and cleanly exit 0 when tokens or endpoints are missing.
7. Zero leakage of RFC 1918 private network addresses in `.github/` configuration files.
"""

from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
GITHUB_DIR = REPO_ROOT / ".github"
WORKFLOWS_DIR = GITHUB_DIR / "workflows"
ACTIONS_DIR = GITHUB_DIR / "actions"
ACTIONLINT_CONFIG = GITHUB_DIR / "actionlint.yaml"
DEPENDABOT_CONFIG = GITHUB_DIR / "dependabot.yml"
CODEOWNERS_FILE = GITHUB_DIR / "CODEOWNERS"
SECURITY_POLICY = REPO_ROOT / "SECURITY.md"
UPLOAD_DASH_SCRIPT = REPO_ROOT / "scripts" / "ci" / "upload_dash_log.sh"
VERIFY_POLICY_SCRIPT = REPO_ROOT / "scripts" / "ci" / "verify_github_security_policy.sh"

ALLOWED_GITHUB_FILES: frozenset[str] = frozenset(
    {
        "CODEOWNERS",
        "actionlint.yaml",
        "dependabot.yml",
    }
)
REQUIRED_DEPENDABOT_ECOSYSTEMS: frozenset[str] = frozenset(
    {
        "uv",
        "npm",
        "docker",
        "docker-compose",
    }
)

RFC_1918_PATTERN = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3})\b"
)
DASH_NOTICE = "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"


def assert_zero_github_workflows(workflows_dir: Path) -> None:
    """Fail closed if `.github/workflows` exists (including as a symlink) or contains files."""
    assert not workflows_dir.is_symlink(), (
        f"GitHub Actions workflows symlink is prohibited on the public mirror: {workflows_dir}"
    )
    if not workflows_dir.exists():
        return
    found = sorted(
        str(p.relative_to(workflows_dir))
        for p in workflows_dir.rglob("*")
        if p.is_file() or p.is_symlink()
    )
    assert not found, (
        "GitHub Actions workflows are prohibited on the public GitHub mirror "
        f"(CI runs exclusively in .forgejo/workflows/); found in {workflows_dir}: {found}"
    )


def test_zero_github_actions_workflows_present() -> None:
    """Verifies `.github/workflows` and `.github/actions` do not exist in the repository."""
    assert not WORKFLOWS_DIR.is_symlink()
    assert not WORKFLOWS_DIR.exists(), (
        f"Prohibited path exists: {WORKFLOWS_DIR} (CI runs exclusively in .forgejo/workflows/)"
    )
    assert not ACTIONS_DIR.is_symlink()
    assert not ACTIONS_DIR.exists(), (
        f"Prohibited path exists: {ACTIONS_DIR} (custom GitHub Actions are prohibited)"
    )
    assert_zero_github_workflows(WORKFLOWS_DIR)


def test_negative_github_workflow_detected_by_guard(tmp_path: Path) -> None:
    """Negative: adding any workflow file or symlink under .github/workflows/ fails closed."""
    absent_dir = tmp_path / "absent-workflows"
    assert_zero_github_workflows(absent_dir)

    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    assert_zero_github_workflows(wf_dir)

    (wf_dir / "ci.yml").write_text("name: forbidden\non: push\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="GitHub Actions workflows are prohibited"):
        assert_zero_github_workflows(wf_dir)

    symlink_dir = tmp_path / ".github" / "workflows-link"
    symlink_dir.symlink_to(wf_dir)
    with pytest.raises(AssertionError, match="symlink is prohibited"):
        assert_zero_github_workflows(symlink_dir)


def test_github_directory_default_deny_allowlist() -> None:
    """Enforces a strict default-deny allowlist on every path under `.github/`."""
    assert GITHUB_DIR.is_dir(), f".github directory not found at {GITHUB_DIR}"
    actual_relpaths = sorted(
        str(p.relative_to(GITHUB_DIR))
        for p in GITHUB_DIR.rglob("*")
        if p.is_file() or p.is_symlink()
    )
    unexpected = sorted(set(actual_relpaths) - ALLOWED_GITHUB_FILES)
    allowed_sorted = sorted(ALLOWED_GITHUB_FILES)
    assert not unexpected, (
        f"Unexpected files under .github/ outside allowlist {allowed_sorted}: {unexpected}"
    )


def test_actionlint_config_declares_forgejo_runner() -> None:
    """Verifies .github/actionlint.yaml parses cleanly and declares inferrence1."""
    assert ACTIONLINT_CONFIG.is_file(), f"Missing {ACTIONLINT_CONFIG}"
    loaded = cast("dict[str, Any]", yaml.safe_load(ACTIONLINT_CONFIG.read_text(encoding="utf-8")))
    assert isinstance(loaded, dict)
    labels = loaded.get("self-hosted-runner", {}).get("labels", [])
    assert "inferrence1" in labels


def test_dependabot_config_security_invariants() -> None:
    """Verifies .github/dependabot.yml covers all ecosystems safely for security-only updates."""
    assert DEPENDABOT_CONFIG.is_file(), f"Missing {DEPENDABOT_CONFIG}"
    loaded = cast("dict[str, Any]", yaml.safe_load(DEPENDABOT_CONFIG.read_text(encoding="utf-8")))
    assert isinstance(loaded, dict)
    assert loaded.get("version") == 2

    updates = loaded.get("updates")
    assert isinstance(updates, list), "dependabot.yml updates must be a list"
    assert updates, "dependabot.yml must define at least one update entry"

    ecosystems: set[str] = set()
    for entry in updates:
        assert isinstance(entry, dict)
        eco = entry.get("package-ecosystem")
        assert isinstance(eco, str)
        assert eco
        assert eco != "github-actions", (
            "github-actions ecosystem must not be configured (no GitHub workflows)"
        )
        ecosystems.add(eco)

        # Prevent arbitrary external code execution during dependency updates.
        ext_exec = entry.get("insecure-external-code-execution")
        assert ext_exec in (None, "deny"), (
            f"dependabot entry for {eco} forbids insecure-external-code-execution: {ext_exec}"
        )

        # Keep GitHub focused on security alerts & security updates (no routine version-bump
        # PR spam without GitHub CI).
        assert entry.get("open-pull-requests-limit") == 0, (
            f"dependabot entry for {eco} must set open-pull-requests-limit: 0 to avoid unverified "
            "routine version-bump PRs on GitHub while keeping security alerts & updates active"
        )

        # Verify every declared directory resolves to a real directory in the repo.
        raw_dirs: list[str] = []
        if "directory" in entry:
            raw_dirs.append(str(entry["directory"]))
        if "directories" in entry:
            raw_dirs.extend(str(d) for d in entry["directories"])
        assert raw_dirs, f"dependabot entry for {eco} must declare directory or directories"
        for rel_dir in raw_dirs:
            resolved = (REPO_ROOT / rel_dir.lstrip("/")).resolve()
            assert resolved.is_dir(), (
                f"dependabot directory '{rel_dir}' for {eco} does not exist: {resolved}"
            )

    missing = REQUIRED_DEPENDABOT_ECOSYSTEMS - ecosystems
    assert not missing, f"dependabot.yml missing required ecosystems: {sorted(missing)}"


def test_codeowners_and_security_policy_alignment() -> None:
    """Verifies CODEOWNERS and SECURITY.md document and protect our GitHub security boundary."""
    assert CODEOWNERS_FILE.is_file(), f"Missing {CODEOWNERS_FILE}"
    codeowners_text = CODEOWNERS_FILE.read_text(encoding="utf-8")
    for protected_path in ("/.github/", "/.forgejo/", "/SECURITY.md"):
        assert protected_path in codeowners_text, f"CODEOWNERS must protect {protected_path}"

    assert SECURITY_POLICY.is_file(), f"Missing {SECURITY_POLICY}"
    security_text = SECURITY_POLICY.read_text(encoding="utf-8")
    assert "github.com/ThumbsUp-HQ/kanban/security/advisories/new" in security_text
    assert ".forgejo/workflows/" in security_text
    assert VERIFY_POLICY_SCRIPT.is_file(), f"Missing {VERIFY_POLICY_SCRIPT}"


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
    assert result.stdout.strip() == expected_notice, (
        f"Expected exact notice '{expected_notice}' in stdout, got:\n{result.stdout!r}"
    )


def test_dash_upload_sigterm_cleans_up_tmpdir(tmp_path: Path) -> None:
    """Behavioral: SIGTERM during an in-flight curl removes all temp files from TMPDIR."""
    assert UPLOAD_DASH_SCRIPT.is_file(), f"Script not found at {UPLOAD_DASH_SCRIPT}"

    iso_tmp = tmp_path / "tmpdir"
    iso_tmp.mkdir(mode=0o700)
    marker_dir = tmp_path / "marker"
    marker_dir.mkdir(mode=0o700)
    ready_file = marker_dir / "curl-ready"
    log_dir = tmp_path / "logs"
    log_dir.mkdir(mode=0o700)
    (log_dir / "step.log").write_text("sample log line\n", encoding="utf-8")
    (log_dir / "step.exit").write_text("0\n", encoding="utf-8")
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir(mode=0o700)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(mode=0o700)

    stub_curl = bin_dir / "curl"
    stub_curl.write_text(
        "#!/usr/bin/env bash\n"
        "trap 'exit 143' TERM\n"
        f": > {str(ready_file)!r}\n"
        "while true; do sleep 0.2; done\n",
        encoding="utf-8",
    )
    stub_curl.chmod(stub_curl.stat().st_mode | stat.S_IXUSR)

    runtime_token = "tok-" + "sigterm-test-value"
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin:/usr/local/bin",
        "TMPDIR": str(iso_tmp),
        "CI_LOG_DIR": str(log_dir),
        "CI_LOCK_DIR": str(lock_dir),
        "CI_IGNORE_DEFAULT_LOCKS": "1",
        "DASH_TOKEN": runtime_token,
        "DASH_ENDPOINT": "http://127.0.0.1:19999",
    }

    proc = subprocess.Popen(
        ["bash", str(UPLOAD_DASH_SCRIPT), "lint-type"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 10.0
        while not ready_file.exists():
            if proc.poll() is not None:
                stdout, stderr = proc.communicate(timeout=2)
                pytest.fail(
                    f"upload_dash_log.sh exited early ({proc.returncode}): "
                    f"stdout={stdout!r} stderr={stderr!r}"
                )
            if time.monotonic() > deadline:
                pytest.fail("Timed out waiting for stubbed curl ready marker")
            time.sleep(0.05)

        inflight_entries = list(iso_tmp.iterdir())
        assert len(inflight_entries) >= 4, (
            f"Expected body, get, curl_cfg, and http_code temp files in TMPDIR while curl blocked, "
            f"found: {inflight_entries}"
        )
        bearer_cfg_files = [
            p
            for p in inflight_entries
            if p.is_file() and f"Authorization: Bearer {runtime_token}" in p.read_text("utf-8")
        ]
        assert len(bearer_cfg_files) == 1, (
            f"Expected curl_cfg containing Bearer token in TMPDIR, found: {bearer_cfg_files}"
        )

        # Send SIGTERM solely to the shell PID (not killpg) to verify immediate trap delivery.
        proc.terminate()
        proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate(timeout=5)

    assert proc.returncode == 143, f"Expected exit 143 from TERM trap, got {proc.returncode}"
    residual = list(iso_tmp.iterdir())
    assert residual == [], f"Residual temp files left in TMPDIR after SIGTERM: {residual}"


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
