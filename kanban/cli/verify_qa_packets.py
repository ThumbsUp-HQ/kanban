# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CLI command handler for ``kanban-ctl verify-qa-packets`` (KAN-846)."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from kanban.ops.qa_packet_verifier import (
    CODE_INVALID_ENTRY,
    CODE_SYMLINK_ESCAPE,
    QAPacketContainmentError,
    QAPacketUsageError,
    WaveVerificationReport,
    discover_all_ticket_keys,
    discover_changed_ticket_keys,
    validate_ticket_key,
    verify_wave_packets,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "EXIT_FAIL",
    "EXIT_OK",
    "EXIT_USAGE_OR_CONTAINMENT",
    "format_ascii_table",
    "register_verify_qa_packets_subparser",
    "run_verify_qa_packets",
]

EXIT_OK: Final[int] = 0
EXIT_FAIL: Final[int] = 1
EXIT_USAGE_OR_CONTAINMENT: Final[int] = 2

_ASCII_PRINTABLE_MIN: Final[int] = 0x20
_ASCII_PRINTABLE_MAX: Final[int] = 0x7E
_MIN_TICKET_COL_WIDTH: Final[int] = 8
_MIN_STATUS_COL_WIDTH: Final[int] = 6
_MIN_FAILED_COL_WIDTH: Final[int] = 13
_MAX_DETAIL_WIDTH: Final[int] = 96


def _parse_ticket_args(
    positional: Sequence[str],
    flag_values: Sequence[str] | None,
) -> list[str]:
    """Parse, deduplicate, and validate explicit ticket keys."""
    raw_items: list[str] = list(positional)
    if flag_values:
        for group in flag_values:
            raw_items.extend(part.strip() for part in group.split(",") if part.strip())

    validated: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        key = validate_ticket_key(item)
        if key not in seen:
            seen.add(key)
            validated.append(key)
    return validated


def _sanitize_ascii_cell(text: str, *, max_len: int | None = None) -> str:
    """Normalize text for plain ASCII table cells (zero ANSI escapes, zero Unicode dashes)."""
    cleaned = (
        text.replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "/")
    )
    ascii_only = "".join(
        ch if _ASCII_PRINTABLE_MIN <= ord(ch) <= _ASCII_PRINTABLE_MAX else "?" for ch in cleaned
    )
    if max_len is not None and len(ascii_only) > max_len:
        return ascii_only[: max_len - 3] + "..."
    return ascii_only


def format_ascii_table(report: WaveVerificationReport) -> str:
    """Render plain ASCII verification table using only '-' and '|' delimiters."""
    rows: list[tuple[str, str, str, str]] = []
    for pkt in report.packets:
        status = "PASS" if pkt.ok else "FAIL"
        failed_str = ",".join(pkt.failures) if pkt.failures else "-"
        if pkt.ok:
            detail_raw = (
                "manifest refreshed"
                if pkt.manifest_refreshed
                else f"{len(pkt.checks)} checks passed"
            )
        else:
            first_fail = next((c for c in pkt.checks if not c.passed), None)
            detail_raw = first_fail.detail if first_fail is not None else "verification failed"
        rows.append(
            (
                _sanitize_ascii_cell(pkt.ticket),
                status,
                _sanitize_ascii_cell(failed_str),
                _sanitize_ascii_cell(detail_raw, max_len=_MAX_DETAIL_WIDTH),
            )
        )

    w_ticket = max([_MIN_TICKET_COL_WIDTH, *(len(r[0]) for r in rows)])
    w_status = max([_MIN_STATUS_COL_WIDTH, *(len(r[1]) for r in rows)])
    w_failed = max([_MIN_FAILED_COL_WIDTH, *(len(r[2]) for r in rows)])
    w_detail = max([len("DETAIL"), *(len(r[3]) for r in rows)])

    sep = (
        "+"
        + "-" * (w_ticket + 2)
        + "+"
        + "-" * (w_status + 2)
        + "+"
        + "-" * (w_failed + 2)
        + "+"
        + "-" * (w_detail + 2)
        + "+"
    )
    header = (
        f"| {'TICKET':<{w_ticket}} | {'STATUS':<{w_status}} "
        f"| {'FAILED CHECKS':<{w_failed}} | {'DETAIL':<{w_detail}} |"
    )

    lines: list[str] = [sep, header, sep]
    for ticket_col, status_col, failed_col, detail_col in rows:
        lines.append(
            f"| {ticket_col:<{w_ticket}} | {status_col:<{w_status}} "
            f"| {failed_col:<{w_failed}} | {detail_col:<{w_detail}} |"
        )
    if not rows:
        lines.append(
            f"| {'(none)':<{w_ticket}} | {'EMPTY':<{w_status}} "
            f"| {'-':<{w_failed}} | {'0 packets matched':<{w_detail}} |"
        )
    lines.append(sep)
    summary = report.summary
    lines.append(
        f"Summary: total={summary['total']} passed={summary['passed']} "
        f"failed={summary['failed']} refreshed_manifests={summary['refreshed_manifests']} "
        f"ok={report.ok}"
    )
    return "\n".join(lines) + "\n"


