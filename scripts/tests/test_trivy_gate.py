# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit, security, and CI wiring tests for scripts/ci/run_trivy_gate.py (KAN-839)."""

from __future__ import annotations

import errno
import fcntl
import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, cast

import pytest
import yaml

from scripts.ci.run_trivy_gate import (
    CONTAINER_OPENVEX_PATH,
    HARDENED_CONTAINER_FLAGS,
    OPENVEX_CONTEXT,
    OPENVEX_JUSTIFICATIONS,
    TRIVY_CACHE_VOLUME,
    TRIVY_IMAGE,
    TRIVY_LOCK_VOLUME,
    OpenVexValidationError,
    SubprocessRunner,
    TrivyGateConfig,
    TrivyGateError,
    TrivyScanContext,
    build_trivy_image_cmd,
    main,
    read_file_no_symlinks,
    resolve_sandbox_mode,
    run_trivy_gate,
    validate_openvex_document,
    validate_openvex_file,
    validate_pinned_trivy_image,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
OPENVEX_FILE = REPO_ROOT / "security" / "openvex.json"
FORGEJO_WORKFLOW = REPO_ROOT / ".forgejo" / "workflows" / "ci.yml"
CI_DOC = REPO_ROOT / "docs" / "CI.md"


def _make_workspace(tmp_path: Path, *, statements: list[dict[str, Any]] | None = None) -> Path:
    ws = tmp_path / "repo"
    (ws / "security").mkdir(parents=True)
    (ws / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (ws / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    doc: dict[str, Any] = {
        "@context": OPENVEX_CONTEXT,
        "@id": "https://github.com/ThumbsUp-HQ/kanban/security/openvex.json",
        "author": "ThumbsUp-HQ Kanban Security Team",
        "timestamp": "2026-12-15T00:00:00Z",
        "version": 1,
        "statements": [] if statements is None else statements,
    }
    (ws / "security" / "openvex.json").write_text(json.dumps(doc), encoding="utf-8")
    return ws


def _valid_not_affected_statement(
    justification: str = "vulnerable_code_not_in_execute_path",
) -> dict[str, Any]:
    return {
        "vulnerability": {"name": "CVE-2026-0001"},
        "products": [
            {
                "@id": "pkg:pypi/example@1.0.0",
                "identifiers": {"purl": "pkg:pypi/example@1.0.0"},
            }
        ],
        "status": "not_affected",
        "justification": justification,
        "impact_statement": "Function is gated behind disabled compile-time flag.",
        "timestamp": "2026-12-15T01:00:00Z",
        "expiration": "2099-01-01T00:00:00Z",
    }


def test_validate_openvex_baseline_and_cli_mode(capsys: pytest.CaptureFixture[str]) -> None:
    """Positive: repository security/openvex.json passes schema and --validate-openvex CLI."""
    doc = validate_openvex_file(OPENVEX_FILE)
    assert doc["@context"] == OPENVEX_CONTEXT
    assert isinstance(doc["author"], str)
    assert doc["author"]
    assert doc["version"] >= 2
    assert isinstance(doc["statements"], list)
    assert any(
        stmt.get("vulnerability", {}).get("name") == "CVE-2026-137940"
        and stmt.get("status") == "not_affected"
        for stmt in doc["statements"]
    )

    rc = main(["--repo-root", str(REPO_ROOT), "--validate-openvex"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "OpenVEX v0.2.0 validation passed" in captured.out


def test_validate_openvex_accepts_all_not_affected_justifications_and_statuses() -> None:
    """Positive: all 5 OpenVEX justifications and non-suppressed statuses validate cleanly."""
    statements: list[dict[str, Any]] = [
        _valid_not_affected_statement(justification)
        for justification in sorted(OPENVEX_JUSTIFICATIONS)
    ]
    statements.append(
        {
            "vulnerability": {"name": "CVE-2026-9999"},
            "products": [
                {
                    "@id": "pkg:npm/example@2.0.0",
                    "identifiers": {"purl": "pkg:npm/example@2.0.0"},
                }
            ],
            "status": "fixed",
            "timestamp": "2026-12-15T02:00:00+00:00",
            "expiration": "2099-01-01T00:00:00Z",
        }
    )
    doc = {
        "@context": OPENVEX_CONTEXT,
        "author": "Security Team",
        "version": 2,
        "statements": statements,
    }
    validated = validate_openvex_document(doc)
    assert len(validated["statements"]) == len(OPENVEX_JUSTIFICATIONS) + 1


def test_run_trivy_gate_ephemeral_pr_scans_lockfiles_and_images_with_pinned_trivy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive & Security: ephemeral-pr scans lockfiles and images with isolated cache."""
    ws = _make_workspace(tmp_path)
    recorded_cmds: list[list[str]] = []

    def _fake_subprocess_run(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        recorded_cmds.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), 0, "", "")

    monkeypatch.setattr(subprocess, "run", _fake_subprocess_run)

    rc = main(
        [
            "--repo-root",
            str(ws),
            "--runtime-image",
            "kanban:runtime-slim-deadbeef",
            "--standalone-image",
            "kanban:standalone-deadbeef",
        ],
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr", "GITHUB_EVENT_NAME": "pull_request"},
    )
    assert rc == 0
    assert len(recorded_cmds) == 6

    # Must never mount shared Trivy BoltDB cache, /locks, docker.sock, or --volumes-from in PR mode.
    scan_cmds = [cmd for cmd in recorded_cmds if cmd[:2] == ["docker", "run"]]
    assert len(scan_cmds) == 4
    save_cmds = [cmd for cmd in recorded_cmds if cmd[:2] == ["docker", "save"]]
    assert len(save_cmds) == 2

    for cmd in scan_cmds:
        joined = " ".join(cmd)
        assert TRIVY_CACHE_VOLUME not in joined
        assert TRIVY_LOCK_VOLUME not in joined
        assert "/locks" not in joined
        assert "/var/run/docker.sock" not in joined
        assert "--volumes-from" not in cmd
        assert "--scanners secret" not in joined
        for hardened_flag in HARDENED_CONTAINER_FLAGS:
            assert hardened_flag in cmd
        assert TRIVY_IMAGE in cmd
        assert "@sha256:" in TRIVY_IMAGE
        for flag in (
            "--scanners",
            "vuln",
            "--severity",
            "CRITICAL,HIGH",
            "--ignore-unfixed",
            "--exit-code",
            "1",
            "--vex",
            CONTAINER_OPENVEX_PATH,
        ):
            assert flag in cmd
        cache_mount = next(arg for arg in cmd if arg.endswith(":/root/.cache/trivy"))
        host_cache_dir = Path(cache_mount.split(":", 1)[0])
        assert host_cache_dir.is_relative_to(ws / ".ci-tmp")

    # Ephemeral cache and saved tarballs are cleaned up after run completes.
    assert not (ws / ".ci-tmp").exists()

    assert scan_cmds[0][-1] == "/workspace/uv.lock"
    assert "fs" in scan_cmds[0]
    assert scan_cmds[1][-1] == "/workspace/pnpm-lock.yaml"
    assert "fs" in scan_cmds[1]
    assert save_cmds[0][-1] == "kanban:runtime-slim-deadbeef"
    assert "image" in scan_cmds[2]
    assert "--input" in scan_cmds[2]
    assert scan_cmds[2][-1].startswith("/scan-input/image-")
    assert save_cmds[1][-1] == "kanban:standalone-deadbeef"
    assert "image" in scan_cmds[3]
    assert "--input" in scan_cmds[3]


def test_run_trivy_gate_trusted_push_mounts_shared_cache_and_uses_flock(
    tmp_path: Path,
) -> None:
    """Positive: trusted-push mounts kanban-ci-trivy-cache and holds flock across scans."""
    ws = _make_workspace(tmp_path)
    lock_dir = tmp_path / "locks"
    recorded_cmds: list[list[str]] = []

    def _runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        recorded_cmds.append(list(cmd))
        # Verify the flock is actively held during BOTH DB refresh AND every scan command.
        lock_file = lock_dir / "trivy-db.lock"
        assert lock_file.is_file()
        with (
            lock_file.open("r+", encoding="utf-8") as probe,
            pytest.raises(BlockingIOError),
        ):
            fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return subprocess.CompletedProcess(list(cmd), 0, "", "")

    cfg = TrivyGateConfig(
        repo_root=ws,
        openvex_path=ws / "security" / "openvex.json",
        trivy_image=TRIVY_IMAGE,
        sandbox_mode="trusted-push",
        lockfiles=("uv.lock", "pnpm-lock.yaml"),
        images=("kanban:runtime-slim-abc123", "kanban:standalone-abc123"),
        lock_dir=lock_dir,
    )
    rc = run_trivy_gate(
        cfg,
        env={"CI_RUNNER_SANDBOX_MODE": "trusted-push", "GITHUB_EVENT_NAME": "push"},
        runner=_runner,
    )
    assert rc == 0
    assert len(recorded_cmds) == 7
    assert "--download-db-only" in recorded_cmds[0]
    assert f"{TRIVY_CACHE_VOLUME}:/root/.cache/trivy" in recorded_cmds[0]
    for hardened_flag in HARDENED_CONTAINER_FLAGS:
        assert hardened_flag in recorded_cmds[0]
    scan_cmds = [cmd for cmd in recorded_cmds[1:] if cmd[:2] == ["docker", "run"]]
    assert len(scan_cmds) == 4
    for scan_cmd in scan_cmds:
        assert f"{TRIVY_CACHE_VOLUME}:/root/.cache/trivy" in scan_cmd
        assert "--skip-db-update" in scan_cmd
        assert "/var/run/docker.sock" not in " ".join(scan_cmd)
        for hardened_flag in HARDENED_CONTAINER_FLAGS:
            assert hardened_flag in scan_cmd


class _FakeStdin:
    def __init__(self) -> None:
        self.closed = False
        self.writes: list[str] = []

    def write(self, data: str) -> int:
        self.writes.append(data)
        return len(data)

    def flush(self) -> None:
        return

    def close(self) -> None:
        self.closed = True


class _FakeStdout:
    def __init__(self, line: str) -> None:
        self._line = line

    def readline(self) -> str:
        return self._line


class _FakePopen:
    def __init__(
        self,
        cmd: Sequence[str],
        *,
        ready_line: str = "READY\n",
        omit_streams: bool = False,
        **_kwargs: object,
    ) -> None:
        self.cmd = list(cmd)
        self.stdin = None if omit_streams else _FakeStdin()
        self.stdout = None if omit_streams else _FakeStdout(ready_line)
        self.waited = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return

    def wait(self, timeout: int | None = None) -> int:
        _ = timeout
        self.waited = True
        return 0


def test_trusted_push_docker_volume_lock_fallback_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive & Negative: cover Docker-volume flock Popen fallback when /locks is absent."""
    ws = _make_workspace(tmp_path)
    monkeypatch.setattr("scripts.ci.run_trivy_gate.TRIVY_LOCK_DIR", tmp_path / "missing-locks")

    popen_calls: list[_FakePopen] = []

    def _ok_popen(cmd: Sequence[str], **_kwargs: object) -> _FakePopen:
        proc = _FakePopen(cmd)
        popen_calls.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", _ok_popen)

    cfg = TrivyGateConfig(
        repo_root=ws,
        openvex_path=ws / "security" / "openvex.json",
        trivy_image=TRIVY_IMAGE,
        sandbox_mode="trusted-push",
        lockfiles=("uv.lock",),
        images=(),
    )
    rc = run_trivy_gate(
        cfg,
        env={},
        runner=lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "", ""),
    )
    assert rc == 0
    assert len(popen_calls) == 1
    assert f"{TRIVY_LOCK_VOLUME}:{tmp_path / 'missing-locks'}" in popen_calls[0].cmd
    assert popen_calls[0].waited is True

    # Non-READY output from lock container fails closed.
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda cmd, **_kw: _FakePopen(cmd, ready_line="TIMEOUT\n"),
    )
    with pytest.raises(TrivyGateError, match="Failed to acquire"):
        run_trivy_gate(
            cfg,
            env={},
            runner=lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "", ""),
        )

    # Missing stdio pipes fails closed.
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda cmd, **_kw: _FakePopen(cmd, omit_streams=True),
    )
    with pytest.raises(TrivyGateError, match="stdio pipes"):
        run_trivy_gate(
            cfg,
            env={},
            runner=lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "", ""),
        )


