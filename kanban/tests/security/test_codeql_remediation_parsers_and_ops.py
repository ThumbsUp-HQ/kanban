# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and ReDoS timing tests for CodeQL parser, agent, and ops remediation."""

from __future__ import annotations

import argparse
import asyncio
import stat
import time
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kanban.attachments.sniff import _BENIGN_SVG_DOCTYPE_RE, _strip_svg_preamble
from kanban.cli.import_plane import (
    ARGV_POLICY_VIOLATION_MSG,
    SECRET_IN_ARGV_FORBIDDEN_MSG,
    _run_dump_db,
)
from kanban.cli.ops import _handle_backup_verify, _handle_promote_compose, _handle_restore
from kanban.content.hidden_dom import _has_scale_zero, prune_hidden_dom
from kanban.content.normalize import (
    DETAILS_OPEN_LINE_RE,
    MD_BLOCK_PATTERN,
    SUMMARY_LINE_RE,
    _iter_html_token_spans,
    _mask_bare_angles,
)
from kanban.ops.backup_service import _copy_attachment_nofollow
from kanban.repos.mirror import FakeGitCommandRunner, GitResult
from kanban.repos.signature_verifier import CommitSignatureVerifier
from kanban.security.scrubber import (
    _strip_ansi_escapes,
    outbound_secret_scrubber,
    scrub_transcript_text,
)
from kanban.services.snippets import _clean_markdown, build_anchored_snippet
from kanban.standalone.export_service import run_pg_dump

if TYPE_CHECKING:
    from pathlib import Path

_MAX_REDOS_SECONDS = 0.1


def test_sniff_svg_doctype_linear_time_under_adversarial_spaces() -> None:
    """_BENIGN_SVG_DOCTYPE_RE and _strip_svg_preamble run in <0.1s on 50k trailing spaces."""
    adversarial = b"<!doctype svg " + b" " * 50_000
    t0 = time.perf_counter()
    assert _BENIGN_SVG_DOCTYPE_RE.match(adversarial) is None
    assert _strip_svg_preamble(adversarial) == adversarial[:4096]
    elapsed = time.perf_counter() - t0
    assert elapsed < _MAX_REDOS_SECONDS, f"SVG DOCTYPE took {elapsed:.4f}s"

    valid = b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd"><svg></svg>'
    assert _strip_svg_preamble(valid) == b"<svg></svg>"
    assert _BENIGN_SVG_DOCTYPE_RE.match(b"<!doctype svg><svg/>") is not None


def test_normalize_md_block_pattern_and_details_regexes_linear_time() -> None:
    """MD_BLOCK_PATTERN, DETAILS_OPEN_LINE_RE, and SUMMARY_LINE_RE avoid polynomial backtracking."""
    newlines = "\n" * 50_000 + "plain text"
    t0 = time.perf_counter()
    assert MD_BLOCK_PATTERN.search(newlines) is None
    assert time.perf_counter() - t0 < _MAX_REDOS_SECONDS

    assert MD_BLOCK_PATTERN.search("  ## Heading") is not None
    assert MD_BLOCK_PATTERN.search("\t| col1 | col2 |") is not None

    details_adv = "<details " + " " * 50_000
    t1 = time.perf_counter()
    assert DETAILS_OPEN_LINE_RE.match(details_adv) is None
    assert time.perf_counter() - t1 < _MAX_REDOS_SECONDS

    summary_adv = "<summary " + " " * 50_000
    t2 = time.perf_counter()
    assert SUMMARY_LINE_RE.match(summary_adv) is None
    assert time.perf_counter() - t2 < _MAX_REDOS_SECONDS

    m_open = DETAILS_OPEN_LINE_RE.match('<details open>   <summary class="x">Title</summary>')
    assert m_open is not None
    assert m_open.group(1) == "<details open>"
    assert m_open.group(2) == '<summary class="x">Title</summary>'