def _atomic_write_json_out(target: Path, json_text: str) -> None:
    """Write JSON report atomically, rejecting symlinks and non-regular destinations."""
    raw = str(target)
    if "\x00" in raw:
        msg = "Output path must not contain NUL bytes"
        raise QAPacketUsageError(msg)

    abs_target = target.absolute()
    for candidate in (abs_target, *abs_target.parents):
        if candidate.is_symlink():
            msg = f"Refusing symlink in --json-out path: {candidate}"
            raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)

    if abs_target.exists():
        st = os.lstat(abs_target)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Refusing to overwrite non-regular --json-out path: {abs_target}"
            raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)

    abs_target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=abs_target.parent,
            prefix=".qa_verify_",
            suffix=".tmp",
            delete=False,
        ) as tmp_fh:
            tmp_path = Path(tmp_fh.name)
            tmp_fh.write(json_text)
            tmp_fh.flush()
            os.fsync(tmp_fh.fileno())
        tmp_path.chmod(0o644)
        tmp_path.replace(abs_target)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _select_tickets(  # noqa: PLR0913
    *,
    positional_tickets: Sequence[str],
    flag_tickets: Sequence[str] | None,
    changed: bool,
    all_bundles: bool,
    repo_root: Path,
    qa_root: Path,
) -> list[str]:
    explicit_tickets = _parse_ticket_args(positional_tickets, flag_tickets)
    if all_bundles and (changed or explicit_tickets):
        msg = "--all-bundles cannot be combined with --changed or explicit ticket keys"
        raise QAPacketUsageError(msg)
    if changed and explicit_tickets:
        msg = "--changed cannot be combined with explicit ticket keys"
        raise QAPacketUsageError(msg)
    if explicit_tickets:
        return explicit_tickets
    if all_bundles:
        return discover_all_ticket_keys(repo_root, qa_root)
    return discover_changed_ticket_keys(repo_root, qa_root)


def _emit_report(
    *,
    report: WaveVerificationReport,
    json_out: str | None,
    out_stream: TextIO,
    err_stream: TextIO,
) -> None:
    json_text = json.dumps(report.to_dict(), indent=2) + "\n"
    if json_out == "-":
        out_stream.write(json_text)
    elif json_out:
        _atomic_write_json_out(Path(json_out), json_text)
        out_stream.write(format_ascii_table(report))
        err_stream.write(f"Wrote QA verification report JSON to {json_out}\n")
    else:
        out_stream.write(format_ascii_table(report))


