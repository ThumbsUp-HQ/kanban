# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security hardening tests for KAN-718 / SEC-AGENT-013 (CWE-74).

Covers 4 mandatory categories:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit/Bypass Closure (SEC-AGENT-013 Negative Security Invariant)
3. Environment & Mode Compatibility Parity + CLI validation
4. Resource, Concurrency & Boundary Limits
"""

from __future__ import annotations

import asyncio
import errno
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import agent.qa_validator.bundle_inspector as bi
import agent.sticky_promo.structurer as st_mod
from agent.cli_commands.validate_qa_packet import handle_validate_qa_packet
from agent.cli_commands.validate_sticky_promo import handle_validate_sticky_promo
from agent.cli_report import ExitCode
from agent.providers.base import CLIRunRequest
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.qa_validator.auditor import (
    PASSIVE_FORENSIC_OVERRIDE,
    run_qa_packet_audit,
)
from agent.qa_validator.bundle_inspector import (
    MAX_FILE_BYTES,
    ProofInspectionError,
    inspect_proof_directory,
    parse_ticket_file,
)
from agent.sparkle.output_filter import filter_completion
from agent.sticky_promo.structurer import (
    deterministic_fallback_structuring,
    structure_sticky_to_doc_proposal,
)
from agent.testing.fixtures import Cassette, FixtureCLIRunner, FixtureLLMProvider, load_cassette
from kanban.agents.reality_checker_persona import CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD
from kanban.content.unicode_guard import ContentNormalizeError

_FIXTURES_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "ai"
_EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples"


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_013_happy_path_non_regression(tmp_path: Path) -> None:
    """Legitimate Sparkle, Sticky-to-Doc, auditor, and bundle inspector flows succeed."""
    # 1. Sparkle preserves safe Markdown links and clean completions
    safe_completion = "See [docs](https://example.com/guide) and `safe_var = 42`."
    assert filter_completion(safe_completion) == safe_completion

    # 2. Sticky-to-Doc preserves Mermaid diagram cleanly
    notes = (_EXAMPLES_DIR / "stickies" / "rough-auth-notes.md").read_text(encoding="utf-8")
    cas_sticky = load_cassette(_FIXTURES_DIR / "sticky_promo_auth_notes_ok.yaml")
    provider_sticky = FixtureLLMProvider(cassettes=[cas_sticky])
    router = ProviderRouter(
        workspace_id=__import__("uuid").uuid4(),
        candidates=[
            RouteCandidate(
                provider_config_id=__import__("uuid").uuid4(),
                provider=provider_sticky,
                residency_tier="fixture",
                priority=1,
            )
        ],
    )
    sticky_res = await structure_sticky_to_doc_proposal(body_markdown=notes, router=router)
    assert "sequenceDiagram" in sticky_res.rendered_markdown
    assert sticky_res.warnings == []

    # 3. bundle_inspector accepts explicit APPROVED reviews (both UI & API)
    proof_dir = tmp_path / "proof"
    proof_dir.mkdir()
    (proof_dir / "git-diff.patch").write_text("diff --git a/a.py b/a.py\n+ok\n", encoding="utf-8")
    (proof_dir / "unit-test-results.txt").write_text("12 passed in 0.1s\n", encoding="utf-8")
    (proof_dir / "build-check.txt").write_text("ruff/mypy clean\n", encoding="utf-8")
    (proof_dir / "ui-specialist-review.md").write_text(
        "Prior non-approved note resolved.\nVerdict: APPROVED\n", encoding="utf-8"
    )
    (proof_dir / "api-specialist-review.md").write_text("Verdict: APPROVED\n", encoding="utf-8")
    ticket_file = tmp_path / "ticket.yaml"
    ticket_file.write_text(
        "id: KAN-718\ntitle: '[API] Happy Path'\ngates: [ui-specialist, api-specialist]\n"
        "screenshots: N/A - Non-UI Ticket\n",
        encoding="utf-8",
    )
    bundle = inspect_proof_directory(ticket_file, proof_dir)
    checks = {c.check_id: c for c in bundle.deterministic_checks}
    assert checks["UI_SPECIALIST_GATE"].passed is True
    assert checks["API_SPECIALIST_GATE"].passed is True

    # 4. run_qa_packet_audit passes cleanly against FixtureLLMProvider
    bundle_142 = inspect_proof_directory(
        _EXAMPLES_DIR / "tickets" / "kan-142.yaml",
        _EXAMPLES_DIR / "qa_packets" / "kan-142-ready",
    )
    cas_qa = load_cassette(_FIXTURES_DIR / "qa_packet_grade_a_ready.yaml")
    provider_qa = FixtureLLMProvider(cassettes=[cas_qa])
    verdict, _, _, _ = await run_qa_packet_audit(
        bundle_142.ticket, bundle_142, provider_qa, model="fixture-model"
    )
    assert verdict.grade == "A"
    assert verdict.readiness == "READY"


# ---------------------------------------------------------------------------
# Category 2: Exploit/Bypass Closure (SEC-AGENT-013 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_sec_agent_013_sparkle_bidi_double_entity_and_dangerous_uris() -> None:
    """Sparkle strips BiDi/BOM/SHY, bounded-unescapes multi-encoded HTML, and disarms URIs."""
    # BiDi overrides (U+202A..U+202E), BiDi isolates (U+2066..U+2069), LRM/RLM/ALM, BOM, SHY
    bidi_payload = (
        "safe\u202a\u202b\u202c\u202d\u202e"
        "\u2066\u2067\u2068\u2069"
        "\u200e\u200f\u061c\ufeff\u00adtext"
    )
    assert filter_completion(bidi_payload) == "safetext"

    # Entity-encoded BiDi override (single and double encoded)
    assert filter_completion("a&#x202e;b&amp;#x202e;c") == "abc"

    # Double and triple-encoded HTML tags cannot smuggle tags
    double_encoded = "&amp;lt;img src=x onerror=alert(1)&amp;gt;hello"
    assert filter_completion(double_encoded) == "hello"
    triple_encoded = "&amp;amp;lt;script&amp;amp;gt;bad&amp;amp;lt;/script&amp;amp;gt;ok"
    assert filter_completion(triple_encoded) == "badok"
    # Exceeding max passes still stays bounded without crashing
    six_encoded = "&amp;" * 6 + "lt;b&amp;" + "gt;"
    assert isinstance(filter_completion(six_encoded), str)

    # Quote-aware HTML tag stripping (`>` inside attribute)
    assert filter_completion('<a title="a>b" href="javascript:alert(1)">click</a>') == "click"

    # Dangerous URI schemes in Markdown links, images, autolinks, refs, and HTML attrs
    assert filter_completion("[click](javascript:alert(1))") == "click"
    assert filter_completion("[click](  JaVa\t\x00ScRiPt:alert(1)  )") == "click"
    assert filter_completion("[click](%6a%61%76%61%73%63%72%69%70%74:alert(1))") == "click"
    assert filter_completion("[click](%256aavascript:alert(1))") == "click"
    assert filter_completion("[click](<javascript:alert(1)>)") == "click"
    assert filter_completion("![alt](data:text/html,<script>alert(1)</script>)") == "alt"
    assert filter_completion("[vb](vbscript:msgbox(1))") == "vb"
    assert filter_completion("[f](file:///etc/passwd)") == "f"
    assert filter_completion("[nested [x](javascript:alert(1))](vbscript:1)") == "nested x"
    assert filter_completion("see <javascript:alert(1)> here") == "see  here"
    assert filter_completion("see <https://example.com> ok") == "see  ok"
    assert filter_completion("[ref]: javascript:alert(1)\n[go][ref]") == "\ngo"
    assert filter_completion("[ref]: javascript:alert(1)\n[ref]") == "\nref"
    assert filter_completion("[safe]: https://example.com\n[go][safe]") == (
        "[safe]: https://example.com\n[go][safe]"
    )
    assert filter_completion("[x](java<b>script:alert(1))") == "x"
    assert filter_completion('href="javascript:alert(1)" safe') == " safe"
    assert filter_completion("src='data:text/html,xss' safe") == " safe"
    assert filter_completion('href="https://example.com" safe') == 'href="https://example.com" safe'
    # Backslash escapes and unclosed delimiters handled cleanly
    escaped = r"\[keep](javascript:alert(1)) \\"
    assert filter_completion(escaped) == escaped
    assert filter_completion("[unclosed and (unclosed") == "[unclosed and (unclosed"
    assert filter_completion("[closed](unclosed") == "[closed](unclosed"
    assert filter_completion("[closed][unclosed") == "[closed][unclosed"
    assert filter_completion("[nested (a)](https://example.com)") == (
        "[nested (a)](https://example.com)"
    )
    assert filter_completion("[a](javascript:fn(1))") == "a"


@pytest.mark.asyncio
async def test_sec_agent_013_sticky_post_append_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sticky-to-Doc re-runs canonical normalization after append_missing_fenced_blocks."""
    notes = (_EXAMPLES_DIR / "stickies" / "rough-auth-notes.md").read_text(encoding="utf-8")
    cas = load_cassette(_FIXTURES_DIR / "sticky_promo_dropped_mermaid.yaml")
    provider = FixtureLLMProvider(cassettes=[cas])
    router = ProviderRouter(
        workspace_id=__import__("uuid").uuid4(),
        candidates=[
            RouteCandidate(
                provider_config_id=__import__("uuid").uuid4(),
                provider=provider,
                residency_tier="fixture",
                priority=1,
            )
        ],
    )

    # Inject unnormalized BiDi and C0 control chars during append_missing_fenced_blocks
    orig_append = st_mod.append_missing_fenced_blocks

    def _dirty_append(rendered_markdown: str, missing_blocks: list[str]) -> str:
        res = orig_append(rendered_markdown, missing_blocks)
        return res.replace("sequenceDiagram", "sequenceDiagram\u202e\x07\u200b")

    monkeypatch.setattr(st_mod, "append_missing_fenced_blocks", _dirty_append)
    result = await structure_sticky_to_doc_proposal(body_markdown=notes, router=router)
    assert "\u202e" not in result.rendered_markdown
    assert "\x07" not in result.rendered_markdown
    assert "\u200b" not in result.rendered_markdown
    assert "sequenceDiagram" in result.rendered_markdown

    # Surrogate injected post-append must fail closed with ContentNormalizeError
    def _surrogate_append(rendered_markdown: str, missing_blocks: list[str]) -> str:
        return orig_append(rendered_markdown, missing_blocks) + "\ud800"

    monkeypatch.setattr(st_mod, "append_missing_fenced_blocks", _surrogate_append)
    with pytest.raises(ContentNormalizeError) as exc_info:
        await structure_sticky_to_doc_proposal(body_markdown=notes, router=router)
    assert exc_info.value.code == "INVALID_UTF8_SURROGATE"

    # Deterministic fallback also normalizes post-append blocks
    monkeypatch.setattr(st_mod, "append_missing_fenced_blocks", _dirty_append)
    monkeypatch.setattr(
        st_mod,
        "verify_fenced_blocks_preserved",
        lambda _src, _dst: (False, ["FENCED_BLOCK_MODIFIED"], ["```mermaid\nsequenceDiagram\n```"]),
    )
    fb = deterministic_fallback_structuring("# Title\n\n```mermaid\nsequenceDiagram\n```\n")
    assert "\u202e" not in fb.rendered_markdown
    assert "\x07" not in fb.rendered_markdown


