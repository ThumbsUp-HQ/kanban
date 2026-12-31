# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and security tests for CI-only scripts/ci/bin/ssh-keygen shim (KAN-975)."""

from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import io
import os
import stat
import struct
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
SHIM_PATH = REPO_ROOT / "scripts" / "ci" / "bin" / "ssh-keygen"


def _load_shim() -> ModuleType:
    loader = importlib.machinery.SourceFileLoader("ci_ssh_keygen_shim", str(SHIM_PATH))
    spec = importlib.util.spec_from_loader("ci_ssh_keygen_shim", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


def _run_shim(
    args: list[str],
    *,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, str(SHIM_PATH), *args],
        input=input_bytes,
        capture_output=True,
        check=False,
    )


def _write_sig_armor(path: Path, blob: bytes) -> None:
    b64_blob = base64.b64encode(blob).decode("ascii")
    text = (
        "-----BEGIN SSH SIGNATURE-----\n"
        + "\n".join(b64_blob[i : i + 70] for i in range(0, len(b64_blob), 70))
        + "\n-----END SSH SIGNATURE-----\n"
    )
    path.write_text(text, encoding="utf-8")


def test_keygen_atomic_permissions_and_refuses_overwrite_and_symlinks(tmp_path: Path) -> None:
    """Positive & Security: private keys are created atomically 0o600; overwrites fail."""
    key_path = tmp_path / "id_ed25519"
    proc = _run_shim(["-t", "ed25519", "-N", "", "-f", str(key_path), "-C", "ci@example.com"])
    assert proc.returncode == 0, proc.stderr
    assert key_path.is_file()
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    pub_path = Path(f"{key_path}.pub")
    assert pub_path.is_file()
    assert "ci@example.com" in pub_path.read_text(encoding="utf-8")

    # Refuse overwriting existing private key.
    proc_overwrite = _run_shim(["-t", "ed25519", "-f", str(key_path)])
    assert proc_overwrite.returncode == 1
    assert b"refusing to overwrite existing key" in proc_overwrite.stderr

    # Refuse overwriting existing public key.
    only_pub = tmp_path / "only_pub"
    Path(f"{only_pub}.pub").write_text("existing\n", encoding="utf-8")
    proc_pub = _run_shim(["-f", str(only_pub)])
    assert proc_pub.returncode == 1
    assert b"refusing to overwrite existing public key" in proc_pub.stderr

    # Refuse symlink destination.
    target = tmp_path / "real_target"
    target.write_text("do-not-touch\n", encoding="utf-8")
    sym_key = tmp_path / "sym_key"
    sym_key.symlink_to(target)
    proc_sym = _run_shim(["-f", str(sym_key)])
    assert proc_sym.returncode == 1
    assert target.read_text(encoding="utf-8") == "do-not-touch\n"

    # Reject non-ed25519 key type and missing -f.
    proc_rsa = _run_shim(["-t", "rsa", "-f", str(tmp_path / "rsa_key")])
    assert proc_rsa.returncode == 1
    assert b"unsupported key type" in proc_rsa.stderr

    proc_missing_f = _run_shim(["-t", "ed25519"])
    assert proc_missing_f.returncode == 1
    assert b"missing -f" in proc_missing_f.stderr


def test_unknown_y_verbs_fail_immediately_without_touching_f(tmp_path: Path) -> None:
    """Security: unknown or missing -Y verb never falls through to keygen."""
    victim = tmp_path / "do_not_create"
    for bad_args in (
        ["-Y", "bogus", "-f", str(victim)],
        ["-Ybogus", "-f", str(victim)],
        ["-Y"],
        ["-f", str(victim), "-Y"],
    ):
        proc = _run_shim(bad_args)
        assert proc.returncode == 1, bad_args
        assert b"unsupported -Y operation" in proc.stderr
        assert not victim.exists()


