# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Operator CLI subcommands for formal security lemma verification (KAN-857).

Exposes `kanban-ctl lemmas verify` with:
- Offline-by-default LemmaDAG ROBDD proof, mutation canary checks, CV stability, and DRT.
- Optional role-aware PostgreSQL RLS governance checks (`--include-rls`):
  runs full SAVEPOINT equivalence probes on migrator/superuser roles, or read-only
  catalog inspection on runtime roles (failing closed if `--require-equivalence-probes`).
- Symlink-safe atomic writes (`O_NOFOLLOW`, `O_EXCL`, mode `0o600`, `os.replace`) for
  `--emit-smt2` and `--json-out`, plus strict process-list secret hygiene (`--db-url`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from database.session import create_rls_engine
from kanban.cli.db import _normalize_async_db_url, _resolve_cli_db_url
from kanban.cli.ops import FORBIDDEN_ARGV_MSG, _sanitize_error_text, has_database_url_password
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.dag import LemmaDAG
from kanban.security.lemmas.drt import DEFAULT_DRT_SAMPLES, DEFAULT_DRT_SEED, run_drt_suite
from kanban.security.lemmas.prover import FiniteDomainProver
from kanban.security.lemmas.rls_prover import RlsEquivalenceReport, verify_rls_catalog_equivalence
from kanban.security.lemmas.smt2 import export_catalog_smt2, export_lemma_smt2

if TYPE_CHECKING:
    from collections.abc import Sequence

_SAFE_LEMMA_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9_]{3,96}$")

__all__ = [
    "EXIT_FINDING",
    "EXIT_OK",
    "EXIT_RUNTIME_ERROR",
    "register_lemmas_subparsers",
    "run_lemmas_verify",
]

EXIT_OK: Final[int] = 0
EXIT_RUNTIME_ERROR: Final[int] = 1
EXIT_FINDING: Final[int] = 2


def _has_symlink_ancestor_or_self(path: Path) -> bool:
    """Return True if path or any existing parent directory is a symlink."""
    candidate = path.absolute()
    if candidate.is_symlink():
        return True
    return any(parent.is_symlink() for parent in candidate.parents)


def _atomic_write_text_secure(target: Path, content: str) -> None:
    """Atomically write UTF-8 text refusing symlinks, FIFOs, and device files."""
    raw_str = str(target)
    if "\x00" in raw_str:
        msg = "Output path must not contain NUL bytes"
        raise ValueError(msg)
    if _has_symlink_ancestor_or_self(target):
        msg = f"Refusing to write through symlink path: {target}"
        raise OSError(msg)

    parent = target.absolute().parent
    parent.mkdir(parents=True, exist_ok=True)
    if _has_symlink_ancestor_or_self(parent):
        msg = f"Refusing to write inside symlink parent directory: {parent}"
        raise OSError(msg)

    if target.exists() or target.is_symlink():
        st = os.lstat(target)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Refusing to overwrite non-regular file: {target}"
            raise OSError(msg)

    fd, tmp_name = tempfile.mkstemp(prefix=".kb_lemma_", dir=str(parent))
    tmp_path = Path(tmp_name)
    fd_owned = True
    try:
        os.fchmod(fd, 0o600)
        fh = os.fdopen(fd, "w", encoding="utf-8")
        fd_owned = False
        with fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        tmp_path.replace(target)
    except Exception:
        if fd_owned:
            os.close(fd)
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _parse_lemma_ids(raw_values: Sequence[str] | None) -> list[str]:
    """Flatten repeatable and comma-separated --lemma values preserving order."""
    if not raw_values:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        for part in raw.split(","):
            lid = part.strip()
            if lid and lid not in seen:
                seen.add(lid)
                result.append(lid)
    return result


def _dependency_closure(dag: LemmaDAG, requested_ids: Sequence[str]) -> list[str]:
    """Compute transitive dependency closure preserving topological ordering."""
    needed: set[str] = set()
    stack = list(requested_ids)
    while stack:
        lid = stack.pop()
        if lid in needed:
            continue
        spec = dag.get(lid)
        needed.add(lid)
        stack.extend(spec.depends_on)
    return [spec.lemma_id for spec in dag.topological_specs() if spec.lemma_id in needed]