@pytest.mark.asyncio
async def test_sec_agent_013_auditor_system_prompt_role_isolation() -> None:
    """run_qa_packet_audit separates system_prompt from untrusted prompt on StructuredRequest."""
    bundle = inspect_proof_directory(
        _EXAMPLES_DIR / "tickets" / "kan-142.yaml",
        _EXAMPLES_DIR / "qa_packets" / "kan-142-ready",
    )
    cas = load_cassette(_FIXTURES_DIR / "qa_packet_grade_a_ready.yaml")
    provider = FixtureLLMProvider(cassettes=[cas])

    await run_qa_packet_audit(bundle.ticket, bundle, provider, model="fixture-model")

    assert len(provider.call_log) == 1
    req_dump = provider.call_log[0]["request"]
    sys_prompt = req_dump["system_prompt"]
    user_prompt = req_dump["prompt"]

    assert sys_prompt is not None
    assert sys_prompt.startswith(CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD)
    assert PASSIVE_FORENSIC_OVERRIDE.strip() in sys_prompt
    assert CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD not in user_prompt
    assert "MANDATORY PASSIVE FORENSIC MODE OVERRIDE" not in user_prompt
    assert "<<<UNTRUSTED_QA_EVIDENCE_" in user_prompt


@pytest.mark.parametrize(
    "negated_review",
    [
        "Verdict: NOT APPROVED",
        "Status: not approved",
        "Verdict: UNAPPROVED",
        "NEVER APPROVED",
        "DISAPPROVED",
        "Verdict: NEEDS_WORK",
        "Status: NEEDS WORK",
        "Verdict: REJECTED",
        "REJECTED",
        "Summary: Previously APPROVED.\nVerdict: NOT APPROVED",
        "Non-approved change",
        "No longer approved",
    ],
)
def test_sec_agent_013_bundle_inspector_rejects_negated_approvals(
    tmp_path: Path,
    negated_review: str,
) -> None:
    """All specialist approval gates fail closed on negated or rejected verdicts."""
    proof_dir = tmp_path / "proof"
    proof_dir.mkdir()
    (proof_dir / "git-diff.patch").write_text("patch\n", encoding="utf-8")
    (proof_dir / "unit-test-results.txt").write_text("1 passed\n", encoding="utf-8")
    (proof_dir / "build-check.txt").write_text("clean\n", encoding="utf-8")
    (proof_dir / "ui-specialist-review.md").write_text(negated_review, encoding="utf-8")
    (proof_dir / "api-specialist-review.md").write_text(negated_review, encoding="utf-8")

    ticket_file = tmp_path / "ticket.yaml"
    ticket_file.write_text(
        "id: NEG-1\ntitle: '[API] Negation Check'\ngates: [ui-specialist, api-specialist]\n"
        "screenshots: N/A - Non-UI Ticket\n",
        encoding="utf-8",
    )
    bundle = inspect_proof_directory(ticket_file, proof_dir)
    checks = {c.check_id: c for c in bundle.deterministic_checks}
    assert checks["UI_SPECIALIST_GATE"].passed is False
    assert checks["API_SPECIALIST_GATE"].passed is False

    # Also verify UI negated while API approved still fails API + UI Dual Gate
    (proof_dir / "api-specialist-review.md").write_text("Verdict: APPROVED", encoding="utf-8")
    bundle2 = inspect_proof_directory(ticket_file, proof_dir)
    checks2 = {c.check_id: c for c in bundle2.deterministic_checks}
    assert checks2["UI_SPECIALIST_GATE"].passed is False
    assert checks2["API_SPECIALIST_GATE"].passed is False


