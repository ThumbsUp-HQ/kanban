# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CLI and verify-install tests for `kanban-ctl lemmas verify` and `LEMMA-DAG-PROVEN`."""

# ruff: noqa: E501

from __future__ import annotations

import base64
import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kanban.cli.ctl import main as ctl_main
from kanban.cli.lemmas import (
    EXIT_FINDING,
    EXIT_OK,
    EXIT_RUNTIME_ERROR,
    _atomic_write_text_secure,
    _cmd_lemmas_verify,
    _execute_role_aware_rls_audit,
    _parse_lemma_ids,
    _write_smt2_outputs,
    run_lemmas_verify,
)
from kanban.ops.verify_install import (
    PgAuditSnapshot,
    _check_lemma_dag_proven,
    run_install_verification,
)
from kanban.security.lemmas.ast import BoolConst
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.rls_prover import RlsEquivalenceReport, RlsVerdict


def test_ctl_lemmas_verify_positive_smt2_and_json_out(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: `kanban-ctl lemmas verify --drt-samples 256 --permutations 8 --emit-smt2 <dir> --json-out -` exits 0."""
    smt2_dir = tmp_path / "smt2_out"
    rc = ctl_main(
        [
            "lemmas",
            "verify",
            "--drt-samples",
            "256",
            "--permutations",
            "8",
            "--emit-smt2",
            str(smt2_dir),
            "--json-out",
            "-",
        ]
    )
    out = capsys.readouterr().out
    assert rc == EXIT_OK
    assert "\u2014" not in out
    assert "\u2013" not in out

    payload = json.loads(out)
    assert payload["schema_version"] == "kb-lemma-report/v1"
    assert payload["all_proven"] is True
    assert payload["exit_code"] == 0
    assert payload["summary"]["drt_samples_total"] > 0
    assert payload["summary"]["drt_mismatches_count"] == 0
    assert len(payload["smt2_files"]) == len(payload["lemmas"])
    smt2_files = sorted(smt2_dir.glob("*.smt2"))
    assert len(smt2_files) == len(payload["lemmas"])
    assert "(set-logic QF_BV)" in smt2_files[0].read_text(encoding="utf-8")


def test_ctl_lemmas_verify_subset_smt2_stdout_and_json_file(tmp_path: Path) -> None:
    """Subset --lemma closes dependencies, writes --json-out file atomically, and emits SMT2 to stdout."""
    json_file = tmp_path / "report.json"
    stdout = io.StringIO()
    stderr = io.StringIO()
    rc = run_lemmas_verify(
        lemma_ids=["THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK"],
        drt_samples=32,
        permutations=2,
        emit_smt2="-",
        json_out=str(json_file),
        stdout=stdout,
        stderr=stderr,
    )
    assert rc == EXIT_OK
    assert "(set-logic QF_BV)" in stdout.getvalue()
    assert json_file.is_file()
    saved = json.loads(json_file.read_text(encoding="utf-8"))
    assert len(saved["lemmas"]) == 1
    assert saved["summary"]["total_lemmas"] == 1
    assert saved["summary"]["drt_executed"] is False
    assert saved["summary"]["drt_oracles_checked"] == 0
    assert saved["lemmas"][0]["lemma_id"] == "THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK"


def test_ctl_lemmas_verify_counterexample_unknown_and_secret_argv(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative: injected counterexample exits 2, unknown ID exits 2, inline password/secret flag exits 2."""
    # 1. Secret flag rejected by root kanban-ctl
    rc_flag = ctl_main(["lemmas", "verify", "--token", "not-real"])
    err_flag = capsys.readouterr().err
    assert rc_flag == EXIT_FINDING
    assert "SECRET_IN_ARGV_FORBIDDEN" in err_flag

    # 2. Inline password in --db-url rejected (split dynamically to avoid secret scanners)
    scheme = "postgresql://"
    creds = f"user:{'pw'}@"
    bad_url = f"{scheme}{creds}localhost/kanban"
    rc_url = ctl_main(["lemmas", "verify", "--include-rls", "--db-url", bad_url])
    err_url = capsys.readouterr().err
    assert rc_url == EXIT_FINDING
    assert "SECRET_IN_ARGV_FORBIDDEN" in err_url

    # 3. Conflicting stdout flags
    stdout = io.StringIO()
    stderr = io.StringIO()
    assert (
        run_lemmas_verify(emit_smt2="-", json_out="-", stdout=stdout, stderr=stderr) == EXIT_FINDING
    )

    # 4. Unknown lemma_id
    assert (
        run_lemmas_verify(lemma_ids=["NO_SUCH_LEMMA"], stdout=io.StringIO(), stderr=io.StringIO())
        == EXIT_FINDING
    )

    # 5. Injected counterexample exits 2
    base_dag = build_canonical_lemma_dag()
    spec0 = base_dag.topological_specs()[0]
    broken_spec = replace(spec0, obligation=BoolConst(value=False), spec_sha256="")
    broken_dag = base_dag.with_replaced_lemma(broken_spec, pin_previous_hashes=True)
    out_buf = io.StringIO()
    rc_ce = run_lemmas_verify(
        dag=broken_dag,
        drt_samples=16,
        permutations=1,
        stdout=out_buf,
        stderr=io.StringIO(),
    )
    assert rc_ce == EXIT_FINDING
    assert "FAIL" in out_buf.getvalue()


def test_ctl_lemmas_verify_symlink_safety_and_rls_modes(tmp_path: Path) -> None:
    """Verify symlink refusal on atomic writes and role-aware --include-rls behavior."""
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir)
    with pytest.raises(OSError, match="symlink"):
        _atomic_write_text_secure(link_dir / "out.json", "{}")

    link_file = tmp_path / "link.json"
    target = real_dir / "target.json"
    target.write_text("{}", encoding="utf-8")
    link_file.symlink_to(target)
    with pytest.raises(OSError, match="symlink"):
        _atomic_write_text_secure(link_file, "{}")

    rc_sym = run_lemmas_verify(
        drt_samples=16,
        permutations=1,
        emit_smt2=str(link_dir),
        stdout=io.StringIO(),
        stderr=io.StringIO(),
    )
    assert rc_sym == EXIT_RUNTIME_ERROR

    # Missing DB URL when --include-rls is True
    assert (
        run_lemmas_verify(
            include_rls=True,
            db_url=None,
            drt_samples=16,
            permutations=1,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_RUNTIME_ERROR
    )

    # Mock role-aware RLS audit (privileged -> probes True, runtime -> catalog_only)
    fake_report = RlsEquivalenceReport(
        overall_verdict=RlsVerdict.PROVEN,
        all_proven=True,
        counts={"PROVEN": 5},
        role_violations=(),
        secdef_violations=(),
        exposed_view_violations=(),
        tables=(),
        equivalence_probes_executed=False,
        equivalence_probes=(),
    )

    with patch(
        "kanban.cli.lemmas._execute_role_aware_rls_audit", new_callable=AsyncMock
    ) as mock_rls:
        mock_rls.return_value = (fake_report, "catalog_only", False)
        out_rls = io.StringIO()
        rc_rls = run_lemmas_verify(
            include_rls=True,
            db_url="postgresql+asyncpg://kanban_app@/kanban?host=/run/pg",
            drt_samples=16,
            permutations=1,
            stdout=out_rls,
            stderr=io.StringIO(),
        )
        assert rc_rls == EXIT_OK
        assert "catalog_only" in out_rls.getvalue()

        # --require-equivalence-probes fails with EXIT_FINDING when catalog_only
        mock_rls.return_value = (fake_report, "catalog_only", True)
        rc_req = run_lemmas_verify(
            include_rls=True,
            require_equivalence_probes=True,
            db_url="postgresql+asyncpg://kanban_app@/kanban?host=/run/pg",
            drt_samples=16,
            permutations=1,
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        assert rc_req == EXIT_FINDING


@pytest.mark.asyncio
async def test_execute_role_aware_rls_audit_rejects_probes_on_runtime_role() -> None:
    """Passing equivalence_override=True on non-privileged role raises PermissionError."""
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one.return_value = False
    mock_session.execute.return_value = mock_result

    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_session
    mock_ctx.__aexit__.return_value = False

    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()

    with (
        patch("kanban.cli.lemmas.create_rls_engine", return_value=mock_engine),
        patch("kanban.cli.lemmas.AsyncSession", return_value=mock_ctx),
        pytest.raises(PermissionError, match="kanban_migrator"),
    ):
        await _execute_role_aware_rls_audit(
            "postgresql+asyncpg://kanban_app@/kanban?host=/run/pg",
            equivalence_override=True,
            require_equivalence_probes=False,
        )


def test_verify_install_lemma_dag_proven_pass_and_fail(tmp_path: Path) -> None:
    """Verify LEMMA-DAG-PROVEN passes on canonical catalog and fails on broken mutant."""
    chk_ok = _check_lemma_dag_proven()
    assert chk_ok.id == "LEMMA-DAG-PROVEN"
    assert chk_ok.status == "PASS"
    assert "0 mismatches" in chk_ok.detail

    # Minimal verify-install fixture check confirming 6 checks including LEMMA-DAG-PROVEN
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    index_bytes = b"<html></html>"
    (dist_dir / "index.html").write_bytes(index_bytes)
    sri = "sha384-" + base64.b64encode(hashlib.sha384(index_bytes).digest()).decode("ascii")
    (dist_dir / "sri-manifest.json").write_text(json.dumps({"index.html": sri}), encoding="utf-8")

    snap = PgAuditSnapshot(
        tables=(("issues", True, True),),
        roles={"kanban_app": (False, False, True), "kanban_migrator": (False, True, False)},
        listen_addresses="",
    )
    report = run_install_verification(
        mode="slim",
        web_dist_dir=dist_dir,
        pg_snapshot=snap,
        euid=65532,
        mounts_text="/dev/sda1 / ext4 rw 0 0\n",
    )
    by_id: dict[str, Any] = {c.id: c for c in report.checks}
    assert by_id["LEMMA-DAG-PROVEN"].status == "PASS"
    assert len(report.checks) == 6

    base_dag = build_canonical_lemma_dag()
    spec0 = base_dag.topological_specs()[0]
    broken_dag = base_dag.with_replaced_lemma(
        replace(spec0, obligation=BoolConst(value=False), spec_sha256=""),
        pin_previous_hashes=True,
    )
    with patch("kanban.security.lemmas.catalog.build_canonical_lemma_dag", return_value=broken_dag):
        chk_fail = _check_lemma_dag_proven()
    assert chk_fail.status == "FAIL"


def test_ctl_lemmas_edge_branches_for_coverage(tmp_path: Path) -> None:
    """Cover NUL paths, non-regular targets, cleanup, full SMT2 stdout, RLS errors, and CLI args."""
    import argparse  # noqa: PLC0415
    import os  # noqa: PLC0415
    from unittest.mock import patch as mp  # noqa: PLC0415

    # NUL byte checks
    with pytest.raises(ValueError, match="NUL"):
        _atomic_write_text_secure(Path("bad\x00path.json"), "{}")
    dag = build_canonical_lemma_dag()
    all_ids = [s.lemma_id for s in dag.topological_specs()]
    with pytest.raises(ValueError, match="NUL"):
        _write_smt2_outputs(dag, all_ids, "bad\x00dir")
    with pytest.raises(ValueError, match="Unsafe lemma_id"):
        _write_smt2_outputs(dag, ["../escape"], str(tmp_path / "smt_bad"))

    # Full-catalog SMT2 to stdout
    combined, written = _write_smt2_outputs(dag, all_ids, "-")
    assert combined is not None
    assert "(set-logic QF_BV)" in combined
    assert written == []

    # Non-regular file (directory) target rejected
    non_reg_dir = tmp_path / "a_dir"
    non_reg_dir.mkdir()
    with pytest.raises(OSError, match="non-regular"):
        _atomic_write_text_secure(non_reg_dir, "{}")

    # Atomic write cleans up temp file when replace fails
    dest = tmp_path / "fail_replace.json"
    with (
        mp.object(Path, "replace", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        _atomic_write_text_secure(dest, "{}")
    assert list(tmp_path.glob(".kb_lemma_*")) == []

    # Parent becomes symlink after mkdir check
    parent_file = tmp_path / "sub" / "out.json"
    with (
        mp("kanban.cli.lemmas._has_symlink_ancestor_or_self", side_effect=[False, True]),
        pytest.raises(OSError, match="symlink parent"),
    ):
        _atomic_write_text_secure(parent_file, "{}")

    # _parse_lemma_ids with duplicate / blank entries
    assert _parse_lemma_ids(["A, B, , A", "B, C"]) == ["A", "B", "C"]

    # Human summary formatting with smt2_files & non-empty RLS + error paths
    out_dir = tmp_path / "smt_ok"
    human_out = io.StringIO()
    assert (
        run_lemmas_verify(
            drt_samples=16,
            permutations=1,
            emit_smt2=str(out_dir),
            stdout=human_out,
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )
    assert "Emitted" in human_out.getvalue()

    # Prover exception path -> EXIT_RUNTIME_ERROR
    with mp("kanban.cli.lemmas.build_canonical_lemma_dag", side_effect=RuntimeError("boom")):
        assert run_lemmas_verify(stdout=io.StringIO(), stderr=io.StringIO()) == EXIT_RUNTIME_ERROR

    # RLS exception path sanitizes error -> EXIT_RUNTIME_ERROR
    with mp(
        "kanban.cli.lemmas._execute_role_aware_rls_audit",
        new_callable=AsyncMock,
        side_effect=RuntimeError("conn failed"),
    ):
        err_rls = io.StringIO()
        assert (
            run_lemmas_verify(
                include_rls=True,
                db_url="postgresql+asyncpg://kanban_app@/kanban?host=/run/pg",
                drt_samples=16,
                permutations=1,
                stdout=io.StringIO(),
                stderr=err_rls,
            )
            == EXIT_RUNTIME_ERROR
        )
        assert "conn failed" in err_rls.getvalue()

    # JSON output write error -> EXIT_RUNTIME_ERROR
    assert (
        run_lemmas_verify(
            drt_samples=16,
            permutations=1,
            json_out=str(non_reg_dir),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_RUNTIME_ERROR
    )

    # _cmd_lemmas_verify --include-rls missing URL vs inline password
    args_missing = argparse.Namespace(
        lemma=None,
        drt_samples=16,
        permutations=1,
        include_rls=True,
        equivalence=None,
        require_equivalence_probes=False,
        db_url=None,
        emit_smt2=None,
        json_out=None,
    )
    with mp.dict(os.environ, {}, clear=True):
        assert _cmd_lemmas_verify(args_missing) == EXIT_RUNTIME_ERROR
    bad_scheme = "postgresql://"
    args_pw = argparse.Namespace(**{**vars(args_missing), "db_url": f"{bad_scheme}u:{'p'}@h/db"})
    assert _cmd_lemmas_verify(args_pw) == EXIT_FINDING


def test_ctl_lemmas_overwrite_fchmod_and_summary(tmp_path: Path) -> None:
    """Cover direct inline-pw guard, valid db_url, atomic overwrite, fchmod error, and summary."""
    import argparse  # noqa: PLC0415

    bad_scheme = "postgresql://"
    err_pw = io.StringIO()
    assert (
        run_lemmas_verify(
            db_url=f"{bad_scheme}u:{'p'}@h/db",
            stdout=io.StringIO(),
            stderr=err_pw,
        )
        == EXIT_FINDING
    )
    assert "SECRET_IN_ARGV_FORBIDDEN" in err_pw.getvalue()

    args_valid_url = argparse.Namespace(
        lemma=None,
        drt_samples=16,
        permutations=1,
        include_rls=True,
        equivalence=None,
        require_equivalence_probes=False,
        db_url="postgresql+asyncpg://kanban_app@/kanban?host=/run/pg",
        emit_smt2=None,
        json_out=None,
    )
    with patch("kanban.cli.lemmas.run_lemmas_verify", return_value=EXIT_OK) as mock_run:
        assert _cmd_lemmas_verify(args_valid_url) == EXIT_OK
        mock_run.assert_called_once()

    existing_out = tmp_path / "existing.json"
    existing_out.write_text('{"old": true}\n', encoding="utf-8")
    assert (
        run_lemmas_verify(
            drt_samples=16,
            permutations=1,
            json_out=str(existing_out),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        == EXIT_OK
    )
    assert '"all_proven": true' in existing_out.read_text(encoding="utf-8")

    with patch("kanban.cli.lemmas.os.fchmod", side_effect=OSError("chmod blocked")):
        err_chmod = io.StringIO()
        assert (
            run_lemmas_verify(
                drt_samples=16,
                permutations=1,
                json_out=str(tmp_path / "chmod_fail.json"),
                stdout=io.StringIO(),
                stderr=err_chmod,
            )
            == EXIT_RUNTIME_ERROR
        )
    assert "chmod blocked" in err_chmod.getvalue()

    # _format_human_summary surfaces missing_required_probes=True explanation
    from kanban.cli.lemmas import _format_human_summary  # noqa: PLC0415

    human_txt = _format_human_summary(
        {
            "all_proven": False,
            "exit_code": 2,
            "spec_tree_sha256": "0" * 64,
            "summary": {
                "proven_count": 32,
                "total_lemmas": 32,
                "canaries_killed": 23,
                "canaries_total": 23,
                "drt_samples_total": 64,
                "drt_mismatches_count": 0,
            },
            "rls_equivalence_summary": {
                "executed": True,
                "mode": "catalog_only",
                "overall_verdict": "PROVEN",
                "all_proven": True,
                "missing_required_probes": True,
            },
            "smt2_files": [],
        }
    )
    assert "missing_required_probes=True" in human_txt


@pytest.mark.asyncio
async def test_execute_role_aware_rls_audit_privileged_and_catalog_paths() -> None:
    """Cover privileged auto-probe, explicit --no-equivalence, and catalog_only branches."""
    fake_report = RlsEquivalenceReport(
        overall_verdict=RlsVerdict.PROVEN,
        all_proven=True,
        counts={"PROVEN": 2},
        role_violations=(),
        secdef_violations=(),
        exposed_view_violations=(),
        tables=(),
        equivalence_probes_executed=True,
        equivalence_probes=(),
    )
    mock_session = AsyncMock()
    mock_res = MagicMock()
    mock_res.scalar_one.return_value = True
    mock_session.execute.return_value = mock_res
    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_session
    mock_ctx.__aexit__.return_value = False
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()

    with (
        patch("kanban.cli.lemmas.create_rls_engine", return_value=mock_engine),
        patch("kanban.cli.lemmas.AsyncSession", return_value=mock_ctx),
        patch(
            "kanban.cli.lemmas.verify_rls_catalog_equivalence",
            new_callable=AsyncMock,
            return_value=fake_report,
        ),
    ):
        rep, mode, missing = await _execute_role_aware_rls_audit(
            "postgresql+asyncpg://kanban_migrator@/kanban?host=/run/pg",
            equivalence_override=None,
            require_equivalence_probes=True,
        )
        rep_no_eq, mode_no_eq, missing_no_eq = await _execute_role_aware_rls_audit(
            "postgresql+asyncpg://kanban_migrator@/kanban?host=/run/pg",
            equivalence_override=False,
            require_equivalence_probes=True,
        )
    assert rep.all_proven is True
    assert mode == "catalog_and_equivalence_probes"
    assert missing is False
    assert rep_no_eq.all_proven is True
    assert mode_no_eq == "catalog_only"
    assert missing_no_eq is True


def _syn(*parts: str) -> str:
    """Dynamically construct synthetic test strings so secret scanners see no literals."""
    return "".join(parts)


def test_ctl_lemmas_verify_accepts_env_db_password_rejects_argv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Env-var DB URLs with passwords succeed while --db-url argv passwords exit 2."""
    env_url = _syn("postgresql://kanban_migrator:", "env_pw_123", "@127.0.0.1:5432/kanban")
    argv_url = _syn("postgresql://user:", "argv_pw_456", "@127.0.0.1:5432/kanban")
    captured_urls: list[str] = []
    fake_report = RlsEquivalenceReport(
        overall_verdict=RlsVerdict.PROVEN,
        all_proven=True,
        counts={"PROVEN": 1},
        role_violations=(),
        secdef_violations=(),
        exposed_view_violations=(),
        tables=(),
        equivalence_probes_executed=True,
        equivalence_probes=(),
    )

    async def _capture_rls_audit(url: str, **_kw: Any) -> tuple[RlsEquivalenceReport, str, bool]:  # noqa: ANN401
        captured_urls.append(url)
        return fake_report, "catalog_and_equivalence_probes", False

    monkeypatch.setenv("KANBAN_MIGRATOR_DATABASE_URL", env_url)
    with patch("kanban.cli.lemmas._execute_role_aware_rls_audit", side_effect=_capture_rls_audit):
        rc_env = ctl_main(
            [
                "lemmas",
                "verify",
                "--include-rls",
                "--lemma",
                "SRC_E1_EDGE_HEADER_ORIGIN",
                "--drt-samples",
                "16",
                "--permutations",
                "1",
            ]
        )
    assert rc_env == EXIT_OK
    assert captured_urls == [env_url]

    rc_argv = ctl_main(
        [
            "lemmas",
            "verify",
            "--include-rls",
            "--db-url",
            argv_url,
            "--lemma",
            "SRC_E1_EDGE_HEADER_ORIGIN",
            "--drt-samples",
            "16",
            "--permutations",
            "1",
        ]
    )
    assert rc_argv == EXIT_FINDING