def _write_smt2_outputs(
    dag: LemmaDAG,
    selected_ids: Sequence[str],
    emit_smt2: str,
) -> tuple[str | None, list[str]]:
    """Export SMT-LIB v2.6 scripts either to stdout ('-') or symlink-safe directory files."""
    if emit_smt2 == "-":
        if len(selected_ids) == len(dag):
            scripts = export_catalog_smt2(dag)
        else:
            scripts = {lid: export_lemma_smt2(dag.get(lid)) for lid in selected_ids}
        combined = "\n".join(scripts[lid] for lid in selected_ids)
        return combined, []

    out_dir = Path(emit_smt2)
    if "\x00" in emit_smt2:
        msg = "SMT2 output directory must not contain NUL bytes"
        raise ValueError(msg)
    if _has_symlink_ancestor_or_self(out_dir):
        msg = f"Refusing to emit SMT2 into symlink path: {out_dir}"
        raise OSError(msg)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for lid in selected_ids:
        if _SAFE_LEMMA_ID_RE.fullmatch(lid) is None:
            msg = f"Unsafe lemma_id for filename: {lid!r}"
            raise ValueError(msg)
        dest = out_dir / f"{lid}.smt2"
        _atomic_write_text_secure(dest, export_lemma_smt2(dag.get(lid)))
        written.append(str(dest))
    return None, written


async def _execute_role_aware_rls_audit(
    db_url: str,
    *,
    equivalence_override: bool | None,
    require_equivalence_probes: bool,
) -> tuple[RlsEquivalenceReport, str, bool]:
    """Run role-aware PostgreSQL RLS catalog/equivalence verification."""
    engine = create_rls_engine(_normalize_async_db_url(db_url), pool_size=1, max_overflow=0)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            is_privileged = bool(
                (
                    await session.execute(
                        text(
                            "SELECT r.rolsuper OR r.rolbypassrls "
                            "OR pg_has_role(current_user, 'kanban_migrator', 'MEMBER') "
                            "FROM pg_roles r WHERE r.rolname = current_user"
                        )
                    )
                ).scalar_one()
            )
            if equivalence_override is None:
                run_probes = is_privileged
            else:
                run_probes = equivalence_override
                if run_probes and not is_privileged:
                    msg = (
                        "Equivalence probes require kanban_migrator or superuser privileges "
                        "(omit --equivalence or pass --no-equivalence for runtime roles)."
                    )
                    raise PermissionError(msg)

            report = await verify_rls_catalog_equivalence(
                session,
                run_equivalence_probes=run_probes,
            )
            rls_mode = "catalog_and_equivalence_probes" if run_probes else "catalog_only"
            missing_required_probes = require_equivalence_probes and not run_probes
            return report, rls_mode, missing_required_probes
    finally:
        await engine.dispose()


def _format_human_summary(payload: dict[str, Any]) -> str:
    """Render concise plain-ASCII summary table for operator terminal output."""
    overall = "PASS" if payload["all_proven"] else "FAIL"
    summary = payload["summary"]
    lines = [
        f"Kanban Security Lemma Verification ({overall})",
        f"spec_tree_sha256: {payload['spec_tree_sha256']}",
        (
            f"Lemmas: {summary['proven_count']}/{summary['total_lemmas']} PROVEN | "
            f"Canaries killed: {summary['canaries_killed']}/{summary['canaries_total']} | "
            f"DRT samples: {summary['drt_samples_total']} "
            f"(mismatches: {summary['drt_mismatches_count']})"
        ),
    ]
    rls_info = payload.get("rls_equivalence_summary")
    if isinstance(rls_info, dict) and rls_info.get("executed"):
        rls_line = (
            f"RLS ({rls_info.get('mode', 'unknown')}): {rls_info['overall_verdict']} "
            f"(all_proven={rls_info['all_proven']})"
        )
        if rls_info.get("missing_required_probes"):
            rls_line += (
                " [missing_required_probes=True "
                "(privileged role required for --require-equivalence-probes)]"
            )
        lines.append(rls_line)
    if payload.get("smt2_files"):
        lines.append(f"Emitted {len(payload['smt2_files'])} SMT-LIB v2.6 file(s)")
    lines.append(f"Overall: {overall} (exit_code={payload['exit_code']})")
    return "\n".join(lines) + "\n"