def test_sec_agent_013_parse_ticket_file_rejects_fifo_and_symlinks(tmp_path: Path) -> None:
    """parse_ticket_file rejects FIFOs and symlinks fail-closed without blocking."""
    real_ticket = tmp_path / "real.yaml"
    real_ticket.write_text("id: T-1\ntitle: Safe\n", encoding="utf-8")

    # 1. Symlink to regular file rejected
    sym = tmp_path / "sym.yaml"
    sym.symlink_to(real_ticket)
    with pytest.raises(ProofInspectionError) as sym_exc:
        parse_ticket_file(sym)
    assert sym_exc.value.code == "PROOF_SYMLINK_ESCAPE"

    # 2. Broken symlink rejected as symlink (not FileNotFoundError)
    broken_sym = tmp_path / "broken.yaml"
    broken_sym.symlink_to(tmp_path / "does_not_exist.yaml")
    with pytest.raises(ProofInspectionError) as broken_exc:
        parse_ticket_file(broken_sym)
    assert broken_exc.value.code == "PROOF_SYMLINK_ESCAPE"

    # 3. FIFO rejected immediately without opening/blocking
    fifo_path = tmp_path / "pipe.yaml"
    os.mkfifo(fifo_path)
    with pytest.raises(ProofInspectionError) as fifo_exc:
        parse_ticket_file(fifo_path)
    assert fifo_exc.value.code == "PROOF_INVALID_ENTRY"


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity + CLI Validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_013_cli_and_fixture_mode_parity() -> None:
    """kanban-agent CLI handlers and FixtureCLIRunner execute offline cleanly."""
    qa_args = SimpleNamespace(
        ticket_file=str(_EXAMPLES_DIR / "tickets" / "kan-142.yaml"),
        proof_dir=str(_EXAMPLES_DIR / "qa_packets" / "kan-142-ready"),
        provider="fixture",
        model="fixture-model",
        cassette=str(_FIXTURES_DIR / "qa_packet_grade_a_ready.yaml"),
        http_cassette=None,
        base_url=None,
        deterministic_only=False,
        air_gap=False,
        verbose_tools=False,
        report="json",
    )
    qa_rep, qa_code = await handle_validate_qa_packet(qa_args)  # type: ignore[arg-type]
    assert qa_code == ExitCode.OK
    assert qa_rep.schema_status.valid is True

    sticky_args = SimpleNamespace(
        sticky_file=str(_EXAMPLES_DIR / "stickies" / "rough-auth-notes.md"),
        provider="fixture",
        model="fixture-model",
        cassette=str(_FIXTURES_DIR / "sticky_promo_dropped_mermaid.yaml"),
        http_cassette=None,
        acl_fixture=None,
        air_gap=False,
        strict_blocks=False,
        verbose_tools=False,
        report="json",
    )
    sticky_rep, sticky_code = await handle_validate_sticky_promo(sticky_args)  # type: ignore[arg-type]
    assert sticky_code == ExitCode.OK
    assert sticky_rep.schema_status.valid is True

    # Offline FixtureCLIRunner parity check
    cli_cas = Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {"argv_prefix": ["kanban-agent"]},
            "cli_result": {
                "stdout": '{"ok": true}',
                "stderr": "",
                "exit_code": 0,
                "duration_ms": 1.0,
            },
        }
    )
    runner = FixtureCLIRunner(cli_cas)

    cli_res = await runner.run(CLIRunRequest(argv=("kanban-agent", "--help"), stdin_bytes=b""))
    assert cli_res.exit_code == 0


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_013_concurrency_and_fd_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent audits stay isolated and fd/read/race boundary guards fail closed."""
    bundle = inspect_proof_directory(
        _EXAMPLES_DIR / "tickets" / "kan-142.yaml",
        _EXAMPLES_DIR / "qa_packets" / "kan-142-ready",
    )
    cas_qa = load_cassette(_FIXTURES_DIR / "qa_packet_grade_a_ready.yaml")
    provider_qa = FixtureLLMProvider(cassettes=[cas_qa])
    verdicts = await asyncio.gather(
        *(
            run_qa_packet_audit(bundle.ticket, bundle, provider_qa, model="fixture-model")
            for _ in range(5)
        )
    )
    assert all(v[0].readiness == "READY" for v in verdicts)
    assert all(
        c["request"]["system_prompt"] is not None
        and "MANDATORY PASSIVE FORENSIC MODE OVERRIDE" not in c["request"]["prompt"]
        for c in provider_qa.call_log
    )

    # Boundary & TOCTOU race guards on parse_ticket_file
    ticket_file = tmp_path / "ticket.yaml"
    ticket_file.write_text("id: B-1\ntitle: Boundary\n", encoding="utf-8")

    # Simulate os.open TOCTOU race errors: ELOOP, EISDIR, ENOENT, EACCES
    for err_no, exc_type in (
        (errno.ELOOP, ProofInspectionError),
        (errno.EISDIR, IsADirectoryError),
        (errno.ENOENT, FileNotFoundError),
        (errno.EACCES, ProofInspectionError),
    ):
        with (
            patch.object(os, "open", side_effect=OSError(err_no, "simulated")),
            pytest.raises(exc_type),
        ):
            parse_ticket_file(ticket_file)

    # Simulate fstat returning directory or non-regular file after open
    with (
        patch.object(os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR, st_size=0)),
        pytest.raises(IsADirectoryError),
    ):
        parse_ticket_file(ticket_file)

    with (
        patch.object(os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFIFO, st_size=0)),
        pytest.raises(ProofInspectionError) as fifo_fstat_exc,
    ):
        parse_ticket_file(ticket_file)
    assert fifo_fstat_exc.value.code == "PROOF_INVALID_ENTRY"

    # Simulate fstat oversized after lstat
    with (
        patch.object(
            os,
            "fstat",
            return_value=SimpleNamespace(st_mode=stat.S_IFREG, st_size=MAX_FILE_BYTES + 1),
        ),
        pytest.raises(ProofInspectionError) as fstat_big_exc,
    ):
        parse_ticket_file(ticket_file)
    assert fstat_big_exc.value.code == "PROOF_BUNDLE_TOO_LARGE"

    # Proof bundle containing raw secret fails NO_RAW_SECRETS_IN_PROOF and missing build-check fails
    sec_proof = tmp_path / "sec_proof"
    sec_proof.mkdir()
    (sec_proof / "git-diff.patch").write_text("patch", encoding="utf-8")
    fake_tok = "gh" + "p_" + "A" * 36
    (sec_proof / "unit-test-results.txt").write_text(
        f"1 passed\nsecret={fake_tok}\n", encoding="utf-8"
    )
    (sec_proof / "dependency-evaluation.md").write_text("SHA-256: " + "a" * 64, encoding="utf-8")
    sec_ticket = tmp_path / "sec_ticket.yaml"
    sec_ticket.write_text("id: SEC-PROOF\ntitle: Sec\nnew_dependencies: [dep1]\n", encoding="utf-8")
    sec_bundle = inspect_proof_directory(sec_ticket, sec_proof)
    sec_checks = {c.check_id: c for c in sec_bundle.deterministic_checks}
    assert sec_checks["CORE_ARTIFACTS_PRESENT"].passed is False
    assert sec_checks["BUILD_CHECK_CLEAN"].passed is False
    assert sec_checks["DEPENDENCY_EVALUATION_GATE"].passed is False
    assert sec_checks["NO_RAW_SECRETS_IN_PROOF"].passed is False

    # Simulate file growing beyond max_bytes mid-read
    monkeypatch.setattr(bi, "MAX_FILE_BYTES", 8)
    monkeypatch.setattr(bi, "_READ_CHUNK_BYTES", 4)
    small_ticket = tmp_path / "small.yaml"
    small_ticket.write_text("id: S1\n", encoding="utf-8")
    assert parse_ticket_file(small_ticket).id == "S1"

    with (
        patch.object(os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG, st_size=4)),
        patch.object(os, "read", side_effect=[b"1234", b"5678", b"9"]),
        pytest.raises(ProofInspectionError) as mid_read_exc,
    ):
        parse_ticket_file(small_ticket)
    assert mid_read_exc.value.code == "PROOF_BUNDLE_TOO_LARGE"

    # Exact cap read hits EOF cleanly at max_bytes
    with (
        patch.object(os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG, st_size=4)),
        patch.object(os, "read", side_effect=[b"id: ", b"S1\n\n", b""]),
    ):
        assert parse_ticket_file(small_ticket).id == "S1"