def test_normalize_mask_bare_angles_linear_time_and_semantics() -> None:
    """_mask_bare_angles and _iter_html_token_spans resist quote/angle ReDoS in <0.1s."""
    for pattern in ('<!"', "<!'", "<a "):
        adversarial = pattern * 15_000
        t0 = time.perf_counter()
        masked = _mask_bare_angles(adversarial, "__LT__", "__GT__")
        elapsed = time.perf_counter() - t0
        assert elapsed < _MAX_REDOS_SECONDS, f"{pattern!r} took {elapsed:.4f}s"
        assert "__LT__" in masked

    # Unclosed quote followed by '>' at end
    adversarial_with_gt = "<a " * 10_000 + ' " >'
    t1 = time.perf_counter()
    masked_gt = _mask_bare_angles(adversarial_with_gt, "__LT__", "__GT__")
    assert time.perf_counter() - t1 < _MAX_REDOS_SECONDS
    assert "__LT__" in masked_gt

    # Alternating quotes with trailing '>'
    alt_quotes = '<!"' * 10_001 + '">"'
    t2 = time.perf_counter()
    _ = list(_iter_html_token_spans(alt_quotes))
    assert time.perf_counter() - t2 < _MAX_REDOS_SECONDS

    # Parity on comments (closed and unclosed), quoted tags, trailing '<', and gt == -1 after quote
    sample = "a < b <!-- c --> <span title=\"x>y\" data-k='1>2'>ok</span> <!-- unclosed"
    out = _mask_bare_angles(sample, "[LT]", "[GT]")
    assert out == "a [LT] b <!-- c --> <span title=\"x>y\" data-k='1>2'>ok</span> <!-- unclosed"
    assert _mask_bare_angles("trail<", "[LT]", "[GT]") == "trail[LT]"
    assert _mask_bare_angles('<a ">" <b ', "[LT]", "[GT]") == '[LT]a "[GT]" [LT]b '
    assert _mask_bare_angles('<a "x" <b \'y', "[LT]", "[GT]") == '[LT]a "x" [LT]b \'y'
    # Trigger multiple failed tag scans so dead_tables is reused
    assert _mask_bare_angles('<a ">" <b "y', "[LT]", "[GT]") == '[LT]a "[GT]" [LT]b "y'


def test_hidden_dom_has_scale_zero_edge_cases_and_timing() -> None:
    """_has_scale_zero detects zero scale variants and resists adversarial repeated '00,'."""
    adversarial = "scale(" + "00," * 20_000
    t0 = time.perf_counter()
    assert _has_scale_zero(adversarial) is False
    assert time.perf_counter() - t0 < _MAX_REDOS_SECONDS

    assert _has_scale_zero("scale(0)") is True
    assert _has_scale_zero("scale(1, 0)") is True
    assert _has_scale_zero("scale3d(1, 2, 0.0)") is True
    assert _has_scale_zero("scaleX(0.0)") is True
    assert _has_scale_zero("scale(1, -0.0)") is True
    assert _has_scale_zero("scale(1, 1)") is False
    assert _has_scale_zero("scale(0, invalid)") is False
    assert _has_scale_zero("scale(nan)") is False
    assert _has_scale_zero("scale()") is False
    assert _has_scale_zero("scale(1, )") is False

    pruned, records = prune_hidden_dom('<div style="transform: scale3d(1, 2, 0.0)">Secret</div>ok')
    assert "Secret" not in pruned
    assert "ok" in pruned
    assert any(r["reason"] == "transform:scale(0)" for r in records)


def test_scrubber_aws_key_and_ansi_linear_time() -> None:
    """AWS key scrubbing matches [A-Z0-9]{16} and ANSI stripping is O(N) on adversarial ESC]."""
    synthetic_aws_key = "AKIA" + "0123456789ABCDEF"
    res = outbound_secret_scrubber(f"key={synthetic_aws_key}")
    assert res.redacted is True
    assert synthetic_aws_key not in res.text

    adversarial_osc = "\x1b]abc" * 15_000
    t0 = time.perf_counter()
    cleaned_adv = _strip_ansi_escapes(adversarial_osc)
    assert time.perf_counter() - t0 < _MAX_REDOS_SECONDS
    assert "\x1b" not in cleaned_adv

    adversarial_csi = "\x1b[0" * 15_000
    t1 = time.perf_counter()
    cleaned_csi = scrub_transcript_text(adversarial_csi)
    assert time.perf_counter() - t1 < _MAX_REDOS_SECONDS
    # KAN-963 strips C0 controls (incl. raw ESC 0x1B) in scrub_transcript_text via unicode_guard
    assert "\x1b" not in cleaned_csi
    assert cleaned_csi == "[0" * 15_000

    mixed = "hi\x1b[31mred\x1b[0m \x1b]0;title\x07 \x1b]8;;https://ex\x1b\\link\x1bM\x1b1end\x1b"
    assert _strip_ansi_escapes(mixed) == "hired  link\x1b1end\x1b"
    assert _strip_ansi_escapes("plain text without esc") == "plain text without esc"


