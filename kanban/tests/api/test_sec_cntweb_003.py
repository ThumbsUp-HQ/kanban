# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-CNTWEB-003 (KAN-770).

Covers:
1. Authorized happy-path non-regression (SSH/GPG commit and tag verification + git hardening).
2. Exploit / bypass closure:
   - Sigstore commit-message spoofing and unverified bundle fail-closed behavior.
   - GPG non-zero exit code with VALIDSIG / missing GOODSIG / REVKEYSIG / EXPSIG rejection.
   - Git tag option injection (-/--/traversal/metacharacters) rejection before git exec.
   - Minimal sanitized subprocess env (no host os.environ secret/LD_PRELOAD inheritance).
3. Environment & mode compatibility parity (SHA-1/SHA-256, wrappers, SSH/GPG tags).
4. Resource, concurrency & boundary limits (SHA length bounds, missing paths, runner errors).
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from kanban.repos.mirror import FakeGitCommandRunner, GitResult
from kanban.repos.signature_verifier import (
    CommitSignatureVerifier,
    _build_sanitized_git_env,
    _hardened_git_prefix,
    _is_valid_tag_name,
    verify_commit_signature,
    verify_tag_signature,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def ssh_signed_repo(tmp_path: Path) -> tuple[Path, str, str, str]:
    """Create a hermetic Git repo with an Ed25519 SSH-signed commit and signed tag."""
    key_dir = tmp_path / "ssh_keys"
    key_dir.mkdir(mode=0o700)
    key_path = key_dir / "id_ed25519"
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-f", str(key_path), "-N", "", "-C", "sec@example.com"],
        check=True,
        capture_output=True,
    )
    pub_key = (key_dir / "id_ed25519.pub").read_text(encoding="utf-8").strip()
    allowed_signers = f"sec@example.com {pub_key}\n"

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()

    def git(*args: str) -> str:
        res = subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    git("init")
    git("config", "user.name", "Sec Lead")
    git("config", "user.email", "sec@example.com")
    git("config", "gpg.format", "ssh")
    git("config", "user.signingkey", str(key_path))
    (repo_dir / "README.md").write_text("# Signed\n", encoding="utf-8")
    git("add", "README.md")
    git("commit", "-S", "-m", "feat: signed commit")
    signed_sha = git("rev-parse", "HEAD")
    git("tag", "-s", "-m", "release tag", "release/v1.0.0-rc1")
    return repo_dir, signed_sha, "release/v1.0.0-rc1", allowed_signers


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_1_authorized_happy_path_ssh_and_gpg_with_hardened_git_args(
    ssh_signed_repo: tuple[Path, str, str, str],
    tmp_path: Path,
) -> None:
    """Valid SSH and GPG commit/tag signatures verify with hardened git flags and env."""
    repo_dir, signed_sha, tag_name, allowed_signers = ssh_signed_repo

    # 1. Real SSH-signed commit and slash-namespaced tag verify cleanly
    res_commit = await verify_commit_signature(
        repo_path=repo_dir,
        commit_sha=signed_sha,
        ssh_allowed_signers=allowed_signers,
    )
    assert res_commit.verified is True
    assert res_commit.sig_scheme == "ssh"
    assert res_commit.signer_identity == "sec@example.com"

    res_tag = await verify_tag_signature(
        repo_path=repo_dir,
        tag_name=tag_name,
        ssh_allowed_signers=allowed_signers,
    )
    assert res_tag.verified is True
    assert res_tag.sig_scheme == "ssh"
    assert res_tag.signer_identity == "sec@example.com"

    # 2. Fake runner confirms exact hardened argv and --end-of-options for SSH & GPG tags
    fake_gpg_dir = tmp_path / "gpg_repo"
    fake_gpg_dir.mkdir()
    trusted_fpr = "AABBCCDDEEFF00112233445566778899"
    gpg_tag_cat = "object 111\ntag v1.0\n-----BEGIN PGP SIGNATURE-----\n..."
    gpg_ok = (
        "[GNUPG:] GOODSIG 1234567890ABCDEF Release <rel@example.com>\n"
        f"[GNUPG:] VALIDSIG {trusted_fpr} 2026-12-07 ...\n"
    )
    runner = FakeGitCommandRunner(
        responses=[
            GitResult(returncode=0, stdout="a" * 40 + "\n", stderr=""),
            GitResult(returncode=0, stdout=gpg_tag_cat, stderr=""),
            GitResult(returncode=0, stdout="", stderr=gpg_ok),
        ]
    )

    async def _fake_bounded(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del env, kwargs
        if "--import" in argv:
            return GitResult(0, "", "")
        return GitResult(0, f"fpr:::::::::{trusted_fpr}:\n", "")

    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_fake_bounded
    ):
        res_gpg_tag = await verify_tag_signature(
            repo_path=fake_gpg_dir,
            tag_name="v1.0",
            gpg_trusted_armored_keys="-----BEGIN PGP PUBLIC KEY BLOCK-----\nkey\n",
            runner=runner,
        )
    assert res_gpg_tag.verified is True
    assert res_gpg_tag.sig_scheme == "gpg"
    assert res_gpg_tag.signer_identity == "Release <rel@example.com>"
    assert res_gpg_tag.key_fingerprint == trusted_fpr

    for argv, _env in runner.calls:
        assert argv[1] == "--no-replace-objects"
        assert "core.hooksPath=/dev/null" in argv
        assert "core.fsmonitor=false" in argv
        assert "--end-of-options" in argv
        assert "refs/tags/v1.0" in argv


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-003 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_2a_sigstore_message_spoofing_and_bundle_bypass_closed(tmp_path: Path) -> None:
    """Commit message substrings and unverified Sigstore bundles fail closed."""
    repo_dir = tmp_path / "sigstore_spoof"
    repo_dir.mkdir()
    trusted = [
        {
            "issuer": "https://token.actions.githubusercontent.com",
            "subject": "https://github.com/org/repo/.github/workflows/ci.yml@refs/heads/main",
        }
    ]

    # 1. Unsigned commit with 'sigstore' + issuer + subject + fake BEGIN markers in message body
    spoofed_msg_commit = (
        "tree 1111111111111111111111111111111111111111\n"
        "author Evil <evil@example.com> 1700000000 +0000\n"
        "\n"
        "sigstore\n"
        "BEGIN SSH SIGNATURE\n"
        "BEGIN PGP SIGNATURE\n"
        "issuer: https://token.actions.githubusercontent.com\n"
        "subject: https://github.com/org/repo/.github/workflows/ci.yml@refs/heads/main\n"
    )
    runner_msg = FakeGitCommandRunner(
        responses=[GitResult(returncode=0, stdout=spoofed_msg_commit, stderr="")]
    )
    v_msg = CommitSignatureVerifier(runner=runner_msg)
    res_msg = await v_msg.verify_commit(
        repo_dir,
        "a" * 40,
        ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA",
        sigstore_trusted_identities=trusted,
    )
    assert res_msg.verified is False
    assert res_msg.sig_scheme == "none"
    assert res_msg.error_code == "SIGNATURE_NOT_FOUND"

    # 2. Commit with BEGIN SIGSTORE BUNDLE header fails closed with UNSUPPORTED_SIGNATURE_SCHEME
    sigstore_header_commit = (
        "tree 2222222222222222222222222222222222222222\n"
        "gpgsig -----BEGIN SIGSTORE BUNDLE-----\n"
        " issuer: https://token.actions.githubusercontent.com\n"
        " subject: https://github.com/org/repo/.github/workflows/ci.yml@refs/heads/main\n"
        " -----END SIGSTORE BUNDLE-----\n"
        "\n"
        "Signed via sigstore\n"
    )
    runner_bundle = FakeGitCommandRunner(
        responses=[GitResult(returncode=0, stdout=sigstore_header_commit, stderr="")]
    )
    v_bundle = CommitSignatureVerifier(runner=runner_bundle)
    res_bundle = await v_bundle.verify_commit(
        repo_dir,
        "b" * 40,
        sigstore_trusted_identities=trusted,
    )
    assert res_bundle.verified is False
    assert res_bundle.sig_scheme == "sigstore"
    assert res_bundle.error_code == "UNSUPPORTED_SIGNATURE_SCHEME"