def test_openvex_negative_validation_cases(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative/Security: invalid OpenVEX documents and not_affected entries fail closed."""
    missing = tmp_path / "missing.json"
    with pytest.raises(OpenVexValidationError, match="not found"):
        validate_openvex_file(missing)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    with pytest.raises(OpenVexValidationError, match="Failed to parse"):
        validate_openvex_file(bad_json)

    rc_bad = main(["--repo-root", str(tmp_path), "--openvex", str(bad_json), "--validate-openvex"])
    assert rc_bad == 1
    assert "run_trivy_gate:" in capsys.readouterr().err

    base: dict[str, Any] = {
        "@context": OPENVEX_CONTEXT,
        "@id": "https://example.invalid/vex.json",
        "author": "Security Team",
        "timestamp": "2026-12-15T00:00:00Z",
        "version": 1,
        "statements": [],
    }

    bad_docs: list[tuple[object, str]] = [
        (["not-a-dict"], "root must be a JSON object"),
        ({**base, "@context": "https://openvex.dev/ns/v0.1.0"}, "@context"),
        ({**base, "author": "  "}, "author"),
        ({**base, "version": True}, "version"),
        ({**base, "version": 0}, "version"),
        ({**base, "@id": ""}, "@id"),
        ({**base, "timestamp": "2026-12-15T00:00:00"}, "timezone offset"),
        ({**base, "timestamp": "not-a-date"}, "ISO-8601"),
        ({**base, "statements": {}}, "JSON array"),
        ({**base, "statements": ["bad"]}, "JSON object"),
        (
            {**base, "statements": [{**_valid_not_affected_statement(), "vulnerability": {}}]},
            "vulnerability.name",
        ),
        (
            {**base, "statements": [{**_valid_not_affected_statement(), "products": []}]},
            "products",
        ),
        (
            {**base, "statements": [{**_valid_not_affected_statement(), "products": [{}]}]},
            "products\\[0\\]",
        ),
        (
            {**base, "statements": [{**_valid_not_affected_statement(), "status": "ignored"}]},
            "status",
        ),
        (
            {
                **base,
                "statements": [{**_valid_not_affected_statement(), "justification": "wontfix"}],
            },
            "justification",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        k: v
                        for k, v in _valid_not_affected_statement().items()
                        if k != "justification"
                    }
                ],
            },
            "justification",
        ),
        (
            {
                **base,
                "statements": [{**_valid_not_affected_statement(), "impact_statement": "   "}],
            },
            "impact_statement",
        ),
        (
            {
                **base,
                "statements": [
                    {k: v for k, v in _valid_not_affected_statement().items() if k != "timestamp"}
                ],
            },
            "timestamp",
        ),
        (
            {
                **base,
                "statements": [
                    {k: v for k, v in _valid_not_affected_statement().items() if k != "expiration"}
                ],
            },
            "expiration",
        ),
        (
            {
                **base,
                "statements": [
                    {**_valid_not_affected_statement(), "expiration": "2020-01-01T00:00:00Z"}
                ],
            },
            "has expired",
        ),
        (
            {**base, "expiration": "2020-01-01T00:00:00Z"},
            "has expired",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        **_valid_not_affected_statement(),
                        "vulnerability": {"name": "CVE-2026-*"},
                    }
                ],
            },
            "non-wildcard",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        **_valid_not_affected_statement(),
                        "vulnerability": {"name": "CVE-2026-0001", "aliases": "bad"},
                    }
                ],
            },
            "aliases must be a JSON array",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        **_valid_not_affected_statement(),
                        "vulnerability": {"name": "CVE-2026-0001", "aliases": ["GHSA-*"]},
                    }
                ],
            },
            "non-wildcard",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        **_valid_not_affected_statement(),
                        "products": [
                            {
                                "@id": "pkg:pypi/example@1.0.0",
                                "identifiers": {"purl": "pkg:pypi/other@1.0.0"},
                            }
                        ],
                    }
                ],
            },
            "must equal",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        **_valid_not_affected_statement(),
                        "products": [
                            {
                                "@id": "pkg:pypi/example",
                                "identifiers": {"purl": "pkg:pypi/example"},
                            }
                        ],
                    }
                ],
            },
            "version-pinned",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        **_valid_not_affected_statement(),
                        "products": ["not-a-dict"],
                    }
                ],
            },
            "must be a JSON object",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        **_valid_not_affected_statement(),
                        "products": [{"@id": "pkg:pypi/example@1.0.0"}],
                    }
                ],
            },
            "identifiers.purl",
        ),
        (
            {
                **base,
                "statements": [
                    {
                        "vulnerability": {"name": "CVE-2026-0001"},
                        "products": [
                            {
                                "@id": "pkg:pypi/example@1.0.0",
                                "identifiers": {"purl": "pkg:pypi/example@1.0.0"},
                            }
                        ],
                        "status": "fixed",
                        "expiration": "2020-01-01T00:00:00Z",
                    }
                ],
            },
            "has expired",
        ),
    ]
    for doc, pattern in bad_docs:
        with pytest.raises(OpenVexValidationError, match=pattern):
            validate_openvex_document(doc)


def test_sandbox_mode_and_input_validation_fail_closed(tmp_path: Path) -> None:
    """Negative/Security: reject pull_request+trusted-push, unpinned Trivy, and path traversal."""
    assert resolve_sandbox_mode({}) == "ephemeral-pr"
    assert resolve_sandbox_mode({"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"}) == "ephemeral-pr"
    assert (
        resolve_sandbox_mode(
            {"CI_RUNNER_SANDBOX_MODE": "trusted-push", "GITHUB_EVENT_NAME": "push"}
        )
        == "trusted-push"
    )

    with pytest.raises(TrivyGateError, match="pull_request"):
        resolve_sandbox_mode(
            {"CI_RUNNER_SANDBOX_MODE": "trusted-push", "GITHUB_EVENT_NAME": "pull_request"}
        )

    with pytest.raises(TrivyGateError, match="Unsupported CI_RUNNER_SANDBOX_MODE"):
        resolve_sandbox_mode({"CI_RUNNER_SANDBOX_MODE": "host-shared"})

    ws = _make_workspace(tmp_path)
    assert (
        main(
            ["--repo-root", str(ws), "--trivy-image", "ghcr.io/aquasecurity/trivy:latest"],
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )
        == 1
    )
    assert (
        main(
            ["--repo-root", str(ws), "--runtime-image", "kanban:runtime-slim-"],
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )
        == 1
    )
    assert (
        main(
            ["--repo-root", str(ws), "--lockfile", "../escape.lock"],
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )
        == 1
    )
    outside_vex = tmp_path / "outside-openvex.json"
    outside_vex.write_text((ws / "security" / "openvex.json").read_text(), encoding="utf-8")
    assert (
        main(
            ["--repo-root", str(ws), "--openvex", str(outside_vex)],
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )
        == 1
    )


def test_trivy_nonzero_exit_propagates_immediately(tmp_path: Path) -> None:
    """Boundary: exit code 1 from any Trivy scan halts immediately and propagates exit code 1."""
    ws = _make_workspace(tmp_path)
    lock_dir = tmp_path / "locks"

    # 1. Failure on first lockfile aborts before scanning pnpm-lock.yaml or images.
    seen_fs_fail: list[list[str]] = []

    def _fail_first_fs(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        seen_fs_fail.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), 1, "", "CRITICAL CVE found")

    rc_fs = run_trivy_gate(
        TrivyGateConfig(
            repo_root=ws,
            openvex_path=ws / "security" / "openvex.json",
            trivy_image=TRIVY_IMAGE,
            sandbox_mode="ephemeral-pr",
            lockfiles=("uv.lock", "pnpm-lock.yaml"),
            images=("kanban:runtime-slim-deadbeef", "kanban:standalone-deadbeef"),
        ),
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        runner=_fail_first_fs,
    )
    assert rc_fs == 1
    assert len(seen_fs_fail) == 1

    # 2. Failure on runtime-slim image aborts before standalone image.
    seen_img_fail: list[list[str]] = []

    def _fail_image(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        seen_img_fail.append(list(cmd))
        rc = 1 if cmd[:2] == ["docker", "run"] and "image" in cmd else 0
        return subprocess.CompletedProcess(list(cmd), rc, "", "")

    rc_img = run_trivy_gate(
        TrivyGateConfig(
            repo_root=ws,
            openvex_path=ws / "security" / "openvex.json",
            trivy_image=TRIVY_IMAGE,
            sandbox_mode="ephemeral-pr",
            lockfiles=("uv.lock", "pnpm-lock.yaml"),
            images=("kanban:runtime-slim-deadbeef", "kanban:standalone-deadbeef"),
        ),
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        runner=_fail_image,
    )
    assert rc_img == 1
    assert len(seen_img_fail) == 4  # 2 fs + 1 docker save + 1 trivy image

    # 2b. Failure during docker save propagates immediately without running trivy image.
    seen_save_fail: list[list[str]] = []

    def _fail_save(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        seen_save_fail.append(list(cmd))
        rc = 3 if cmd[:2] == ["docker", "save"] else 0
        return subprocess.CompletedProcess(list(cmd), rc, "", "save failed")

    rc_save = run_trivy_gate(
        TrivyGateConfig(
            repo_root=ws,
            openvex_path=ws / "security" / "openvex.json",
            trivy_image=TRIVY_IMAGE,
            sandbox_mode="ephemeral-pr",
            lockfiles=(),
            images=("kanban:runtime-slim-deadbeef",),
        ),
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        runner=_fail_save,
    )
    assert rc_save == 3
    assert len(seen_save_fail) == 1

    # 3. Failure during trusted-push DB refresh propagates immediately without running scans.
    seen_db_fail: list[list[str]] = []

    def _fail_db(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        seen_db_fail.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), 2, "", "db download failed")

    rc_db = run_trivy_gate(
        TrivyGateConfig(
            repo_root=ws,
            openvex_path=ws / "security" / "openvex.json",
            trivy_image=TRIVY_IMAGE,
            sandbox_mode="trusted-push",
            lockfiles=("uv.lock",),
            images=("kanban:runtime-slim-deadbeef",),
            lock_dir=lock_dir,
        ),
        env={"CI_RUNNER_SANDBOX_MODE": "trusted-push"},
        runner=_fail_db,
    )
    assert rc_db == 2
    assert len(seen_db_fail) == 1


def test_forgejo_workflow_and_ci_docs_wire_trivy_gate_before_dash_upload() -> None:
    """Boundary: docker-build runs trivy-vuln-gate after SEC-INFRA-006 and before Dash upload."""
    wf = cast("dict[str, Any]", yaml.safe_load(FORGEJO_WORKFLOW.read_text(encoding="utf-8")))
    steps = cast("list[dict[str, Any]]", wf["jobs"]["docker-build"]["steps"])
    names = [str(step.get("name", "")) for step in steps]

    sec_idx = names.index("Verify standalone image contains zero deploy/secrets (SEC-INFRA-006)")
    trivy_idx = names.index("Trivy lockfile and container vulnerability gate (OpenVEX)")
    dash_idx = names.index("Upload logs to Dash")

    assert sec_idx < trivy_idx < dash_idx
    assert dash_idx == len(steps) - 1

    trivy_run = str(steps[trivy_idx]["run"])
    assert "scripts/ci/run_and_log.sh trivy-vuln-gate --" in trivy_run
    assert "python3 scripts/ci/run_trivy_gate.py" in trivy_run
    run_tag = "${GITHUB_SHA}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
    assert f'--runtime-image "kanban:runtime-slim-{run_tag}"' in trivy_run
    assert f'--standalone-image "kanban:standalone-{run_tag}"' in trivy_run

    doc_text = CI_DOC.read_text(encoding="utf-8")
    for token in (
        "scripts/ci/run_trivy_gate.py",
        "security/openvex.json",
        "kanban-ci-trivy-cache",
        "/locks/trivy-db.lock",
        "ephemeral-pr",
        "--validate-openvex",
    ):
        assert token in doc_text, token
    assert "\u2014" not in doc_text
    assert "\u2013" not in doc_text


def test_run_trivy_gate_volumes_from_in_dind_ci(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive: DinD CI containers share workspace via --volumes-from and --cache-dir for PRs."""
    ws = _make_workspace(tmp_path)
    lock_dir = tmp_path / "locks"
    monkeypatch.setattr("scripts.ci.run_trivy_gate.socket.gethostname", lambda: "runner-ctr-1")

    fake_dockerenv = tmp_path / ".dockerenv"
    fake_dockerenv.write_text("", encoding="utf-8")
    monkeypatch.setattr("scripts.ci.run_trivy_gate.DOCKERENV_PATH", fake_dockerenv)

    def _record_into(sink: list[list[str]]) -> SubprocessRunner:
        def _run(
            cmd: Sequence[str],
            *,
            cwd: Path,
            env: Mapping[str, str],
            check: bool = False,
        ) -> subprocess.CompletedProcess[str]:
            _ = (cwd, env, check)
            sink.append(list(cmd))
            return subprocess.CompletedProcess(list(cmd), 0, "", "")

        return _run

    trusted_cmds: list[list[str]] = []
    rc_trusted = run_trivy_gate(
        TrivyGateConfig(
            repo_root=ws,
            openvex_path=ws / "security" / "openvex.json",
            trivy_image=TRIVY_IMAGE,
            sandbox_mode="trusted-push",
            lockfiles=("uv.lock",),
            images=("kanban:runtime-slim-abc",),
            lock_dir=lock_dir,
        ),
        env={"CI": "true", "CI_RUNNER_SANDBOX_MODE": "trusted-push", "GITHUB_EVENT_NAME": "push"},
        runner=_record_into(trusted_cmds),
    )
    assert rc_trusted == 0
    assert len(trusted_cmds) == 4  # db refresh + fs + docker save + image
    fs_cmd = trusted_cmds[1]
    assert "--volumes-from" in fs_cmd
    assert "runner-ctr-1:ro" in fs_cmd
    assert str(ws.resolve()) in fs_cmd
    assert f"{ws.resolve()}/security/openvex.json" in fs_cmd
    assert fs_cmd[-1] == f"{ws.resolve()}/uv.lock"
    assert f"{TRIVY_CACHE_VOLUME}:/root/.cache/trivy" in fs_cmd

    # PR / ephemeral-pr mode MUST drop --volumes-from even if CI=true and override=True.
    ephemeral_cmds: list[list[str]] = []
    rc_ephemeral = run_trivy_gate(
        TrivyGateConfig(
            repo_root=ws,
            openvex_path=ws / "security" / "openvex.json",
            trivy_image=TRIVY_IMAGE,
            sandbox_mode="ephemeral-pr",
            lockfiles=("uv.lock",),
            images=(),
            use_volumes_from=True,
        ),
        env={"CI": "true"},
        runner=_record_into(ephemeral_cmds),
    )
    assert rc_ephemeral == 0
    assert len(ephemeral_cmds) == 1
    eph_cmd = ephemeral_cmds[0]
    assert "--volumes-from" not in eph_cmd
    assert any(arg.endswith(":/root/.cache/trivy") for arg in eph_cmd)

    # Direct build_trivy_image_cmd without tarball mounts docker.sock read-only.
    sock_cmd = build_trivy_image_cmd(
        target_image="kanban:runtime-slim-abc",
        ctx=TrivyScanContext(
            repo_root=ws, trivy_image=TRIVY_IMAGE, cache_source=TRIVY_CACHE_VOLUME
        ),
    )
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in sock_cmd


def test_trivy_image_pin_ci_override_symlinks_pr_base_ref_and_lock_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security: enforce registry pin, CI override block, symlinks, PR_BASE_SHA, and timeout."""
    ws = _make_workspace(tmp_path)

    # Wrong registry/repo prefix rejected even with valid 64-hex sha256 digest.
    fake_digest = "a" * 64
    with pytest.raises(TrivyGateError, match=r"ghcr\.io/aquasecurity/trivy"):
        validate_pinned_trivy_image(f"evil.example/trivy@sha256:{fake_digest}")

    # Valid registry prefix with different digest rejected in CI.
    other_trivy = f"ghcr.io/aquasecurity/trivy@sha256:{fake_digest}"
    assert validate_pinned_trivy_image(other_trivy, env={}) == other_trivy
    with pytest.raises(TrivyGateError, match="forbidden in CI"):
        validate_pinned_trivy_image(other_trivy, env={"CI": "true"})
    with pytest.raises(TrivyGateError, match="forbidden in CI"):
        validate_pinned_trivy_image(other_trivy, env={"GITHUB_ACTIONS": "true"})

    # Symlink on uv.lock and parent dir of openvex.json rejected.
    real_lock = tmp_path / "real.lock"
    real_lock.write_text("version = 1\n", encoding="utf-8")
    (ws / "uv.lock").unlink()
    (ws / "uv.lock").symlink_to(real_lock)
    assert (
        main(
            ["--repo-root", str(ws)],
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )
        == 1
    )
    (ws / "uv.lock").unlink()
    (ws / "uv.lock").write_text("version = 1\n", encoding="utf-8")

    sym_vex = ws / "security" / "sym.json"
    sym_vex.symlink_to(ws / "security" / "openvex.json")
    with pytest.raises(OpenVexValidationError, match="symlink"):
        validate_openvex_file(sym_vex, repo_root=ws)

    # Non-contained path rejected in read_file_no_symlinks (repo_root=None works on real file).
    assert read_file_no_symlinks(real_lock, label="lock") == b"version = 1\n"
    sym_outside = tmp_path / "sym_outside.lock"
    sym_outside.symlink_to(real_lock)
    with pytest.raises(ValueError, match="symlink"):
        read_file_no_symlinks(sym_outside, label="lock")

    # CI=true pull_request without --openvex or PR_BASE_SHA fails closed.
    assert (
        main(
            ["--repo-root", str(ws)],
            env={"CI": "true", "GITHUB_EVENT_NAME": "pull_request"},
        )
        == 1
    )

    # Invalid PR_BASE_SHA fails closed.
    assert (
        main(
            ["--repo-root", str(ws)],
            env={"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_SHA": "not-a-sha"},
        )
        == 1
    )

    # Valid PR_BASE_SHA loads security/openvex.json from git show.
    vex_bytes = (ws / "security" / "openvex.json").read_bytes()
    monkeypatch.setattr(
        "scripts.ci.run_trivy_gate.subprocess.run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=vex_bytes, stderr=b""),
    )
    assert (
        main(
            ["--repo-root", str(ws), "--validate-openvex"],
            env={"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_SHA": "a" * 40},
        )
        == 0
    )

    # Local fcntl.flock timeout raises TrivyGateError.
    lock_dir = tmp_path / "busy_locks"
    lock_dir.mkdir()
    lock_file = lock_dir / "trivy-db.lock"
    lock_file.write_text("", encoding="utf-8")
    with lock_file.open("r+", encoding="utf-8") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg = TrivyGateConfig(
            repo_root=ws,
            openvex_path=ws / "security" / "openvex.json",
            trivy_image=TRIVY_IMAGE,
            sandbox_mode="trusted-push",
            lockfiles=("uv.lock",),
            images=(),
            lock_dir=lock_dir,
            lock_timeout_seconds=1,
        )
        with pytest.raises(TrivyGateError, match="Timed out acquiring"):
            run_trivy_gate(
                cfg,
                env={"CI_RUNNER_SANDBOX_MODE": "trusted-push"},
                runner=lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "", ""),
            )
        fcntl.flock(holder.fileno(), fcntl.LOCK_UN)

    # lock_timeout_seconds < 1 fails closed.
    with pytest.raises(TrivyGateError, match="lock_timeout_seconds"):
        run_trivy_gate(
            TrivyGateConfig(
                repo_root=ws,
                openvex_path=ws / "security" / "openvex.json",
                trivy_image=TRIVY_IMAGE,
                sandbox_mode="trusted-push",
                lockfiles=("uv.lock",),
                images=(),
                lock_dir=lock_dir,
                lock_timeout_seconds=0,
            ),
            env={"CI_RUNNER_SANDBOX_MODE": "trusted-push"},
            runner=lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "", ""),
        )


def test_trivy_edge_error_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary: cover remaining fail-closed branches in run_trivy_gate."""
    ws = _make_workspace(tmp_path)

    # Non-regular file (directory) rejected by read_file_no_symlinks and validate_lockfile_rel.
    with pytest.raises(ValueError, match="regular file"):
        read_file_no_symlinks(ws / "security", repo_root=ws, label="dir")
    (ws / "dir.lock").mkdir()
    assert main(["--repo-root", str(ws), "--lockfile", "dir.lock"], env={}) == 1

    # Non-dict vulnerability fails OpenVEX validation.
    with pytest.raises(OpenVexValidationError, match=r"vulnerability\.name"):
        validate_openvex_document(
            {
                "@context": OPENVEX_CONTEXT,
                "author": "Security",
                "version": 1,
                "statements": [{**_valid_not_affected_statement(), "vulnerability": "bad"}],
            }
        )

    # os.open ELOOP / ENOENT handling in read_file_no_symlinks.
    real_file = ws / "security" / "openvex.json"
    with monkeypatch.context() as mp:
        mp.setattr(
            "scripts.ci.run_trivy_gate.os.open",
            lambda *_a, **_kw: (_ for _ in ()).throw(OSError(errno.ELOOP, "symlink loop")),
        )
        with pytest.raises(ValueError, match="symlink"):
            read_file_no_symlinks(real_file, repo_root=ws, label="vex")
    with monkeypatch.context() as mp:
        mp.setattr(
            "scripts.ci.run_trivy_gate.os.open",
            lambda *_a, **_kw: (_ for _ in ()).throw(OSError(errno.ENOENT, "gone")),
        )
        with pytest.raises(FileNotFoundError, match="not found"):
            read_file_no_symlinks(real_file, repo_root=ws, label="vex")

    # git missing and git show failure on PR_BASE_SHA.
    with monkeypatch.context() as mp:
        mp.setattr("scripts.ci.run_trivy_gate.shutil.which", lambda _name: None)
        assert (
            main(
                ["--repo-root", str(ws)],
                env={"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_SHA": "a" * 40},
            )
            == 1
        )
    with monkeypatch.context() as mp:
        mp.setattr(
            "scripts.ci.run_trivy_gate.subprocess.run",
            lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 128, stdout=b"", stderr=b"missing"),
        )
        assert (
            main(
                ["--repo-root", str(ws)],
                env={"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_SHA": "a" * 40},
            )
            == 1
        )

    # CI_LOCK_DIR env var and volumes_from override in trusted-push.
    env_lock_dir = tmp_path / "env_locks"
    assert (
        run_trivy_gate(
            TrivyGateConfig(
                repo_root=ws,
                openvex_path=ws / "security" / "openvex.json",
                trivy_image=TRIVY_IMAGE,
                sandbox_mode="trusted-push",
                lockfiles=("uv.lock",),
                images=(),
                use_volumes_from=False,
            ),
            env={"CI_RUNNER_SANDBOX_MODE": "trusted-push", "CI_LOCK_DIR": str(env_lock_dir)},
            runner=lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "", ""),
        )
        == 0
    )
    assert (env_lock_dir / "trivy-db.lock").is_file()

    # build_trivy_image_cmd with tarball and volumes_from=True passes direct path.
    tar_path = ws / ".ci-tmp" / "image-0.tar"
    vf_img_cmd = build_trivy_image_cmd(
        target_image="kanban:runtime-slim-abc",
        ctx=TrivyScanContext(
            repo_root=ws,
            trivy_image=TRIVY_IMAGE,
            cache_source=TRIVY_CACHE_VOLUME,
            use_volumes_from=True,
        ),
        input_tar_path=tar_path,
    )
    assert "--input" in vf_img_cmd
    assert str(tar_path) in vf_img_cmd
    assert "/var/run/docker.sock" not in " ".join(vf_img_cmd)

    # _container_openvex_flag rejects escaped openvex_path inside run_trivy_gate.
    outside_vex = tmp_path / "escaped.json"
    outside_vex.write_text((ws / "security" / "openvex.json").read_text(), encoding="utf-8")
    with pytest.raises((OpenVexValidationError, TrivyGateError), match="inside repo"):
        run_trivy_gate(
            TrivyGateConfig(
                repo_root=ws,
                openvex_path=outside_vex,
                trivy_image=TRIVY_IMAGE,
                sandbox_mode="ephemeral-pr",
                lockfiles=(),
                images=(),
            ),
            env={},
            runner=lambda cmd, **_kw: subprocess.CompletedProcess(list(cmd), 0, "", ""),
        )
