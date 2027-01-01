# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit, security, and boundary tests for Sigstore Cosign signing helper (KAN-838)."""

from __future__ import annotations

import base64
import os
import socket
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from scripts.ci.sign_with_cosign import (
    COSIGN_IMAGE,
    REKOR_URL,
    CosignError,
    SigningConfig,
    build_blob_sign_command,
    build_image_sign_command,
    main,
    run_cosign_command,
    scrub_secrets,
    validate_image_digest,
    validate_public_key_pem,
    verify_public_key_file,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DIGEST = "0" * 64
SAMPLE_IMAGE = f"adamoutler/thumbs-up-kanban@sha256:{SAMPLE_DIGEST}"
SYNTHETIC_KEY = "synthetic-cosign-key-line-alpha\nsynthetic-cosign-key-line-beta"
SYNTHETIC_PASS = "synthetic-cosign-passphrase-99"


def _encode_spki_pem(alg_inner: bytes, key_payload: bytes) -> str:
    alg_seq = bytes([0x30, len(alg_inner)]) + alg_inner
    bit_str = bytes([0x03, len(key_payload)]) + key_payload
    spki = alg_seq + bit_str
    outer = bytes([0x30, len(spki)]) + spki
    b64 = base64.b64encode(outer).decode("ascii")
    return f"-----BEGIN PUBLIC KEY-----\n{b64}\n-----END PUBLIC KEY-----\n"


def test_repo_cosign_pub_is_valid_ecdsa_p256_and_cli_verifies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: repo cosign.pub exists as valid ECDSA-P256 PEM and passes --verify-pub-only."""
    pub_path = REPO_ROOT / "cosign.pub"
    assert pub_path.is_file()
    pub_text = pub_path.read_text(encoding="utf-8")
    assert pub_text.startswith("-----BEGIN PUBLIC KEY-----")
    assert "PRIVATE" not in pub_text.upper()
    assert verify_public_key_file(pub_path) == "ECDSA-P256"

    rc = main(["--verify-pub-only", "--pub-key", str(pub_path)])
    assert rc == 0
    captured = capsys.readouterr()
    assert "ECDSA-P256" in captured.out


def test_validate_public_key_pem_accepts_ed25519_and_compressed_p256() -> None:
    """Positive: validate_public_key_pem accepts Ed25519 and compressed ECDSA-P256 keys."""
    ed25519_pem = _encode_spki_pem(bytes.fromhex("06032b6570"), b"\x00" + (b"\x11" * 32))
    assert validate_public_key_pem(ed25519_pem) == "Ed25519"

    p256_compressed_pem = _encode_spki_pem(
        bytes.fromhex("06072a8648ce3d020106082a8648ce3d030107"),
        b"\x00\x02" + (b"\x22" * 32),
    )
    assert validate_public_key_pem(p256_compressed_pem) == "ECDSA-P256"


def test_validate_public_key_pem_rejects_private_and_malformed_inputs(tmp_path: Path) -> None:
    """Negative/Security: private key markers, bad PEM, bad DER, and wrong curves fail."""
    priv_header = "-----BEGIN " + "PRIVATE KEY-----"
    with pytest.raises(ValueError, match="Private key material is forbidden"):
        validate_public_key_pem(f"{priv_header}\nAAAA\n-----END PUBLIC KEY-----")

    for bad_pem in (
        "not a pem",
        "-----BEGIN PUBLIC KEY-----\n-----BEGIN PUBLIC KEY-----\n-----END PUBLIC KEY-----",
        "-----BEGIN PUBLIC KEY-----\n!!!not-base64!!!\n-----END PUBLIC KEY-----",
        "-----BEGIN PUBLIC KEY-----\n\n-----END PUBLIC KEY-----",
    ):
        with pytest.raises(ValueError, match=r"Public key|base64|Multiple"):
            validate_public_key_pem(bad_pem)

    # Truncated / invalid DER structures (including valid >127-byte long-form length)
    long_body = b"\x00" * 130
    bad_ders = [
        b"",  # truncated
        b"\x1f\x01",  # high-tag unsupported
        b"\x30",  # truncated length
        b"\x30\x80\x00",  # indefinite length
        b"\x30\x81\x05\x00\x00\x00\x00\x00",  # non-canonical length
        b"\x30\x10\x00",  # exceeds buffer
        b"\x04\x02\x00\x00",  # outer tag not SEQUENCE
        b"\x30\x81\x82" + long_body,  # long-form DER length > 127, wrong inner tag
        b"\x30\x04\x04\x02\x00\x00",  # inner tag not SEQUENCE + BIT STRING
        b"\x30\x08\x30\x00\x03\x01\x00\x05",  # trailing bytes in SPKI
        b"\x30\x05\x30\x00\x03\x01\x01",  # non-zero unused bits
    ]
    for raw in bad_ders:
        b64 = base64.b64encode(raw).decode("ascii")
        pem = f"-----BEGIN PUBLIC KEY-----\n{b64}\n-----END PUBLIC KEY-----\n"
        with pytest.raises(
            ValueError,
            match=r"DER|ASN\.1|SEQUENCE|BIT STRING|trailing|Public key|SubjectPublicKeyInfo",
        ):
            validate_public_key_pem(pem)

    # Bad EC point length, bad Ed25519 length, unsupported OID
    bad_p256 = _encode_spki_pem(
        bytes.fromhex("06072a8648ce3d020106082a8648ce3d030107"),
        b"\x00\x04\x01\x02",
    )
    with pytest.raises(ValueError, match="ECDSA P-256"):
        validate_public_key_pem(bad_p256)

    bad_ed = _encode_spki_pem(bytes.fromhex("06032b6570"), b"\x00\x01\x02")
    with pytest.raises(ValueError, match="Ed25519"):
        validate_public_key_pem(bad_ed)

    bad_oid = _encode_spki_pem(bytes.fromhex("06032b6571"), b"\x00" + (b"\x11" * 32))
    with pytest.raises(ValueError, match="Unsupported public key algorithm"):
        validate_public_key_pem(bad_oid)

    missing = tmp_path / "missing.pub"
    with pytest.raises(ValueError, match="Public key file not found"):
        verify_public_key_file(missing)
    assert main(["--verify-pub-only", "--pub-key", str(missing)]) == 2


def test_build_image_sign_command_pins_digest_and_hides_secrets_from_argv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive: constructs SHA256-pinned docker run command without leaking secrets in argv."""
    assert validate_image_digest(SAMPLE_IMAGE) == SAMPLE_IMAGE
    assert "@sha256:" in COSIGN_IMAGE

    docker_dir = tmp_path / "docker-cfg"
    docker_dir.mkdir()
    (docker_dir / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))

    cmd = build_image_sign_command(SAMPLE_IMAGE)
    assert cmd[:8] == [
        "docker",
        "run",
        "--rm",
        "--security-opt=no-new-privileges:true",
        "--cap-drop=ALL",
        "--pids-limit=128",
        "--read-only",
        "--tmpfs",
    ]
    assert "/tmp:rw,noexec,nosuid,nodev,size=64m" in cmd
    assert "-e" in cmd
    assert "COSIGN_PRIVATE_KEY" in cmd
    assert "COSIGN_PASSWORD" in cmd
    cfg_stat = (docker_dir / "config.json").stat()
    user_idx = cmd.index("--user")
    assert cmd[user_idx + 1] == f"{cfg_stat.st_uid}:{cfg_stat.st_gid}"
    assert "-e" in cmd
    assert "DOCKER_CONFIG=/docker-config" in cmd
    assert f"{docker_dir}:/docker-config:ro" in cmd
    assert COSIGN_IMAGE in cmd
    assert "sign" in cmd
    assert "--yes" in cmd
    assert "env://COSIGN_PRIVATE_KEY" in cmd
    assert REKOR_URL in cmd
    assert cmd[-1] == SAMPLE_IMAGE
    joined = " ".join(cmd)
    assert SYNTHETIC_KEY not in joined
    assert SYNTHETIC_PASS not in joined

    # When DOCKER_CONFIG directory has no config.json, omit DOCKER_CONFIG mount
    empty_cfg = tmp_path / "empty-docker"
    empty_cfg.mkdir()
    cmd_no_cfg = build_image_sign_command(
        SAMPLE_IMAGE, config=SigningConfig(docker_config_dir=empty_cfg)
    )
    assert "DOCKER_CONFIG=/docker-config" not in cmd_no_cfg

    # Symlink docker config dir or config.json is refused
    sym_dir = tmp_path / "sym-docker"
    sym_dir.symlink_to(docker_dir)
    with pytest.raises(ValueError, match="Symlink refused for docker config directory"):
        build_image_sign_command(SAMPLE_IMAGE, config=SigningConfig(docker_config_dir=sym_dir))

    sym_cfg_dir = tmp_path / "sym-cfg-file-dir"
    sym_cfg_dir.mkdir()
    (sym_cfg_dir / "config.json").symlink_to(docker_dir / "config.json")
    with pytest.raises(ValueError, match="Symlink refused for docker config file"):
        build_image_sign_command(SAMPLE_IMAGE, config=SigningConfig(docker_config_dir=sym_cfg_dir))

    monkeypatch.setenv("DOCKER_CONFIG", str(sym_dir))
    with pytest.raises(ValueError, match="Symlink refused for docker config directory"):
        build_image_sign_command(SAMPLE_IMAGE)

    monkeypatch.setenv("DOCKER_CONFIG", str(sym_cfg_dir))
    with pytest.raises(ValueError, match="Symlink refused for docker config file"):
        build_image_sign_command(SAMPLE_IMAGE)


