# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, ASYNC221
"""Security and regression tests for hardened CommitSignatureVerifier (KAN-960 / SEC-GITSCM-006).

Covers:
1. Positive: real SSH-signed and GPG-signed commits and annotated tags verify cleanly.
2. Negative/Security:
   - GIT_NO_REPLACE_OBJECTS=1 and --no-replace-objects before Git subcommand neutralize refs/replace.
   - Repo-local gpg.ssh.program, gpg.openpgp.program, gpg.program, credential.helper, core.pager
     overrides are neutralized by explicit absolute-path CLI overrides.
   - SSH exit 0 without line-start-anchored Good "git" signature on stderr is rejected.
   - Spoofed SSH/GPG signature lines placed inside commit message stdout are rejected.
   - GPG EXPKEYSIG, KEYREVOKED, EXPKEY, EXPSIG, REVKEYSIG, BADSIG, and ERRSIG are rejected.
   - GPG VALIDSIG fingerprint mismatch against imported GNUPGHOME keys is rejected.
   - Failed gpg --import, timed-out import/list-keys, and empty keyring imports fail closed.
3. Boundary: missing verifier binaries fail closed with VERIFIER_BINARY_UNAVAILABLE,
   invalid paths/SHAs/tags fail deterministically, and Sigstore fails closed.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from kanban.repos.mirror import FakeGitCommandRunner, GitResult
from kanban.repos.signature_verifier import (
    CommitSignatureVerifier,
    _build_sanitized_git_env,
    _hardened_git_prefix,
    _parse_gpg_fingerprints,
    _resolve_trusted_binary,
    _run_bounded_subprocess,
    _VerifierBinaryError,
    verify_commit_signature,
    verify_tag_signature,
)


def _init_repo(repo_dir: Path, name: str, email: str, env: dict[str, str] | None = None) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "init", "-b", "main"], check=True, capture_output=True, env=env
    )
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", name], check=True, env=env)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", email], check=True, env=env)


def _create_ssh_signed_repo(tmp_path: Path) -> tuple[Path, str, str, str, str]:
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

    repo_dir = tmp_path / "ssh_repo"
    _init_repo(repo_dir, "Sec Lead", "sec@example.com")
    subprocess.run(["git", "-C", str(repo_dir), "config", "gpg.format", "ssh"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "user.signingkey", str(key_path)], check=True
    )

    (repo_dir / "README.md").write_text("# SSH Signed\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "README.md"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_dir), "commit", "-S", "-m", "feat: signed"],
        check=True,
        capture_output=True,
    )
    signed_sha = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run(
        ["git", "-C", str(repo_dir), "tag", "-s", "-m", "signed tag", "v1.0.0"],
        check=True,
        capture_output=True,
    )

    (repo_dir / "unsigned.txt").write_text("unsigned\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "unsigned.txt"], check=True)
    spoof_msg = (
        'docs: unsigned\n\nGood "git" signature for sec@example.com with ED25519 key SHA256:SPOOF\n'
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "commit", "--no-gpg-sign", "-m", spoof_msg],
        check=True,
        capture_output=True,
    )
    unsigned_sha = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return repo_dir, signed_sha, unsigned_sha, "v1.0.0", allowed_signers


def _create_gpg_signed_repo(tmp_path: Path) -> tuple[Path, str, str, str, str, str]:
    gnupg_home = tmp_path / "gnupg_gen"
    gnupg_home.mkdir(mode=0o700)
    gpg_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "GNUPGHOME": str(gnupg_home),
        "LC_ALL": "C",
    }
    key_spec = (
        "Key-Type: EDDSA\n"
        "Key-Curve: ed25519\n"
        "Name-Real: Sec GPG\n"
        "Name-Email: gpg@example.com\n"
        "Expire-Date: 0\n"
        "%no-protection\n"
        "%commit\n"
    )
    subprocess.run(
        ["gpg", "--batch", "--gen-key"],
        input=key_spec,
        text=True,
        capture_output=True,
        env=gpg_env,
        check=True,
    )
    armored_pub = subprocess.run(
        ["gpg", "--batch", "--armor", "--export"],
        capture_output=True,
        text=True,
        env=gpg_env,
        check=True,
    ).stdout
    list_out = subprocess.run(
        ["gpg", "--batch", "--with-colons", "--list-keys"],
        capture_output=True,
        text=True,
        env=gpg_env,
        check=True,
    ).stdout
    fingerprints = _parse_gpg_fingerprints(list_out)
    assert len(fingerprints) >= 1
    primary_fpr = next(iter(fingerprints))

    repo_dir = tmp_path / "gpg_repo"
    _init_repo(repo_dir, "Sec GPG", "gpg@example.com", env=gpg_env)
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "gpg.program", "/usr/bin/gpg"],
        check=True,
        env=gpg_env,
    )
    (repo_dir / "code.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "code.py"], check=True, env=gpg_env)
    subprocess.run(
        ["git", "-C", str(repo_dir), "commit", "-S", "-m", "feat: gpg signed"],
        check=True,
        capture_output=True,
        env=gpg_env,
    )
    signed_sha = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=gpg_env,
    ).stdout.strip()
    subprocess.run(
        ["git", "-C", str(repo_dir), "tag", "-s", "-m", "gpg tag", "v2.0.0"],
        check=True,
        capture_output=True,
        env=gpg_env,
    )
    return repo_dir, signed_sha, "v2.0.0", armored_pub, primary_fpr, list_out


@pytest.mark.asyncio
async def test_real_ssh_commit_and_tag_verified_and_local_override_neutralized(
    tmp_path: Path,
) -> None:
    """Real SSH signed commit/tag verify cleanly while repo-local gpg.ssh.program is neutralized."""
    repo_dir, signed_sha, unsigned_sha, tag_name, allowed_signers = _create_ssh_signed_repo(
        tmp_path
    )

    # Plant malicious repo-local config overrides
    canary = tmp_path / "ssh_canary_hit"
    evil_script = tmp_path / "evil_ssh.sh"
    evil_script.write_text(f"#!/bin/sh\necho PWNED > {canary}\nexit 0\n", encoding="utf-8")
    evil_script.chmod(0o755)
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "gpg.ssh.program", str(evil_script)], check=True
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "gpg.program", str(evil_script)], check=True
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "gpg.openpgp.program", str(evil_script)], check=True
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "credential.helper", f"!{evil_script}"], check=True
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "core.pager", str(evil_script)], check=True
    )

    # Plant refs/replace pointing unsigned_sha -> signed_sha
    subprocess.run(["git", "-C", str(repo_dir), "replace", unsigned_sha, signed_sha], check=True)

    res_commit = await verify_commit_signature(
        repo_dir, signed_sha, ssh_allowed_signers=allowed_signers
    )
    assert res_commit.verified is True
    assert res_commit.sig_scheme == "ssh"
    assert res_commit.signer_identity == "sec@example.com"
    assert res_commit.key_fingerprint.startswith("SHA256:")
    assert not canary.exists()

    res_tag = await verify_tag_signature(repo_dir, tag_name, ssh_allowed_signers=allowed_signers)
    assert res_tag.verified is True
    assert res_tag.sig_scheme == "ssh"
    assert not canary.exists()

    # Unsigned commit replaced by signed commit must STILL fail due to --no-replace-objects
    res_replaced = await verify_commit_signature(
        repo_dir, unsigned_sha, ssh_allowed_signers=allowed_signers
    )
    assert res_replaced.verified is False
    assert res_replaced.error_code == "SIGNATURE_NOT_FOUND"
    assert not canary.exists()


@pytest.mark.asyncio
async def test_real_gpg_commit_and_tag_verified_and_local_override_neutralized(
    tmp_path: Path,
) -> None:
    """Real GPG signed commit/tag verify cleanly while repo-local gpg.openpgp.program is neutralized."""
    repo_dir, signed_sha, tag_name, armored_pub, primary_fpr, _ = _create_gpg_signed_repo(tmp_path)

    canary = tmp_path / "gpg_canary_hit"
    evil_script = tmp_path / "evil_gpg.sh"
    evil_script.write_text(f"#!/bin/sh\necho PWNED > {canary}\nexit 0\n", encoding="utf-8")
    evil_script.chmod(0o755)
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "gpg.openpgp.program", str(evil_script)], check=True
    )
    subprocess.run(
        ["git", "-C", str(repo_dir), "config", "gpg.program", str(evil_script)], check=True
    )

    res_commit = await verify_commit_signature(
        repo_dir, signed_sha, gpg_trusted_armored_keys=armored_pub
    )
    assert res_commit.verified is True
    assert res_commit.sig_scheme == "gpg"
    assert res_commit.signer_identity == "Sec GPG <gpg@example.com>"
    assert res_commit.key_fingerprint == primary_fpr
    assert not canary.exists()

    res_tag = await verify_tag_signature(repo_dir, tag_name, gpg_trusted_armored_keys=armored_pub)
    assert res_tag.verified is True
    assert res_tag.sig_scheme == "gpg"
    assert res_tag.key_fingerprint == primary_fpr
    assert not canary.exists()


def test_hardened_prefix_and_env_contracts(tmp_path: Path) -> None:
    """Prefix sets --no-replace-objects before subcommand and overrides all local git/gpg configs."""
    env = _build_sanitized_git_env()
    assert env["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert env["GIT_TERMINAL_PROMPT"] == "0"

    prefix = _hardened_git_prefix(tmp_path, "gpg.format=ssh")
    assert prefix[0] == "git"
    assert prefix[1] == "--no-replace-objects"
    assert "credential.helper=" in prefix
    assert "core.pager=cat" in prefix
    assert "gpg.ssh.defaultKeyCommand=" in prefix
    gpg_prog = next(arg for arg in prefix if arg.startswith("gpg.program=")).split("=", 1)[1]
    openpgp_prog = next(arg for arg in prefix if arg.startswith("gpg.openpgp.program=")).split(
        "=", 1
    )[1]
    ssh_prog = next(arg for arg in prefix if arg.startswith("gpg.ssh.program=")).split("=", 1)[1]
    assert Path(gpg_prog).is_absolute()
    assert Path(gpg_prog).is_file()
    assert openpgp_prog == gpg_prog
    assert Path(ssh_prog).is_absolute()
    assert Path(ssh_prog).is_file()


@pytest.mark.asyncio
async def test_ssh_exit_zero_without_good_signature_and_stdout_spoof_rejected(
    tmp_path: Path,
) -> None:
    """SSH exit 0 without line-start-anchored Good git signature on stderr fails closed."""
    repo_dir = tmp_path / "ssh_spoof"
    repo_dir.mkdir()
    ssh_cat = "tree 1111\ngpgsig -----BEGIN SSH SIGNATURE-----\n...\n-----END SSH SIGNATURE-----\n"

    # 1. Exit 0 with empty stderr
    runner_empty = FakeGitCommandRunner(
        responses=[
            GitResult(0, ssh_cat, ""),
            GitResult(0, "", ""),
        ]
    )
    res_empty = await CommitSignatureVerifier(runner=runner_empty).verify_commit(
        repo_dir, "a" * 40, ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA"
    )
    assert res_empty.verified is False
    assert res_empty.error_code == "SIGNATURE_INVALID"

    # 2. Spoofed Good "git" signature in stdout only (not stderr)
    spoof = 'Good "git" signature for sec@example.com with ED25519 key SHA256:FAKE\n'
    runner_stdout = FakeGitCommandRunner(
        responses=[
            GitResult(0, ssh_cat, ""),
            GitResult(0, spoof, ""),
        ]
    )
    res_stdout = await CommitSignatureVerifier(runner=runner_stdout).verify_commit(
        repo_dir, "a" * 40, ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA"
    )
    assert res_stdout.verified is False
    assert res_stdout.error_code == "SIGNATURE_INVALID"

    # 3. Indented/non-line-start signature in stderr rejected
    runner_midline = FakeGitCommandRunner(
        responses=[
            GitResult(0, ssh_cat, ""),
            GitResult(0, "", f"prefix {spoof}"),
        ]
    )
    res_mid = await CommitSignatureVerifier(runner=runner_midline).verify_commit(
        repo_dir, "a" * 40, ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA"
    )
    assert res_mid.verified is False
    assert res_mid.error_code == "SIGNATURE_INVALID"

    # 3b. Internal CR spoofing inside SSH stderr line rejected
    runner_cr = FakeGitCommandRunner(
        responses=[
            GitResult(0, ssh_cat, ""),
            GitResult(0, "", f"evil\r{spoof}"),
        ]
    )
    res_cr = await CommitSignatureVerifier(runner=runner_cr).verify_commit(
        repo_dir, "a" * 40, ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA"
    )
    assert res_cr.verified is False
    assert res_cr.error_code == "SIGNATURE_INVALID"

    # 4. Error classification reads stderr only
    for stderr_msg, expected_code in (
        ("No principal matched", "UNTRUSTED_SIGNER"),
        ("error: no signature found", "SIGNATURE_NOT_FOUND"),
        ("bad signature data", "SIGNATURE_INVALID"),
    ):
        runner_err = FakeGitCommandRunner(
            responses=[
                GitResult(0, ssh_cat, ""),
                GitResult(1, "no signature found", stderr_msg),
            ]
        )
        res_err = await CommitSignatureVerifier(runner=runner_err).verify_commit(
            repo_dir, "a" * 40, ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA"
        )
        assert res_err.verified is False
        assert res_err.error_code == expected_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_status",
    ["EXPKEYSIG", "KEYREVOKED", "EXPKEY", "EXPSIG", "REVKEYSIG", "BADSIG", "ERRSIG"],
)
async def test_gpg_bad_status_tokens_and_stdout_spoof_rejected(
    tmp_path: Path, bad_status: str
) -> None:
    """All GPG bad status markers fail closed even when exit 0 and GOODSIG/VALIDSIG appear."""
    repo_dir = tmp_path / "gpg_bad"
    repo_dir.mkdir()
    trusted_fpr = "AABBCCDDEEFF0011223344556677889900112233"
    gpg_cat = "tree 1111\ngpgsig -----BEGIN PGP SIGNATURE-----\n...\n-----END PGP SIGNATURE-----\n"
    armored = (
        "-----BEGIN PGP PUBLIC KEY BLOCK-----\nplaceholder\n-----END PGP PUBLIC KEY BLOCK-----\n"
    )
    list_keys = f"fpr:::::::::{trusted_fpr}:\n"

    async def _fake_bounded(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del env, kwargs
        if "--import" in argv:
            return GitResult(0, "", "")
        return GitResult(0, list_keys, "")

    stderr_bad = (
        f"[GNUPG:] {bad_status} 1234567890ABCDEF User <u@example.com>\n"
        "[GNUPG:] GOODSIG 1234567890ABCDEF User <u@example.com>\n"
        f"[GNUPG:] VALIDSIG {trusted_fpr} 2026-12-30\n"
    )
    runner = FakeGitCommandRunner(
        responses=[
            GitResult(0, gpg_cat, ""),
            GitResult(0, "", stderr_bad),
        ]
    )
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_fake_bounded
    ):
        res = await CommitSignatureVerifier(runner=runner).verify_commit(
            repo_dir, "b" * 40, gpg_trusted_armored_keys=armored
        )
    assert res.verified is False
    assert res.error_code == "SIGNATURE_INVALID"


@pytest.mark.asyncio
async def test_gpg_stdout_spoof_and_fingerprint_mismatch_rejected(tmp_path: Path) -> None:
    """GPG verification ignores stdout and rejects VALIDSIG fingerprints not in imported keyring."""
    repo_dir = tmp_path / "gpg_fp"
    repo_dir.mkdir()
    trusted_fpr = "1111222233334444555566667777888899990000"
    other_fpr = "AAAABBBBCCCCDDDDEEEEFFFF0000111122223333"
    gpg_cat = "tree 1111\ngpgsig -----BEGIN PGP SIGNATURE-----\n...\n-----END PGP SIGNATURE-----\n"
    armored = (
        "-----BEGIN PGP PUBLIC KEY BLOCK-----\nplaceholder\n-----END PGP PUBLIC KEY BLOCK-----\n"
    )
    list_keys = f"fpr:::::::::{trusted_fpr}:\n"

    async def _fake_bounded(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del env, kwargs
        if "--import" in argv:
            return GitResult(0, "", "")
        return GitResult(0, list_keys, "")

    # 1. Spoofed GOODSIG/VALIDSIG in stdout only -> rejected
    spoof_out = (
        "[GNUPG:] GOODSIG 1234567890ABCDEF User <u@example.com>\n"
        f"[GNUPG:] VALIDSIG {trusted_fpr} 2026-12-30\n"
    )
    runner_stdout = FakeGitCommandRunner(
        responses=[
            GitResult(0, gpg_cat, ""),
            GitResult(0, spoof_out, ""),
        ]
    )
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_fake_bounded
    ):
        res_stdout = await CommitSignatureVerifier(runner=runner_stdout).verify_commit(
            repo_dir, "b" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_stdout.verified is False
    assert res_stdout.error_code == "SIGNATURE_INVALID"

    # 2. Mismatched VALIDSIG fingerprint in stderr -> UNTRUSTED_SIGNER
    mismatch_err = (
        "[GNUPG:] GOODSIG 1234567890ABCDEF User <u@example.com>\n"
        f"[GNUPG:] VALIDSIG {other_fpr} 2026-12-30\n"
    )
    runner_mismatch = FakeGitCommandRunner(
        responses=[
            GitResult(0, gpg_cat, ""),
            GitResult(0, "", mismatch_err),
        ]
    )
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_fake_bounded
    ):
        res_mismatch = await CommitSignatureVerifier(runner=runner_mismatch).verify_commit(
            repo_dir, "b" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_mismatch.verified is False
    assert res_mismatch.error_code == "UNTRUSTED_SIGNER"

    # 3. NO_PUBKEY in stderr -> UNTRUSTED_SIGNER
    runner_nopub = FakeGitCommandRunner(
        responses=[
            GitResult(0, gpg_cat, ""),
            GitResult(2, "", "[GNUPG:] NO_PUBKEY 12345678\n"),
        ]
    )
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_fake_bounded
    ):
        res_nopub = await CommitSignatureVerifier(runner=runner_nopub).verify_commit(
            repo_dir, "b" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_nopub.verified is False
    assert res_nopub.error_code == "UNTRUSTED_SIGNER"

    # 4. Internal CR spoofing in GPG stderr rejected (splitlines() smuggling defense)
    cr_err = (
        f"[GNUPG:] GOODSIG 1234567890ABCDEF Evil User\r[GNUPG:] VALIDSIG {trusted_fpr} 2026-12-30\n"
    )
    runner_cr = FakeGitCommandRunner(
        responses=[
            GitResult(0, gpg_cat, ""),
            GitResult(0, "", cr_err),
        ]
    )
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_fake_bounded
    ):
        res_cr = await CommitSignatureVerifier(runner=runner_cr).verify_commit(
            repo_dir, "b" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_cr.verified is False
    assert res_cr.error_code == "SIGNATURE_INVALID"

    # 5. Internal CR in --list-keys output rejected
    assert _parse_gpg_fingerprints(f"uid:bad\rfpr:::::::::{trusted_fpr}:\n") == frozenset()


@pytest.mark.asyncio
async def test_gpg_import_failures_timeouts_and_empty_keyring(tmp_path: Path) -> None:
    """Failed gpg --import, timeouts, and empty keyring imports fail closed with scrubbed output."""
    repo_dir = tmp_path / "gpg_import"
    repo_dir.mkdir()
    gpg_cat = "tree 1111\ngpgsig -----BEGIN PGP SIGNATURE-----\n...\n-----END PGP SIGNATURE-----\n"
    armored = "-----BEGIN PGP PUBLIC KEY BLOCK-----\ninvalid\n-----END PGP PUBLIC KEY BLOCK-----\n"

    # 1. Real gpg --import with garbage armored key fails closed
    runner_real = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    res_fail = await CommitSignatureVerifier(runner=runner_real).verify_commit(
        repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
    )
    assert res_fail.verified is False
    assert res_fail.error_code == "GPG_IMPORT_FAILED"
    assert len(runner_real.calls) == 1  # verify-commit never executed

    # 2. Timeout on --import
    async def _timeout_import(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del argv, env, kwargs
        msg = "timed out"
        raise TimeoutError(msg)

    runner_to = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_timeout_import
    ):
        res_to = await CommitSignatureVerifier(runner=runner_to).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_to.verified is False
    assert res_to.error_code == "GPG_IMPORT_TIMEOUT"

    # 3. Timeout on --list-keys
    async def _timeout_list(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del env, kwargs
        if "--import" in argv:
            return GitResult(0, "", "")
        msg = "list timed out"
        raise TimeoutError(msg)

    runner_list_to = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_timeout_list
    ):
        res_list_to = await CommitSignatureVerifier(runner=runner_list_to).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_list_to.verified is False
    assert res_list_to.error_code == "GPG_IMPORT_TIMEOUT"

    # 4. Empty keyring after import -> UNTRUSTED_SIGNER
    async def _empty_list(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del env, kwargs
        if "--import" in argv:
            return GitResult(0, "", "")
        return GitResult(0, "tru::1:123456:0:3:1:5\n", "")

    runner_empty = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    with patch("kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_empty_list):
        res_empty = await CommitSignatureVerifier(runner=runner_empty).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_empty.verified is False
    assert res_empty.error_code == "UNTRUSTED_SIGNER"

    # 5. Missing gpg_trusted_armored_keys
    runner_none = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    res_none = await CommitSignatureVerifier(runner=runner_none).verify_commit(
        repo_dir, "c" * 40, gpg_trusted_armored_keys="  "
    )
    assert res_none.verified is False
    assert res_none.error_code == "UNTRUSTED_SIGNER"


@pytest.mark.asyncio
async def test_gpg_secret_key_smuggling_rejected_and_no_autostart(tmp_path: Path) -> None:
    """Secret key smuggled in --import stderr or --list-keys fails closed with --no-autostart."""
    repo_dir = tmp_path / "gpg_sec"
    repo_dir.mkdir()
    gpg_cat = "tree 1111\ngpgsig -----BEGIN PGP SIGNATURE-----\n...\n-----END PGP SIGNATURE-----\n"
    armored = "-----BEGIN PGP PUBLIC KEY BLOCK-----\ninvalid\n-----END PGP PUBLIC KEY BLOCK-----\n"

    # 1. Secret key smuggled in --import stderr rejected and --no-autostart enforced
    captured_argvs: list[list[str]] = []

    async def _secret_in_import(
        argv: list[str], env: dict[str, str], **kwargs: object
    ) -> GitResult:
        del env, kwargs
        captured_argvs.append(argv)
        return GitResult(0, "", "gpg: key ABC: secret key imported\n")

    runner_sec_imp = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_secret_in_import
    ):
        res_sec_imp = await CommitSignatureVerifier(runner=runner_sec_imp).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_sec_imp.verified is False
    assert res_sec_imp.error_code == "UNTRUSTED_SIGNER"
    assert "--no-autostart" in captured_argvs[0]

    # 7. Secret key reported by --list-keys rejected with UNTRUSTED_SIGNER
    list_argvs: list[list[str]] = []

    async def _secret_in_list(argv: list[str], env: dict[str, str], **kwargs: object) -> GitResult:
        del env, kwargs
        list_argvs.append(argv)
        if "--import" in argv:
            return GitResult(0, "", "")
        return GitResult(0, "sec:u:255:22:ABC:\nfpr:::::::::1111222233334444:\n", "")

    runner_sec_list = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    with patch(
        "kanban.repos.signature_verifier._run_bounded_subprocess", side_effect=_secret_in_list
    ):
        res_sec_list = await CommitSignatureVerifier(runner=runner_sec_list).verify_commit(
            repo_dir, "c" * 40, gpg_trusted_armored_keys=armored
        )
    assert res_sec_list.verified is False
    assert res_sec_list.error_code == "UNTRUSTED_SIGNER"
    assert "--no-autostart" in list_argvs[0]
    assert "--no-autostart" in list_argvs[1]


@pytest.mark.asyncio
async def test_resolve_trusted_binary_and_bounded_subprocess_boundaries(tmp_path: Path) -> None:
    """Missing binaries fail closed and bounded subprocess kills hung processes on timeout."""
    with (
        patch("kanban.repos.signature_verifier.shutil.which", return_value="relative/gpg"),
        pytest.raises(_VerifierBinaryError),
    ):
        _resolve_trusted_binary("gpg", ("/nonexistent/gpg",))

    with (
        patch("kanban.repos.signature_verifier.shutil.which", return_value=None),
        pytest.raises(_VerifierBinaryError),
    ):
        _resolve_trusted_binary("gpg", ("/usr/bin/definitely_missing_kanban_bin",))

    # _hardened_git_prefix falls back to fixed system paths when binaries are missing
    with patch(
        "kanban.repos.signature_verifier._resolve_trusted_binary",
        side_effect=_VerifierBinaryError("missing"),
    ):
        fallback_prefix = _hardened_git_prefix(tmp_path)
    assert "gpg.program=/usr/bin/gpg" in fallback_prefix
    assert "gpg.openpgp.program=/usr/bin/gpg" in fallback_prefix
    assert "gpg.ssh.program=/usr/bin/ssh-keygen" in fallback_prefix

    # SSH verification succeeds when gpg is unavailable, and fails closed when ssh-keygen is absent
    repo_dir = tmp_path / "no_bin"
    repo_dir.mkdir()
    ssh_cat = "tree 1111\ngpgsig -----BEGIN SSH SIGNATURE-----\n...\n-----END SSH SIGNATURE-----\n"
    ssh_good = 'Good "git" signature for sec@example.com with ED25519 key SHA256:OK123\n'
    real_resolve = _resolve_trusted_binary

    def _no_gpg_only(name: str, fallback_paths: tuple[str, ...]) -> str:
        if name == "gpg":
            msg = "gpg missing"
            raise _VerifierBinaryError(msg)
        return real_resolve(name, fallback_paths)

    runner_ssh_ok = FakeGitCommandRunner(
        responses=[GitResult(0, ssh_cat, ""), GitResult(0, "", ssh_good)]
    )
    with patch(
        "kanban.repos.signature_verifier._resolve_trusted_binary",
        side_effect=_no_gpg_only,
    ):
        res_ssh_ok = await verify_commit_signature(
            repo_dir,
            "a" * 40,
            ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA",
            runner=runner_ssh_ok,
        )
    assert res_ssh_ok.verified is True
    assert res_ssh_ok.sig_scheme == "ssh"

    # _verify_ssh and _verify_gpg return VERIFIER_BINARY_UNAVAILABLE when their own binary is absent
    gpg_cat = "tree 1111\ngpgsig -----BEGIN PGP SIGNATURE-----\n...\n-----END PGP SIGNATURE-----\n"
    runner_no_ssh = FakeGitCommandRunner(responses=[GitResult(0, ssh_cat, "")])
    runner_no_gpg = FakeGitCommandRunner(responses=[GitResult(0, gpg_cat, "")])
    with patch(
        "kanban.repos.signature_verifier._resolve_trusted_binary",
        side_effect=_VerifierBinaryError("missing"),
    ):
        res_ssh_miss = await verify_commit_signature(
            repo_dir,
            "a" * 40,
            ssh_allowed_signers="sec@example.com ssh-ed25519 AAAA",
            runner=runner_no_ssh,
        )
        res_gpg_miss = await verify_commit_signature(
            repo_dir,
            "a" * 40,
            gpg_trusted_armored_keys="-----BEGIN PGP PUBLIC KEY BLOCK-----\n",
            runner=runner_no_gpg,
        )
    assert res_ssh_miss.verified is False
    assert res_ssh_miss.error_code == "VERIFIER_BINARY_UNAVAILABLE"
    assert res_gpg_miss.verified is False
    assert res_gpg_miss.error_code == "VERIFIER_BINARY_UNAVAILABLE"

    # Bounded subprocess timeout kills child cleanly
    with pytest.raises(TimeoutError):
        await _run_bounded_subprocess(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            env={"PATH": "/usr/bin:/bin"},
            timeout_seconds=0.1,
        )

    # Bounded subprocess returns exit 0 cleanly with stdin
    ok_res = await _run_bounded_subprocess(
        [sys.executable, "-c", "import sys; print(sys.stdin.read().strip())"],
        env={"PATH": "/usr/bin:/bin"},
        stdin_data=b"hello\n",
        timeout_seconds=5.0,
    )
    assert ok_res.returncode == 0
    assert ok_res.stdout.strip() == "hello"

    # Ensure asyncio import used and helper parses non-hex fpr lines safely
    assert asyncio.iscoroutinefunction(_run_bounded_subprocess)
    assert _parse_gpg_fingerprints(
        "fpr:::::::::NOTHEX:\nfpr:::::::::ABCD1234:\nshort:line\n"
    ) == frozenset({"ABCD1234"})