@pytest.mark.asyncio
async def test_2b_gpg_nonzero_exit_and_missing_goodsig_bypass_closed(tmp_path: Path) -> None:
    """GPG rejects non-zero exit codes with VALIDSIG, missing GOODSIG, and REVKEYSIG/EXPSIG."""
    repo_dir = tmp_path / "gpg_bypass"
    repo_dir.mkdir()
    trusted_fpr = "AABBCCDD"
    gpg_cat = "tree 1111\ngpgsig -----BEGIN PGP SIGNATURE-----\n...\n-----END PGP SIGNATURE-----\n"
    armored = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nkeydata\n-----END PGP PUBLIC KEY BLOCK-----\n"

    async def _fake_bounded(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del env, kwargs
        if "--import" in argv:
            return GitResult(0, "", "")
        return GitResult(0, f"fpr:::::::::{trusted_fpr}:\n", "")

    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_fake_bounded
    ):
        # 1. Non-zero exit code with VALIDSIG + GOODSIG MUST fail closed
        runner_rc1 = FakeGitCommandRunner(
            responses=[
                GitResult(returncode=0, stdout=gpg_cat, stderr=""),
                GitResult(
                    returncode=1,
                    stdout="",
                    stderr=(
                        "[GNUPG:] GOODSIG 1234567890ABCDEF Attacker <a@example.com>\n"
                        f"[GNUPG:] VALIDSIG {trusted_fpr} 2026-12-07\n"
                        "expired or revoked\n"
                    ),
                ),
            ]
        )
        res_rc1 = await CommitSignatureVerifier(runner=runner_rc1).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
        assert res_rc1.verified is False
        assert res_rc1.error_code == "SIGNATURE_INVALID"

        # 2. Exit 0 with VALIDSIG but missing GOODSIG fails closed
        runner_no_goodsig = FakeGitCommandRunner(
            responses=[
                GitResult(returncode=0, stdout=gpg_cat, stderr=""),
                GitResult(
                    returncode=0,
                    stdout="",
                    stderr=f"[GNUPG:] VALIDSIG {trusted_fpr} 2026-12-07\n",
                ),
            ]
        )
        res_no_goodsig = await CommitSignatureVerifier(runner=runner_no_goodsig).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
        assert res_no_goodsig.verified is False
        assert res_no_goodsig.error_code == "SIGNATURE_INVALID"

        # 3. REVKEYSIG / EXPSIG / ERRSIG alongside VALIDSIG fails closed even if returncode=0
        runner_revoked = FakeGitCommandRunner(
            responses=[
                GitResult(returncode=0, stdout=gpg_cat, stderr=""),
                GitResult(
                    returncode=0,
                    stdout="",
                    stderr=(
                        "[GNUPG:] REVKEYSIG 1234567890ABCDEF Revoked <r@example.com>\n"
                        "[GNUPG:] GOODSIG 1234567890ABCDEF Revoked <r@example.com>\n"
                        f"[GNUPG:] VALIDSIG {trusted_fpr} 2026-12-07\n"
                    ),
                ),
            ]
        )
        res_rev = await CommitSignatureVerifier(runner=runner_revoked).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
        assert res_rev.verified is False
        assert res_rev.error_code == "SIGNATURE_INVALID"

        # 4. NO_PUBKEY maps to UNTRUSTED_SIGNER
        runner_nopub = FakeGitCommandRunner(
            responses=[
                GitResult(returncode=0, stdout=gpg_cat, stderr=""),
                GitResult(returncode=2, stdout="", stderr="[GNUPG:] NO_PUBKEY 12345678\n"),
            ]
        )
        res_nopub = await CommitSignatureVerifier(runner=runner_nopub).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
        assert res_nopub.verified is False
        assert res_nopub.error_code == "UNTRUSTED_SIGNER"