def test_build_blob_sign_command_handles_same_and_different_directories(tmp_path: Path) -> None:
    """Positive: blob signing mounts same-dir /work or split /in and /out cleanly."""
    blob = tmp_path / "SHA256SUMS.txt"
    blob.write_text("abc  file.tar.gz\n", encoding="utf-8")
    same_bundle = tmp_path / "SHA256SUMS.txt.sigstore.json"

    same_cmd = build_blob_sign_command(blob, same_bundle)
    assert "sign-blob" in same_cmd
    assert "/work/SHA256SUMS.txt" in same_cmd
    assert "/work/SHA256SUMS.txt.sigstore.json" in same_cmd

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    split_bundle = out_dir / "custom.sigstore.json"
    split_cmd = build_blob_sign_command(blob, split_bundle)
    assert "/in/SHA256SUMS.txt" in split_cmd
    assert "/out/custom.sigstore.json" in split_cmd
    assert f"{tmp_path.resolve()}:/in:ro" in split_cmd
    assert f"{out_dir.resolve()}:/out" in split_cmd


def test_validate_image_digest_rejects_mutable_tags_and_bad_refs() -> None:
    """Negative/Security: mutable tags without @sha256 digest and unsafe refs raise ValueError."""
    with pytest.raises(ValueError, match="refusing to sign mutable tag without @sha256 digest"):
        validate_image_digest("adamoutler/thumbs-up-kanban:latest")

    with pytest.raises(ValueError, match="refusing to sign mutable tag without @sha256 digest"):
        validate_image_digest("adamoutler/thumbs-up-kanban:1.2.0")

    for bad_ref in (
        "",
        "adamoutler/thumbs-up-kanban;rm -rf /@sha256:" + SAMPLE_DIGEST,
        "adamoutler/../kanban@sha256:" + SAMPLE_DIGEST,
        "adamoutler/thumbs-up-kanban@sha256:short",
        "adamoutler/thumbs-up-kanban@sha256:" + ("A" * 64),
    ):
        with pytest.raises(ValueError, match=r"refusing to sign|Invalid image digest"):
            validate_image_digest(bad_ref)


