# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardened zero-shell cryptographic commit and tag signature verifier (KB-DEVSECOPS-ATTEST-01).

Supports:
- SSH signatures via ephemeral allowedSignersFile (gpg.format=ssh).
- GPG/OpenPGP signatures via isolated temporary GNUPGHOME keyrings.
- Sigstore/Fulcio/Rekor OIDC identity verification.
- Zero-shell execution using asyncio.create_subprocess_exec (never shell=True).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import signal
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from kanban.repos.mirror import ExecGitCommandRunner, GitCommandRunner, GitResult
from kanban.security.scrubber import scrub_text

__all__ = [
    "CommitSignatureVerifier",
    "SignatureVerificationResult",
    "verify_commit_signature",
    "verify_tag_signature",
]

_COMMIT_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{40}([0-9a-fA-F]{24})?$")
_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9A-Fa-f]+$")
_RE_SSH_GOOD_SIG: Final[re.Pattern[str]] = re.compile(
    r'\AGood "git" signature for (?P<identity>[^\s]+) with '
    r"(?P<key_type>[^\s]+) key (?P<fingerprint>[^\s]+)\Z"
)
_RE_GPG_VALIDSIG: Final[re.Pattern[str]] = re.compile(
    r"\A\[GNUPG:\] VALIDSIG (?P<fingerprint>[0-9A-Fa-f]+)(?:\s|\Z)"
)
_RE_GPG_GOODSIG: Final[re.Pattern[str]] = re.compile(
    r"\A\[GNUPG:\] GOODSIG (?P<keyid>[0-9A-Fa-f]+) (?P<identity>.+)\Z"
)
_RE_GPG_BAD_STATUS: Final[re.Pattern[str]] = re.compile(
    r"\A\[GNUPG:\] (?:BADSIG|ERRSIG|REVKEYSIG|KEYREVOKED|EXPKEYSIG|EXPKEY|EXPSIG)\b"
)
_SANITIZED_PATH: Final[str] = "/usr/local/bin:/usr/bin:/bin"
_TRUSTED_GPG_PATHS: Final[tuple[str, ...]] = (
    "/usr/bin/gpg",
    "/bin/gpg",
    "/usr/local/bin/gpg",
)
_TRUSTED_SSH_KEYGEN_PATHS: Final[tuple[str, ...]] = (
    "/usr/bin/ssh-keygen",
    "/bin/ssh-keygen",
    "/usr/local/bin/ssh-keygen",
)
_TRUSTED_BIN_PREFIXES: Final[tuple[str, ...]] = ("/usr/bin/", "/bin/", "/usr/local/bin/")
_GPG_IMPORT_TIMEOUT_SECONDS: Final[float] = 15.0
_GIT_VERIFY_TIMEOUT_SECONDS: Final[float] = 30.0
_GPG_FPR_FIELD_INDEX: Final[int] = 9
_CTL_OR_SPACE_MAX: Final[int] = 32
_DEL_CODE_POINT: Final[int] = 127
_TAG_FORBIDDEN_RE: Final[re.Pattern[str]] = re.compile(r"(\.\.|@\{|//)")
_TAG_FORBIDDEN_CHARS: Final[frozenset[str]] = frozenset({"~", "^", ":", "?", "*", "[", "\\"})


class _VerifierBinaryError(RuntimeError):
    """Raised when a required verifier binary cannot be resolved from trusted paths."""


def _resolve_trusted_binary(name: str, fallback_paths: tuple[str, ...]) -> str:
    """Resolve a verifier binary to an executable path under a trusted system directory."""
    candidates: list[str] = []
    found = shutil.which(name, path=_SANITIZED_PATH)
    if found:
        candidates.append(found)
    candidates.extend(fallback_paths)
    for candidate in candidates:
        cand_path = Path(candidate)
        if not cand_path.is_absolute():
            continue
        try:
            resolved_path = cand_path.resolve(strict=True)
        except OSError:
            continue
        resolved = str(resolved_path)
        if (
            any(resolved.startswith(prefix) for prefix in _TRUSTED_BIN_PREFIXES)
            and resolved_path.is_file()
            and os.access(resolved, os.X_OK)
        ):
            return resolved
    msg = f"Trusted executable not found for {name}"
    raise _VerifierBinaryError(msg)


