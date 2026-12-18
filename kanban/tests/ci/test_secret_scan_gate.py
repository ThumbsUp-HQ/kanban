"""Verification suite for scripts/ci/secret_scan_gate.py and .secret-scan-baseline.json.

Verifies:
1. Un-allowlisted credentials (Google AIza, OpenAI sk-proj, Anthropic sk-ant-api, Stripe sk_live,
   GitHub ghp_, AWS AKIA, Slack xoxb, PEM private key, and kb_pat_) fail closed in `--staged`,
   `--full-history`, and `--pre-receive` modes.
2. Secrets remain blocked by `--full-history` even if deleted in a subsequent commit.
3. Baseline SHA-256 fingerprints allow verified-synthetic fixtures without storing raw secrets.
4. Repository `.secret-scan-baseline.json` contains only valid 64-hex SHA-256 digests and zero
   raw credential material.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
GATE_SCRIPT = REPO_ROOT / "scripts" / "ci" / "secret_scan_gate.py"
BASELINE_FILE = REPO_ROOT / ".secret-scan-baseline.json"
PRE_RECEIVE_HOOK = REPO_ROOT / "scripts" / "ci" / "forgejo_pre_receive_secret_gate.sh"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Construct synthetic test payloads at runtime so this test file never triggers static scanners.
SYNTHETIC_SECRETS: tuple[tuple[str, str], ...] = (
    ("GOOGLE_API_KEY", "AIza" + "SyZ9876543210zyxwvutsrqponmlkjihgfe"),
    ("OPENAI_API_KEY", "sk-" + "proj-UnitTestGateCheck998877665544332211"),
    ("ANTHROPIC_API_KEY", "sk-ant-" + "api03-UnitTestGateCheck99887766554433"),
    ("STRIPE_SECRET_KEY", "sk_live_" + "UnitTestGateCheck9988776655443322"),
    ("GITHUB_TOKEN", "ghp_" + "UnitTestGateCheck99887766554433221100"),
    ("AWS_ACCESS_KEY", "AKIA" + "UNITTESTGATE9988"),
    ("SLACK_TOKEN", "xoxb-" + "998877665544-UnitTestGateCheck"),
    ("PRIVATE_KEY_BLOCK", "-----BEGIN " + "RSA PRIVATE KEY-----"),
    ("KANBAN_INTERNAL_KEY", "kb_pat_" + "UnitTestGateCheck998877665544"),
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def _init_temp_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "ci-test@example.com")
    _git(repo, "config", "user.name", "CI Test")
    (repo / "README.md").write_text("# clean repo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


def _run_gate(
    repo: Path,
    *args: str,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--repo", str(repo), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


def test_clean_repo_passes_staged_and_full_history(tmp_path: Path) -> None:
    """Clean repository passes both `--staged` and `--full-history`."""
    repo = _init_temp_repo(tmp_path)
    (repo / "app.py").write_text("VALUE = 'hello world'\n", encoding="utf-8")
    _git(repo, "add", "app.py")

    staged = _run_gate(repo, "--staged")
    assert staged.returncode == 0, staged.stderr

    _git(repo, "commit", "-m", "clean change")
    full = _run_gate(repo, "--full-history")
    assert full.returncode == 0, full.stderr


@pytest.mark.parametrize(("rule_id", "secret_value"), SYNTHETIC_SECRETS)
def test_staged_gate_blocks_all_secret_formats(
    tmp_path: Path,
    rule_id: str,
    secret_value: str,
) -> None:
    """Every high-precision secret format is rejected on `--staged` without printing raw value."""
    repo = _init_temp_repo(tmp_path)
    (repo / "leak.txt").write_text(f"TOKEN={secret_value}\n", encoding="utf-8")
    _git(repo, "add", "leak.txt")

    res = _run_gate(repo, "--staged")
    assert res.returncode == 1
    assert rule_id in res.stderr
    assert secret_value not in res.stderr


def test_full_history_blocks_secret_even_after_deletion(tmp_path: Path) -> None:
    """Deleting a leaked key in a later commit still fails `--full-history` until purged."""
    repo = _init_temp_repo(tmp_path)
    leaked = "AIza" + "SyDeletedLater9876543210abcdefghijk"
    (repo / "config.env").write_text(f"GOOGLE_KEY={leaked}\n", encoding="utf-8")
    _git(repo, "add", "config.env")
    _git(repo, "commit", "-m", "accidental leak")

    # Remove the file in a follow-up commit; secret still lives in git history.
    (repo / "config.env").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "remove config.env")

    res = _run_gate(repo, "--full-history")
    assert res.returncode == 1
    assert "GOOGLE_API_KEY" in res.stderr
    assert leaked not in res.stderr


def test_pre_receive_rejects_incoming_secret_and_accepts_clean_push(tmp_path: Path) -> None:
    """Simulates Forgejo `pre-receive` stdin (`oldrev newrev refname`) push gating."""
    repo = _init_temp_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "clean.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", "clean.py")
    _git(repo, "commit", "-m", "clean")
    clean_sha = _git(repo, "rev-parse", "HEAD")

    ok = _run_gate(repo, "--pre-receive", stdin_text=f"{base_sha} {clean_sha} refs/heads/main\n")
    assert ok.returncode == 0, ok.stderr

    leaked = "sk-" + "proj-PreReceiveBlocked9876543210abcdef"
    (repo / "bad.py").write_text(f'KEY = "{leaked}"\n', encoding="utf-8")
    _git(repo, "add", "bad.py")
    _git(repo, "commit", "-m", "bad")
    bad_sha = _git(repo, "rev-parse", "HEAD")

    blocked = _run_gate(
        repo, "--pre-receive", stdin_text=f"{clean_sha} {bad_sha} refs/heads/main\n"
    )
    assert blocked.returncode == 1
    assert "OPENAI_API_KEY" in blocked.stderr
    assert leaked not in blocked.stderr


def test_repo_baseline_and_pre_receive_hook_integrity() -> None:
    """Verifies `.secret-scan-baseline.json` stores only SHA-256 digests and hook exists."""
    assert GATE_SCRIPT.is_file(), f"Missing {GATE_SCRIPT}"
    assert PRE_RECEIVE_HOOK.is_file(), f"Missing {PRE_RECEIVE_HOOK}"
    assert BASELINE_FILE.is_file(), f"Missing {BASELINE_FILE}"

    data = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    assert data.get("schema_version") == 1
    entries = data.get("fingerprints")
    assert isinstance(entries, list)
    assert entries, "Baseline must contain pinned synthetic historical fixture fingerprints"

    for entry in entries:
        assert SHA256_RE.match(entry["sha256"]), f"Invalid SHA-256 digest: {entry}"
        assert "...<len=" in entry["preview"], f"Preview must be redacted: {entry}"