def test_snippets_html_parser_malformed_and_nested_scripts() -> None:
    """_clean_markdown strips malformed/nested script and style tags while preserving markdown."""
    assert _clean_markdown("<script>alert(1)</script >hello") == "hello"
    assert _clean_markdown("<script>alert(1)</script\t\n>hello") == "hello"
    assert _clean_markdown("<scr<script></script>ipt>alert(1)</script>safe") == "safe"
    assert _clean_markdown("<style>body{color:red}</style >text") == "text"
    assert _clean_markdown("<script/>alert") == "alert"

    md = "a < b and c > d <https://example.com> <custom>ok</custom> &amp; &#39;x&#39; <!-- note -->"
    assert _clean_markdown(md) == md

    # Exercise self-closing, decl/pi, stray end tags, nested non-drop tags, and drop-depth filtering
    assert _clean_markdown("<br/><span/>ok") == "<br/>ok"
    assert _clean_markdown("<!DOCTYPE html><?pi test?>ok") == "<!DOCTYPE html><?pi test?>ok"
    assert _clean_markdown("hello</script>world") == "helloworld"
    assert _clean_markdown("<foo<bar>ok") == "<foo<bar>ok"
    assert _clean_markdown("<scr<b>ipt>x") == ""
    assert _clean_markdown("<scr<b/>ipt>alert(1)</script>safe") == "safe"
    attr_cleaned = _clean_markdown("<div <script>alert(1)</script>>kept")
    assert "alert(1)" not in attr_cleaned
    assert "<script" not in attr_cleaned.lower()
    assert "kept" in attr_cleaned
    deep_nested = "<scr" * 40 + "<script>x</script>" + "ipt>" * 40 + "alert(1)</script>"
    cleaned_deep = _clean_markdown(deep_nested)
    assert "<script" not in cleaned_deep.lower()
    assert (
        _clean_markdown("<style><b><custom/><!--c--><!D><?p?>&amp;&#39;</b></style>kept") == "kept"
    )
    assert _mask_bare_angles("<!-- c --!> x < 5", "LT", "GT") == "<!-- c --!> x LT 5"

    snippet = build_anchored_snippet(
        "# Title\n<script>evil()</script >Visible <b>match</b> content.",
        "match",
    )
    assert "evil" not in snippet.snippet
    assert "<script" not in snippet.snippet
    assert "<b>" not in snippet.snippet
    assert "Visible match content." in snippet.snippet


@pytest.mark.asyncio
async def test_signature_verifier_gpg_pipes_keys_over_stdin(tmp_path: Path) -> None:
    """_verify_gpg feeds armored keys over stdin PIPE and never writes keys.asc to disk."""
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    gpg_cat = "tree 1111\ngpgsig -----BEGIN PGP SIGNATURE-----\n...\n-----END PGP SIGNATURE-----\n"
    gpg_ok = "[GNUPG:] GOODSIG ABC123 User <u@example.com>\n[GNUPG:] VALIDSIG DEADBEEF 2026-12-26\n"
    runner = FakeGitCommandRunner(
        responses=[
            GitResult(returncode=0, stdout=gpg_cat, stderr=""),
            GitResult(returncode=0, stdout="", stderr=gpg_ok),
        ]
    )
    verifier = CommitSignatureVerifier(runner=runner)

    captured_calls: list[tuple[tuple[object, ...], bytes | None]] = []

    async def _fake_exec(*args: object, **kwargs: object) -> MagicMock:
        proc = MagicMock()
        proc.returncode = 0
        is_import = "--import" in args
        if is_import:
            assert kwargs.get("stdin") == asyncio.subprocess.PIPE

        async def _comm(input_data: bytes | None = None) -> tuple[bytes, bytes]:
            captured_calls.append((args, input_data))
            if is_import:
                return (b"", b"")
            return (b"fpr:::::::::DEADBEEF:\n", b"")

        proc.communicate = _comm
        return proc

    armored_pub = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nKEY\n-----END PGP PUBLIC KEY BLOCK-----"
    with patch(
        "kanban.repos.signature_verifier.asyncio.create_subprocess_exec",
        side_effect=_fake_exec,
    ):
        res = await verifier.verify_commit(
            repo_dir,
            "a" * 40,
            gpg_trusted_armored_keys=armored_pub,
        )

    assert res.verified is True
    assert len(captured_calls) == 2
    argv, stdin_bytes = captured_calls[0]
    assert not any("keys.asc" in str(part) for part in argv)
    assert stdin_bytes is not None
    assert b"BEGIN PGP PUBLIC KEY BLOCK" in stdin_bytes