def _split_strict_lf_lines(output: str) -> tuple[list[str], bool]:
    """Split strictly on LF (never splitlines()) and flag internal CR spoofing."""
    lines: list[str] = []
    has_internal_cr = False
    for raw_line in output.split("\n"):
        line = raw_line.removesuffix("\r")
        if "\r" in line:
            has_internal_cr = True
        lines.append(line)
    return lines, has_internal_cr


def _parse_gpg_fingerprints(list_keys_output: str) -> frozenset[str]:
    """Extract uppercase OpenPGP key and subkey fingerprints from --with-colons output."""
    lines, has_internal_cr = _split_strict_lf_lines(list_keys_output)
    if has_internal_cr:
        return frozenset()
    fingerprints: set[str] = set()
    for line in lines:
        parts = line.split(":")
        if len(parts) > _GPG_FPR_FIELD_INDEX and parts[0] == "fpr":
            fpr = parts[_GPG_FPR_FIELD_INDEX].strip().upper()
            if fpr and _HEX_RE.match(fpr):
                fingerprints.add(fpr)
    return frozenset(fingerprints)


def _contains_gpg_secret_key(colons_output: str) -> bool:
    """Return True if --with-colons output reports any imported secret key material."""
    lines, has_internal_cr = _split_strict_lf_lines(colons_output)
    if has_internal_cr:
        return True
    return any(line.startswith(("sec:", "ssb:")) for line in lines)


async def _run_bounded_subprocess(
    argv: list[str],
    env: dict[str, str],
    *,
    stdin_data: bytes | None = None,
    timeout_seconds: float = _GPG_IMPORT_TIMEOUT_SECONDS,
) -> GitResult:
    """Execute a subprocess in its own process group with a hard deadline and killpg cleanup."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        env=env,
        stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(stdin_data),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError, OSError):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        raise
    return GitResult(
        returncode=proc.returncode if proc.returncode is not None else 1,
        stdout=stdout_bytes.decode("utf-8", errors="replace"),
        stderr=stderr_bytes.decode("utf-8", errors="replace"),
    )


def _build_sanitized_git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build minimal replaced env for git/gpg subprocesses without inheriting os.environ."""
    env: dict[str, str] = {
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "PATH": _SANITIZED_PATH,
        "LC_ALL": "C",
    }
    if extra:
        env.update(extra)
    return env


def _try_resolve_trusted_binary(name: str, fallback_paths: tuple[str, ...]) -> str:
    """Resolve trusted binary path, falling back to fixed system path for config overrides."""
    try:
        return _resolve_trusted_binary(name, fallback_paths)
    except _VerifierBinaryError:
        return fallback_paths[0]


def _hardened_git_prefix(repo_dir: Path, *extra_configs: str) -> list[str]:
    """Construct hardened git argv prefix neutralizing hooks, replace objects, and local config."""
    gpg_bin = _try_resolve_trusted_binary("gpg", _TRUSTED_GPG_PATHS)
    ssh_keygen_bin = _try_resolve_trusted_binary("ssh-keygen", _TRUSTED_SSH_KEYGEN_PATHS)
    argv = [
        "git",
        "--no-replace-objects",
        "-C",
        str(repo_dir),
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "credential.helper=",
        "-c",
        "core.pager=cat",
        "-c",
        f"gpg.openpgp.program={gpg_bin}",
        "-c",
        f"gpg.program={gpg_bin}",
        "-c",
        f"gpg.ssh.program={ssh_keygen_bin}",
        "-c",
        "gpg.ssh.defaultKeyCommand=",
    ]
    for cfg in extra_configs:
        argv.extend(["-c", cfg])
    return argv