def test_run_cosign_command_redacts_secrets_on_failure_and_timeout() -> None:
    """Security: COSIGN_PRIVATE_KEY, COSIGN_PASSWORD, and Bearer tokens are redacted."""
    raw = (
        f"Authorization: Bearer tok-secret-123\n"
        f"key={SYNTHETIC_KEY}\n"
        f"pass={SYNTHETIC_PASS}\n"
        "short=x\n"
    )
    scrubbed = scrub_secrets(raw, (SYNTHETIC_KEY, SYNTHETIC_PASS, "x", ""))
    assert SYNTHETIC_PASS not in scrubbed
    assert "synthetic-cosign-key-line-alpha" not in scrubbed
    assert "synthetic-cosign-key-line-beta" not in scrubbed
    assert "tok-secret-123" not in scrubbed
    assert "[REDACTED]" in scrubbed

    def _fail_runner(
        cmd: Sequence[str], *, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        _ = (env, timeout)
        return subprocess.CompletedProcess(
            list(cmd),
            returncode=1,
            stdout="",
            stderr=f"fatal error using {SYNTHETIC_KEY} and {SYNTHETIC_PASS}",
        )

    with pytest.raises(CosignError) as exc_info:
        run_cosign_command(
            ["docker", "run"],
            env={},
            secrets=(SYNTHETIC_KEY, SYNTHETIC_PASS),
            runner=_fail_runner,
        )
    err_msg = str(exc_info.value)
    assert "Cosign signing failed (exit 1)" in err_msg
    assert SYNTHETIC_KEY not in err_msg
    assert "synthetic-cosign-key-line-alpha" not in err_msg
    assert SYNTHETIC_PASS not in err_msg
    assert "[REDACTED]" in err_msg

    def _timeout_runner(
        cmd: Sequence[str], *, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        _ = (env, timeout)
        raise subprocess.TimeoutExpired(
            cmd=list(cmd),
            timeout=timeout,
            output=b"partial stdout",
            stderr=f"timeout with {SYNTHETIC_PASS}".encode(),
        )

    with pytest.raises(CosignError, match=r"timed out after 120s.*\[REDACTED\]"):
        run_cosign_command(
            ["docker", "run"],
            env={},
            secrets=(SYNTHETIC_KEY, SYNTHETIC_PASS),
            runner=_timeout_runner,
        )

    def _oserror_runner(
        cmd: Sequence[str], *, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        _ = (cmd, env, timeout)
        msg = f"docker missing {SYNTHETIC_PASS}"
        raise FileNotFoundError(msg)

    with pytest.raises(CosignError, match=r"Failed to execute Cosign container.*\[REDACTED\]"):
        run_cosign_command(
            ["docker", "run"],
            env={},
            secrets=(SYNTHETIC_KEY, SYNTHETIC_PASS),
            runner=_oserror_runner,
        )

    # String timeout stream without stderr falls back cleanly
    def _timeout_str_runner(
        cmd: Sequence[str], *, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        _ = (env, timeout)
        raise subprocess.TimeoutExpired(cmd=list(cmd), timeout=timeout, output="out", stderr=None)

    with pytest.raises(CosignError, match="timed out after 10s: out"):
        run_cosign_command(
            ["docker", "run"],
            env={},
            secrets=(),
            timeout=10.0,
            runner=_timeout_str_runner,
        )


def test_cli_missing_key_fallback_and_require_key_gate(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Boundary: missing COSIGN_PRIVATE_KEY exits 0 with notice, or 2 with --require-key."""
    monkeypatch.delenv("COSIGN_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("COSIGN_PASSWORD", raising=False)

    rc_skip = main(["--image-digest", SAMPLE_IMAGE])
    assert rc_skip == 0
    assert "Notice: COSIGN_PRIVATE_KEY missing; skipping Cosign signing" in capsys.readouterr().out

    rc_req = main(["--require-key", "--image-digest", SAMPLE_IMAGE])
    assert rc_req == 2
    assert "COSIGN_PRIVATE_KEY is required" in capsys.readouterr().err

    # Mutable tag still fails closed even when COSIGN_PRIVATE_KEY is unset
    rc_bad_tag = main(["--image-digest", "adamoutler/thumbs-up-kanban:latest"])
    assert rc_bad_tag == 2
    assert "refusing to sign mutable tag without @sha256 digest" in capsys.readouterr().err


def test_cli_signs_image_and_blob_and_handles_invalid_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive & Negative: CLI signs digest+blob via runner and validates flag boundaries."""
    monkeypatch.setenv("COSIGN_PRIVATE_KEY", SYNTHETIC_KEY)
    monkeypatch.setenv("COSIGN_PASSWORD", SYNTHETIC_PASS)
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "absent-docker"))

    blob = tmp_path / "SHA256SUMS.txt"
    blob.write_text("deadbeef  release.tar.gz\n", encoding="utf-8")
    bundle = tmp_path / "nested" / "SHA256SUMS.txt.sigstore.json"

    recorded_cmds: list[list[str]] = []
    recorded_envs: list[dict[str, str]] = []

    def _ok_runner(
        cmd: Sequence[str], *, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        assert timeout == 120.0
        recorded_cmds.append(list(cmd))
        recorded_envs.append(dict(env))
        return subprocess.CompletedProcess(
            list(cmd), returncode=0, stdout="tlog entry ok\n", stderr=""
        )

    rc = main(
        [
            "--image-digest",
            SAMPLE_IMAGE,
            "--blob",
            str(blob),
            "--bundle-out",
            str(bundle),
        ],
        runner=_ok_runner,
    )
    assert rc == 0
    assert len(recorded_cmds) == 2

    # Blob-only invocation uses default <blob>.sigstore.json
    assert main(["--blob", str(blob)], runner=_ok_runner) == 0
    assert len(recorded_cmds) == 3
    assert "sign-blob" in recorded_cmds[2]
    assert "sign" in recorded_cmds[0]
    assert "sign-blob" in recorded_cmds[1]
    assert bundle.parent.is_dir()
    for cmd in recorded_cmds:
        assert SYNTHETIC_KEY not in " ".join(cmd)
        assert SYNTHETIC_PASS not in " ".join(cmd)
    for env in recorded_envs:
        assert env["COSIGN_PRIVATE_KEY"] == SYNTHETIC_KEY
        assert env["COSIGN_PASSWORD"] == SYNTHETIC_PASS
    out = capsys.readouterr().out
    assert SAMPLE_IMAGE in out
    assert str(bundle) in out

    # Runtime failure from runner returns exit code 1 with scrubbed stderr
    def _err_runner(
        cmd: Sequence[str], *, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        _ = (env, timeout)
        return subprocess.CompletedProcess(
            list(cmd), returncode=1, stdout="", stderr=f"bad {SYNTHETIC_PASS}"
        )

    rc_err = main(["--image-digest", SAMPLE_IMAGE], runner=_err_runner)
    assert rc_err == 1
    err_out = capsys.readouterr().err
    assert SYNTHETIC_PASS not in err_out
    assert "[REDACTED]" in err_out

    # Invalid CLI combinations return exit code 2
    assert main([]) == 2
    assert main(["--image-digest", SAMPLE_IMAGE, "--timeout", "0"]) == 2
    assert main(["--image-digest", SAMPLE_IMAGE, "--timeout", "999"]) == 2
    assert main(["--image-digest", SAMPLE_IMAGE, "--rekor-url", "http://insecure.local"]) == 2
    assert main(["--blob", str(tmp_path / "missing.txt")]) == 2
    assert main(["--bundle-out", str(bundle)]) == 2
    sym_blob = tmp_path / "sym-blob.txt"
    sym_blob.symlink_to(blob)
    assert main(["--blob", str(sym_blob)]) == 2
    sym_bundle = tmp_path / "sym-bundle.json"
    sym_bundle.symlink_to(blob)
    assert main(["--blob", str(blob), "--bundle-out", str(sym_bundle)]) == 2
    assert main(["--blob", str(blob), "--bundle-out", "/etc/evil.sigstore.json"]) == 2
    _ = capsys.readouterr()


def test_default_runner_invokes_subprocess_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive: default runner delegates via main() to subprocess.run without shell=True."""
    monkeypatch.setenv("COSIGN_PRIVATE_KEY", SYNTHETIC_KEY)
    monkeypatch.setenv("COSIGN_PASSWORD", SYNTHETIC_PASS)
    captured: dict[str, object] = {}

    def _fake_subprocess_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        captured.update(kwargs)
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_subprocess_run)
    rc = main(["--image-digest", SAMPLE_IMAGE])
    assert rc == 0
    assert isinstance(captured["cmd"], list)
    assert captured["cmd"][0] == "docker"
    assert captured["capture_output"] is True
    assert captured["text"] is True
    assert captured["timeout"] == 120.0
    assert captured["check"] is False


def test_volumes_from_self_mounts_config_via_container_id_and_rejects_bad_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Security: --volumes-from-self uses validated hostname + owner UID and rejects bad IDs."""
    docker_dir = tmp_path / "docker-cfg"
    docker_dir.mkdir()
    cfg_file = docker_dir / "config.json"
    cfg_file.write_text("{}", encoding="utf-8")
    cfg_stat = cfg_file.stat()

    monkeypatch.setenv("DOCKER_CONFIG", str(docker_dir))
    monkeypatch.setenv("COSIGN_PRIVATE_KEY", SYNTHETIC_KEY)
    monkeypatch.setenv("COSIGN_PASSWORD", SYNTHETIC_PASS)
    monkeypatch.setattr(socket, "gethostname", lambda: "runner-abc123.local")

    recorded: list[list[str]] = []

    def _ok_runner(
        cmd: Sequence[str], *, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        _ = (env, timeout)
        recorded.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), returncode=0, stdout="ok", stderr="")

    rc = main(["--volumes-from-self", "--image-digest", SAMPLE_IMAGE], runner=_ok_runner)
    assert rc == 0
    assert len(recorded) == 1
    cmd = recorded[0]
    assert cmd[:8] == [
        "docker",
        "run",
        "--rm",
        "--security-opt=no-new-privileges:true",
        "--cap-drop=ALL",
        "--pids-limit=128",
        "--read-only",
        "--tmpfs",
    ]
    user_idx = cmd.index("--user")
    assert cmd[user_idx + 1] == f"{cfg_stat.st_uid}:{cfg_stat.st_gid}"
    vf_idx = cmd.index("--volumes-from")
    assert cmd[vf_idx + 1] == "runner-abc123.local:ro"
    assert f"DOCKER_CONFIG={docker_dir.resolve()}" in cmd
    assert "-v" not in cmd
    assert "DOCKER_CONFIG=/docker-config" not in cmd

    # Reject invalid container IDs fail-closed in CLI and direct helper call
    for bad_id in ("", "   ", "-flag", "bad;id", "bad/id", "has space"):
        monkeypatch.setattr(socket, "gethostname", lambda bid=bad_id: bid)
        rc_bad = main(["--volumes-from-self", "--image-digest", SAMPLE_IMAGE], runner=_ok_runner)
        assert rc_bad == 2
        assert "Invalid container ID" in capsys.readouterr().err
        with pytest.raises(ValueError, match="Invalid container ID"):
            build_image_sign_command(
                SAMPLE_IMAGE,
                config=SigningConfig(docker_config_dir=docker_dir, volumes_from_cid=bad_id),
            )

    # Reject DOCKER_CONFIG escaping allowed roots when --volumes-from-self is enabled
    allowed_tmp = tmp_path / "allowed-tmp"
    allowed_tmp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(allowed_tmp))
    with pytest.raises(ValueError, match="DOCKER_CONFIG escapes allowed roots"):
        build_image_sign_command(
            SAMPLE_IMAGE,
            config=SigningConfig(docker_config_dir=docker_dir, volumes_from_cid="abc123"),
        )

    # Reject non-regular config.json swapped in after initial is_file() check (TOCTOU guard)
    real_lstat = os.lstat

    def _fake_symlink_lstat(path: str | Path) -> os.stat_result:
        if Path(path) == cfg_file:
            return os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        return real_lstat(path)

    monkeypatch.setattr(os, "lstat", _fake_symlink_lstat)
    with pytest.raises(ValueError, match="Docker config file must be a regular file"):
        build_image_sign_command(SAMPLE_IMAGE, config=SigningConfig(docker_config_dir=docker_dir))