def run_lemmas_verify(  # noqa: C901, PLR0911, PLR0912, PLR0913, PLR0915
    *,
    dag: LemmaDAG | None = None,
    lemma_ids: Sequence[str] | None = None,
    drt_samples: int = DEFAULT_DRT_SAMPLES,
    permutations: int = 8,
    seed: int = DEFAULT_DRT_SEED,
    include_rls: bool = False,
    equivalence_override: bool | None = None,
    require_equivalence_probes: bool = False,
    db_url: str | None = None,
    check_db_url_password: bool = True,
    emit_smt2: str | None = None,
    json_out: str | None = None,
    stdout: Any = None,  # noqa: ANN401
    stderr: Any = None,  # noqa: ANN401
) -> int:
    """Execute lemma DAG proof, DRT, optional SMT2 export, and optional RLS audit."""
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr

    if emit_smt2 == "-" and json_out == "-":
        err_stream.write("Error: --emit-smt2 - and --json-out - cannot both write to stdout.\n")
        return EXIT_FINDING

    if check_db_url_password and db_url and has_database_url_password(db_url):
        err_stream.write(FORBIDDEN_ARGV_MSG + "\n")
        return EXIT_FINDING

    try:
        active_dag = build_canonical_lemma_dag() if dag is None else dag
        requested = _parse_lemma_ids(lemma_ids)
        known = {s.lemma_id for s in active_dag.topological_specs()}
        unknown = [lid for lid in requested if lid not in known]
        if unknown:
            err_stream.write(f"Error: Unknown lemma_id(s): {', '.join(unknown)}\n")
            return EXIT_FINDING

        if requested:
            closure_ids = _dependency_closure(active_dag, requested)
            sub_specs = [active_dag.get(lid) for lid in closure_ids]
            eval_dag = LemmaDAG(sub_specs)
            selected_set = set(requested)
        else:
            eval_dag = active_dag
            closure_ids = [s.lemma_id for s in active_dag.topological_specs()]
            selected_set = set(closure_ids)

        prover = FiniteDomainProver(permutations=permutations)
        proof_report = eval_dag.prove_all(prover=prover, verify_canaries=True)
        drt_report = run_drt_suite(
            eval_dag,
            seed=seed,
            samples_per_lemma=drt_samples,
        )
    except Exception as exc:  # noqa: BLE001
        err_stream.write(f"Error running lemma verification: {_sanitize_error_text(str(exc))}\n")
        return EXIT_RUNTIME_ERROR

    rls_summary: dict[str, Any] = {"executed": False}
    rls_ok = True
    if include_rls:
        if not db_url:
            err_stream.write(
                "Error: --include-rls requires --db-url, KANBAN_MIGRATOR_DATABASE_URL, "
                "DATABASE_URL, or KB_DATABASE_URL.\n"
            )
            return EXIT_RUNTIME_ERROR
        try:
            rls_report, rls_mode, missing_probes = asyncio.run(
                _execute_role_aware_rls_audit(
                    db_url,
                    equivalence_override=equivalence_override,
                    require_equivalence_probes=require_equivalence_probes,
                )
            )
        except Exception as exc:  # noqa: BLE001
            safe = _sanitize_error_text(str(exc), secret_url=db_url)
            err_stream.write(f"Error executing RLS audit: {safe}\n")
            return EXIT_RUNTIME_ERROR

        rls_ok = rls_report.all_proven and not missing_probes
        rls_summary = {
            "executed": True,
            "mode": rls_mode,
            "overall_verdict": rls_report.overall_verdict.value,
            "all_proven": rls_report.all_proven,
            "counts": dict(rls_report.counts),
            "equivalence_probes_executed": rls_report.equivalence_probes_executed,
            "equivalence_probes_passed": sum(1 for p in rls_report.equivalence_probes if p.passed),
            "equivalence_probes_total": len(rls_report.equivalence_probes),
            "role_violations": list(rls_report.role_violations),
            "secdef_violations": list(rls_report.secdef_violations),
            "exposed_view_violations": list(rls_report.exposed_view_violations),
            "missing_required_probes": missing_probes,
        }

    smt2_stdout: str | None = None
    smt2_files: list[str] = []
    if emit_smt2 is not None:
        try:
            export_ids = [lid for lid in closure_ids if lid in selected_set]
            smt2_stdout, smt2_files = _write_smt2_outputs(eval_dag, export_ids, emit_smt2)
        except Exception as exc:  # noqa: BLE001
            err_stream.write(f"Error exporting SMT-LIB2 scripts: {exc}\n")
            return EXIT_RUNTIME_ERROR

    drt_by_id = {res.lemma_id: res for res in drt_report.results}
    all_lemmas_payload = []
    for res in proof_report.results:
        if requested and res.lemma_id not in selected_set:
            continue
        drt_res = drt_by_id.get(res.lemma_id)
        item = res.to_dict()
        item["drt"] = drt_res.to_dict() if drt_res is not None else None
        all_lemmas_payload.append(item)

    selected_results = [
        res for res in proof_report.results if not requested or res.lemma_id in selected_set
    ]
    selected_drt = [
        res for res in drt_report.results if not requested or res.lemma_id in selected_set
    ]
    overall_proven = proof_report.all_proven and drt_report.all_passed and rls_ok
    exit_code = EXIT_OK if overall_proven else EXIT_FINDING

    payload: dict[str, Any] = {
        "schema_version": "kb-lemma-report/v1",
        "spec_tree_sha256": proof_report.catalog_merkle_root,
        "reflected_constants_sha256": proof_report.reflected_constants_sha256,
        "all_proven": overall_proven,
        "exit_code": exit_code,
        "total_duration_ms": round(proof_report.total_duration_ms + drt_report.duration_ms, 3),
        "summary": {
            "total_lemmas": len(selected_results),
            "proven_count": sum(1 for r in selected_results if r.verdict.value == "PROVEN"),
            "counterexample_count": sum(
                1 for r in selected_results if r.verdict.value == "COUNTEREXAMPLE"
            ),
            "stale_dependency_count": sum(
                1 for r in selected_results if r.verdict.value == "STALE_DEPENDENCY"
            ),
            "vacuous_assumptions_count": sum(
                1 for r in selected_results if r.verdict.value == "VACUOUS_ASSUMPTIONS"
            ),
            "complexity_exceeded_count": sum(
                1 for r in selected_results if r.verdict.value == "COMPLEXITY_BUDGET_EXCEEDED"
            ),
            "canaries_killed": sum(r.canaries_killed for r in selected_results),
            "canaries_total": sum(r.canaries_total for r in selected_results),
            "drt_executed": len(selected_drt) > 0,
            "drt_oracles_checked": len(selected_drt),
            "drt_samples_total": sum(r.samples_checked for r in selected_drt),
            "drt_mismatches_count": sum(1 for r in selected_drt if not r.passed),
        },
        "rls_equivalence_summary": rls_summary,
        "smt2_files": smt2_files,
        "lemmas": all_lemmas_payload,
    }
    json_text = json.dumps(payload, indent=2) + "\n"

    try:
        if json_out and json_out != "-":
            _atomic_write_text_secure(Path(json_out), json_text)
        if json_out == "-":
            out_stream.write(json_text)
        elif smt2_stdout is not None:
            out_stream.write(smt2_stdout)
        else:
            out_stream.write(_format_human_summary(payload))
    except Exception as exc:  # noqa: BLE001
        err_stream.write(f"Error writing verification output: {exc}\n")
        return EXIT_RUNTIME_ERROR

    return exit_code


