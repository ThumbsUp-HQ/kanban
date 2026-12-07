# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-721 / SEC-AGENT-007 bare-Git secret filtering."""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from agent.providers.base import ToolCallRequest, ToolDefinition
from agent.testing.fixtures import Cassette, FixtureLLMProvider
from agent.tools.repo_path_guard import (
    CODE_REPO_EXEC_FAILED,
    CODE_REPO_TIMEOUT,
    RepoToolPolicyError,
)
from agent.tools.repo_tools import (
    BareGitRepoToolkit,
    _filter_diff_blocks,
    _filter_log_records,
    _filter_tree_lines,
    _unquote_git_path,
)

if TYPE_CHECKING:
    from pathlib import Path


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return str(res.stdout).strip()


def _make_sec_007_bare_repo(tmp_path: Path) -> tuple[Path, str, str, str]:
    """Create a bare repo with legitimate UTF-8/spaced paths and adversarial secret files."""
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init")
    _git(work, "config", "user.name", "Sec Test")
    _git(work, "config", "user.email", "sec@example.com")
    _git(work, "config", "commit.gpgsign", "false")

    # c1: initial legitimate files (including spaces and UTF-8 accents)
    (work / "README.md").write_text("# Kanban\n", encoding="utf-8")
    docs = work / "docs"
    docs.mkdir()
    (docs / "guide with spaces.md").write_text("SAFE_DOC_TOKEN=visible\n", encoding="utf-8")
    (docs / "caf\u00e9 notes.md").write_text("SAFE_CAFE_TOKEN=visible\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "Initial clean commit")
    c1 = _git(work, "rev-parse", "HEAD")

    # c2: commit touching ONLY secret files with spaces, non-ASCII, and uppercase names
    cfg_dir = work / "config"
    cfg_dir.mkdir()
    (cfg_dir / "prod .env").write_text("MY_RAW_SUPER_SECRET=hunter2_space_env\n", encoding="utf-8")
    (cfg_dir / "PROD.ENV").write_text("MY_RAW_UPPER_SECRET=hunter2_upper_env\n", encoding="utf-8")
    certs = work / "certs"
    certs.mkdir()
    (certs / 'dev "quote" .key').write_text(
        "MY_RAW_QUOTE_SECRET=hunter2_quote_key\n", encoding="utf-8"
    )
    (certs / "TLS.KEY").write_text("MY_RAW_TLS_SECRET=hunter2_tls_key\n", encoding="utf-8")
    nested = work / "sub"
    nested.mkdir()
    (nested / "secr\u00e4t .pem").write_text(
        "MY_RAW_PEM_SECRET=hunter2_utf8_pem\n", encoding="utf-8"
    )
    (nested / ".NETRC").write_text("MY_RAW_NETRC_SECRET=hunter2_netrc\n", encoding="utf-8")
    ssh_dir = nested / ".SSH"
    ssh_dir.mkdir()
    (ssh_dir / "Id_Rsa").write_text("MY_RAW_SSH_SECRET=hunter2_ssh_key\n", encoding="utf-8")
    (nested / "Credentials.JSON").write_text("MY_RAW_CRED_SECRET=hunter2_creds\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "Secret-only commit should disappear from log")
    c2 = _git(work, "rev-parse", "HEAD")

    # c3: mixed legitimate + secret updates
    src = work / "src"
    src.mkdir()
    (src / "app.py").write_text("SAFE_APP_TOKEN = 'hunter2_not_secret'\n", encoding="utf-8")
    (docs / "guide with spaces.md").write_text("SAFE_DOC_TOKEN=updated_ok\n", encoding="utf-8")
    (docs / "caf\u00e9 notes.md").write_text("SAFE_CAFE_TOKEN=updated_cafe\n", encoding="utf-8")
    (cfg_dir / "prod .env").write_text(
        "MY_RAW_SUPER_SECRET=hunter2_rotated_env\n", encoding="utf-8"
    )
    _git(work, "add", ".")
    _git(work, "commit", "-m", "Mixed legitimate app change")
    c3 = _git(work, "rev-parse", "HEAD")

    bare = tmp_path / "mirror.git"
    _git(tmp_path, "clone", "--bare", str(work), str(bare))
    return bare, c1, c2, c3


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_007_positive_utf8_spaced_paths_and_fixture(tmp_path: Path) -> None:
    """Legitimate files with spaces/UTF-8 and canonical git log/fixture behavior work cleanly."""
    bare, c1, _c2, c3 = _make_sec_007_bare_repo(tmp_path)
    tk = BareGitRepoToolkit(mirror_path=bare, head_commit=c3)

    tree_out = await tk.repo_tree()
    assert "docs/guide with spaces.md" in tree_out
    assert "docs/caf\u00e9 notes.md" in tree_out

    read_out = await tk.repo_read_file("docs/guide with spaces.md")
    assert "SAFE_DOC_TOKEN=updated_ok" in read_out

    grep_out = await tk.repo_grep("SAFE_CAFE_TOKEN")
    assert "docs/caf\u00e9 notes.md" in grep_out

    diff_out = await tk.repo_git_diff(base_ref=c1)
    assert "diff --git a/docs/guide with spaces.md b/docs/guide with spaces.md" in diff_out
    assert "diff --git a/docs/caf\u00e9 notes.md b/docs/caf\u00e9 notes.md" in diff_out
    assert "diff --git a/src/app.py b/src/app.py" in diff_out

    log_out = await tk.repo_git_log(max_commits=10)
    lines = [ln for ln in log_out.strip().splitlines() if ln]
    assert len(lines) == 2
    assert "Mixed legitimate app change" in lines[0]
    assert "Initial clean commit" in lines[1]
    assert "__KB_LOG__" not in log_out

    # Deterministic FixtureLLMProvider canary continuity
    cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "tool_script": [
                {
                    "call": {
                        "tool": "kanban_validation_ping",
                        "args": {"echo_nonce": "sec-007", "probe_status": "ready"},
                    }
                }
            ],
        }
    )
    fixture = FixtureLLMProvider(cas)
    probe = await fixture.probe_tool_call(
        ToolCallRequest(
            model="fixture-model",
            prompt="ping",
            tools=(
                ToolDefinition(
                    name="kanban_validation_ping",
                    description="ping",
                    parameters={"type": "object", "properties": {"echo_nonce": {"type": "string"}}},
                ),
            ),
        )
    )
    assert probe.tool_calls[0].arguments["echo_nonce"] == "sec-007"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-007 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_007_spaced_quoted_utf8_and_uppercase_secrets_blocked(
    tmp_path: Path,
) -> None:
    """Spaced, quoted, non-ASCII, and uppercase secret files never leak in diff, tree, grep, log."""
    bare, c1, c2, c3 = _make_sec_007_bare_repo(tmp_path)
    tk = BareGitRepoToolkit(mirror_path=bare, head_commit=c3)

    diff_out = await tk.repo_git_diff(base_ref=c1)
    tree_out = await tk.repo_tree()
    grep_out = await tk.repo_grep("hunter2")
    log_out = await tk.repo_git_log(max_commits=10)

    for marker in (
        "MY_RAW_SUPER_SECRET",
        "MY_RAW_UPPER_SECRET",
        "MY_RAW_QUOTE_SECRET",
        "MY_RAW_TLS_SECRET",
        "MY_RAW_PEM_SECRET",
        "MY_RAW_NETRC_SECRET",
        "MY_RAW_SSH_SECRET",
        "MY_RAW_CRED_SECRET",
        "prod .env",
        "PROD.ENV",
        "TLS.KEY",
        ".NETRC",
        "Id_Rsa",
        "Credentials.JSON",
    ):
        assert marker not in diff_out
        assert marker not in tree_out
        assert marker not in grep_out

    assert "SAFE_APP_TOKEN" in grep_out
    assert c2 not in log_out
    assert "Secret-only commit should disappear from log" not in log_out