def test_sign_verify_find_principals_and_check_novalidate_roundtrip(tmp_path: Path) -> None:
    """Positive & Security: full sign/verify lifecycle, no .pub fallback, no blind args[-1]."""
    key_path = tmp_path / "signer"
    assert _run_shim(["-f", str(key_path), "-C", "signer@example.com"]).returncode == 0
    pub_b64 = Path(f"{key_path}.pub").read_text(encoding="utf-8").split()[1]

    payload = tmp_path / "commit.txt"
    payload.write_bytes(b"tree abc123\n\nSigned commit\n")

    # Reject blind args[-1] / wrong positional count.
    assert _run_shim(["-Y", "sign", "-f", str(key_path), "-n", "git"]).returncode == 1
    assert (
        _run_shim(
            ["-Y", "sign", "-f", str(key_path), "-n", "git", str(payload), "extra"]
        ).returncode
        == 1
    )
    assert _run_shim(["-Y", "sign", "-n", "git", str(payload)]).returncode == 1
    assert _run_shim(["-Y", "sign", "-f", str(key_path), "-n", "", str(payload)]).returncode == 1

    # Refuse silently stripping .pub suffix on _load_privkey.
    pub_proc = _run_shim(["-Y", "sign", "-f", f"{key_path}.pub", "-n", "git", str(payload)])
    assert pub_proc.returncode == 1
    assert not Path(f"{payload}.sig").exists()

    # Valid sign with attached -f / -n and '--' terminator.
    sign_proc = _run_shim(["-Ysign", f"-f{key_path}", "-ngit", "--", str(payload)])
    assert sign_proc.returncode == 0, sign_proc.stderr
    sig_path = Path(f"{payload}.sig")
    assert sig_path.is_file()

    # check-novalidate verifies valid signature and rejects wrong namespace or tampered payload.
    ok_check = _run_shim(
        ["-Y", "check-novalidate", "-n", "git", "-s", str(sig_path)],
        input_bytes=payload.read_bytes(),
    )
    assert ok_check.returncode == 0
    assert b'Good "git" signature with ED25519 key SHA256:' in ok_check.stdout

    assert (
        _run_shim(
            ["-Y", "check-novalidate", "-n", "file", "-s", str(sig_path)],
            input_bytes=payload.read_bytes(),
        ).returncode
        == 1
    )
    assert (
        _run_shim(
            ["-Y", "check-novalidate", "-n", "git", "-s", str(sig_path)],
            input_bytes=b"tampered",
        ).returncode
        == 1
    )
    assert _run_shim(["-Y", "check-novalidate"]).returncode == 1

    # Verify allowed_signers with namespaces, valid-after, and valid-before.
    now = datetime.now(UTC)
    past = (now - timedelta(days=2)).strftime("%Y%m%d%H%M%S")
    future = (now + timedelta(days=2)).strftime("%Y%m%d%H%M%S")
    signers = tmp_path / "allowed_signers"
    signers.write_text(
        "# comment line\n"
        f'alice@example.com,ops@example.com namespaces="git,file",'
        f'valid-after="{past}",valid-before="{future}" ssh-ed25519 {pub_b64}\n',
        encoding="utf-8",
    )

    find_ok = _run_shim(["-Y", "find-principals", "-f", str(signers), "-s", str(sig_path)])
    assert find_ok.returncode == 0
    assert find_ok.stdout.decode("utf-8").splitlines() == ["alice@example.com", "ops@example.com"]

    assert (
        _run_shim(
            ["-Y", "find-principals", "-f", str(signers), "-s", str(sig_path), "-n", "wrong"]
        ).returncode
        == 1
    )
    assert _run_shim(["-Y", "find-principals", "-f", str(signers)]).returncode == 1

    verify_ok = _run_shim(
        [
            "-Y",
            "verify",
            "-f",
            str(signers),
            "-I",
            "alice@example.com",
            "-n",
            "git",
            "-s",
            str(sig_path),
        ],
        input_bytes=payload.read_bytes(),
    )
    assert verify_ok.returncode == 0
    assert b'Good "git" signature for alice@example.com' in verify_ok.stdout

    # Wrong principal, wrong namespace, tampered payload, missing args all fail.
    assert (
        _run_shim(
            ["-Y", "verify", "-f", str(signers), "-I", "mallory", "-n", "git", "-s", str(sig_path)],
            input_bytes=payload.read_bytes(),
        ).returncode
        == 1
    )
    assert (
        _run_shim(
            [
                "-Y",
                "verify",
                "-f",
                str(signers),
                "-I",
                "alice@example.com",
                "-n",
                "file",
                "-s",
                str(sig_path),
            ],
            input_bytes=payload.read_bytes(),
        ).returncode
        == 1
    )
    assert (
        _run_shim(
            [
                "-Y",
                "verify",
                "-f",
                str(signers),
                "-I",
                "alice@example.com",
                "-n",
                "git",
                "-s",
                str(sig_path),
            ],
            input_bytes=b"tampered",
        ).returncode
        == 1
    )
    assert _run_shim(["-Y", "verify", "-f", str(signers), "-s", str(sig_path)]).returncode == 1