def test_backup_service_copy_attachment_mode_0600(tmp_path: Path) -> None:
    """_copy_attachment_nofollow creates restored attachments with mode 0600."""
    src = tmp_path / "src.bin"
    src.write_bytes(b"attachment-bytes")
    dst = tmp_path / "dst.bin"
    _copy_attachment_nofollow(src, dst)
    assert dst.read_bytes() == b"attachment-bytes"
    assert stat.S_IMODE(dst.stat().st_mode) == 0o600


def test_cli_import_plane_and_ops_neutral_logging(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """import_plane and cli/ops emit identical output without secret-tainted variable logging."""
    assert SECRET_IN_ARGV_FORBIDDEN_MSG == ARGV_POLICY_VIOLATION_MSG
    monkeypatch.setattr("sys.argv", ["kanban-ctl", "import", "plane", "dump-db", "--password", "x"])
    code = _run_dump_db(
        argparse.Namespace(
            out_dir=str(tmp_path), workspace_slug=None, exclude_project_identifiers="TEST"
        )
    )
    assert code == 2
    assert "SECRET_IN_ARGV_FORBIDDEN" in capsys.readouterr().err

    archive = tmp_path / "b.kbbak"
    archive.write_bytes(b"x")
    key_file = tmp_path / "key.txt"
    key_file.write_text("pass", encoding="utf-8")
    key_file.chmod(0o600)

    manifest = MagicMock(
        format_version=1,
        created_at="2026-12-26T00:00:00Z",
        alembic_revision="head",
        sha256_pgdump="abc",
        includes_keyring_secrets=True,
    )
    with patch("kanban.cli.ops.verify_backup", return_value=manifest):
        assert (
            _handle_backup_verify(
                argparse.Namespace(
                    in_file=str(archive), key_env=None, passphrase_file=str(key_file)
                )
            )
            == 0
        )
    assert "Includes keyring secrets: True" in capsys.readouterr().out

    report = MagicMock(
        workspaces_verified=1,
        links_audited=2,
        secrets_restored=False,
        duration_seconds=0.1,
    )
    with patch("kanban.cli.ops.restore_backup", return_value=report):
        assert (
            _handle_restore(
                argparse.Namespace(
                    in_file=str(archive),
                    target_db_url="postgresql://u@localhost/db",
                    target_db_url_file=None,
                    key_env=None,
                    passphrase_file=str(key_file),
                    confirm_overwrite=True,
                    target_keyring=None,
                    restore_attachments_dir=None,
                )
            )
            == 0
        )
    assert "Secrets restored: False" in capsys.readouterr().out

    summary = MagicMock(
        out_dir=tmp_path,
        compose_path=tmp_path / "docker-compose.yml",
        caddyfile_path=tmp_path / "Caddyfile",
        env_path=tmp_path / ".env",
        carried_over_secrets=True,
    )
    with patch("kanban.cli.ops.export_production_bundle", return_value=summary):
        assert (
            _handle_promote_compose(
                argparse.Namespace(
                    out_dir=str(tmp_path), domain="example.com", carry_over_keyring=None
                )
            )
            == 0
        )
    assert "Carried over keyring secrets: True" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_export_service_run_pg_dump_malformed_url_no_leak(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """run_pg_dump logs exception type without passing DSN string on parse failure."""
    secret_pw = "MyPgDumpSecret99!"
    with patch("asyncio.create_subprocess_exec") as mock_exec, caplog.at_level("WARNING"):
        proc = AsyncMock()
        proc.communicate = AsyncMock(return_value=(b"OK", b""))
        proc.returncode = 0
        mock_exec.return_value = proc
        out = await run_pg_dump(
            pg_dump_bin="pg_dump",
            database_url=f"postgresql://user:{secret_pw}@db:notaport/kanban",
        )
        assert out == b"OK"
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "Could not parse database_url for pg_dump" in joined
    assert "***" in joined
    assert secret_pw not in joined