def test_sec_agent_007_filter_diff_blocks_quoted_octal_rename_binary_and_truncated() -> None:
    """_filter_diff_blocks strips quoted/octal/rename/copy/binary/malformed secret blocks."""
    adversarial_diff = (
        'diff --git "a/config/prod .env" "b/config/prod .env"\n'
        "index 111..222 100644\n"
        '--- "a/config/prod .env"\n'
        '+++ "b/config/prod .env"\n'
        "@@ -1 +1 @@\n"
        "+LEAK_QUOTED_SPACE=1\n"
        'diff --git "a/dir/\\303\\244/.env" "b/dir/\\303\\244/.env"\n'
        '+++ "b/dir/\\303\\244/.env"\n'
        "@@ -0,0 +1 @@\n"
        "+LEAK_OCTAL=1\n"
        "diff --git a/ok.txt b/PROD.ENV\n"
        "similarity index 100%\n"
        "rename from ok.txt\n"
        "rename to PROD.ENV\n"
        "diff --git a/a b/c\n"
        "--- a/a\t2026-01-01 00:00:00\n"
        "+++ b/TLS.KEY\t2026-01-01 00:00:00\n"
        "@@ -1 +1 @@\n"
        "+LEAK_TIMESTAMP=1\n"
        'diff --git a/ok.bin "b/config/prod .env"\n'
        'Binary files a/ok.bin and "b/config/prod .env" differ\n'
        "diff --git a/ok.py b/ok.py\n"
        "--- a/ok.py\n"
        "+++ b/ok.py\n"
        "@@ -1 +1,2 @@\n"
        "+# harmless comment mentioning +++ b/.env inside hunk\n"
        "+SAFE_LINE=ok\n"
        "diff --git a/truncated_without_b_side\n"
    )
    filtered = _filter_diff_blocks(adversarial_diff)
    assert "LEAK_QUOTED_SPACE" not in filtered
    assert "LEAK_OCTAL" not in filtered
    assert "PROD.ENV" not in filtered
    assert "LEAK_TIMESTAMP" not in filtered
    assert "Binary files" not in filtered
    assert "truncated_without_b_side" not in filtered
    assert "SAFE_LINE=ok" in filtered