def test_allowed_signers_options_and_fail_closed_parsing(tmp_path: Path) -> None:
    """Security: enforce revoked, valid-before/after, namespaces, and reject unknown options."""
    shim = _load_shim()
    key_path = tmp_path / "k"
    assert shim.main(["-f", str(key_path)]) == 0
    pub_b64 = Path(f"{key_path}.pub").read_text(encoding="utf-8").split()[1]
    payload = tmp_path / "msg.txt"
    payload.write_bytes(b"hello")
    assert shim.main(["-Y", "sign", "-f", str(key_path), "-n", "git", str(payload)]) == 0
    sig_path = Path(f"{payload}.sig")

    now = datetime.now(UTC)
    past = (now - timedelta(days=5)).strftime("%Y%m%d")
    future = (now + timedelta(days=5)).strftime("%Y%m%d")

    cases = [
        f"a@x revoked ssh-ed25519 {pub_b64}\n",
        f'a@x valid-after="{future}" ssh-ed25519 {pub_b64}\n',
        f'a@x valid-before="{past}" ssh-ed25519 {pub_b64}\n',
        f'a@x namespaces="file" ssh-ed25519 {pub_b64}\n',
        f"a@x cert-authority ssh-ed25519 {pub_b64}\n",
        f'a@x unknown-opt="1" ssh-ed25519 {pub_b64}\n',
        f'a@x namespaces="" ssh-ed25519 {pub_b64}\n',
        f'a@x valid-after="bad" ssh-ed25519 {pub_b64}\n',
        f'a@x valid-before="202612" ssh-ed25519 {pub_b64}\n',
        f'a@x namespaces="git ssh-ed25519 {pub_b64}\n',
        f"a@x ssh-rsa {pub_b64}\n",
        "onlytwo tokens\n",
        "a@x ssh-ed25519 !!!invalid-b64!!!\n",
        f",,, ssh-ed25519 {pub_b64}\n",
        f'a@x namespaces="git", ssh-ed25519 {pub_b64}\n',
        f'a@x namespaces="git ssh-ed25519 {pub_b64}\n',
    ]
    for idx, content in enumerate(cases):
        sfile = tmp_path / f"signers_{idx}"
        sfile.write_text(content, encoding="utf-8")
        assert shim.main(["-Y", "find-principals", "-f", str(sfile), "-s", str(sig_path)]) == 1

    # Missing allowed_signers returns no matches cleanly.
    assert (
        shim.main(
            ["-Y", "find-principals", "-f", str(tmp_path / "missing_signers"), "-s", str(sig_path)]
        )
        == 1
    )

    # Symlink allowed_signers fails closed.
    real_signers = tmp_path / "real_signers"
    real_signers.write_text(f"a@x ssh-ed25519 {pub_b64}\n", encoding="utf-8")
    sym_signers = tmp_path / "sym_signers"
    sym_signers.symlink_to(real_signers)
    assert shim.main(["-Y", "find-principals", "-f", str(sym_signers), "-s", str(sig_path)]) == 1


