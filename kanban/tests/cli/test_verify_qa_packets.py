# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for ``kanban-ctl verify-qa-packets`` and ``kanban.ops.qa_packet_verifier`` (KAN-846)."""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import shutil
import stat
import struct
import subprocess
import zlib
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from kanban.cli.ctl import main as ctl_main
from kanban.cli.verify_qa_packets import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_CONTAINMENT,
    run_verify_qa_packets,
)
from kanban.ops.qa_packet_verifier import (
    CODE_BUNDLE_TOO_LARGE,
    CODE_INVALID_ENTRY,
    CODE_PATH_ESCAPE,
    CODE_SECRET_PATH_DENIED,
    CODE_SYMLINK_ESCAPE,
    QAPacketContainmentError,
    QAPacketUsageError,
    check_no_symlink_segments,
    discover_all_ticket_keys,
    discover_changed_ticket_keys,
    inspect_png_bytes,
    is_secret_repo_path,
    read_regular_bytes_bounded,
    refresh_manifest_atomically,
    resolve_contained_repo_path,
    verify_single_packet,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


def _make_png(path: Path, width: int = 120, height: int = 80) -> None:
    """Write a valid minimal PNG with IHDR, IDAT, and IEND chunks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr_crc = struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF)
    ihdr_chunk = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + ihdr_crc
    scanlines = b"".join(b"\x00" + b"\x10\x20\x30" * width for _ in range(height))
    compressed = zlib.compress(scanlines)
    idat_crc = struct.pack(">I", zlib.crc32(b"IDAT" + compressed) & 0xFFFFFFFF)
    idat_chunk = struct.pack(">I", len(compressed)) + b"IDAT" + compressed + idat_crc
    iend_crc = struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    iend_chunk = struct.pack(">I", 0) + b"IEND" + iend_crc
    path.write_bytes(header + ihdr_chunk + idat_chunk + iend_chunk)


def _create_valid_packet(  # noqa: PLR0913
    repo_root: Path,
    ticket: str = "KAN-901",
    *,
    primary_rel: str = "kanban/ops/sample_mod.py",
    primary_lines: Sequence[str] = ("line1", "line2", "line3", "line4"),
    line_range: str = "L1-L4",
    ui_mode: bool = False,
) -> Path:
    """Scaffold a valid repository + QA packet tree inside ``repo_root``."""
    src_file = repo_root / primary_rel
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text("\n".join(primary_lines) + "\n", encoding="utf-8")

    packet_dir = repo_root / "docs" / "qa" / ticket
    packet_dir.mkdir(parents=True, exist_ok=True)
    (packet_dir / "git-diff.patch").write_text(
        f"diff --git a/{primary_rel} b/{primary_rel}\n+ok\n",
        encoding="utf-8",
    )
    (packet_dir / "unit-test-results.txt").write_text(
        "14 passed in 0.25s\n",
        encoding="utf-8",
    )
    (packet_dir / "build-check.txt").write_text(
        "ruff check: All checks passed!\nmypy: Success: no issues found\n",
        encoding="utf-8",
    )
    (packet_dir / "api-specialist-review.md").write_text(
        "# API Specialist Review\n\nVerdict: APPROVED\n",
        encoding="utf-8",
    )
    if ui_mode:
        (packet_dir / "ui-specialist-review.md").write_text(
            "# UI Specialist Review\n\nVerdict: APPROVED\n",
            encoding="utf-8",
        )
        for name in ("desktop.png", "tablet.png", "mobile.png"):
            _make_png(packet_dir / "screenshots" / name)
    else:
        (packet_dir / "ui-specialist-review.md").write_text(
            "# UI Specialist Review\n\nN/A - Non-UI Ticket\n",
            encoding="utf-8",
        )

    (packet_dir / "message-to-reality-checker.md").write_text(
        "## Turn-1 Primary Source Files\n\n"
        "| File | Exact HEAD Line Range | Role |\n"
        "| :--- | :--- | :--- |\n"
        f"| `{primary_rel}` | `{line_range}` | Implementation |\n\n"
        "## Summary\nAll checks verified.\n",
        encoding="utf-8",
    )
    return packet_dir


def _run_git(repo_root: Path, *args: str) -> None:
    git_bin = shutil.which("git")
    assert git_bin is not None
    subprocess.run(
        [git_bin, "-C", str(repo_root), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def test_refresh_manifests_and_verify_roundtrip_human_and_json(tmp_path: Path) -> None:
    """Refresh manifests atomically (0o644), then verify pass in JSON and ASCII table modes."""
    _create_valid_packet(tmp_path, "KAN-901")

    # 1. Without manifest -> fails with MANIFEST_SHA256_MISMATCH (exit 1)
    out_fail = io.StringIO()
    err_fail = io.StringIO()
    rc_fail = run_verify_qa_packets(
        positional_tickets=["KAN-901"],
        repo_root=tmp_path,
        json_out="-",
        stdout=out_fail,
        stderr=err_fail,
    )
    assert rc_fail == EXIT_FAIL
    payload_fail = json.loads(out_fail.getvalue())
    assert payload_fail["schema_version"] == 1
    assert payload_fail["ok"] is False
    assert "MANIFEST_SHA256_MISMATCH" in payload_fail["packets"][0]["failures"]

    # 2. Refresh manifests -> exit 0, mode 0o644, zero leftover tmp files
    out_refresh = io.StringIO()
    err_refresh = io.StringIO()
    rc_refresh = run_verify_qa_packets(
        flag_tickets=["KAN-901"],
        repo_root=tmp_path,
        refresh_manifests=True,
        json_out="-",
        stdout=out_refresh,
        stderr=err_refresh,
    )
    assert rc_refresh == EXIT_OK
    payload_refresh = json.loads(out_refresh.getvalue())
    assert payload_refresh["ok"] is True
    assert payload_refresh["summary"] == {
        "total": 1,
        "passed": 1,
        "failed": 0,
        "refreshed_manifests": 1,
    }
    manifest_file = tmp_path / "docs" / "qa" / "KAN-901" / "changed-files-manifest.txt"
    assert manifest_file.is_file()
    assert stat.S_IMODE(manifest_file.stat().st_mode) == 0o644
    tmp_leftovers = list((tmp_path / "docs" / "qa" / "KAN-901").glob("*.tmp"))
    assert tmp_leftovers == []

    # 3. Verify subsequent pass in plain ASCII table mode + --json-out file
    json_dest = tmp_path / "reports" / "wave.json"
    out_ascii = io.StringIO()
    err_ascii = io.StringIO()
    rc_ok = run_verify_qa_packets(
        positional_tickets=["KAN-901"],
        repo_root=tmp_path,
        json_out=str(json_dest),
        stdout=out_ascii,
        stderr=err_ascii,
    )
    assert rc_ok == EXIT_OK
    ascii_text = out_ascii.getvalue()
    assert "\x1b" not in ascii_text
    assert "\u2014" not in ascii_text
    assert "\u2013" not in ascii_text
    assert "|" in ascii_text
    assert "-" in ascii_text
    assert "KAN-901" in ascii_text
    assert "PASS" in ascii_text
    assert json.loads(json_dest.read_text(encoding="utf-8"))["ok"] is True

    # 4. Mutate primary file -> MANIFEST_SHA256_MISMATCH
    (tmp_path / "kanban" / "ops" / "sample_mod.py").write_text(
        "line1\nline2\nline3\nmutated\n",
        encoding="utf-8",
    )
    out_drift = io.StringIO()
    rc_drift = run_verify_qa_packets(
        positional_tickets=["KAN-901"],
        repo_root=tmp_path,
        json_out="-",
        stdout=out_drift,
        stderr=io.StringIO(),
    )
    assert rc_drift == EXIT_FAIL
    assert "MANIFEST_SHA256_MISMATCH" in json.loads(out_drift.getvalue())["packets"][0]["failures"]


def test_git_changed_and_all_bundles_discovery_and_empty_flags(tmp_path: Path) -> None:
    """Verify --changed default discovery, --all-bundles, --allow-empty, and CLI conflicts."""
    _run_git(tmp_path, "init")
    _run_git(tmp_path, "config", "user.email", "qa@example.com")
    _run_git(tmp_path, "config", "user.name", "QA Bot")

    # Empty repo -> exit 2 without --allow-empty, exit 0 with --allow-empty
    rc_empty_fail = run_verify_qa_packets(
        repo_root=tmp_path,
        json_out="-",
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    assert rc_empty_fail == EXIT_USAGE_OR_CONTAINMENT

    out_empty_ok = io.StringIO()
    rc_empty_ok = run_verify_qa_packets(
        repo_root=tmp_path,
        allow_empty=True,
        stdout=out_empty_ok,
        stderr=io.StringIO(),
    )
    assert rc_empty_ok == EXIT_OK
    assert "EMPTY" in out_empty_ok.getvalue()

    # Commit KAN-901, leave KAN-902 untracked
    _create_valid_packet(tmp_path, "KAN-901")
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-901"],
            repo_root=tmp_path,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )
    _run_git(tmp_path, "add", ".")
    _run_git(tmp_path, "commit", "-m", "commit KAN-901")

    _create_valid_packet(tmp_path, "KAN-902", primary_rel="kanban/ops/mod902.py")
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-902"],
            repo_root=tmp_path,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )

    # Default mode (--changed) discovers ONLY KAN-902
    out_changed = io.StringIO()
    rc_changed = run_verify_qa_packets(
        repo_root=tmp_path,
        json_out="-",
        stdout=out_changed,
        stderr=io.StringIO(),
    )
    assert rc_changed == EXIT_OK
    changed_payload = json.loads(out_changed.getvalue())
    assert [p["ticket"] for p in changed_payload["packets"]] == ["KAN-902"]

    # --all-bundles discovers both KAN-901 and KAN-902
    out_all = io.StringIO()
    rc_all = run_verify_qa_packets(
        all_bundles=True,
        repo_root=tmp_path,
        json_out="-",
        stdout=out_all,
        stderr=io.StringIO(),
    )
    assert rc_all == EXIT_OK
    assert [p["ticket"] for p in json.loads(out_all.getvalue())["packets"]] == [
        "KAN-901",
        "KAN-902",
    ]

    # Conflicting flags and invalid ticket regex -> exit 2
    assert (
        run_verify_qa_packets(
            all_bundles=True,
            changed=True,
            repo_root=tmp_path,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_USAGE_OR_CONTAINMENT
    )
    assert (
        run_verify_qa_packets(
            changed=True,
            positional_tickets=["KAN-901"],
            repo_root=tmp_path,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_USAGE_OR_CONTAINMENT
    )
    assert (
        run_verify_qa_packets(
            positional_tickets=["invalid-key"],
            repo_root=tmp_path,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_USAGE_OR_CONTAINMENT
    )


def test_symlink_escape_every_segment_and_fifo_containment(tmp_path: Path) -> None:
    """Reject intermediate directory symlinks, file symlinks, escapes, and FIFOs (exit 2)."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside secret", encoding="utf-8")

    # 1. Intermediate segment `docs` is a symlink -> PROOF_SYMLINK_ESCAPE (exit 2)
    repo1 = tmp_path / "repo1"
    repo1.mkdir()
    (repo1 / "docs").symlink_to(outside)
    rc1 = run_verify_qa_packets(
        positional_tickets=["KAN-901"],
        repo_root=repo1,
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    assert rc1 == EXIT_USAGE_OR_CONTAINMENT

    # 2. Intermediate segment `docs/qa` is a symlink -> PROOF_SYMLINK_ESCAPE (exit 2)
    repo2 = tmp_path / "repo2"
    (repo2 / "docs").mkdir(parents=True)
    (repo2 / "docs" / "qa").symlink_to(outside)
    with pytest.raises(QAPacketContainmentError) as exc2:
        verify_single_packet(
            repo_root=repo2,
            qa_root=repo2 / "docs" / "qa",
            ticket="KAN-901",
        )
    assert exc2.value.code == CODE_SYMLINK_ESCAPE

    # 3. `docs/qa/KAN-901/screenshots` is a symlink -> PROOF_SYMLINK_ESCAPE (exit 2)
    repo3 = tmp_path / "repo3"
    pkt3 = _create_valid_packet(repo3, "KAN-901")
    (pkt3 / "screenshots").symlink_to(outside)
    with pytest.raises(QAPacketContainmentError) as exc3:
        verify_single_packet(
            repo_root=repo3,
            qa_root=repo3 / "docs" / "qa",
            ticket="KAN-901",
        )
    assert exc3.value.code == CODE_SYMLINK_ESCAPE

    # 4. Target file inside packet is a symlink -> PROOF_SYMLINK_ESCAPE (exit 2)
    repo4 = tmp_path / "repo4"
    pkt4 = _create_valid_packet(repo4, "KAN-901")
    (pkt4 / "extra.txt").symlink_to(outside / "secret.txt")
    rc4 = run_verify_qa_packets(
        positional_tickets=["KAN-901"],
        repo_root=repo4,
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    assert rc4 == EXIT_USAGE_OR_CONTAINMENT

    # 5. --qa-root outside --repo-root -> PROOF_PATH_ESCAPE (exit 2)
    with pytest.raises(QAPacketContainmentError) as exc5:
        verify_single_packet(
            repo_root=repo4,
            qa_root=outside,
            ticket="KAN-901",
        )
    assert exc5.value.code == CODE_PATH_ESCAPE

    # 6. FIFO inside packet is rejected immediately without blocking -> PROOF_INVALID_ENTRY
    repo5 = tmp_path / "repo5"
    pkt5 = _create_valid_packet(repo5, "KAN-901")
    fifo_path = pkt5 / "hang.fifo"
    os.mkfifo(fifo_path)
    with pytest.raises(QAPacketContainmentError) as exc6:
        verify_single_packet(
            repo_root=repo5,
            qa_root=repo5 / "docs" / "qa",
            ticket="KAN-901",
        )
    assert exc6.value.code == CODE_INVALID_ENTRY

    # 7. File exceeding size limit triggers PROOF_BUNDLE_TOO_LARGE
    big_file = outside / "big.txt"
    big_file.write_bytes(b"a" * 32)
    with pytest.raises(QAPacketContainmentError) as exc7:
        read_regular_bytes_bounded(big_file, max_bytes=16)
    assert exc7.value.code == CODE_BUNDLE_TOO_LARGE

    # 8. --json-out through symlink rejected -> exit 2
    sym_out = tmp_path / "sym_out.json"
    sym_out.symlink_to(outside / "secret.txt")
    rc8 = run_verify_qa_packets(
        positional_tickets=["KAN-901"],
        repo_root=repo4,
        json_out=str(sym_out),
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    assert rc8 == EXIT_USAGE_OR_CONTAINMENT


def test_secret_repo_path_parity_and_rejection(tmp_path: Path) -> None:
    """Verify is_secret_repo_path behavior and rejection in Turn-1 primary sources."""
    expected_secret = (
        ".env",
        ".env.production",
        "config/app.env",
        "certs/server.pem",
        "certs/private.key",
        ".ssh/id_rsa",
        ".git/config",
        "secrets.yaml",
        "aws_credentials.json",
    )
    expected_safe = (
        "kanban/ops/qa_packet_verifier.py",
        "docs/qa/KAN-846/git-diff.patch",
    )
    for sample in expected_secret:
        assert is_secret_repo_path(sample) is True
    for sample in expected_safe:
        assert is_secret_repo_path(sample) is False

    pkt = _create_valid_packet(tmp_path, "KAN-901")
    (tmp_path / ".env").write_text("FOO=bar\n", encoding="utf-8")
    (pkt / "message-to-reality-checker.md").write_text(
        "## Turn-1 Primary Source Files\n\n- `.env`\n",
        encoding="utf-8",
    )
    with pytest.raises(QAPacketContainmentError) as exc:
        verify_single_packet(repo_root=tmp_path, qa_root=tmp_path / "docs" / "qa", ticket="KAN-901")
    assert exc.value.code == CODE_SECRET_PATH_DENIED


def test_zero_echo_secret_detector_never_leaks_matched_secret(tmp_path: Path) -> None:
    """Detect all secret formats while never echoing raw matched secrets to stdout/stderr/JSON."""
    pem_hdr = "-" * 5 + "BEGIN " + "RSA PRIVATE " + "KEY" + "-" * 5
    pem_ftr = "-" * 5 + "END " + "RSA PRIVATE " + "KEY" + "-" * 5
    synthetic_secrets = [
        ("gh" + "p_" + "a" * 36, "git-diff.patch"),
        ("github_" + "pat_" + "A1b2" * 6, "unit-test-results.txt"),
        ("gl" + "pat-" + "xY9_" * 5, "git-diff.patch"),
        ("AK" + "IA" + "0123456789ABCDEF", "git-diff.patch"),
        ("AI" + "za" + "B" * 35, "unit-test-results.txt"),
        ("sk" + "_live_" + "C1d2" * 6, "git-diff.patch"),
        ("sk" + "-proj-" + "a1B2" * 6, "git-diff.patch"),
        ("xo" + "xb-" + "1234567890abcdef", "message-to-reality-checker.md"),
        ("kb_" + "agt_" + "Z9y8" * 5, "git-diff.patch"),
        ("AGE-SECRET-" + "KEY-1" + "Q" * 58, "git-diff.patch"),
        (f"{pem_hdr}\nMIIEowIBAAKCAQEAtestbody\n{pem_ftr}", "git-diff.patch"),
    ]

    for idx, (raw_secret, target_name) in enumerate(synthetic_secrets, start=1):
        repo = tmp_path / f"sec_{idx}"
        pkt = _create_valid_packet(repo, "KAN-910")
        assert (
            run_verify_qa_packets(
                positional_tickets=["KAN-910"],
                repo_root=repo,
                refresh_manifests=True,
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
            == EXIT_OK
        )
        target_file = pkt / target_name
        existing = target_file.read_text(encoding="utf-8")
        target_file.write_text(f"{existing}\nleak_line={raw_secret}\n", encoding="utf-8")
        rc_refresh_leak = run_verify_qa_packets(
            positional_tickets=["KAN-910"],
            repo_root=repo,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        assert rc_refresh_leak == EXIT_FAIL

        out_json = io.StringIO()
        err_json = io.StringIO()
        rc_json = run_verify_qa_packets(
            positional_tickets=["KAN-910"],
            repo_root=repo,
            json_out="-",
            stdout=out_json,
            stderr=err_json,
        )
        assert rc_json == EXIT_FAIL
        json_text = out_json.getvalue()
        err_text = err_json.getvalue()
        assert raw_secret not in json_text
        assert raw_secret not in err_text
        parsed = json.loads(json_text)
        pkt_res = parsed["packets"][0]
        assert "SECRET_TOKEN_DETECTED" in pkt_res["failures"]
        findings = pkt_res["secret_findings"]
        assert len(findings) >= 1
        expected_hash8 = hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()[:8]
        assert any(
            f["rel_path"] == target_name and len(f["sha256_prefix_8"]) == 8 for f in findings
        )
        if not raw_secret.startswith("-" * 5):
            assert any(f["sha256_prefix_8"] == expected_hash8 for f in findings)

        out_human = io.StringIO()
        err_human = io.StringIO()
        rc_human = run_verify_qa_packets(
            positional_tickets=["KAN-910"],
            repo_root=repo,
            stdout=out_human,
            stderr=err_human,
        )
        assert rc_human == EXIT_FAIL
        assert raw_secret not in out_human.getvalue()
        assert raw_secret not in err_human.getvalue()


def test_line_ranges_placeholders_dashes_and_ui_gate_checks(tmp_path: Path) -> None:
    """Verify line-range bounds, placeholder exclusion, Unicode dashes, and UI screenshots."""
    # 1. Stale line range fails with --check-line-ranges and passes with --no-check-line-ranges
    repo1 = tmp_path / "r1"
    _create_valid_packet(repo1, "KAN-920", line_range="L1-L99")
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-920"],
            repo_root=repo1,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_FAIL
    )
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-920"],
            repo_root=repo1,
            check_line_ranges=False,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )

    # 2. Placeholder text rejected in message/review/test/build, allowed in git-diff.patch
    repo2 = tmp_path / "r2"
    pkt2 = _create_valid_packet(repo2, "KAN-921")
    patch_p = pkt2 / "git-diff.patch"
    patch_p.write_text(
        patch_p.read_text(encoding="utf-8") + "+# " + ("pending " + "coordinator") + "\n",
        encoding="utf-8",
    )
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-921"],
            repo_root=repo2,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )
    for phrase in (
        "to be " + "attached",
        "will be " + "attached",
        "pending " + "coordinator",
        "todo: " + "attach",
    ):
        (pkt2 / "message-to-reality-checker.md").write_text(
            f"## Turn-1 Primary Source Files\n\n- `kanban/ops/sample_mod.py`\n\nNote: {phrase}\n",
            encoding="utf-8",
        )
        out_ph = io.StringIO()
        rc_ph = run_verify_qa_packets(
            positional_tickets=["KAN-921"],
            repo_root=repo2,
            refresh_manifests=True,
            json_out="-",
            stdout=out_ph,
            stderr=io.StringIO(),
        )
        assert rc_ph == EXIT_FAIL
        assert "PLACEHOLDER_TEXT_FOUND" in json.loads(out_ph.getvalue())["packets"][0]["failures"]

    # 3. Unicode em-dash in markdown fails UNICODE_DASH_FREE
    repo3 = tmp_path / "r3"
    pkt3 = _create_valid_packet(repo3, "KAN-922")
    (pkt3 / "api-specialist-review.md").write_text(
        "Verdict: APPROVED \u2014 clean\n",
        encoding="utf-8",
    )
    out_dash = io.StringIO()
    rc_dash = run_verify_qa_packets(
        positional_tickets=["KAN-922"],
        repo_root=repo3,
        refresh_manifests=True,
        json_out="-",
        stdout=out_dash,
        stderr=io.StringIO(),
    )
    assert rc_dash == EXIT_FAIL
    assert "UNICODE_DASH_FREE" in json.loads(out_dash.getvalue())["packets"][0]["failures"]

    # 4. UI ticket touching kanban/web/ requires APPROVED + >=3 valid IHDR PNG screenshots
    repo4 = tmp_path / "r4"
    pkt4 = _create_valid_packet(
        repo4,
        "KAN-923",
        primary_rel="kanban/web/src/App.tsx",
        ui_mode=False,
    )
    out_ui_fail = io.StringIO()
    rc_ui_fail = run_verify_qa_packets(
        positional_tickets=["KAN-923"],
        repo_root=repo4,
        refresh_manifests=True,
        json_out="-",
        stdout=out_ui_fail,
        stderr=io.StringIO(),
    )
    assert rc_ui_fail == EXIT_FAIL
    assert "UI_SPECIALIST_GATE" in json.loads(out_ui_fail.getvalue())["packets"][0]["failures"]

    # Now provide APPROVED + 3 valid IHDR PNGs -> pass
    (pkt4 / "ui-specialist-review.md").write_text("Verdict: APPROVED\n", encoding="utf-8")
    for name in ("desktop.png", "tablet.png", "mobile.png"):
        _make_png(pkt4 / "screenshots" / name)
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-923"],
            repo_root=repo4,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )


def test_ctl_entrypoint_verify_qa_packets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify ``kanban-ctl verify-qa-packets`` root dispatcher wiring and --help."""
    assert ctl_main(["verify-qa-packets", "--help"]) == 0
    _ = capsys.readouterr()

    _create_valid_packet(tmp_path, "KAN-930")
    rc = ctl_main(
        [
            "verify-qa-packets",
            "--repo-root",
            str(tmp_path),
            "--qa-root",
            str(tmp_path / "docs" / "qa"),
            "--tickets",
            "KAN-930",
            "--refresh-manifests",
            "--json-out",
            "-",
        ]
    )
    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["ok"] is True
    assert data["packets"][0]["ticket"] == "KAN-930"


def test_containment_fd_and_edge_branches(tmp_path: Path) -> None:
    """Cover containment, fd/fstat TOCTOU, PNG, manifest, and git edge branches."""
    assert is_secret_repo_path("") is False

    repo = tmp_path / "repo"
    _create_valid_packet(repo, "KAN-940")
    sample_file = repo / "kanban" / "ops" / "sample_mod.py"

    # Raw path validation rejections
    for bad in ("", "bad\x00path", "bad\ud800path", "bad\\path", "../escape", "."):
        with pytest.raises(QAPacketContainmentError) as exc_bad:
            resolve_contained_repo_path(repo, bad)
        assert exc_bad.value.code == CODE_PATH_ESCAPE

    # Repo root validation errors
    with pytest.raises(QAPacketContainmentError):
        resolve_contained_repo_path(tmp_path / "missing_root", "a.txt")
    sym_root = tmp_path / "sym_root"
    sym_root.symlink_to(repo)
    with pytest.raises(QAPacketContainmentError) as exc_sr:
        resolve_contained_repo_path(sym_root, "a.txt")
    assert exc_sr.value.code == CODE_SYMLINK_ESCAPE
    file_root = tmp_path / "file_root"
    file_root.write_text("x", encoding="utf-8")
    with pytest.raises(QAPacketContainmentError) as exc_fr:
        resolve_contained_repo_path(file_root, "a.txt")
    assert exc_fr.value.code == CODE_INVALID_ENTRY

    # Absolute path inside vs outside repo_root
    resolved_sample, rel_sample = resolve_contained_repo_path(repo, sample_file)
    assert resolved_sample == sample_file.resolve()
    assert rel_sample == "kanban/ops/sample_mod.py"
    with pytest.raises(QAPacketContainmentError):
        resolve_contained_repo_path(repo, tmp_path / "outside.txt")

    # check_no_symlink_segments error branches
    check_no_symlink_segments(tmp_path / "does_not_exist.txt")
    sym_file = tmp_path / "sym_file.txt"
    sym_file.symlink_to(sample_file)
    with pytest.raises(QAPacketContainmentError) as exc_sf:
        check_no_symlink_segments(sym_file)
    assert exc_sf.value.code == CODE_SYMLINK_ESCAPE
    with pytest.raises(QAPacketContainmentError):
        check_no_symlink_segments(sample_file, base_dir=tmp_path / "no_base")
    with pytest.raises(QAPacketContainmentError):
        check_no_symlink_segments(sample_file, base_dir=sym_root)
    with pytest.raises(QAPacketContainmentError):
        check_no_symlink_segments(sample_file, base_dir=file_root)
    with pytest.raises(QAPacketContainmentError):
        check_no_symlink_segments(tmp_path / "out.txt", base_dir=repo)
    # Intermediate segment is regular file instead of directory
    with pytest.raises(QAPacketContainmentError) as exc_int:
        check_no_symlink_segments(file_root / "child.txt", base_dir=tmp_path)
    assert exc_int.value.code == CODE_INVALID_ENTRY

    # PNG inspection failure branches
    with pytest.raises(ValueError, match="Invalid PNG signature"):
        inspect_png_bytes(b"bad", "bad.png")
    with pytest.raises(ValueError, match="Truncated PNG chunk length"):
        inspect_png_bytes(b"\x89PNG\r\n\x1a\n\x00\x00", "bad.png")
    with pytest.raises(ValueError, match="Expected IHDR chunk"):
        inspect_png_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIDAT1234567890123", "bad.png")
    with pytest.raises(ValueError, match="Truncated IHDR data"):
        inspect_png_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00", "bad.png")


def test_fd_toctou_and_mid_read_branches(tmp_path: Path) -> None:
    """Cover open/fstat/read TOCTOU and mid-read overflow branches."""
    repo = tmp_path / "repo"
    pkt = _create_valid_packet(repo, "KAN-941")
    sample_file = repo / "kanban" / "ops" / "sample_mod.py"
    with pytest.raises(FileNotFoundError):
        read_regular_bytes_bounded(repo / "missing.txt")
    with pytest.raises(IsADirectoryError):
        read_regular_bytes_bounded(pkt)
    for err_no, exc_cls in (
        (errno.ELOOP, QAPacketContainmentError),
        (errno.EISDIR, IsADirectoryError),
        (errno.ENOENT, FileNotFoundError),
        (errno.EACCES, QAPacketContainmentError),
    ):
        with (
            patch("kanban.ops.qa_packet_verifier.os.open", side_effect=OSError(err_no, "sim")),
            pytest.raises(exc_cls),
        ):
            read_regular_bytes_bounded(sample_file)

    with (
        patch(
            "kanban.ops.qa_packet_verifier.os.fstat",
            return_value=SimpleNamespace(st_mode=stat.S_IFDIR, st_size=0),
        ),
        pytest.raises(IsADirectoryError),
    ):
        read_regular_bytes_bounded(sample_file)
    with (
        patch(
            "kanban.ops.qa_packet_verifier.os.fstat",
            return_value=SimpleNamespace(st_mode=stat.S_IFIFO, st_size=0),
        ),
        pytest.raises(QAPacketContainmentError),
    ):
        read_regular_bytes_bounded(sample_file)
    with (
        patch(
            "kanban.ops.qa_packet_verifier.os.fstat",
            return_value=SimpleNamespace(st_mode=stat.S_IFREG, st_size=4),
        ),
        patch("kanban.ops.qa_packet_verifier.os.read", side_effect=[b"1234", b"5678", b"9"]),
        pytest.raises(QAPacketContainmentError) as exc_grow,
    ):
        read_regular_bytes_bounded(sample_file, max_bytes=8, chunk_bytes=4)
    assert exc_grow.value.code == CODE_BUNDLE_TOO_LARGE


def test_specialist_manifest_and_cli_error_branches(tmp_path: Path) -> None:
    """Cover manifest parsing, specialist negation, UI zero-dim PNGs, and CLI output errors."""
    repo = tmp_path / "repo"
    pkt = _create_valid_packet(
        repo,
        "KAN-950",
        primary_rel="kanban/web/src/App.tsx",
        ui_mode=True,
    )
    # Zero-dimension PNG + negated API review + malformed manifest
    _make_png(pkt / "screenshots" / "desktop.png", width=0, height=100)
    (pkt / "api-specialist-review.md").write_text("Verdict: NOT APPROVED\n", encoding="utf-8")
    (pkt / "changed-files-manifest.txt").write_text("bad-manifest-line\n", encoding="utf-8")

    rep = verify_single_packet(repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-950")
    assert rep.ok is False
    assert "API_SPECIALIST_GATE" in rep.failures
    assert "UI_SPECIALIST_GATE" in rep.failures
    assert "MANIFEST_SHA256_MISMATCH" in rep.failures

    # Missing UI/API reviews and API-touched without APPROVED
    (pkt / "api-specialist-review.md").unlink()
    (pkt / "ui-specialist-review.md").write_text("Verdict: REJECTED\n", encoding="utf-8")
    rep_neg = verify_single_packet(repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-950")
    assert "API_SPECIALIST_GATE" in rep_neg.failures
    assert "UI_SPECIALIST_GATE" in rep_neg.failures

    # Duplicate manifest entry + unexpected manifest entry + missing manifest entry
    (pkt / "api-specialist-review.md").write_text("Verdict: APPROVED\n", encoding="utf-8")
    (pkt / "ui-specialist-review.md").write_text("Verdict: APPROVED\n", encoding="utf-8")
    _make_png(pkt / "screenshots" / "desktop.png", width=120, height=80)
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-950"],
            repo_root=repo,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )
    manifest_p = pkt / "changed-files-manifest.txt"
    orig_m = manifest_p.read_text(encoding="utf-8")
    lines_m = orig_m.splitlines()
    manifest_p.write_text(f"{orig_m}{lines_m[0]}\n", encoding="utf-8")
    rep_dup = verify_single_packet(repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-950")
    assert "MANIFEST_SHA256_MISMATCH" in rep_dup.failures

    manifest_p.write_text("\n".join(lines_m[1:]) + "\n", encoding="utf-8")
    rep_miss_m = verify_single_packet(
        repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-950"
    )
    assert "MANIFEST_SHA256_MISMATCH" in rep_miss_m.failures

    manifest_p.write_text(f"{orig_m}{'0' * 64}  extra/ghost.py\n", encoding="utf-8")
    rep_extra = verify_single_packet(repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-950")
    assert "MANIFEST_SHA256_MISMATCH" in rep_extra.failures

    # Missing Turn-1 primary sources and missing packet directory
    (pkt / "message-to-reality-checker.md").write_text("# No Turn-1 section\n", encoding="utf-8")
    rep_no_t1 = verify_single_packet(
        repo_root=repo,
        qa_root=repo / "docs" / "qa",
        ticket="KAN-950",
        refresh_manifests=True,
    )
    assert "MISSING_PRIMARY_SOURCE_FILE" in rep_no_t1.failures
    assert "MANIFEST_SHA256_MISMATCH" in rep_no_t1.failures

    rep_missing_pkt = verify_single_packet(
        repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-999"
    )
    assert rep_missing_pkt.ok is False

    # refresh_manifest_atomically cleans temp file on Path.replace failure
    with (
        patch("pathlib.Path.replace", side_effect=OSError("replace fail")),
        pytest.raises(OSError, match="replace fail"),
    ):
        refresh_manifest_atomically(pkt, "abc\n")
    assert list(pkt.glob(".changed-files-manifest.*.tmp")) == []


def test_cli_output_errors_and_discovery_edge_branches(tmp_path: Path) -> None:
    """Cover CLI empty/--json-out errors, truncation, and git discovery edge cases."""
    repo = tmp_path / "repo"
    long_name = "kanban/ops/" + ("very_long_missing_module_name_" * 4) + ".py"
    pkt = _create_valid_packet(repo, "KAN-951")
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-951"],
            repo_root=repo,
            refresh_manifests=True,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )
    (pkt / "message-to-reality-checker.md").write_text(
        f"## Turn-1 Primary Source Files\n\n- `{long_name}`\n",
        encoding="utf-8",
    )

    # CLI empty + --json-out file path, NUL byte, directory target, and long detail truncation
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    _run_git(empty_repo, "init")
    empty_json = tmp_path / "empty_out.json"
    assert (
        run_verify_qa_packets(
            repo_root=empty_repo,
            json_out=str(empty_json),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_USAGE_OR_CONTAINMENT
    )
    assert json.loads(empty_json.read_text(encoding="utf-8"))["ok"] is False

    # NUL byte in --json-out -> exit 2
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-951"],
            repo_root=repo,
            json_out="bad\x00.json",
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_USAGE_OR_CONTAINMENT
    )
    # Non-regular --json-out (directory) -> exit 2
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-951"],
            repo_root=repo,
            json_out=str(pkt),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_USAGE_OR_CONTAINMENT
    )
    # Human mode on failing packet with long detail exercises _sanitize_ascii_cell truncation
    out_trunc = io.StringIO()
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-951"],
            repo_root=repo,
            stdout=out_trunc,
            stderr=io.StringIO(),
        )
        == EXIT_FAIL
    )
    assert "..." in out_trunc.getvalue()

    # Replace failure inside _atomic_write_json_out triggers OSError -> exit 2 and temp cleanup
    out_json_fail = tmp_path / "out_fail.json"
    with patch("pathlib.Path.replace", side_effect=OSError("atomic fail")):
        assert (
            run_verify_qa_packets(
                positional_tickets=["KAN-951"],
                repo_root=repo,
                json_out=str(out_json_fail),
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
            == EXIT_USAGE_OR_CONTAINMENT
        )
    assert list(tmp_path.glob(".qa_verify_*.tmp")) == []

    # Repeat flag_tickets and ctl_main with default cwd/args and non-existent qa_root
    no_qa_repo = tmp_path / "no_qa_repo"
    no_qa_repo.mkdir()
    rep_no_qa = verify_single_packet(
        repo_root=no_qa_repo, qa_root=no_qa_repo / "docs" / "qa", ticket="KAN-952"
    )
    assert rep_no_qa.ok is False

    # qa_root being a regular file triggers CODE_INVALID_ENTRY
    file_qa = tmp_path / "file_qa_repo"
    (file_qa / "docs").mkdir(parents=True)
    (file_qa / "docs" / "qa").write_text("not a dir", encoding="utf-8")
    with pytest.raises(QAPacketContainmentError) as exc_qa_file:
        verify_single_packet(repo_root=file_qa, qa_root=file_qa / "docs" / "qa", ticket="KAN-952")
    assert exc_qa_file.value.code == CODE_INVALID_ENTRY


def test_verifier_parser_and_review_edge_cases(tmp_path: Path) -> None:
    """Cover Turn-1 parser edge lines, non-secret sk- tokens, and review fallback checks."""
    repo = tmp_path / "repo"
    pkt = _create_valid_packet(repo, "KAN-960")
    # Non-secret lowercase sk- string + empty text scan + non-API/non-UI review missing N/A
    (pkt / "git-diff.patch").write_text(
        "diff --git a/kanban/ops/sample_mod.py b/kanban/ops/sample_mod.py\n"
        "+css_class = 'sk-alllowercaseidentifieronly'\n",
        encoding="utf-8",
    )
    (pkt / "api-specialist-review.md").write_text("Just a neutral comment.\n", encoding="utf-8")
    (pkt / "ui-specialist-review.md").write_text("Just a neutral comment.\n", encoding="utf-8")
    (pkt / "message-to-reality-checker.md").write_text(
        "## Turn-1 Primary Source Files\n\n"
        "| File | Exact HEAD Line Range |\n"
        "| :--- | :--- |\n"
        "| `docs/qa/KAN-960/git-diff.patch` | `L1-L2` |\n"
        "- `kanban/ops/sample_mod.py` (`L1-L4`)\n"
        "- kanban/ops\n\n"
        "## Notes\n",
        encoding="utf-8",
    )
    rep = verify_single_packet(repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-960")
    assert "SECRET_TOKEN_DETECTED" not in rep.failures
    assert "API_SPECIALIST_GATE" in rep.failures
    assert "UI_SPECIALIST_GATE" in rep.failures
    assert "MISSING_PRIMARY_SOURCE_FILE" in rep.failures

    # Missing ui-specialist-review.md and <3 PNG screenshots when UI file touched
    (pkt / "ui-specialist-review.md").unlink()
    rep_no_ui = verify_single_packet(repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-960")
    assert "UI_SPECIALIST_GATE" in rep_no_ui.failures
    assert "CORE_ARTIFACTS_PRESENT" in rep_no_ui.failures

    # UI file touched + APPROVED + only 1 PNG -> fails MIN_UI_SCREENSHOTS
    (repo / "kanban" / "web").mkdir(parents=True)
    (repo / "kanban" / "web" / "Page.tsx").write_text("export const A = 1;\n", encoding="utf-8")
    (pkt / "ui-specialist-review.md").write_text("Verdict: APPROVED\n", encoding="utf-8")
    _make_png(pkt / "screenshots" / "desktop.png")
    (pkt / "message-to-reality-checker.md").write_text(
        "## Turn-1 Primary Source Files\n\n- `kanban/web/Page.tsx`\n",
        encoding="utf-8",
    )
    rep_one_png = verify_single_packet(
        repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-960"
    )
    assert "UI_SPECIALIST_GATE" in rep_one_png.failures

    # Missing build-check / unit-test-results / message-to-reality-checker
    (pkt / "build-check.txt").unlink()
    (pkt / "unit-test-results.txt").unlink()
    (pkt / "message-to-reality-checker.md").unlink()
    rep_empty_core = verify_single_packet(
        repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-960"
    )
    assert "CORE_ARTIFACTS_PRESENT" in rep_empty_core.failures
    assert "UNIT_TESTS_EXIT_ZERO" in rep_empty_core.failures
    assert "BUILD_CHECK_CLEAN" in rep_empty_core.failures

    # ctl_main default cwd invocation with --allow-empty (no explicit tickets)
    empty_git = tmp_path / "empty_git"
    empty_git.mkdir()
    _run_git(empty_git, "init")
    assert ctl_main(["verify-qa-packets", "--repo-root", str(empty_git), "--allow-empty"]) == 0


def test_discovery_edge_branches(tmp_path: Path) -> None:
    """Cover git porcelain discovery, symlinked packet dirs, and missing git errors."""
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    _run_git(empty_repo, "init")

    assert discover_changed_ticket_keys(empty_repo, empty_repo / "docs" / "qa") == []
    assert discover_all_ticket_keys(empty_repo, empty_repo / "docs" / "qa") == []
    (empty_repo / "docs" / "qa" / "not-a-ticket").mkdir(parents=True)
    with (
        patch("kanban.ops.qa_packet_verifier.shutil.which", return_value=None),
        pytest.raises(QAPacketUsageError),
    ):
        discover_changed_ticket_keys(empty_repo, empty_repo / "docs" / "qa")
    with (
        patch(
            "kanban.ops.qa_packet_verifier.subprocess.run",
            return_value=SimpleNamespace(returncode=128, stdout=b"", stderr=b"fatal"),
        ),
        pytest.raises(QAPacketUsageError),
    ):
        discover_changed_ticket_keys(empty_repo, empty_repo / "docs" / "qa")

    rename_stdout = (
        b"R  docs/qa/KAN-800/a.txt\x00docs/qa/KAN-799/a.txt\x00"
        b" D docs/qa/KAN-801/gone.txt\x00"
        b"M  other/file.txt\x00"
    )
    (empty_repo / "docs" / "qa" / "KAN-800").mkdir(parents=True)
    with patch(
        "kanban.ops.qa_packet_verifier.subprocess.run",
        return_value=SimpleNamespace(returncode=0, stdout=rename_stdout, stderr=b""),
    ):
        assert discover_changed_ticket_keys(empty_repo, empty_repo / "docs" / "qa") == ["KAN-800"]

    assert discover_all_ticket_keys(empty_repo, empty_repo / "docs" / "qa") == ["KAN-800"]

    # Duplicate keys, short token, non-ticket dir, and symlink dir in git porcelain discovery
    dup_stdout = (
        b"XY\x00"
        b"?? docs/qa/not-ticket/a.txt\x00"
        b"M  docs/qa/KAN-800/a.txt\x00"
        b"M  docs/qa/KAN-800/b.txt\x00"
    )
    with patch(
        "kanban.ops.qa_packet_verifier.subprocess.run",
        return_value=SimpleNamespace(returncode=0, stdout=dup_stdout, stderr=b""),
    ):
        assert discover_changed_ticket_keys(empty_repo, empty_repo / "docs" / "qa") == ["KAN-800"]

    (empty_repo / "docs" / "qa" / "KAN-777").symlink_to(tmp_path)
    with (
        patch(
            "kanban.ops.qa_packet_verifier.subprocess.run",
            return_value=SimpleNamespace(
                returncode=0, stdout=b"?? docs/qa/KAN-777/a.txt\x00", stderr=b""
            ),
        ),
        pytest.raises(QAPacketContainmentError) as exc_chg_sym,
    ):
        discover_changed_ticket_keys(empty_repo, empty_repo / "docs" / "qa")
    assert exc_chg_sym.value.code == CODE_SYMLINK_ESCAPE

    with pytest.raises(QAPacketContainmentError) as exc_all_sym:
        discover_all_ticket_keys(empty_repo, empty_repo / "docs" / "qa")
    assert exc_all_sym.value.code == CODE_SYMLINK_ESCAPE


def test_additional_verifier_coverage_branches(tmp_path: Path) -> None:
    """Cover remaining packet verifier helper branches for >=95% branch+stmt coverage."""
    from kanban.ops.qa_packet_verifier import (  # noqa: PLC0415
        collect_packet_files,
        inspect_png_file,
        parse_turn1_primary_source_files,
        scan_text_for_zero_echo_secrets,
    )

    assert scan_text_for_zero_echo_secrets("empty.txt", "") == []
    parsed_misc = parse_turn1_primary_source_files(
        "## Turn-1 Primary Source Files\n\n"
        "| |\n"
        "-   \n"
        "Random prose line\n"
        "- `kanban/ops/a.py`\n"
        "## Next\n"
    )
    assert [e.rel_path for e in parsed_misc] == ["kanban/ops/a.py"]

    with pytest.raises(ValueError, match="Failed to read PNG file"):
        inspect_png_file(tmp_path / "missing.png")

    repo = tmp_path / "repo_cov"
    pkt = _create_valid_packet(repo, "KAN-970")
    # Secret file inside packet dir rejected
    (pkt / ".env").write_text("SECRET=1\n", encoding="utf-8")
    with pytest.raises(QAPacketContainmentError) as exc_sec:
        collect_packet_files(pkt, resolved_repo_root=repo.resolve())
    assert exc_sec.value.code == CODE_SECRET_PATH_DENIED
    (pkt / ".env").unlink()

    # Non-directory passed to collect_packet_files rejected
    reg_file = repo / "reg.txt"
    reg_file.write_text("hi", encoding="utf-8")
    with pytest.raises(QAPacketContainmentError) as exc_nd:
        collect_packet_files(reg_file)
    assert exc_nd.value.code == CODE_INVALID_ENTRY

    # Primary source path is a directory -> MISSING_PRIMARY_SOURCE_FILE
    (repo / "kanban" / "ops" / "subdir").mkdir(parents=True)
    (pkt / "message-to-reality-checker.md").write_text(
        "## Turn-1 Primary Source Files\n\n- `kanban/ops/subdir`\n",
        encoding="utf-8",
    )
    (pkt / "unit-test-results.txt").write_text("1 failed\n", encoding="utf-8")
    (pkt / "build-check.txt").write_text("SyntaxError: oops\n", encoding="utf-8")
    rep = verify_single_packet(repo_root=repo, qa_root=repo / "docs" / "qa", ticket="KAN-970")
    assert "MISSING_PRIMARY_SOURCE_FILE" in rep.failures
    assert "UNIT_TESTS_EXIT_ZERO" in rep.failures
    assert "BUILD_CHECK_CLEAN" in rep.failures

    # Non-regular FIFO passed as --json-out -> exit 2
    fifo_out = tmp_path / "out.fifo"
    os.mkfifo(fifo_out)
    assert (
        run_verify_qa_packets(
            positional_tickets=["KAN-970"],
            repo_root=repo,
            json_out=str(fifo_out),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_USAGE_OR_CONTAINMENT
    )


def test_is_frontend_ui_path_excludes_non_ui_manifests() -> None:
    """Documentation manifests under kanban/web/ do not trigger UI screenshot gate."""
    from kanban.ops.qa_packet_verifier import _is_frontend_ui_path  # noqa: PLC0415

    assert _is_frontend_ui_path("kanban/web/AGENTS.md") is False
    assert _is_frontend_ui_path("kanban/web/CLAUDE.md") is False
    assert _is_frontend_ui_path("kanban/web/README.md") is False
    assert _is_frontend_ui_path("./kanban/web/AGENTS.md") is False

    assert _is_frontend_ui_path("kanban/web/src/App.tsx") is True
    assert _is_frontend_ui_path("kanban/web/index.html") is True
    assert _is_frontend_ui_path("kanban/web/src/styles/base.css") is True