def _cmd_lemmas_verify(args: argparse.Namespace) -> int:
    """CLI handler for `kanban-ctl lemmas verify`."""
    db_url: str | None = None
    if bool(args.include_rls):
        resolved_url, err_code = _resolve_cli_db_url(args)
        if resolved_url is None:
            return EXIT_FINDING if err_code == EXIT_FINDING else EXIT_RUNTIME_ERROR
        db_url = resolved_url

    return run_lemmas_verify(
        lemma_ids=args.lemma,
        drt_samples=int(args.drt_samples),
        permutations=int(args.permutations),
        include_rls=bool(args.include_rls),
        equivalence_override=args.equivalence,
        require_equivalence_probes=bool(args.require_equivalence_probes),
        db_url=db_url,
        check_db_url_password=bool(getattr(args, "db_url", None)),
        emit_smt2=args.emit_smt2,
        json_out=args.json_out,
    )


def register_lemmas_subparsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the `lemmas` formal verification subcommand group on kanban-ctl."""
    lemmas_p = subparsers.add_parser(
        "lemmas",
        help="Formal QF_BV security lemma verification and SMT-LIB2 export commands",
    )
    lemmas_subs = lemmas_p.add_subparsers(dest="lemmas_action", required=True)

    verify_p = lemmas_subs.add_parser(
        "verify",
        help="Prove the canonical security LemmaDAG, run DRT, and optionally audit Postgres RLS",
    )
    verify_p.add_argument(
        "--lemma",
        action="append",
        default=None,
        help="Verify specific lemma_id (repeatable or comma-separated); closes dependencies",
    )
    verify_p.add_argument(
        "--drt-samples",
        type=int,
        default=DEFAULT_DRT_SAMPLES,
        help=f"Deterministic DRT vectors per oracle (default: {DEFAULT_DRT_SAMPLES})",
    )
    verify_p.add_argument(
        "--permutations",
        type=int,
        default=8,
        help="ROBDD variable-ordering permutations for CV stability gate (default: 8)",
    )
    verify_p.add_argument(
        "--include-rls",
        action="store_true",
        default=False,
        help="Also run role-aware PostgreSQL RLS catalog/equivalence verification",
    )
    verify_p.add_argument(
        "--equivalence",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override SAVEPOINT equivalence probes (default: auto by PostgreSQL role)",
    )
    verify_p.add_argument(
        "--require-equivalence-probes",
        action="store_true",
        default=False,
        help="Exit 2 if --include-rls ran catalog-only without SAVEPOINT probes",
    )
    verify_p.add_argument(
        "--db-url",
        default=None,
        help="PostgreSQL connection URL without inline password (env fallback supported)",
    )
    verify_p.add_argument(
        "--emit-smt2",
        default=None,
        help="Write SMT-LIB v2.6 QF_BV files to directory or '-' for stdout",
    )
    verify_p.add_argument(
        "--json-out",
        default=None,
        help="Write kb-lemma-report/v1 JSON to file path or '-' for stdout",
    )
    verify_p.set_defaults(func=_cmd_lemmas_verify)