def _build_sshsig_test_blob(
    shim: ModuleType,
    pk: bytes,
    raw_sig: bytes,
    *,
    overrides: dict[str, object] | None = None,
) -> bytes:
    opts = overrides or {}
    magic = opts.get("magic", b"SSHSIG")
    version = opts.get("version", 1)
    ns = opts.get("ns", b"git")
    hash_alg = opts.get("hash_alg", b"sha512")
    sig_type = opts.get("sig_type", b"ssh-ed25519")
    sig = opts.get("sig", raw_sig)
    inner_tail = opts.get("inner_tail", b"")
    outer_tail = opts.get("outer_tail", b"")
    assert isinstance(magic, bytes)
    assert isinstance(version, int)
    assert isinstance(ns, bytes)
    assert isinstance(hash_alg, bytes)
    assert isinstance(sig_type, bytes)
    assert isinstance(sig, bytes)
    assert isinstance(inner_tail, bytes)
    assert isinstance(outer_tail, bytes)
    inner = shim._ssh_str(sig_type) + shim._ssh_str(sig) + inner_tail  # noqa: SLF001
    blob: bytes = (
        magic
        + struct.pack(">I", version)
        + shim._ssh_str(pk)  # noqa: SLF001
        + shim._ssh_str(ns)  # noqa: SLF001
        + shim._ssh_str(b"")  # noqa: SLF001
        + shim._ssh_str(hash_alg)  # noqa: SLF001
        + shim._ssh_str(inner)  # noqa: SLF001
        + outer_tail
    )
    return blob