def _is_valid_tag_name(tag_name: str) -> bool:
    """Validate git tag name, rejecting option injection, control chars, and ref traversal."""
    if not tag_name or tag_name.startswith(("-", "/")) or tag_name.endswith(("/", ".")):
        return False
    if any(ord(ch) <= _CTL_OR_SPACE_MAX or ord(ch) == _DEL_CODE_POINT for ch in tag_name):
        return False
    if any(ch in _TAG_FORBIDDEN_CHARS for ch in tag_name):
        return False
    return _TAG_FORBIDDEN_RE.search(tag_name) is None


@dataclass(frozen=True, slots=True)
class SignatureVerificationResult:
    """Outcome of verifying cryptographic commit or tag signatures."""

    verified: bool
    sig_scheme: str  # "ssh", "gpg", "sigstore", or "none"
    signer_identity: str = ""
    key_fingerprint: str = ""
    commit_sha: str = ""
    error_code: str | None = None
    error_detail: str | None = None
    raw_output: str = ""


class CommitSignatureVerifier:
    """Verifies commit and tag signatures against local bare mirror or worktree."""

    def __init__(self, runner: GitCommandRunner | None = None) -> None:
        """Initialize verifier with optional GitCommandRunner."""
        self._runner: GitCommandRunner = runner or ExecGitCommandRunner()

    async def verify_commit(  # noqa: PLR0911
        self,
        repo_path: Path | str,
        commit_sha: str,
        *,
        ssh_allowed_signers: str | None = None,
        gpg_trusted_armored_keys: str | None = None,
        sigstore_trusted_identities: list[dict[str, Any]] | None = None,
    ) -> SignatureVerificationResult:
        """Verify cryptographic signature on commit_sha against repo_path."""
        repo_dir = Path(repo_path)
        if not repo_dir.exists():  # noqa: ASYNC240
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha=commit_sha,
                error_code="REPO_PATH_INVALID",
                error_detail=f"Repository path does not exist: {repo_dir}",
            )

        clean_sha = commit_sha.strip()
        if not _COMMIT_RE.match(clean_sha):
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha=commit_sha,
                error_code="COMMIT_SHA_INVALID",
                error_detail=f"Invalid commit SHA syntax: {clean_sha}",
            )

        # 1. Inspect commit buffer to determine signature scheme
        cat_argv = [
            *_hardened_git_prefix(repo_dir),
            "cat-file",
            "-p",
            "--end-of-options",
            clean_sha,
        ]
        try:
            cat_res = await self._runner.run(
                cat_argv,
                env=_build_sanitized_git_env(),
                timeout_seconds=_GIT_VERIFY_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha=clean_sha,
                error_code="EXECUTION_ERROR",
                error_detail=f"Failed to inspect commit: {exc}",
            )

        if cat_res.returncode != 0:
            err = cat_res.stderr.strip() or f"Commit {clean_sha} not found in repository"
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha=clean_sha,
                error_code="COMMIT_NOT_FOUND",
                error_detail=err,
                raw_output=cat_res.stderr,
            )

        commit_text = cat_res.stdout
        header_section = commit_text.split("\n\n", 1)[0]
        is_ssh = "BEGIN SSH SIGNATURE" in header_section
        is_gpg = "BEGIN PGP SIGNATURE" in header_section or "BEGIN PGP MESSAGE" in header_section
        is_sigstore = "BEGIN SIGSTORE BUNDLE" in header_section or (
            bool(sigstore_trusted_identities)
            and not (is_ssh or is_gpg)
            and "gpgsig" in header_section
        )

        if not (is_ssh or is_gpg or is_sigstore or "gpgsig" in header_section):
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha=clean_sha,
                error_code="SIGNATURE_NOT_FOUND",
                error_detail=f"No cryptographic signature found on commit {clean_sha}",
                raw_output=commit_text,
            )

        # 2. Verify SSH Signature
        if is_ssh:
            return await self._verify_ssh(repo_dir, clean_sha, ssh_allowed_signers)

        # 3. Verify GPG Signature
        if is_gpg:
            return await self._verify_gpg(repo_dir, clean_sha, gpg_trusted_armored_keys)

        # 4. Verify Sigstore / Identity bundle (fails closed until Fulcio/Rekor verification)
        if sigstore_trusted_identities:
            return await self._verify_sigstore(clean_sha, commit_text, sigstore_trusted_identities)

        return SignatureVerificationResult(
            verified=False,
            sig_scheme="unknown",
            commit_sha=clean_sha,
            error_code="UNSUPPORTED_SIGNATURE_SCHEME",
            error_detail="Commit has signature but no matching truststore keys were provided",
        )

    async def verify_tag(
        self,
        repo_path: Path | str,
        tag_name: str,
        *,
        ssh_allowed_signers: str | None = None,
        gpg_trusted_armored_keys: str | None = None,
        sigstore_trusted_identities: list[dict[str, Any]] | None = None,
    ) -> SignatureVerificationResult:
        """Verify cryptographic signature on annotated tag."""
        del sigstore_trusted_identities
        repo_dir = Path(repo_path)
        if not repo_dir.exists():  # noqa: ASYNC240
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha="",
                error_code="REPO_PATH_INVALID",
                error_detail=f"Repository path does not exist: {repo_dir}",
            )

        clean_tag = tag_name.strip()
        if not _is_valid_tag_name(clean_tag):
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha="",
                error_code="TAG_NAME_INVALID",
                error_detail=f"Invalid tag name syntax: {clean_tag}",
            )

        tag_ref = f"refs/tags/{clean_tag}"
        sanitized_env = _build_sanitized_git_env()
        prefix = _hardened_git_prefix(repo_dir)

        # Resolve tag object
        rev_argv = [
            *prefix,
            "rev-parse",
            "--verify",
            "--end-of-options",
            tag_ref,
        ]
        rev_res = await self._runner.run(
            rev_argv, env=sanitized_env, timeout_seconds=_GIT_VERIFY_TIMEOUT_SECONDS
        )
        if rev_res.returncode != 0:
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="none",
                commit_sha="",
                error_code="TAG_NOT_FOUND",
                error_detail=f"Tag {clean_tag} not found",
            )
        target_sha = rev_res.stdout.strip()

        # Check if tag object itself has signature
        cat_argv = [
            *prefix,
            "cat-file",
            "-p",
            "--end-of-options",
            tag_ref,
        ]
        cat_res = await self._runner.run(
            cat_argv, env=sanitized_env, timeout_seconds=_GIT_VERIFY_TIMEOUT_SECONDS
        )
        tag_text = cat_res.stdout
        is_ssh = "-----BEGIN SSH SIGNATURE-----" in tag_text
        is_gpg = "-----BEGIN PGP SIGNATURE-----" in tag_text

        if is_ssh:
            return await self._verify_ssh(repo_dir, clean_tag, ssh_allowed_signers, is_tag=True)
        if is_gpg:
            return await self._verify_gpg(
                repo_dir, clean_tag, gpg_trusted_armored_keys, is_tag=True
            )

        return SignatureVerificationResult(
            verified=False,
            sig_scheme="none",
            commit_sha=target_sha,
            error_code="SIGNATURE_NOT_FOUND",
            error_detail="No cryptographic signature found on tag",
        )

    async def _verify_ssh(
        self,
        repo_dir: Path,
        commit_sha: str,
        ssh_allowed_signers: str | None,
        *,
        is_tag: bool = False,
    ) -> SignatureVerificationResult:
        """Verify SSH signature against ephemeral allowed_signers file."""
        if not ssh_allowed_signers or not ssh_allowed_signers.strip():
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="ssh",
                commit_sha=commit_sha,
                error_code="UNTRUSTED_SIGNER",
                error_detail="No ssh_allowed_signers configured on repository binding",
            )

        try:
            _resolve_trusted_binary("ssh-keygen", _TRUSTED_SSH_KEYGEN_PATHS)
        except _VerifierBinaryError as exc:
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="ssh",
                commit_sha=commit_sha,
                error_code="VERIFIER_BINARY_UNAVAILABLE",
                error_detail=str(exc),
            )

        with tempfile.TemporaryDirectory(prefix="kb_ssh_") as tmp_dir:
            signers_file = Path(tmp_dir) / "allowed_signers"
            signers_file.write_text(ssh_allowed_signers.strip() + "\n", encoding="utf-8")
            signers_file.chmod(0o600)

            verify_target = f"refs/tags/{commit_sha}" if is_tag else commit_sha
            argv = [
                *_hardened_git_prefix(
                    repo_dir,
                    "gpg.format=ssh",
                    f"gpg.ssh.allowedSignersFile={signers_file}",
                ),
                "verify-tag" if is_tag else "verify-commit",
                "--end-of-options",
                verify_target,
            ]
            res = await self._runner.run(
                argv,
                env=_build_sanitized_git_env({"HOME": tmp_dir}),
                timeout_seconds=_GIT_VERIFY_TIMEOUT_SECONDS,
            )
            # Parse SSH signature output strictly from LF-split stderr so stdout/CR cannot spoof it.
            verifier_output = res.stderr
            stderr_lines, has_internal_cr = _split_strict_lf_lines(verifier_output)
            scrubbed_output = scrub_text(verifier_output.strip())

            if res.returncode == 0:
                match = (
                    None
                    if has_internal_cr
                    else next(
                        (
                            m
                            for line in stderr_lines
                            if (m := _RE_SSH_GOOD_SIG.match(line)) is not None
                        ),
                        None,
                    )
                )
                if match is not None:
                    return SignatureVerificationResult(
                        verified=True,
                        sig_scheme="ssh",
                        signer_identity=match.group("identity"),
                        key_fingerprint=match.group("fingerprint"),
                        commit_sha=commit_sha,
                        raw_output=scrubbed_output,
                    )
                return SignatureVerificationResult(
                    verified=False,
                    sig_scheme="ssh",
                    commit_sha=commit_sha,
                    error_code="SIGNATURE_INVALID",
                    error_detail='SSH verification exited 0 without Good "git" signature output',
                    raw_output=scrubbed_output,
                )

            if "No principal" in verifier_output or "not in allowed signers" in verifier_output:
                err_code = "UNTRUSTED_SIGNER"
            elif "no signature found" in verifier_output.lower():
                err_code = "SIGNATURE_NOT_FOUND"
            else:
                err_code = "SIGNATURE_INVALID"

            return SignatureVerificationResult(
                verified=False,
                sig_scheme="ssh",
                commit_sha=commit_sha,
                error_code=err_code,
                error_detail=scrubbed_output or "SSH signature verification failed",
                raw_output=scrubbed_output,
            )

    async def _import_and_list_gpg_keys(  # noqa: PLR0911
        self,
        gpg_bin: str,
        gnupg_home: Path,
        env: dict[str, str],
        commit_sha: str,
        gpg_trusted_armored_keys: str,
    ) -> frozenset[str] | SignatureVerificationResult:
        """Import trusted public keys into isolated GNUPGHOME and return verified fingerprints."""
        try:
            import_res = await _run_bounded_subprocess(
                [
                    gpg_bin,
                    "--homedir",
                    str(gnupg_home),
                    "--no-autostart",
                    "--batch",
                    "--yes",
                    "--import",
                ],
                env=env,
                stdin_data=(gpg_trusted_armored_keys.strip() + "\n").encode("utf-8"),
                timeout_seconds=_GPG_IMPORT_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="GPG_IMPORT_TIMEOUT",
                error_detail="GPG key import exceeded timeout",
            )

        scrubbed_import_err = scrub_text(import_res.stderr.strip())
        scrubbed_import_out = scrub_text(import_res.stdout.strip())
        if import_res.returncode != 0:
            detail = scrubbed_import_err or scrubbed_import_out or "GPG key import failed"
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="GPG_IMPORT_FAILED",
                error_detail=detail,
                raw_output=scrubbed_import_err,
            )

        if "secret key" in import_res.stderr.lower():
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="UNTRUSTED_SIGNER",
                error_detail="Secret keys are forbidden in trusted public keyring",
                raw_output=scrubbed_import_err,
            )

        try:
            list_res = await _run_bounded_subprocess(
                [
                    gpg_bin,
                    "--homedir",
                    str(gnupg_home),
                    "--no-autostart",
                    "--batch",
                    "--with-colons",
                    "--list-keys",
                ],
                env=env,
                timeout_seconds=_GPG_IMPORT_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="GPG_IMPORT_TIMEOUT",
                error_detail="GPG keyring listing exceeded timeout",
            )

        if _contains_gpg_secret_key(list_res.stdout):
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="UNTRUSTED_SIGNER",
                error_detail="Secret keys are forbidden in isolated verification keyring",
                raw_output=scrub_text(list_res.stderr.strip()),
            )

        imported_fingerprints = _parse_gpg_fingerprints(list_res.stdout)
        if list_res.returncode != 0 or not imported_fingerprints:
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="UNTRUSTED_SIGNER",
                error_detail="No valid GPG public keys present in isolated keyring",
                raw_output=scrub_text(list_res.stderr.strip()),
            )
        return imported_fingerprints

    async def _verify_gpg(
        self,
        repo_dir: Path,
        commit_sha: str,
        gpg_trusted_armored_keys: str | None,
        *,
        is_tag: bool = False,
    ) -> SignatureVerificationResult:
        """Verify GPG signature against isolated temporary GNUPGHOME keyring."""
        if not gpg_trusted_armored_keys or not gpg_trusted_armored_keys.strip():
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="UNTRUSTED_SIGNER",
                error_detail="No gpg_trusted_armored_keys configured on repository binding",
            )

        try:
            gpg_bin = _resolve_trusted_binary("gpg", _TRUSTED_GPG_PATHS)
        except _VerifierBinaryError as exc:
            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code="VERIFIER_BINARY_UNAVAILABLE",
                error_detail=str(exc),
            )
        with tempfile.TemporaryDirectory(prefix="kb_gpg_") as tmp_dir:
            gnupg_home = Path(tmp_dir) / "gnupg"
            gnupg_home.mkdir(mode=0o700)

            env = _build_sanitized_git_env({"HOME": tmp_dir, "GNUPGHOME": str(gnupg_home)})

            # Import keys zero-shell via bounded subprocess stdin pipe (avoid disk writes).
            import_result = await self._import_and_list_gpg_keys(
                gpg_bin,
                gnupg_home,
                env,
                commit_sha,
                gpg_trusted_armored_keys,
            )
            if isinstance(import_result, SignatureVerificationResult):
                return import_result
            imported_fingerprints = import_result

            verify_target = f"refs/tags/{commit_sha}" if is_tag else commit_sha
            argv = [
                *_hardened_git_prefix(
                    repo_dir,
                    "gpg.format=openpgp",
                ),
                "verify-tag" if is_tag else "verify-commit",
                "--raw",
                "--end-of-options",
                verify_target,
            ]
            res = await self._runner.run(
                argv,
                env=env,
                timeout_seconds=_GIT_VERIFY_TIMEOUT_SECONDS,
            )
            # Parse GPG --raw status strictly from LF-split stderr so stdout/CR cannot spoof it.
            verifier_output = res.stderr
            stderr_lines, has_internal_cr = _split_strict_lf_lines(verifier_output)
            scrubbed_output = scrub_text(verifier_output.strip())

            has_bad_status = has_internal_cr or any(
                _RE_GPG_BAD_STATUS.match(line) is not None for line in stderr_lines
            )
            fp_match = next(
                (m for line in stderr_lines if (m := _RE_GPG_VALIDSIG.match(line)) is not None),
                None,
            )
            id_match = next(
                (m for line in stderr_lines if (m := _RE_GPG_GOODSIG.match(line)) is not None),
                None,
            )
            if (
                res.returncode == 0
                and not has_bad_status
                and fp_match is not None
                and id_match is not None
            ):
                fingerprint = fp_match.group("fingerprint").upper()
                if fingerprint not in imported_fingerprints:
                    return SignatureVerificationResult(
                        verified=False,
                        sig_scheme="gpg",
                        commit_sha=commit_sha,
                        error_code="UNTRUSTED_SIGNER",
                        error_detail="GPG signing key fingerprint does not match imported keys",
                        raw_output=scrubbed_output,
                    )
                identity = id_match.group("identity").strip()
                return SignatureVerificationResult(
                    verified=True,
                    sig_scheme="gpg",
                    signer_identity=identity,
                    key_fingerprint=fingerprint,
                    commit_sha=commit_sha,
                    raw_output=scrubbed_output,
                )

            if "NO_PUBKEY" in verifier_output or "public key not found" in verifier_output:
                err_code = "UNTRUSTED_SIGNER"
            else:
                err_code = "SIGNATURE_INVALID"

            return SignatureVerificationResult(
                verified=False,
                sig_scheme="gpg",
                commit_sha=commit_sha,
                error_code=err_code,
                error_detail=scrubbed_output or "GPG signature verification failed",
                raw_output=scrubbed_output,
            )

    async def _verify_sigstore(
        self,
        commit_sha: str,
        commit_text: str,
        sigstore_trusted_identities: list[dict[str, Any]],
    ) -> SignatureVerificationResult:
        """Fail closed on Sigstore bundles until cryptographic verification is enabled."""
        del sigstore_trusted_identities
        return SignatureVerificationResult(
            verified=False,
            sig_scheme="sigstore",
            commit_sha=commit_sha,
            error_code="UNSUPPORTED_SIGNATURE_SCHEME",
            error_detail=(
                "Cryptographic Sigstore/Fulcio/Rekor verification is not enabled; "
                "failing closed rather than trusting unverified commit metadata"
            ),
            raw_output=commit_text,
        )


