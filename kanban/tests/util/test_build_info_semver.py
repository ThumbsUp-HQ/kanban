# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and contract tests for SemVer build metadata, OCI labels, and SECURITY.md (KAN-833)."""

from __future__ import annotations

import ast
import os
import re
import subprocess
from pathlib import Path

import pytest

from kanban.ops.build_info import (
    MAX_SEMVER_LEN,
    BuildInfo,
    compute_openapi_bundle_hash,
    get_build_info,
    normalize_semver_tag,
    resolve_build_timestamp,
    resolve_frontend_bundle_hash,
    resolve_git_commit,
    resolve_git_commit_count,
    resolve_platform_version,
)
from scripts.check_no_dashes import check_file

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKERFILE_PATH = REPO_ROOT / "Dockerfile"
SECURITY_MD_PATH = REPO_ROOT / "SECURITY.md"

RFC_1918_PATTERN = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3})\b"
)


def _logical_dockerfile_lines(content: str) -> list[str]:
    """Join Dockerfile backslash line continuations and strip comments/blank lines."""
    lines: list[str] = []
    acc = ""
    for raw in content.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            acc += stripped[:-1].rstrip() + " "
        else:
            acc += stripped
            lines.append(acc.strip())
            acc = ""
    if acc:
        lines.append(acc.strip())
    return lines


def test_semver_env_normalization_and_build_info_propagation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive: KB_VERSION SemVer tags normalize cleanly and propagate to get_build_info()."""
    monkeypatch.setenv("KB_GIT_COMMIT", "abc123def456")
    monkeypatch.setenv("KB_GIT_COMMIT_COUNT", "42")
    monkeypatch.setenv("KB_BUILD_TIMESTAMP", "2026-12-15T00:00:00Z")

    for raw, expected in [
        ("v1.2.0", "1.2.0"),
        ("1.2.0-rc.1", "1.2.0-rc.1"),
        ("v0.0.1", "0.0.1"),
        ("v1.2.3-alpha.1+build.42", "1.2.3-alpha.1+build.42"),
        (" 1.2.3+meta.7 ", "1.2.3+meta.7"),
    ]:
        assert normalize_semver_tag(raw) == expected
        monkeypatch.setenv("KB_VERSION", raw)
        assert resolve_platform_version() == expected
        info = get_build_info(openapi_doc={"paths": {"/healthz": {}}, "components": {}})
        assert isinstance(info, BuildInfo)
        assert info.version == expected
        assert info.openapi_version == expected
        assert info.git_commit == "abc123def456"
        assert info.git_commit_count == 42
        assert info.build_timestamp == "2026-12-15T00:00:00Z"
        assert info.openapi_bundle_hash is not None
        assert len(info.openapi_bundle_hash) == 64


def test_git_tag_resolution_and_untagged_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Positive: Exact SemVer Git tag overrides fallback; untagged/non-SemVer falls back."""
    monkeypatch.delenv("KB_VERSION", raising=False)
    monkeypatch.setenv("KB_RELEASE_VERSION", "2")
    monkeypatch.setenv("KB_GIT_COMMIT_COUNT", "317")

    def _mock_describe(stdout: str, returncode: int = 0) -> object:
        def _runner(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            assert "describe" in cmd
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=returncode,
                stdout=stdout,
                stderr="",
            )

        return _runner

    # 1. Exact SemVer release tag on HEAD
    monkeypatch.setattr(subprocess, "run", _mock_describe("v0.3.0\n", 0))
    assert resolve_platform_version() == "0.3.0"

    # 2. Exact SemVer RC tag with empty KB_VERSION="" (Dockerfile default)
    monkeypatch.setenv("KB_VERSION", "")
    monkeypatch.setattr(subprocess, "run", _mock_describe("v1.2.0-rc.1\n", 0))
    assert resolve_platform_version() == "1.2.0-rc.1"

    # 3. Non-SemVer tag like pentest-baseline-2026-11-19 falls back to 0.<release>.<commits>
    monkeypatch.delenv("KB_VERSION", raising=False)
    monkeypatch.setattr(subprocess, "run", _mock_describe("pentest-baseline-2026-11-19\n", 0))
    assert resolve_platform_version() == "0.2.317"

    # 4. Non-zero git exit falls back to 0.<release>.<commits>
    monkeypatch.setattr(subprocess, "run", _mock_describe("", 128))
    assert resolve_platform_version() == "0.2.317"

    # 5. Subprocess raising OSError falls back cleanly
    def _raising_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        msg = "git missing"
        raise OSError(msg)

    monkeypatch.setattr(subprocess, "run", _raising_run)
    assert resolve_platform_version(cwd=tmp_path) == "0.2.317"


