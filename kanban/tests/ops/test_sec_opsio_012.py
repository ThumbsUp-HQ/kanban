# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security hardening tests for SEC-OPSIO-012 (KAN-674).

Covers:
1. Authorized Happy-Path Non-Regression (Positive) for scrub=False and scrub=True
   portable bundle exports, including API handler parity.
2. Exploit/Bypass Closure (SEC-OPSIO-012 Negative Security Invariant):
   - Sensitive tokens/credentials in WorkflowState.name, Attachment.original_filename,
     and IssueKeyAlias.legacy_key are scrubbed when scrub=True (entities + front matter).
   - YAML front-matter scalar values (state, priority, key, title, timestamps) are
     safely serialized so newlines or YAML syntax in WorkflowState.name or keys cannot
     inject arbitrary front-matter keys into exported Markdown files.
   - Attachment streaming streams blobs in bounded chunks directly from disk without
     buffering all attachment blobs in memory or calling blob_store.read(), and
     export_bundle uses SpooledTemporaryFile with disk rollover support.
3. Environment & Mode Compatibility Parity (resolved default attachments_dir,
   missing dir / missing blob / PermissionError fallback, deduplicated blobs,
   export_bundle vs export_to_file byte parity, _yaml_scalar reserved keywords).
4. Resource, Concurrency & Boundary Limits (SAVEPOINT-isolated kanban_app with
   FORCE ROW LEVEL SECURITY cross-workspace isolation, concurrent exports,
   missing workspace / fallback metadata, >=95% coverage on portable_bundle.py).
"""
# ruff: noqa: E501, SIM117, TC002, TC003, ANN401, PLR0913

from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import json
import os
import tarfile
import tempfile
import tracemalloc
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import IssueKeyAlias
from database.tests.conftest import bootstrap_workspace_admin
from kanban.api.deps import PrincipalContext
from kanban.api.v1.admin.exports import AdminPortableExportRequest, export_portable_workspace
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.exporter import portable_bundle as pb_mod
from kanban.exporter.portable_bundle import (
    _EMPTY_SHA256,
    PortableWorkspaceExporter,
    _hash_and_size_file,
    _serialize_value,
    _to_jsonl_bytes,
    _yaml_scalar,
)

_EXPECTED_FRONT_MATTER_KEYS = frozenset(
    {"key", "title", "state", "priority", "created_at", "updated_at"}
)


def _extract_bundle_members(bundle_bytes: bytes) -> tuple[dict[str, bytes], list[tarfile.TarInfo]]:
    """Extract all member bytes and TarInfo headers from a .tar.gz portable bundle."""
    files: dict[str, bytes] = {}
    infos: list[tarfile.TarInfo] = []
    with gzip.GzipFile(fileobj=io.BytesIO(bundle_bytes), mode="rb") as gz:
        with tarfile.TarFile(fileobj=gz, mode="r") as tar:
            for member in tar.getmembers():
                infos.append(member)
                extracted = tar.extractfile(member)
                assert extracted is not None
                files[member.name] = extracted.read()
    return files, infos


def _parse_front_matter(markdown_text: str) -> tuple[dict[str, Any], str]:
    """Parse YAML front matter and return (parsed_dict, raw_yaml_block)."""
    assert markdown_text.startswith("---\n")
    end_idx = markdown_text.find("\n---\n\n", 4)
    assert end_idx != -1, f"Missing closing front-matter delimiter in: {markdown_text!r}"
    raw_yaml = markdown_text[4:end_idx]
    parsed = yaml.safe_load(raw_yaml)
    assert isinstance(parsed, dict)
    return parsed, raw_yaml


class _FakeExecuteResult:
    """Minimal SQLAlchemy execute result stub for deterministic unit-level export tests."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalars(self) -> _FakeExecuteResult:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeExportSession:
    """In-memory async session stub returning controlled ORM-like objects per query."""

    def __init__(
        self,
        *,
        workspace: Any,
        projects: list[Any] | None = None,
        states: list[Any] | None = None,
        priorities: list[Any] | None = None,
        labels: list[Any] | None = None,
        cycles: list[Any] | None = None,
        modules: list[Any] | None = None,
        issues: list[Any] | None = None,
        comments: list[Any] | None = None,
        aliases: list[Any] | None = None,
        object_links: list[Any] | None = None,
        docs: list[Any] | None = None,
        pages: list[Any] | None = None,
        obj_meta: list[tuple[Any, Any, Any, Any]] | None = None,
        stickies: list[Any] | None = None,
        attachments: list[Any] | None = None,
    ) -> None:
        self._responses: list[list[Any]] = [
            [workspace] if workspace is not None else [],
            projects or [],
        ]
        if projects:
            self._responses.extend(
                [
                    states or [],
                    priorities or [],
                    labels or [],
                    cycles or [],
                    modules or [],
                ]
            )
        self._responses.append(issues or [])
        if issues:
            self._responses.append(comments or [])
        self._responses.extend(
            [
                aliases or [],
                object_links or [],
                docs or [],
                pages or [],
                obj_meta or [],
                stickies or [],
                attachments or [],
            ]
        )
        self._idx = 0

    async def execute(self, _stmt: Any, _params: Any = None) -> _FakeExecuteResult:
        if self._idx >= len(self._responses):
            msg = f"Unexpected extra SQL execute call #{self._idx}"
            raise AssertionError(msg)
        rows = self._responses[self._idx]
        self._idx += 1
        return _FakeExecuteResult(rows)