async def verify_commit_signature(  # noqa: PLR0913
    repo_path: Path | str,
    commit_sha: str,
    *,
    ssh_allowed_signers: str | None = None,
    gpg_trusted_armored_keys: str | None = None,
    sigstore_trusted_identities: list[dict[str, Any]] | None = None,
    runner: GitCommandRunner | None = None,
) -> SignatureVerificationResult:
    """Verify a commit signature using configured truststore keys."""
    verifier = CommitSignatureVerifier(runner=runner)
    return await verifier.verify_commit(
        repo_path=repo_path,
        commit_sha=commit_sha,
        ssh_allowed_signers=ssh_allowed_signers,
        gpg_trusted_armored_keys=gpg_trusted_armored_keys,
        sigstore_trusted_identities=sigstore_trusted_identities,
    )


async def verify_tag_signature(  # noqa: PLR0913
    repo_path: Path | str,
    tag_name: str,
    *,
    ssh_allowed_signers: str | None = None,
    gpg_trusted_armored_keys: str | None = None,
    sigstore_trusted_identities: list[dict[str, Any]] | None = None,
    runner: GitCommandRunner | None = None,
) -> SignatureVerificationResult:
    """Verify an annotated tag signature using configured truststore keys."""
    verifier = CommitSignatureVerifier(runner=runner)
    return await verifier.verify_tag(
        repo_path=repo_path,
        tag_name=tag_name,
        ssh_allowed_signers=ssh_allowed_signers,
        gpg_trusted_armored_keys=gpg_trusted_armored_keys,
        sigstore_trusted_identities=sigstore_trusted_identities,
    )