@pytest.mark.parametrize(
    "bad_version",
    [
        "1.2.0\nX-Injected: true",
        "1.2.0\r\n",
        "1.2.0\x00",
        "1.2.0\x7f",
        "1.2.0\u0085",
        "1.2.0\ud800",
        "\udfff1.2.0",
        "1.2.3+" + ("a" * 60),
        "v" + ("1.2.3+" + ("a" * 58)),
        "",
        "   ",
        "v",
        "vv1.2.0",
        "V1.2.0",
        "01.2.3",
        "1.02.3",
        "1.2",
        "1.2.3-",
        "not-a-semver",
    ],
)
def test_invalid_or_hostile_kb_version_rejected(
    monkeypatch: pytest.MonkeyPatch,
    bad_version: str,
) -> None:
    """Negative/Security: Reject control chars, surrogates, >64 len, and invalid SemVer."""
    err_pattern = r"Version string|Invalid SemVer"
    with pytest.raises(ValueError, match=err_pattern):
        normalize_semver_tag(bad_version)

    if bad_version:
        fake_env = dict(os.environ)
        fake_env["KB_VERSION"] = bad_version
        monkeypatch.setattr(os, "environ", fake_env)
        with pytest.raises(ValueError, match=err_pattern):
            resolve_platform_version()


def test_semver_max_length_boundary() -> None:
    """Boundary: Exact 64-character SemVer succeeds while 65-character SemVer raises ValueError."""
    exact_64 = "1.2.3+" + ("a" * (MAX_SEMVER_LEN - 6))
    assert len(exact_64) == MAX_SEMVER_LEN
    assert normalize_semver_tag(exact_64) == exact_64

    too_long_65 = exact_64 + "b"
    assert len(too_long_65) == MAX_SEMVER_LEN + 1
    with pytest.raises(ValueError, match="maximum length"):
        normalize_semver_tag(too_long_65)


def test_dockerfile_oci_annotations_and_kb_version_contract() -> None:
    """Contract: Dockerfile defines ARG/ENV KB_VERSION and all 8 OCI annotations in runtime-slim."""
    assert DOCKERFILE_PATH.is_file(), f"Missing {DOCKERFILE_PATH}"
    content = DOCKERFILE_PATH.read_text(encoding="utf-8")
    logical_lines = _logical_dockerfile_lines(content)

    stages: dict[str, list[str]] = {}
    current_stage: str | None = None
    for line in logical_lines:
        from_match = re.match(r"^FROM\s+\S+\s+AS\s+(\S+)$", line, re.IGNORECASE)
        if from_match:
            current_stage = from_match.group(1)
            stages[current_stage] = [line]
        elif current_stage is not None:
            stages[current_stage].append(line)

    assert "runtime-slim" in stages
    for child in ("agent-runner", "sandbox", "standalone"):
        assert child in stages
        assert stages[child][0].startswith("FROM runtime-slim AS ")

    slim_body = "\n".join(stages["runtime-slim"])
    assert re.search(r'^ARG\s+KB_VERSION=""$', slim_body, re.MULTILINE)
    assert re.search(r"^ENV\s+KB_VERSION=\$\{KB_VERSION\}$", slim_body, re.MULTILINE)

    expected_labels = {
        "org.opencontainers.image.title": "thumbs-up-kanban",
        "org.opencontainers.image.description": (
            "Apache-2.0 Zero-Trust Kanban with PostgreSQL FORCE RLS and 3-Surface MCP"
        ),
        "org.opencontainers.image.url": "https://github.com/ThumbsUp-HQ/kanban",
        "org.opencontainers.image.source": "https://github.com/ThumbsUp-HQ/kanban",
        "org.opencontainers.image.licenses": "Apache-2.0",
        "org.opencontainers.image.version": "${KB_VERSION}",
        "org.opencontainers.image.revision": "${KB_GIT_COMMIT}",
        "org.opencontainers.image.created": "${KB_BUILD_TIMESTAMP}",
    }
    for key, val in expected_labels.items():
        expected_fragment = f'{key}="{val}"'
        assert expected_fragment in slim_body, (
            f"Missing OCI label in runtime-slim: {expected_fragment}"
        )