async def _seed_workspace_fixture(
    db_session: AsyncSession,
    tmp_path: Path,
    *,
    state_name: str = "Triage",
    attachment_filename: str = "diagram.png",
    legacy_key: str = "JIRA-42",
    issue_summary: str = "Normal Issue Summary",
    issue_desc: str = "Clean issue description",
    doc_key: str = "DOC-guide",
    blob_payload: bytes = b"png-payload-bytes",
    att_subdir: str = "attachments",
) -> tuple[PrincipalContext, uuid.UUID, str, Path]:
    """Seed an isolated RLS-enforced workspace with entities and attachment blobs."""
    ws_id, admin_id = await bootstrap_workspace_admin(db_session)
    await db_session.execute(
        text(
            "SELECT set_config('app.current_workspace_id', :ws, true), "
            "set_config('app.current_principal_id', :pid, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"ws": str(ws_id), "pid": str(admin_id)},
    )
    ws_slug = (
        await db_session.execute(text("SELECT slug FROM workspaces WHERE id = :ws"), {"ws": ws_id})
    ).scalar_one()

    caller = PrincipalContext(principal_id=admin_id, workspace_id=ws_id, aal_level=2)

    proj_id = (
        await db_session.execute(
            text(
                "SELECT register_object('project'::object_kind, :ws, NULL, 'OPS', 'Ops Project', :admin)"
            ),
            {"ws": ws_id, "admin": admin_id},
        )
    ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO projects (id, workspace_id, identifier, name, description_markdown) "
            "VALUES (:id, :ws, 'OPS', 'Ops Project', 'Ops project description')"
        ),
        {"id": proj_id, "ws": ws_id},
    )

    state_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO workflow_states (id, workspace_id, project_id, name, state_group, color_hex, sort_order, is_default) "
            "VALUES (:id, :ws, :proj, :name, 'started', '#336699', 99, false)"
        ),
        {"id": state_id, "ws": ws_id, "proj": proj_id, "name": state_name},
    )

    prio_id = (
        await db_session.execute(
            text(
                "SELECT id FROM project_priorities WHERE project_id = :proj AND is_default LIMIT 1"
            ),
            {"proj": proj_id},
        )
    ).scalar_one()

    seq = (
        await db_session.execute(text("SELECT allocate_issue_sequence(:proj)"), {"proj": proj_id})
    ).scalar_one()

    iss_id = (
        await db_session.execute(
            text("SELECT register_object('issue'::object_kind, :ws, :proj, :key, :title, :admin)"),
            {
                "ws": ws_id,
                "proj": proj_id,
                "key": f"OPS-{seq}",
                "title": issue_summary,
                "admin": admin_id,
            },
        )
    ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO issues (id, workspace_id, project_id, sequence_id, summary, description_markdown, state_id, priority_id, created_by_id, original_created_by_id, board_rank) "
            "VALUES (:id, :ws, :proj, :seq, :summary, :desc, :state, :prio, :admin, :admin, '0|hzzzzz:')"
        ),
        {
            "id": iss_id,
            "ws": ws_id,
            "proj": proj_id,
            "seq": seq,
            "summary": issue_summary,
            "desc": issue_desc,
            "state": state_id,
            "prio": prio_id,
            "admin": admin_id,
        },
    )

    db_session.add(
        IssueKeyAlias(
            workspace_id=ws_id,
            legacy_key=legacy_key,
            issue_id=iss_id,
            source_system="jira",
        )
    )

    doc_id = (
        await db_session.execute(
            text(
                "SELECT register_object('doc'::object_kind, :ws, :proj, :ckey, 'Runbook', :admin)"
            ),
            {"ws": ws_id, "proj": proj_id, "ckey": doc_key, "admin": admin_id},
        )
    ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO docs (id, workspace_id, project_id, title, body_markdown) "
            "VALUES (:id, :ws, :proj, 'Runbook', 'Operational runbook body')"
        ),
        {"id": doc_id, "ws": ws_id, "proj": proj_id},
    )

    att_dir = tmp_path / att_subdir
    att_dir.mkdir(parents=True, exist_ok=True)
    blob_store = LocalFilesystemBlobStore(att_dir)
    storage_key, raw_sha = blob_store.store(blob_payload)
    att_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO attachments (id, workspace_id, project_id, issue_id, uploaded_by_id, original_filename, content_type, byte_size, blob_sha256, storage_key) "
            "VALUES (:id, :ws, :proj, :iss, :admin, :fname, 'image/png', :bsize, :sha, :skey)"
        ),
        {
            "id": att_id,
            "ws": ws_id,
            "proj": proj_id,
            "iss": iss_id,
            "admin": admin_id,
            "fname": attachment_filename,
            "bsize": len(blob_payload),
            "sha": raw_sha,
            "skey": storage_key,
        },
    )

    await db_session.flush()
    return caller, ws_id, ws_slug, att_dir


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_category1_happy_path_portable_bundle_scrub_false_and_true(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Authorized exports work cleanly for scrub=False and scrub=True with deterministic digests."""
    caller, ws_id, ws_slug, att_dir = await _seed_workspace_fixture(
        db_session,
        tmp_path,
        state_name="In Review",
        attachment_filename="architecture-v1.png",
        legacy_key="JIRA-101",
        issue_summary="Implement streaming tar export",
        issue_desc="Clean authorized description without secrets.",
    )
    exporter = PortableWorkspaceExporter(
        session=db_session,
        workspace_id=ws_id,
        caller=caller,
        attachments_dir=att_dir,
    )

    raw_a = await exporter.export_bundle(scrub=False)
    raw_b = await exporter.export_bundle(scrub=False)
    assert raw_a == raw_b

    files_unscrubbed, infos_unscrubbed = _extract_bundle_members(raw_a)
    assert [m.name for m in infos_unscrubbed] == sorted(m.name for m in infos_unscrubbed)
    for info in infos_unscrubbed:
        assert (info.mtime, info.uid, info.gid, info.uname, info.gname, info.mode) == (
            0,
            0,
            0,
            "",
            "",
            0o644,
        )

    manifest = json.loads(files_unscrubbed["manifest.json"].decode("utf-8"))
    assert manifest["scrubbed"] is False
    for path_key, expected_sha in manifest["files"].items():
        assert hashlib.sha256(files_unscrubbed[path_key]).hexdigest() == expected_sha

    issue_md = files_unscrubbed["markdown/issues/OPS-1.md"].decode("utf-8")
    parsed_issue, _ = _parse_front_matter(issue_md)
    assert set(parsed_issue.keys()) == _EXPECTED_FRONT_MATTER_KEYS
    assert parsed_issue["key"] == "OPS-1"
    assert parsed_issue["state"] == "In Review"

    # scrub=True non-regression for clean authorized content
    scrubbed_bytes = await exporter.export_bundle(scrub=True)
    files_scrubbed, _ = _extract_bundle_members(scrubbed_bytes)
    manifest_scrubbed = json.loads(files_scrubbed["manifest.json"].decode("utf-8"))
    assert manifest_scrubbed["scrubbed"] is True
    assert "In Review" in files_scrubbed["entities/states.jsonl"].decode("utf-8")
    assert "architecture-v1.png" in files_scrubbed["entities/attachments.jsonl"].decode("utf-8")
    assert "JIRA-101" in files_scrubbed["entities/issue_key_aliases.jsonl"].decode("utf-8")

    # API caller contract regression check
    req = AdminPortableExportRequest(workspace_slug=ws_slug, scrub=True)
    resp = await export_portable_workspace(req, caller=caller, session=db_session)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/gzip"
    api_files, _ = _extract_bundle_members(bytes(resp.body))
    assert json.loads(api_files["manifest.json"].decode("utf-8"))["scrubbed"] is True


# ---------------------------------------------------------------------------
# Category 2: Exploit/Bypass Closure (SEC-OPSIO-012 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_category2_scrubs_workflow_state_attachment_filename_and_legacy_key_in_db_and_unit(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Sensitive tokens in WorkflowState.name, Attachment.original_filename, and IssueKeyAlias.legacy_key are scrubbed."""
    tok_state = "kb_adm_11111111111111111111111111111111"
    tok_att = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"
    dsn_att = "https://ops:SuperSecretPass@db.internal:5432/kanban"
    tok_alias = "sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz123456"

    # 1. Real RLS-enforced DB export for WorkflowState.name and Attachment.original_filename
    caller, ws_id, _, att_dir = await _seed_workspace_fixture(
        db_session,
        tmp_path,
        state_name=f"Escalated {tok_state}",
        attachment_filename=f"creds {tok_att} {dsn_att}.png",
        legacy_key="JIRA-777",
    )
    exporter = PortableWorkspaceExporter(
        session=db_session,
        workspace_id=ws_id,
        caller=caller,
        attachments_dir=att_dir,
    )

    unscrubbed_files, _ = _extract_bundle_members(await exporter.export_bundle(scrub=False))
    assert tok_state in unscrubbed_files["markdown/issues/OPS-1.md"].decode("utf-8")
    assert tok_att in unscrubbed_files["entities/attachments.jsonl"].decode("utf-8")

    scrubbed_files, _ = _extract_bundle_members(await exporter.export_bundle(scrub=True))
    states_jsonl = scrubbed_files["entities/states.jsonl"].decode("utf-8")
    att_jsonl = scrubbed_files["entities/attachments.jsonl"].decode("utf-8")
    issue_md = scrubbed_files["markdown/issues/OPS-1.md"].decode("utf-8")

    assert tok_state not in states_jsonl
    assert tok_state not in issue_md
    assert "[REDACTED:KANBAN_KEY]" in states_jsonl
    assert "[REDACTED:KANBAN_KEY]" in issue_md

    assert tok_att not in att_jsonl
    assert "SuperSecretPass" not in att_jsonl
    assert "[REDACTED:GITHUB_TOKEN]" in att_jsonl
    assert "[REDACTED:CONNECTION_URI]" in att_jsonl

    # 2. Controlled session export verifying IssueKeyAlias.legacy_key scrubbing
    #    (Postgres CHECK constraint restricts legacy_key format, so mock session tests arbitrary payloads)
    now = datetime.now(UTC)
    ws_uuid = uuid.uuid4()
    proj_uuid = uuid.uuid4()
    st_uuid = uuid.uuid4()
    pr_uuid = uuid.uuid4()
    iss_uuid = uuid.uuid4()
    doc_uuid = uuid.uuid4()

    fake_session = _FakeExportSession(
        workspace=SimpleNamespace(id=ws_uuid, slug="sec-ws", name="Sec WS"),
        projects=[
            SimpleNamespace(
                id=proj_uuid,
                workspace_id=ws_uuid,
                identifier="SEC",
                name="Sec Proj",
                description_markdown="desc",
            )
        ],
        states=[
            SimpleNamespace(
                id=st_uuid,
                project_id=proj_uuid,
                name=f"State {tok_state}",
                state_group="started",
                emoji=None,
                color_hex="#000000",
                sort_order=1,
                is_default=True,
            )
        ],
        priorities=[
            SimpleNamespace(
                id=pr_uuid,
                project_id=proj_uuid,
                slug="high",
                label="High",
                emoji=None,
                color_hex="#ff0000",
                sort_order=1,
                is_default=True,
            )
        ],
        issues=[
            SimpleNamespace(
                id=iss_uuid,
                workspace_id=ws_uuid,
                project_id=proj_uuid,
                sequence_id=9,
                summary="Issue",
                description_markdown="Body",
                state_id=st_uuid,
                priority_id=pr_uuid,
            )
        ],
        aliases=[
            SimpleNamespace(
                workspace_id=ws_uuid,
                legacy_key=f"LEGACY {tok_alias}",
                issue_id=iss_uuid,
                source_system="jira",
                created_at=now,
            )
        ],
        docs=[
            SimpleNamespace(
                id=doc_uuid,
                workspace_id=ws_uuid,
                project_id=proj_uuid,
                title="Doc",
                body_markdown="Body",
                hierarchy_path="root.doc1",
                version_seq=1,
            )
        ],
        obj_meta=[
            (iss_uuid, now, now, "SEC-9"),
            (doc_uuid, now, now, f"DOC-{tok_state}"),
        ],
        attachments=[
            SimpleNamespace(
                id=uuid.uuid4(),
                workspace_id=ws_uuid,
                project_id=proj_uuid,
                issue_id=iss_uuid,
                original_filename=f"secret {tok_att}.png",
                content_type="image/png",
                byte_size=0,
                blob_sha256=b"\x00" * 32,
                storage_key="sha256/00/00/" + ("00" * 32),
            )
        ],
    )
    mock_exporter = PortableWorkspaceExporter(
        session=fake_session,  # type: ignore[arg-type]
        workspace_id=ws_uuid,
        attachments_dir=tmp_path / "nonexistent_att_dir",
    )
    mock_files, _ = _extract_bundle_members(await mock_exporter.export_bundle(scrub=True))
    aliases_jsonl = mock_files["entities/issue_key_aliases.jsonl"].decode("utf-8")
    assert tok_alias not in aliases_jsonl
    assert "[REDACTED:API_KEY]" in aliases_jsonl
    assert tok_state not in mock_files["markdown/docs/root/doc1.md"].decode("utf-8")
    assert tok_att not in mock_files["entities/attachments.jsonl"].decode("utf-8")


@pytest.mark.asyncio
async def test_category2_yaml_front_matter_injection_blocked_in_state_and_keys(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Newlines and YAML metacharacters in WorkflowState.name or keys cannot inject front-matter keys."""
    injected_state = "Done\ninjected_key: pwned\n---\n# hijacked"
    caller, ws_id, _, att_dir = await _seed_workspace_fixture(
        db_session,
        tmp_path,
        state_name=injected_state,
        issue_summary='Title\nfake_key: "injected"\n---\n',
        doc_key="DOC-1\ninjected_doc_key: pwned",
    )
    exporter = PortableWorkspaceExporter(
        session=db_session,
        workspace_id=ws_id,
        caller=caller,
        attachments_dir=att_dir,
    )
    files, _ = _extract_bundle_members(await exporter.export_bundle(scrub=False))

    issue_md = files["markdown/issues/OPS-1.md"].decode("utf-8")
    parsed_issue, raw_issue_yaml = _parse_front_matter(issue_md)
    assert set(parsed_issue.keys()) == _EXPECTED_FRONT_MATTER_KEYS
    assert "injected_key" not in parsed_issue
    assert "fake_key" not in parsed_issue
    assert parsed_issue["state"] == injected_state
    assert len(raw_issue_yaml.splitlines()) == 6

    doc_member = next(name for name in files if name.startswith("markdown/docs/"))
    doc_md = files[doc_member].decode("utf-8")
    parsed_doc, raw_doc_yaml = _parse_front_matter(doc_md)
    assert set(parsed_doc.keys()) == _EXPECTED_FRONT_MATTER_KEYS
    assert "injected_doc_key" not in parsed_doc
    assert parsed_doc["key"] == "DOC-1\ninjected_doc_key: pwned"
    assert len(raw_doc_yaml.splitlines()) == 6

    # Also test YAML metacharacters in priority slug and issue key via controlled session
    now = datetime.now(UTC)
    ws_uuid = uuid.uuid4()
    proj_uuid = uuid.uuid4()
    st_uuid = uuid.uuid4()
    pr_uuid = uuid.uuid4()
    iss_uuid = uuid.uuid4()
    fake_session = _FakeExportSession(
        workspace=SimpleNamespace(id=ws_uuid, slug="yaml-ws", name="YAML WS"),
        projects=[
            SimpleNamespace(
                id=proj_uuid,
                workspace_id=ws_uuid,
                identifier="OPS: evil\ninjected_proj: 1",
                name="Proj",
                description_markdown="",
            )
        ],
        states=[
            SimpleNamespace(
                id=st_uuid,
                project_id=proj_uuid,
                name="Open\r\nevil_crlf: true",
                state_group="started",
                emoji=None,
                color_hex="#111111",
                sort_order=1,
                is_default=True,
            )
        ],
        priorities=[
            SimpleNamespace(
                id=pr_uuid,
                project_id=proj_uuid,
                slug="urgent\ninjected_prio: pwned",
                label="Urgent",
                emoji=None,
                color_hex="#ff0000",
                sort_order=1,
                is_default=True,
            )
        ],
        issues=[
            SimpleNamespace(
                id=iss_uuid,
                workspace_id=ws_uuid,
                project_id=proj_uuid,
                sequence_id=1,
                summary="Summary\u2028injected_u2028: 1",
                description_markdown="Body",
                state_id=st_uuid,
                priority_id=pr_uuid,
            )
        ],
        obj_meta=[(iss_uuid, now, now, "OPS-1")],
    )
    mock_exporter = PortableWorkspaceExporter(
        session=fake_session,  # type: ignore[arg-type]
        workspace_id=ws_uuid,
        attachments_dir=tmp_path / "no_att",
    )
    mock_files, _ = _extract_bundle_members(await mock_exporter.export_bundle(scrub=False))
    md_key = next(k for k in mock_files if k.startswith("markdown/issues/"))
    parsed_mock, raw_mock_yaml = _parse_front_matter(mock_files[md_key].decode("utf-8"))
    assert set(parsed_mock.keys()) == _EXPECTED_FRONT_MATTER_KEYS
    assert "injected_proj" not in parsed_mock
    assert "evil_crlf" not in parsed_mock
    assert "injected_prio" not in parsed_mock
    assert "injected_u2028" not in parsed_mock
    assert len(raw_mock_yaml.splitlines()) == 6


@pytest.mark.asyncio
async def test_category2_attachment_streaming_no_full_blob_buffering_and_spool_rollover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attachment blobs stream in bounded chunks without blob_store.read() or archive_files buffering."""
    ws_uuid = uuid.uuid4()
    proj_uuid = uuid.uuid4()
    att_dir = tmp_path / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    blob_store = LocalFilesystemBlobStore(att_dir)

    # Create 6 distinct 1 MiB incompressible attachment blobs (6 MiB total)
    blob_rows: list[Any] = []
    expected_digests: dict[str, str] = {}
    for idx in range(6):
        payload = os.urandom(1024 * 1024)
        skey, raw_sha = blob_store.store(payload)
        sha_hex = raw_sha.hex()
        expected_digests[f"attachments/sha256/{sha_hex}"] = sha_hex
        blob_rows.append(
            SimpleNamespace(
                id=uuid.uuid4(),
                workspace_id=ws_uuid,
                project_id=proj_uuid,
                issue_id=None,
                original_filename=f"blob_{idx}.bin",
                content_type="application/pdf",
                byte_size=len(payload),
                blob_sha256=raw_sha,
                storage_key=skey,
            )
        )

    def _build_session() -> _FakeExportSession:
        return _FakeExportSession(
            workspace=SimpleNamespace(id=ws_uuid, slug="stream-ws", name="Stream WS"),
            projects=[
                SimpleNamespace(
                    id=proj_uuid,
                    workspace_id=ws_uuid,
                    identifier="STR",
                    name="Stream",
                    description_markdown="",
                )
            ],
            attachments=blob_rows,
        )

    # 1. Assert LocalFilesystemBlobStore.read() is NEVER called (streaming only)
    with patch.object(
        LocalFilesystemBlobStore,
        "read",
        side_effect=AssertionError("LocalFilesystemBlobStore.read must not be called"),
    ):
        exporter_file = PortableWorkspaceExporter(
            session=_build_session(),  # type: ignore[arg-type]
            workspace_id=ws_uuid,
            attachments_dir=att_dir,
        )
        out_path = tmp_path / "streamed.tar.gz"
        tracemalloc.start()
        try:
            await exporter_file.export_to_file(out_path, scrub=False)
            _current_mem, peak_mem = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

    # 6 MiB of attachments streamed to disk must use well under 3 MiB peak Python heap
    assert peak_mem < 3 * 1024 * 1024, f"Peak memory {peak_mem} indicates full-blob buffering"

    # 2. Verify SpooledTemporaryFile rolls over to disk when archive exceeds _SPOOL_MAX_BYTES
    monkeypatch.setattr(pb_mod, "_SPOOL_MAX_BYTES", 64 * 1024)
    real_spooled_cls = tempfile.SpooledTemporaryFile
    created_spools: list[Any] = []

    def _tracking_spooled(*args: Any, **kwargs: Any) -> Any:
        sp = real_spooled_cls(*args, **kwargs)
        created_spools.append(sp)
        return sp

    with (
        patch.object(
            LocalFilesystemBlobStore,
            "read",
            side_effect=AssertionError("LocalFilesystemBlobStore.read must not be called"),
        ),
        patch("kanban.exporter.portable_bundle.tempfile.SpooledTemporaryFile", _tracking_spooled),
    ):
        exporter_bytes = PortableWorkspaceExporter(
            session=_build_session(),  # type: ignore[arg-type]
            workspace_id=ws_uuid,
            attachments_dir=att_dir,
        )
        bundle_bytes = await exporter_bytes.export_bundle(scrub=False)

    assert len(created_spools) == 1
    assert getattr(created_spools[0], "_rolled", False) is True
    assert bundle_bytes == out_path.read_bytes()

    files, _ = _extract_bundle_members(bundle_bytes)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    for att_path, expected_sha in expected_digests.items():
        assert manifest["files"][att_path] == expected_sha
        assert hashlib.sha256(files[att_path]).hexdigest() == expected_sha


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_category3_env_storage_resolution_and_missing_or_duplicate_blobs(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify STOR-02 env resolution, missing blob / dir fallback, and blob deduplication."""
    canonical_att_dir = tmp_path / "env_canonical_attachments"
    monkeypatch.setenv("KANBAN_ATTACHMENT_DIR", str(canonical_att_dir))

    caller, ws_id, _, _ = await _seed_workspace_fixture(
        db_session,
        tmp_path,
        att_subdir="env_canonical_attachments",
        blob_payload=b"canonical-blob-bytes",
    )

    # Exporter instantiated WITHOUT attachments_dir resolves canonical env directory
    exporter_env = PortableWorkspaceExporter(
        session=db_session,
        workspace_id=ws_id,
        caller=caller,
    )
    assert exporter_env.attachments_dir == canonical_att_dir.resolve()
    bundle_from_bytes = await exporter_env.export_bundle(scrub=False)
    out_file = await exporter_env.export_to_file(tmp_path / "parity.tar.gz", scrub=False)
    assert bundle_from_bytes == out_file.read_bytes()

    # Missing attachments directory falls back cleanly to 0-byte member with _EMPTY_SHA256
    exporter_missing_dir = PortableWorkspaceExporter(
        session=db_session,
        workspace_id=ws_id,
        caller=caller,
        attachments_dir=tmp_path / "does_not_exist",
    )
    missing_files, _ = _extract_bundle_members(await exporter_missing_dir.export_bundle())
    missing_manifest = json.loads(missing_files["manifest.json"].decode("utf-8"))
    att_member = next(k for k in missing_files if k.startswith("attachments/sha256/"))
    assert missing_files[att_member] == b""
    assert missing_manifest["files"][att_member] == _EMPTY_SHA256

    # LocalFilesystemBlobStore init error gracefully degrades to empty blob payloads
    with patch(
        "kanban.exporter.portable_bundle.LocalFilesystemBlobStore",
        side_effect=PermissionError("denied"),
    ):
        err_files, _ = _extract_bundle_members(await exporter_env.export_bundle())
        assert err_files[att_member] == b""

    # Duplicate content-addressed attachments produce a single tar entry without duplicates
    ws_uuid = uuid.uuid4()
    proj_uuid = uuid.uuid4()
    shared_payload = b"deduplicated-bytes"
    skey, raw_sha = LocalFilesystemBlobStore(canonical_att_dir).store(shared_payload)
    dup_session = _FakeExportSession(
        workspace=SimpleNamespace(id=ws_uuid, slug="dup-ws", name="Dup WS"),
        projects=[
            SimpleNamespace(
                id=proj_uuid,
                workspace_id=ws_uuid,
                identifier="DUP",
                name="Dup",
                description_markdown="",
            )
        ],
        attachments=[
            SimpleNamespace(
                id=uuid.uuid4(),
                workspace_id=ws_uuid,
                project_id=proj_uuid,
                issue_id=None,
                original_filename="first.png",
                content_type="image/png",
                byte_size=len(shared_payload),
                blob_sha256=raw_sha,
                storage_key=skey,
            ),
            SimpleNamespace(
                id=uuid.uuid4(),
                workspace_id=ws_uuid,
                project_id=proj_uuid,
                issue_id=None,
                original_filename="second.png",
                content_type="image/png",
                byte_size=len(shared_payload),
                blob_sha256=raw_sha,
                storage_key=skey,
            ),
        ],
    )
    dup_exporter = PortableWorkspaceExporter(
        session=dup_session,  # type: ignore[arg-type]
        workspace_id=ws_uuid,
        attachments_dir=canonical_att_dir,
    )
    _, dup_infos = _extract_bundle_members(await dup_exporter.export_bundle())
    att_names = [i.name for i in dup_infos if i.name.startswith("attachments/sha256/")]
    assert len(att_names) == 1


def test_category3_yaml_scalar_and_serialization_helper_parity() -> None:
    """Verify _yaml_scalar, _hash_and_size_file, _serialize_value, and _to_jsonl_bytes parity."""
    assert _yaml_scalar("OPS-1", allow_bare_key=True) == "OPS-1"
    assert _yaml_scalar("DOC-arch", allow_bare_key=True) == "DOC-arch"
    for keyword in ("true", "false", "null", "yes", "no", "on", "off", "y", "n", "TRUE"):
        assert _yaml_scalar(keyword, allow_bare_key=True) == json.dumps(keyword)
    assert _yaml_scalar("OPS-1\ninjected: 1", allow_bare_key=True) == '"OPS-1\\ninjected: 1"'
    assert _yaml_scalar("OPS-1: bad", allow_bare_key=True) == '"OPS-1: bad"'
    assert _yaml_scalar("-leading", allow_bare_key=True) == '"-leading"'
    assert _yaml_scalar("", allow_bare_key=True) == '""'
    assert _yaml_scalar("OPS-1", allow_bare_key=False) == '"OPS-1"'

    assert _to_jsonl_bytes([]) == b""
    assert _serialize_value(42) == 42
    assert _serialize_value(val=True) is True


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_category4_rls_tenant_isolation_and_concurrent_exports(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """FORCE RLS prevents cross-workspace leakage and concurrent exports stay deterministic."""
    caller_a, ws_a, _, att_dir_a = await _seed_workspace_fixture(
        db_session,
        tmp_path,
        state_name="AlphaState",
        attachment_filename="alpha_secret_file.png",
        legacy_key="ALPHA-1",
        att_subdir="att_a",
        blob_payload=b"alpha-blob",
    )

    # Seed a second isolated workspace B in the same DB transaction
    ws_b, admin_b = await bootstrap_workspace_admin(db_session)
    await db_session.execute(
        text(
            "SELECT set_config('app.current_workspace_id', :ws, true), "
            "set_config('app.current_principal_id', :pid, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"ws": str(ws_b), "pid": str(admin_b)},
    )
    proj_b = (
        await db_session.execute(
            text(
                "SELECT register_object('project'::object_kind, :ws, NULL, 'BETA', 'Beta Project', :admin)"
            ),
            {"ws": ws_b, "admin": admin_b},
        )
    ).scalar_one()
    await db_session.execute(
        text(
            "INSERT INTO projects (id, workspace_id, identifier, name, description_markdown) "
            "VALUES (:id, :ws, 'BETA', 'Beta Project', 'Secret Beta')"
        ),
        {"id": proj_b, "ws": ws_b},
    )
    await db_session.execute(
        text(
            "INSERT INTO workflow_states (id, workspace_id, project_id, name, state_group, color_hex, sort_order, is_default) "
            "VALUES (:id, :ws, :proj, 'BetaOnlyState_kb_adm_99999999999999999999999999999999', 'started', '#123456', 99, false)"
        ),
        {"id": uuid.uuid4(), "ws": ws_b, "proj": proj_b},
    )

    # Switch RLS context back to Workspace A and verify Workspace B never leaks
    await db_session.execute(
        text(
            "SELECT set_config('app.current_workspace_id', :ws, true), "
            "set_config('app.current_principal_id', :pid, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"ws": str(ws_a), "pid": str(caller_a.principal_id)},
    )
    exporter_a = PortableWorkspaceExporter(
        session=db_session,
        workspace_id=ws_a,
        caller=caller_a,
        attachments_dir=att_dir_a,
    )
    bundle_a = await exporter_a.export_bundle(scrub=False)
    files_a, _ = _extract_bundle_members(bundle_a)
    combined_a = b"".join(files_a.values()).decode("utf-8", errors="ignore")
    assert "AlphaState" in combined_a
    assert "BetaOnlyState" not in combined_a
    assert "Beta Project" not in combined_a

    # Concurrent file exports using isolated fake sessions produce byte-identical archives
    ws_c = uuid.uuid4()
    proj_c = uuid.uuid4()
    blob_c = tmp_path / "c.bin"
    blob_c.write_bytes(b"concurrent-blob-content" * 500)
    digest_c, size_c = _hash_and_size_file(blob_c)
    assert size_c == len(b"concurrent-blob-content" * 500)
    assert digest_c == hashlib.sha256(b"concurrent-blob-content" * 500).hexdigest()

    att_dir_c = tmp_path / "att_c"
    skey_c, sha_c = LocalFilesystemBlobStore(att_dir_c).store(blob_c.read_bytes())
    att_id_c = uuid.uuid4()

    def _make_concurrent_exporter() -> PortableWorkspaceExporter:
        sess = _FakeExportSession(
            workspace=SimpleNamespace(id=ws_c, slug="conc-ws", name="Concurrent"),
            projects=[
                SimpleNamespace(
                    id=proj_c,
                    workspace_id=ws_c,
                    identifier="CON",
                    name="Con",
                    description_markdown="",
                )
            ],
            attachments=[
                SimpleNamespace(
                    id=att_id_c,
                    workspace_id=ws_c,
                    project_id=proj_c,
                    issue_id=None,
                    original_filename="c.bin",
                    content_type="application/pdf",
                    byte_size=size_c,
                    blob_sha256=sha_c,
                    storage_key=skey_c,
                )
            ],
        )
        return PortableWorkspaceExporter(
            session=sess,  # type: ignore[arg-type]
            workspace_id=ws_c,
            attachments_dir=att_dir_c,
        )

    out_1 = tmp_path / "conc_1.tar.gz"
    out_2 = tmp_path / "conc_2.tar.gz"
    await asyncio.gather(
        _make_concurrent_exporter().export_to_file(out_1, scrub=True),
        _make_concurrent_exporter().export_to_file(out_2, scrub=True),
    )
    assert out_1.read_bytes() == out_2.read_bytes()


@pytest.mark.asyncio
async def test_category4_boundary_fallbacks_and_missing_workspace_no_partial_file(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """Verify fallback front-matter values on missing metadata and no partial file on error."""
    missing_out = tmp_path / "should_not_exist.tar.gz"
    missing_exp = PortableWorkspaceExporter(session=db_session, workspace_id=uuid.uuid4())
    with pytest.raises(ValueError, match="not found"):
        await missing_exp.export_to_file(missing_out)
    assert not missing_out.exists()

    ws_uuid = uuid.uuid4()
    iss_uuid = uuid.uuid4()
    doc_uuid = uuid.uuid4()
    fake_session = _FakeExportSession(
        workspace=SimpleNamespace(id=ws_uuid, slug="fb-ws", name="Fallback WS"),
        projects=[],
        issues=[
            SimpleNamespace(
                id=iss_uuid,
                workspace_id=ws_uuid,
                project_id=uuid.uuid4(),
                sequence_id=7,
                summary="Orphan Issue",
                description_markdown="Orphan body",
                state_id=uuid.uuid4(),
                priority_id=uuid.uuid4(),
            )
        ],
        docs=[
            SimpleNamespace(
                id=doc_uuid,
                workspace_id=ws_uuid,
                project_id=None,
                title="Orphan Doc",
                body_markdown="Orphan doc body",
                hierarchy_path="orphan",
                version_seq=1,
            )
        ],
        obj_meta=[],
    )
    fb_exp = PortableWorkspaceExporter(
        session=fake_session,  # type: ignore[arg-type]
        workspace_id=ws_uuid,
        attachments_dir=tmp_path / "no_att",
    )
    files, _ = _extract_bundle_members(await fb_exp.export_bundle(scrub=True))
    issue_parsed, _ = _parse_front_matter(files["markdown/issues/ISSUE-7.md"].decode("utf-8"))
    assert issue_parsed["key"] == "ISSUE-7"
    assert issue_parsed["state"] == "unstarted"
    assert issue_parsed["priority"] == "medium"
    assert issue_parsed["created_at"] == "2026-01-01T00:00:00+00:00"

    doc_parsed, _ = _parse_front_matter(files["markdown/docs/orphan.md"].decode("utf-8"))
    assert doc_parsed["key"] == f"doc-{str(doc_uuid)[:8]}"
    assert doc_parsed["created_at"] == "2026-01-01T00:00:00+00:00"