def test_sshsig_binary_bounds_and_format_rejections(tmp_path: Path) -> None:
    """Security: _read_ssh_str bounds, hash/sig_type/key/trailing-byte checks all fail closed."""
    shim = _load_shim()

    with pytest.raises(ValueError, match="length"):
        shim._read_ssh_str(b"\x00\x00", 0)  # noqa: SLF001
    with pytest.raises(ValueError, match="length"):
        shim._read_ssh_str(b"\x00\x00\x00\x00", -1)  # noqa: SLF001
    with pytest.raises(ValueError, match="payload"):
        shim._read_ssh_str(struct.pack(">I", 10) + b"abc", 0)  # noqa: SLF001
    with pytest.raises(ValueError, match="public key length"):
        shim._wire_pubkey(b"short")  # noqa: SLF001

    priv = Ed25519PrivateKey.generate()
    raw_pub = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    wire_pk = shim._wire_pubkey(raw_pub)  # noqa: SLF001
    raw_sig = b"\x01" * 64

    bad_blobs: list[tuple[bytes, str]] = [
        (b"BADMAG\x00\x00\x00\x01", "magic"),
        (_build_sshsig_test_blob(shim, wire_pk, raw_sig, overrides={"version": 2}), "version"),
        (
            _build_sshsig_test_blob(shim, wire_pk, raw_sig, overrides={"outer_tail": b"\x00"}),
            "trailing bytes",
        ),
        (
            _build_sshsig_test_blob(shim, wire_pk, raw_sig, overrides={"hash_alg": b"sha256"}),
            "hash algorithm",
        ),
        (
            _build_sshsig_test_blob(shim, b"bad" + raw_pub, raw_sig),
            "wire public key",
        ),
        (
            _build_sshsig_test_blob(shim, wire_pk, raw_sig, overrides={"inner_tail": b"\x00"}),
            "trailing bytes",
        ),
        (
            _build_sshsig_test_blob(shim, wire_pk, raw_sig, overrides={"sig_type": b"ssh-rsa"}),
            "signature type",
        ),
        (
            _build_sshsig_test_blob(shim, wire_pk, raw_sig, overrides={"sig": b"\x01" * 32}),
            "signature length",
        ),
        (
            _build_sshsig_test_blob(shim, wire_pk, raw_sig, overrides={"ns": b""}),
            "Empty SSHSIG namespace",
        ),
    ]
    for idx, (blob, pattern) in enumerate(bad_blobs):
        sig_file = tmp_path / f"bad_{idx}.sig"
        _write_sig_armor(sig_file, blob)
        with pytest.raises(ValueError, match=pattern):
            shim._parse_sig_file(sig_file)  # noqa: SLF001

    bad_armor = tmp_path / "bad_armor.sig"
    bad_armor.write_text("not armored\n", encoding="utf-8")
    with pytest.raises(ValueError, match="armor header"):
        shim._parse_sig_file(bad_armor)  # noqa: SLF001

    bad_b64 = tmp_path / "bad_b64.sig"
    bad_b64.write_text(
        "-----BEGIN SSH SIGNATURE-----\n***bad***\n-----END SSH SIGNATURE-----\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="base64"):
        shim._parse_sig_file(bad_b64)  # noqa: SLF001

    assert shim._verify_raw(wire_pk, "git", b"short", b"data") == (False, "")  # noqa: SLF001
    assert (
        shim._verify_raw(wire_pk, "git", raw_sig, b"data", sig_namespace="file")  # noqa: SLF001
        == (False, "")
    )


def test_in_process_cli_keygen_and_sign(tmp_path: Path) -> None:
    """Positive & Security: exercise keygen, -Y dispatch, and sign branches in-process."""
    shim = _load_shim()

    assert shim.main(["-t", "rsa", "-f", str(tmp_path / "r")]) == 1
    assert shim.main(["-t", "ed25519"]) == 1
    key_path = tmp_path / "inproc_key"
    assert shim.main(["-t", "ed25519", "-N", "", "-f", str(key_path), "-C", "ci@test"]) == 0
    assert shim.main(["-t", "ed25519", "-f", str(key_path)]) == 1
    only_pub = tmp_path / "only_pub_inproc"
    Path(f"{only_pub}.pub").write_text("exists\n", encoding="utf-8")
    assert shim.main(["-f", str(only_pub)]) == 1

    victim = tmp_path / "never_created_inproc"
    for bad in (
        ["-Y", "bogus", "-f", str(victim)],
        ["-Ybogus", "-f", str(victim)],
        ["-Y"],
        ["-f", str(victim), "-Y"],
    ):
        assert shim.main(bad) == 1
    assert not victim.exists()

    payload = tmp_path / "data.bin"
    payload.write_bytes(b"payload-data")
    assert shim.main(["-Y", "sign", "-f", str(key_path), "-n", "git"]) == 1
    assert shim.main(["-Y", "sign", "-f", str(key_path), "-n", "git", str(payload), "extra"]) == 1
    assert shim.main(["-Y", "sign", "-n", "git", str(payload)]) == 1
    assert shim.main(["-Y", "sign", "-f", str(key_path), "-n", "", str(payload)]) == 1
    assert shim.main(["-Y", "sign", "-f", f"{key_path}.pub", "-n", "git", str(payload)]) == 1
    assert shim.main(["-Ysign", f"-f{key_path}", "-ngit", "--", str(payload)]) == 0
    assert Path(f"{payload}.sig").is_file()


def test_in_process_cli_verify_and_find(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive & Security: exercise check-novalidate, verify, and find-principals in-process."""
    shim = _load_shim()

    class _FakeStdin:
        def __init__(self, data: bytes) -> None:
            self.buffer = io.BytesIO(data)

    key_path = tmp_path / "inproc_vkey"
    assert shim.main(["-t", "ed25519", "-f", str(key_path)]) == 0
    payload = tmp_path / "vdata.bin"
    payload.write_bytes(b"payload-data")
    assert shim.main(["-Y", "sign", "-f", str(key_path), "-n", "git", str(payload)]) == 0
    sig_path = Path(f"{payload}.sig")

    assert shim.main(["-Y", "check-novalidate"]) == 1
    monkeypatch.setattr(sys, "stdin", _FakeStdin(b"payload-data"))
    assert shim.main(["-Y", "check-novalidate", "-n", "git", "-s", str(sig_path)]) == 0
    assert 'Good "git" signature' in capsys.readouterr().out
    monkeypatch.setattr(sys, "stdin", _FakeStdin(b"payload-data"))
    assert shim.main(["-Y", "check-novalidate", "-n", "file", "-s", str(sig_path)]) == 1
    monkeypatch.setattr(sys, "stdin", _FakeStdin(b"tampered"))
    assert shim.main(["-Y", "check-novalidate", "-n", "git", "-s", str(sig_path)]) == 1

    pub_b64 = Path(f"{key_path}.pub").read_text(encoding="utf-8").split()[1]
    now = datetime.now(UTC)
    past = (now - timedelta(days=1)).strftime("%Y%m%d%H%M%S")
    future = (now + timedelta(days=1)).strftime("%Y%m%d%H%M%S")
    signers = tmp_path / "signers_inproc"
    signers.write_text(
        f'bob@test namespaces="git,file",valid-after="{past}",'
        f'valid-before="{future}" ssh-ed25519 {pub_b64}\n',
        encoding="utf-8",
    )
    assert shim.main(["-Y", "verify", "-f", str(signers), "-s", str(sig_path)]) == 1
    for principal, ns, data, expected in (
        ("bob@test", "git", b"payload-data", 0),
        ("other", "git", b"payload-data", 1),
        ("bob@test", "file", b"payload-data", 1),
        ("bob@test", "git", b"bad", 1),
    ):
        monkeypatch.setattr(sys, "stdin", _FakeStdin(data))
        rc = shim.main(
            ["-Y", "verify", "-f", str(signers), "-I", principal, "-n", ns, "-s", str(sig_path)]
        )
        assert rc == expected
        if expected == 0:
            assert 'Good "git" signature for bob@test' in capsys.readouterr().out
    assert shim.main(["-Y", "find-principals", "-f", str(signers), "-s", str(sig_path)]) == 0
    assert (
        shim.main(["-Y", "find-principals", "-f", str(signers), "-s", str(sig_path), "-n", "bad"])
        == 1
    )
    assert shim.main(["-Y", "find-principals", "-f", str(signers)]) == 1


def test_io_and_keytype_fail_closed_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security: reject non-Ed25519/non-regular/oversized inputs and clean up partial keys."""
    shim = _load_shim()

    rsa_priv = generate_private_key(public_exponent=65537, key_size=2048)
    rsa_path = tmp_path / "rsa_priv"
    rsa_path.write_bytes(
        rsa_priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.OpenSSH,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    with pytest.raises(TypeError, match="Only Ed25519"):
        shim._load_privkey(rsa_path)  # noqa: SLF001

    with pytest.raises(ValueError, match="Not a regular file"):
        shim._read_file_nofollow(tmp_path)  # noqa: SLF001

    huge_file = tmp_path / "huge.bin"
    huge_file.write_bytes(b"a" * (shim._MAX_FILE_BYTES + 1))  # noqa: SLF001
    with pytest.raises(ValueError, match="maximum allowed size"):
        shim._read_file_nofollow(huge_file)  # noqa: SLF001

    fail_out = tmp_path / "fail_out"
    real_write = os.write

    def _boom_write(fd: int, data: bytes | bytearray | memoryview) -> int:
        _ = (fd, data)
        msg = "disk full"
        raise OSError(msg)

    monkeypatch.setattr(os, "write", _boom_write)
    with pytest.raises(OSError, match="disk full"):
        shim._write_file_exclusive(fail_out, b"data", 0o600)  # noqa: SLF001
    monkeypatch.setattr(os, "write", real_write)
    assert not fail_out.exists()

    k_clean = tmp_path / "cleanup_key"
    calls = 0
    real_excl = shim._write_file_exclusive  # noqa: SLF001

    def _fail_second(path: Path, data: bytes, mode: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            msg = "pub write failed"
            raise OSError(msg)
        real_excl(path, data, mode)

    monkeypatch.setattr(shim, "_write_file_exclusive", _fail_second)
    assert shim.main(["-f", str(k_clean)]) == 1
    assert not k_clean.exists()