def test_root_security_md_policy_and_hygiene_contract() -> None:
    """Contract: Root SECURITY.md links docs/SECURITY.md, has CVD + scope, and zero dashes."""
    assert SECURITY_MD_PATH.is_file(), f"Missing {SECURITY_MD_PATH}"
    text = SECURITY_MD_PATH.read_text(encoding="utf-8")

    assert "latest stable SemVer tag" in text
    assert "security@hackedyour.info" in text
    assert "24 hours" in text or "24-hour" in text
    assert "FORCE RLS" in text
    assert "AAL2" in text
    assert "MCP" in text
    assert "nsjail" in text
    assert "docs/SECURITY.md" in text
    assert not RFC_1918_PATTERN.findall(text)

    violations, utf8_err = check_file(str(SECURITY_MD_PATH))
    assert not utf8_err
    assert violations == 0

    # AST contract check confirming build_info.py exports required callables
    build_info_src = (REPO_ROOT / "kanban" / "ops" / "build_info.py").read_text(encoding="utf-8")
    tree = ast.parse(build_info_src)
    exported_defs = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {"normalize_semver_tag", "resolve_platform_version", "get_build_info"} <= exported_defs


def test_build_info_git_and_timestamp_resolvers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Ensure coverage of git commit, commit count, and build timestamp resolvers."""
    monkeypatch.setenv("KB_GIT_COMMIT", "env-commit-1")
    assert resolve_git_commit() == "env-commit-1"
    monkeypatch.delenv("KB_GIT_COMMIT", raising=False)
    monkeypatch.setenv("GIT_SHA", "env-sha-2")
    assert resolve_git_commit() == "env-sha-2"
    monkeypatch.delenv("GIT_SHA", raising=False)
    assert resolve_git_commit(cwd=REPO_ROOT) != "unknown"
    empty_dir = tmp_path / "no-git"
    empty_dir.mkdir()
    assert resolve_git_commit(cwd=empty_dir) == "unknown"

    monkeypatch.setenv("KB_GIT_COMMIT_COUNT", "123")
    assert resolve_git_commit_count() == 123
    monkeypatch.delenv("KB_GIT_COMMIT_COUNT", raising=False)
    assert resolve_git_commit_count(cwd=REPO_ROOT) > 0
    assert resolve_git_commit_count(cwd=empty_dir) == 0

    def _raise_subproc(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        msg = "subprocess error"
        raise subprocess.SubprocessError(msg)

    monkeypatch.setattr(subprocess, "run", _raise_subproc)
    assert resolve_git_commit() == "unknown"
    assert resolve_git_commit_count() == 0

    monkeypatch.setenv("KB_BUILD_TIMESTAMP", "2026-12-15T01:02:03Z")
    assert resolve_build_timestamp() == "2026-12-15T01:02:03Z"
    monkeypatch.delenv("KB_BUILD_TIMESTAMP", raising=False)
    assert resolve_build_timestamp() is None


def test_build_info_bundle_hash_resolvers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Ensure coverage of OpenAPI and frontend bundle hash resolvers and get_build_info."""
    digest = compute_openapi_bundle_hash({"paths": {"/x": {}}, "components": {}})
    assert len(digest) == 64

    monkeypatch.delenv("KB_WEB_DIST", raising=False)
    assert resolve_frontend_bundle_hash(repo_root=tmp_path) is None

    dist_dir = tmp_path / "kanban" / "web" / "dist"
    dist_dir.mkdir(parents=True)
    manifest = dist_dir / "sri-manifest.json"
    manifest.write_text('{"a": 1}', encoding="utf-8")
    assert resolve_frontend_bundle_hash(repo_root=tmp_path) is not None
    manifest.unlink()
    assert resolve_frontend_bundle_hash(repo_root=tmp_path) is None

    assets = dist_dir / "assets"
    assets.mkdir()
    assert resolve_frontend_bundle_hash(repo_root=tmp_path) is None
    bundle = assets / "index-1234.js"
    bundle.write_text("console.log(1);", encoding="utf-8")
    assert resolve_frontend_bundle_hash(repo_root=tmp_path) is not None

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    custom_dist = tmp_path / "custom-dist"
    custom_dist.mkdir()
    (custom_dist / "sri-manifest.json").write_text('{"custom": 1}', encoding="utf-8")
    monkeypatch.setenv("KB_WEB_DIST", str(custom_dist))
    assert resolve_frontend_bundle_hash(repo_root=empty_dir) is not None
    monkeypatch.delenv("KB_WEB_DIST", raising=False)

    manifest.write_text('{"a": 1}', encoding="utf-8")
    orig_read_bytes = Path.read_bytes

    def _failing_read(self_path: Path) -> bytes:
        if self_path.name in ("sri-manifest.json", "index-1234.js"):
            msg = "read denied"
            raise OSError(msg)
        return orig_read_bytes(self_path)

    monkeypatch.setattr(Path, "read_bytes", _failing_read)
    assert resolve_frontend_bundle_hash(repo_root=tmp_path) is None

    monkeypatch.setenv("KB_VERSION", "1.0.0")
    info_min = get_build_info(openapi_doc=None)
    assert info_min.openapi_bundle_hash is None
    assert info_min.version == "1.0.0"