def run_verify_qa_packets(  # noqa: PLR0913
    *,
    positional_tickets: Sequence[str] = (),
    flag_tickets: Sequence[str] | None = None,
    changed: bool = False,
    all_bundles: bool = False,
    allow_empty: bool = False,
    repo_root: Path | None = None,
    qa_root: Path | None = None,
    refresh_manifests: bool = False,
    check_line_ranges: bool = True,
    json_out: str | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Execute ``verify-qa-packets`` discovery, verification, and output formatting."""
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr

    resolved_repo_root = Path.cwd() if repo_root is None else repo_root
    resolved_qa_root = (resolved_repo_root / "docs" / "qa") if qa_root is None else qa_root

    try:
        selected_tickets = _select_tickets(
            positional_tickets=positional_tickets,
            flag_tickets=flag_tickets,
            changed=changed,
            all_bundles=all_bundles,
            repo_root=resolved_repo_root,
            qa_root=resolved_qa_root,
        )

        if not selected_tickets and not allow_empty:
            empty_report = WaveVerificationReport(
                schema_version=1,
                ok=False,
                summary={"total": 0, "passed": 0, "failed": 0, "refreshed_manifests": 0},
                packets=(),
            )
            if json_out == "-":
                out_stream.write(json.dumps(empty_report.to_dict(), indent=2) + "\n")
            elif json_out:
                _atomic_write_json_out(
                    Path(json_out), json.dumps(empty_report.to_dict(), indent=2) + "\n"
                )
            err_stream.write(
                "Error: 0 QA packets matched selection "
                "(pass --allow-empty to allow empty selection).\n"
            )
            return EXIT_USAGE_OR_CONTAINMENT

        report = verify_wave_packets(
            repo_root=resolved_repo_root,
            qa_root=resolved_qa_root,
            tickets=selected_tickets,
            refresh_manifests=refresh_manifests,
            check_line_ranges=check_line_ranges,
        )
        _emit_report(
            report=report,
            json_out=json_out,
            out_stream=out_stream,
            err_stream=err_stream,
        )
    except (QAPacketContainmentError, QAPacketUsageError) as err:
        err_stream.write(f"Error: {err}\n")
        return EXIT_USAGE_OR_CONTAINMENT
    except OSError as err:
        err_stream.write(f"I/O Error: {err}\n")
        return EXIT_USAGE_OR_CONTAINMENT

    return EXIT_OK if report.ok else EXIT_FAIL


def _handle_verify_qa_packets(args: argparse.Namespace) -> int:
    """Handle ``kanban-ctl verify-qa-packets`` CLI invocation."""
    return run_verify_qa_packets(
        positional_tickets=args.tickets_pos,
        flag_tickets=args.tickets,
        changed=bool(args.changed),
        all_bundles=bool(args.all_bundles),
        allow_empty=bool(args.allow_empty),
        repo_root=Path(args.repo_root) if args.repo_root is not None else None,
        qa_root=Path(args.qa_root) if args.qa_root is not None else None,
        refresh_manifests=bool(args.refresh_manifests),
        check_line_ranges=bool(args.check_line_ranges),
        json_out=args.json_out,
    )


def register_verify_qa_packets_subparser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the ``verify-qa-packets`` subcommand on ``kanban-ctl``."""
    parser = subparsers.add_parser(
        "verify-qa-packets",
        help="Verify wave QA proof packets and optionally refresh changed-files-manifest.txt",
    )
    parser.add_argument(
        "tickets_pos",
        nargs="*",
        metavar="TICKETS",
        help="Optional ticket keys to verify (e.g. KAN-831 KAN-832)",
    )
    parser.add_argument(
        "--tickets",
        action="append",
        default=None,
        help="Comma-separated or repeatable ticket keys (e.g. --tickets KAN-831,KAN-832)",
    )
    parser.add_argument(
        "--changed",
        action="store_true",
        default=False,
        help="Auto-discover modified/untracked docs/qa/<KEY>/ bundles via git (default)",
    )
    parser.add_argument(
        "--all-bundles",
        action="store_true",
        default=False,
        help="Verify all docs/qa/<KEY>/ proof bundles",
    )
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        default=False,
        help="Exit 0 instead of 2 when 0 packets match",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory (default: current working directory)",
    )
    parser.add_argument(
        "--qa-root",
        default=None,
        help="QA packets root directory confined inside --repo-root (default: <repo-root>/docs/qa)",
    )
    parser.add_argument(
        "--refresh-manifests",
        action="store_true",
        default=False,
        help="Atomically recompute and write changed-files-manifest.txt for verified packets",
    )
    parser.add_argument(
        "--check-line-ranges",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Verify Turn-1 Primary Source Files L<start>-L<end> line ranges (default: enabled)",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Write structured JSON report to file path or '-' for stdout",
    )
    parser.set_defaults(func=_handle_verify_qa_packets)