@pytest.mark.asyncio
async def test_2c_tag_option_injection_and_sanitized_subprocess_env(tmp_path: Path) -> None:
    """Option-like tag names fail before git exec and git never inherits os.environ secrets."""
    repo_dir = tmp_path / "opt_inj"
    repo_dir.mkdir()
    runner = FakeGitCommandRunner()
    verifier = CommitSignatureVerifier(runner=runner)

    for bad_tag in (
        "--upload-pack=/tmp/evil",
        "-h",
        "-c",
        "",
        "   ",
        "/leading-slash",
        "trailing-slash/",
        "trailing-dot.",
        "v1..v2",
        "tag@{0}",
        "tag//name",
        "tag with space",
        "tag\nline",
        "tag\x7f",
        "tag~1",
        "tag^2",
        "tag:bad",
        "tag*",
        "tag?",
        "tag[0]",
        "tag\\bad",
    ):
        res = await verifier.verify_tag(repo_dir, bad_tag)
        assert res.verified is False
        assert res.error_code == "TAG_NAME_INVALID"
    assert runner.calls == []

    # Verify host os.environ secrets and hijack variables are NEVER forwarded to git runner
    poisoned_env = {
        "KANBAN_MASTER_KEK": "super-secret-kek",
        "LD_PRELOAD": "/tmp/evil.so",
        "GIT_CONFIG_PARAMETERS": "'core.fsmonitor=evil'",
        "GIT_SSH_COMMAND": "/tmp/evil_ssh",
        "GIT_EXEC_PATH": "/tmp/evil_exec",
    }
    commit_runner = FakeGitCommandRunner(
        responses=[
            GitResult(returncode=0, stdout="tree 1\nBEGIN SSH SIGNATURE\n", stderr=""),
            GitResult(returncode=1, stdout="", stderr="failed signature"),
        ]
    )
    with patch.dict(os.environ, poisoned_env, clear=False):
        res_env = await CommitSignatureVerifier(runner=commit_runner).verify_commit(
            repo_dir,
            "d" * 40,
            ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA",
        )
    assert res_env.verified is False
    assert res_env.error_code == "SIGNATURE_INVALID"
    assert len(commit_runner.calls) == 2
    for argv, env_passed in commit_runner.calls:
        assert "core.hooksPath=/dev/null" in argv
        assert "core.fsmonitor=false" in argv
        assert "--end-of-options" in argv
        for secret_key in poisoned_env:
            assert secret_key not in env_passed
        assert env_passed["GIT_CONFIG_NOSYSTEM"] == "1"
        assert env_passed["GIT_CONFIG_GLOBAL"] == "/dev/null"
        assert env_passed["GIT_TERMINAL_PROMPT"] == "0"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_3_sha256_mode_and_tag_parity(tmp_path: Path) -> None:
    """SHA-256 commit hashes, SSH tags, and missing repo_path on verify_tag behave consistently."""
    repo_dir = tmp_path / "parity_repo"
    repo_dir.mkdir()

    # 1. Missing repo path on verify_tag returns REPO_PATH_INVALID
    res_missing_repo = await verify_tag_signature(tmp_path / "missing", "v1.0.0")
    assert res_missing_repo.verified is False
    assert res_missing_repo.error_code == "REPO_PATH_INVALID"

    # 2. 64-hex SHA-256 commit hash accepted and verified
    sha256_commit = "a" * 64
    ssh_cat = "tree 1\nBEGIN SSH SIGNATURE\n"
    ssh_good = 'Good "git" signature for dev@example.com with ED25519 key SHA256:xyz123\n'
    runner = FakeGitCommandRunner(
        responses=[
            GitResult(returncode=0, stdout=ssh_cat, stderr=""),
            GitResult(returncode=0, stdout="", stderr=ssh_good),
        ]
    )
    res_256 = await verify_commit_signature(
        repo_dir,
        sha256_commit,
        ssh_allowed_signers="dev@example.com ssh-ed25519 AAAA",
        runner=runner,
    )
    assert res_256.verified is True
    assert res_256.commit_sha == sha256_commit
    assert res_256.signer_identity == "dev@example.com"
    assert res_256.key_fingerprint == "SHA256:xyz123"

    # 3. Missing ssh_allowed_signers returns UNTRUSTED_SIGNER
    runner_no_ssh_key = FakeGitCommandRunner(
        responses=[GitResult(returncode=0, stdout=ssh_cat, stderr="")]
    )
    res_no_ssh_key = await verify_commit_signature(
        repo_dir,
        sha256_commit,
        ssh_allowed_signers="   ",
        runner=runner_no_ssh_key,
    )
    assert res_no_ssh_key.verified is False
    assert res_no_ssh_key.error_code == "UNTRUSTED_SIGNER"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_4_boundary_limits_and_helper_contracts(tmp_path: Path) -> None:
    """SHA length boundaries, tag syntax helpers, and runner errors fail deterministically."""
    repo_dir = tmp_path / "bounds"
    repo_dir.mkdir()
    verifier = CommitSignatureVerifier()

    for bad_sha in ("a" * 39, "a" * 41, "a" * 63, "a" * 65, "z" * 40):
        res = await verifier.verify_commit(repo_dir, bad_sha)
        assert res.verified is False
        assert res.error_code == "COMMIT_SHA_INVALID"

    assert _is_valid_tag_name("v1.2.3-rc_1") is True
    assert _is_valid_tag_name("--evil") is False
    assert _hardened_git_prefix(repo_dir, "gpg.format=ssh")[:7] == [
        "git",
        "--no-replace-objects",
        "-C",
        str(repo_dir),
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
    ]
    assert _build_sanitized_git_env()["LC_ALL"] == "C"
    assert _build_sanitized_git_env()["GIT_NO_REPLACE_OBJECTS"] == "1"

    class _ExplodingRunner:
        async def run(self, *_args: Any, **_kw: Any) -> GitResult:  # noqa: ANN401
            msg = "unexpected exec failure"
            raise RuntimeError(msg)

    res_boom = await CommitSignatureVerifier(runner=_ExplodingRunner()).verify_commit(
        repo_dir, "f" * 40
    )
    assert res_boom.verified is False
    assert res_boom.error_code == "EXECUTION_ERROR"