def test_hermetic_git_repo_exact_tag_v010_and_get_build_info(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Positive: real tmp_path Git repo on exact tag v0.1.0 resolves 0.1.0 cleanly."""
    repo = tmp_path / "tagged-repo"
    repo.mkdir()
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init"], cwd=repo, env=git_env, check=True, capture_output=True)
    (repo / "README.md").write_text("release v0.1.0\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "README.md"],
        cwd=repo,
        env=git_env,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "chore: release v0.1.0"],
        cwd=repo,
        env=git_env,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "tag", "-a", "v0.1.0", "-m", "v0.1.0"],
        cwd=repo,
        env=git_env,
        check=True,
        capture_output=True,
    )

    monkeypatch.delenv("KB_VERSION", raising=False)
    monkeypatch.delenv("KB_GIT_COMMIT", raising=False)
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("KB_GIT_COMMIT_COUNT", raising=False)
    assert resolve_platform_version(cwd=repo) == "0.1.0"
    assert resolve_git_commit_count(cwd=repo) == 1
    assert resolve_git_commit(cwd=repo) != "unknown"

    monkeypatch.setenv("KB_VERSION", "")
    assert resolve_platform_version(cwd=repo) == "0.1.0"

    # Malformed KB_VERSION stays fail-closed even when HEAD sits on exact v0.1.0 tag
    monkeypatch.setenv("KB_VERSION", "not-a-semver")
    with pytest.raises(ValueError, match="Invalid SemVer"):
        resolve_platform_version(cwd=repo)

    # get_build_info() propagates 0.1.0 when HEAD resolves to exact tag v0.1.0
    monkeypatch.delenv("KB_VERSION", raising=False)
    monkeypatch.setattr("kanban.ops.build_info._resolve_exact_git_tag", lambda **_kw: "0.1.0")
    info = get_build_info(openapi_doc=None)
    assert info.version == "0.1.0"
    assert info.openapi_version == "0.1.0"


@pytest.mark.parametrize(
    "hostile_stdout",
    [
        "",
        "\n",
        "v0.1.0;rm\n",
        "../v0.1.0\n",
        "v0.1.0\nv0.2.0\n",
        "v0.1.0\rv0.2.0\n",
        "v0.1.0\x00\n",
        "v0.1.0\ud800\n",
        " v0.1.0\n",
        "v0.1.0 \n",
        "v1.2.3-rc." + ("1" * 60) + "\n",
    ],
)
def test_hostile_and_overlong_git_tags_return_none_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
    hostile_stdout: str,
) -> None:
    """Security: hostile, control-char, or >64-char git tags fall back without raising."""
    monkeypatch.delenv("KB_VERSION", raising=False)
    monkeypatch.setenv("KB_RELEASE_VERSION", "2")
    monkeypatch.setenv("KB_GIT_COMMIT_COUNT", "99")

    def _mock_describe(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert "describe" in cmd
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=hostile_stdout, stderr="")

    monkeypatch.setattr(subprocess, "run", _mock_describe)
    assert resolve_platform_version() == "0.2.99"


def test_git_describe_timeout_expired_falls_back_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary: TimeoutExpired during git describe falls back to 0.<release>.<commits>."""
    monkeypatch.delenv("KB_VERSION", raising=False)
    monkeypatch.setenv("KB_RELEASE_VERSION", "2")
    monkeypatch.setenv("KB_GIT_COMMIT_COUNT", "42")

    def _raise_timeout(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=5)

    monkeypatch.setattr(subprocess, "run", _raise_timeout)
    assert resolve_platform_version() == "0.2.42"