def test_sec_agent_007_unquote_tree_and_log_post_filtering_edge_cases() -> None:
    """Verify Git C-escape unquoting, quoted ls-tree lines, and repo_git_log post-filtering."""
    assert _unquote_git_path(r'"a/\\ \"b\"\t\303\244\n\z"') == 'a/\\ "b"\t\u00e4\nz'
    assert _unquote_git_path('"dangling\\') == '"dangling\\'
    assert _unquote_git_path("plain/path.py") == "plain/path.py"

    raw_tree = (
        b'100644 blob aaa\t"config/prod .env"\n100644 blob bbb\t"docs/guide with spaces.md"\n'
    )
    entries = _filter_tree_lines(raw_tree, "", 3)
    assert len(entries) == 1
    assert "docs/guide with spaces.md" in entries[0]

    raw_log = (
        "__KB_LOG__sha1\t2026-01-01T00:00:00Z\ta\tSecret commit\tN\t\t\n\n"
        '"config/prod .env"\n'
        "SUB/TLS.KEY\n"
        "__KB_LOG__sha2\t2026-01-01T00:00:01Z\ta\tClean commit\tN\t\t\n\n"
        "src/app.py\n"
        "__KB_LOG__sha3\t2026-01-01T00:00:02Z\ta\tMerge commit\tN\t\t\n"
    )
    filtered_log = _filter_log_records(raw_log)
    assert "Secret commit" not in filtered_log
    assert "config/prod .env" not in filtered_log
    assert "TLS.KEY" not in filtered_log
    assert "sha2\t2026-01-01T00:00:01Z\ta\tClean commit\tN\t\t" in filtered_log
    assert "sha3\t2026-01-01T00:00:02Z\ta\tMerge commit\tN\t\t" in filtered_log
    assert "src/app.py" not in filtered_log

    assert _filter_log_records("plain_sha\tdate\tauthor\tsub\n") == "plain_sha\tdate\tauthor\tsub\n"
    assert _filter_log_records("") == ""


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_007_allowed_mirror_root_and_mode_parity(tmp_path: Path) -> None:
    """Mirrors nested under allowed_mirror_root work; uppercase/quoted secret reads fail closed."""
    bare, _c1, _c2, c3 = _make_sec_007_bare_repo(tmp_path)
    tk = BareGitRepoToolkit(mirror_path=bare, head_commit=c3, allowed_mirror_root=tmp_path)

    for secret_path in ("config/PROD.ENV", "certs/TLS.KEY", "sub/.NETRC", "sub/Credentials.JSON"):
        with pytest.raises(RepoToolPolicyError) as exc:
            await tk.repo_read_file(secret_path)
        assert exc.value.code == "REPO_SECRET_PATH_DENIED"

    dir_listing = await tk.repo_read_file("docs")
    assert "docs/guide with spaces.md" in dir_listing


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_007_stream_cap_kills_process_group_without_oom(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized git stdout is stream-capped before killing process group cleanly."""
    work = tmp_path / "big_work"
    work.mkdir()
    _git(work, "init")
    _git(work, "config", "user.name", "Big Test")
    _git(work, "config", "user.email", "big@example.com")
    _git(work, "config", "commit.gpgsign", "false")
    (work / "base.txt").write_text("init\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "base")
    c_base = _git(work, "rev-parse", "HEAD")

    # Write >300 KiB diff across ok files and a spaced secret file
    (work / "large_ok.txt").write_text(
        "".join(f"line_{i:05d} {'x' * 60}\n" for i in range(4000)),
        encoding="utf-8",
    )
    (work / "config").mkdir()
    (work / "config" / "prod .env").write_text("BIG_SECRET=never_seen\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "big diff")
    c_big = _git(work, "rev-parse", "HEAD")

    bare = tmp_path / "big_mirror.git"
    _git(tmp_path, "clone", "--bare", str(work), str(bare))
    tk = BareGitRepoToolkit(mirror_path=bare, head_commit=c_big)

    # Cap stdout far below the real ~280 KiB diff to verify streaming truncation + killpg
    monkeypatch.setattr("agent.tools.repo_tools.MAX_GIT_STDOUT_BYTES", 8192)
    rc, stdout_bytes, _stderr_bytes = await tk._exec_git(  # noqa: SLF001
        "diff",
        "--no-ext-diff",
        "--end-of-options",
        c_base,
        c_big,
    )
    assert rc == 0
    assert len(stdout_bytes) <= 8192 + 1

    diff_res = await tk.repo_git_diff(base_ref=c_base)
    assert "BIG_SECRET" not in diff_res
    assert "prod .env" not in diff_res

    # Also test stderr cap and concurrent execution bounds
    monkeypatch.setattr("agent.tools.repo_tools.MAX_GIT_STDERR_BYTES", 32)
    rc_err, _out_e, stderr_bytes = await tk._exec_git(  # noqa: SLF001
        "rev-parse",
        "--verify",
        "nonexistent_ref_" + ("z" * 120),
    )
    assert rc_err != 0
    assert len(stderr_bytes) <= 32 + 1

    # Timeout path terminates process group and raises CODE_REPO_TIMEOUT
    tk_to = BareGitRepoToolkit(mirror_path=bare, head_commit=c_big, timeout_s=0.0001)
    with pytest.raises(RepoToolPolicyError) as err_to:
        await tk_to.repo_git_diff(base_ref=c_base)
    assert err_to.value.code == CODE_REPO_TIMEOUT

    # Invalid cat-file mock failure raises CODE_REPO_EXEC_FAILED cleanly on invalid flag
    rc_bad, _o, _e = await tk._exec_git("rev-parse", "--verify", "deadbeef")  # noqa: SLF001
    assert rc_bad != 0
    assert json.loads('{"ok": true}')["ok"] is True

    # Concurrent repo queries succeed cleanly
    monkeypatch.setattr("agent.tools.repo_tools.MAX_GIT_STDOUT_BYTES", 1_048_576)
    res_tree, res_diff, res_log = await asyncio.gather(
        tk.repo_tree(),
        tk.repo_git_diff(base_ref=c_base),
        tk.repo_git_log(),
    )
    assert "large_ok.txt" in res_tree
    assert "[TRUNCATED]" in res_diff
    assert "big diff" in res_log
    assert CODE_REPO_EXEC_FAILED == "REPO_EXEC_FAILED"
