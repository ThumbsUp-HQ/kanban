# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for SemVer tag planning, deterministic bundling, GitHub publishing, and workflow."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any, Self, cast

import pytest
import yaml

import scripts.release.compute_release_tags as tag_mod
import scripts.release.publish_github_release as pub_mod

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_WORKFLOW = REPO_ROOT / ".forgejo" / "workflows" / "release.yml"
GITHUB_WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
CI_DOCS = REPO_ROOT / "docs" / "CI.md"
SHA_PIN_LINE_RE = re.compile(r"@[0-9a-f]{40} # v\d+\.\d+\.\d+$")


class _FakeResponse:
    """Minimal urllib HTTP response context manager for offline release tests."""

    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _http_error(url: str, code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url=url,
        code=code,
        msg="err",
        hdrs=Message(),
        fp=io.BytesIO(body),
    )


def _copy_compose_fixture_tree(tmp_path: Path) -> Path:
    """Create a minimal repository fixture tree for fast isolated compose-bundle tests."""
    (tmp_path / "deploy" / "compose").mkdir(parents=True)
    (tmp_path / "deploy" / "caddy").mkdir(parents=True)
    (tmp_path / "deploy" / "seccomp").mkdir(parents=True)
    (tmp_path / "docs").mkdir(parents=True)

    (tmp_path / "deploy" / "compose" / "docker-compose.yml").write_text(
        "services:\n  kanban-api:\n    image: kanban:runtime-slim\n",
        encoding="utf-8",
    )
    (tmp_path / "deploy" / "compose" / "init-db-roles.sh").write_text(
        "#!/usr/bin/env sh\necho ok\n",
        encoding="utf-8",
    )
    (tmp_path / "deploy" / "caddy" / "Caddyfile").write_text(
        ":80 {\n  respond 200\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "deploy" / "seccomp" / "sandbox-profile.json").write_text(
        '{"defaultAction":"SCMP_ACT_ERRNO"}\n',
        encoding="utf-8",
    )
    (tmp_path / "docs" / "PROMOTION_AND_BACKUP.md").write_text(
        "# Promotion Runbook\n",
        encoding="utf-8",
    )
    return tmp_path


def _create_staged_fixture(base_dir: Path, tag: str = "v1.0.0") -> tuple[Path, Path]:
    """Create a valid staged release bundle directory for mocked API tests."""
    fixture_repo = _copy_compose_fixture_tree(base_dir / "repo")
    staging = base_dir / "staged"
    staging.mkdir(parents=True, exist_ok=True)
    sbom_p = staging / f"thumbs-up-kanban-{tag}-sbom.cdx.json"
    openapi_p = staging / f"thumbs-up-kanban-{tag}-openapi.json"
    bundle_p = staging / f"thumbs-up-kanban-{tag}-compose-bundle.tar.gz"
    sums_p = staging / "SHA256SUMS.txt"
    notes_p = staging / "release-notes.md"

    sbom_p.write_text('{"bomFormat":"CycloneDX"}\n', encoding="utf-8")
    openapi_p.write_text('{"info":{"x-openapi-bundle-hash":"abc"}}\n', encoding="utf-8")
    pub_mod.write_deterministic_compose_bundle(repo_root=fixture_repo, dest_path=bundle_p)
    lines = [
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}"
        for p in sorted([sbom_p, openapi_p, bundle_p], key=lambda item: item.name)
    ]
    sums_p.write_text("\n" + "\n".join(lines) + "\n\n", encoding="utf-8")
    notes_p.write_text(f"# Release {tag}\n", encoding="utf-8")
    return staging, sums_p


# --- 1. Positive SemVer Tag & Multi-Target Docker Tag Tests ---


def test_compute_release_tags_matrices_and_downgrade_protection() -> None:
    """Positive: exact matrices for v0.3.0, v1.0.0, v1.2.0-rc.1, and v1.1.9 downgrade guard."""
    plan_030 = tag_mod.compute_release_tags("v0.3.0", namespace="adamoutler", existing_tags=[])
    assert plan_030.version == "0.3.0"
    assert plan_030.prerelease is False
    assert plan_030.updates_latest is True
    assert plan_030.short_stage_tags["standalone"] == ("0.3.0", "0.3", "latest")
    assert plan_030.short_stage_tags["runtime-slim"] == ("0.3.0-runtime-slim", "runtime-slim")
    assert plan_030.short_stage_tags["agent-runner"] == ("0.3.0-agent-runner", "agent-runner")
    assert plan_030.short_stage_tags["sandbox"] == ("0.3.0-sandbox", "sandbox")
    assert plan_030.stage_tags["standalone"] == (
        "adamoutler/thumbs-up-kanban:0.3.0",
        "adamoutler/thumbs-up-kanban:0.3",
        "adamoutler/thumbs-up-kanban:latest",
    )
    assert len(plan_030.all_tags) == 9

    plan_100 = tag_mod.compute_release_tags(
        "v1.0.0",
        namespace="adamoutler",
        existing_tags=["v0.3.0", "pentest-baseline-2026-11-19"],
    )
    assert plan_100.updates_latest is True
    assert plan_100.short_stage_tags["standalone"] == ("1.0.0", "1.0", "1", "latest")
    assert plan_100.short_stage_tags["runtime-slim"] == ("1.0.0-runtime-slim", "runtime-slim")

    plan_rc = tag_mod.compute_release_tags(
        "v1.2.0-rc.1",
        namespace="adamoutler",
        existing_tags=["v1.0.0"],
    )
    assert plan_rc.prerelease is True
    assert plan_rc.updates_latest is False
    assert plan_rc.short_stage_tags == {
        "standalone": ("1.2.0-rc.1",),
        "runtime-slim": ("1.2.0-rc.1-runtime-slim",),
        "agent-runner": ("1.2.0-rc.1-agent-runner",),
        "sandbox": ("1.2.0-rc.1-sandbox",),
    }

    plan_hotfix = tag_mod.compute_release_tags(
        "v1.1.9",
        namespace="adamoutler",
        existing_tags=["v1.0.0", "v1.2.0"],
    )
    assert plan_hotfix.prerelease is False
    assert plan_hotfix.updates_latest is False
    assert plan_hotfix.short_stage_tags["standalone"] == ("1.1.9", "1.1")
    assert plan_hotfix.short_stage_tags["runtime-slim"] == ("1.1.9-runtime-slim",)
    assert plan_hotfix.short_stage_tags["agent-runner"] == ("1.1.9-agent-runner",)
    assert plan_hotfix.short_stage_tags["sandbox"] == ("1.1.9-sandbox",)


def test_semver_ordering_and_cli_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: SemVer ordering, git tag discovery, and compute_release_tags CLI flags."""
    t_rc1 = tag_mod.parse_semver_tag("v1.2.0-rc.1")
    t_rc2 = tag_mod.parse_semver_tag("v1.2.0-rc.2")
    t_final = tag_mod.parse_semver_tag("v1.2.0")
    assert t_rc1 < t_rc2 < t_final
    assert t_final > t_rc2
    assert t_final >= t_rc2
    assert t_rc1 <= t_rc2
    assert t_rc1 != cast("object", "v1.2.0-rc.1")

    tags_in_repo = tag_mod.list_existing_semver_tags(cwd=REPO_ROOT)
    assert isinstance(tags_in_repo, list)

    gh_out = tmp_path / "github_output.txt"
    json_out = tmp_path / "plan.json"
    rc = tag_mod.main(
        [
            "--ref",
            "refs/tags/v1.2.0",
            "--namespace",
            "adamoutler",
            "--existing-tags-json",
            '["v1.0.0", "v1.2.0-rc.1"]',
            "--github-output",
            str(gh_out),
            "--json-out",
            str(json_out),
            "--json",
        ]
    )
    assert rc == 0
    stdout_doc = json.loads(capsys.readouterr().out)
    assert stdout_doc["version"] == "1.2.0"
    assert stdout_doc["updates_latest"] is True
    assert json.loads(json_out.read_text(encoding="utf-8")) == stdout_doc
    gh_text = gh_out.read_text(encoding="utf-8")
    assert "version=1.2.0\n" in gh_text
    assert "standalone_tags=adamoutler/thumbs-up-kanban:1.2.0," in gh_text

    monkeypatch.setenv("GITHUB_REF_NAME", "v0.3.0-rc.1")
    assert tag_mod.main(["--existing-tags-json", "[]"]) == 0
    monkeypatch.delenv("GITHUB_REF_NAME", raising=False)
    monkeypatch.delenv("GITHUB_REF", raising=False)
    assert tag_mod.main([]) == 2
    assert tag_mod.main(["--tag", "bad-tag"]) == 2
    assert tag_mod.main(["--tag", "v1.0.0", "--existing-tags-json", "{}"]) == 2


# --- 2. Positive Deterministic Release Bundle & Dry-Run CLI Tests ---


def test_publish_github_release_dry_run_sbom_and_openapi(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: dry-run generates valid CycloneDX 1.5 SBOM, OpenAPI 3.1, and release notes."""
    out_dir = tmp_path / "run1"
    rc1 = pub_mod.main(
        [
            "--tag",
            "v0.3.0-rc.1",
            "--namespace",
            "adamoutler",
            "--dry-run",
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc1 == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["mode"] == "dry-run"
    assert summary["tag"] == "v0.3.0-rc.1"
    assert summary["version"] == "0.3.0-rc.1"
    assert summary["prerelease"] is True
    assert len(summary["assets"]) == 4

    sbom_doc = json.loads(
        (out_dir / "thumbs-up-kanban-v0.3.0-rc.1-sbom.cdx.json").read_text(encoding="utf-8")
    )
    assert sbom_doc["bomFormat"] == "CycloneDX"
    assert sbom_doc["specVersion"] == "1.5"
    assert sbom_doc["metadata"]["component"]["version"] == "0.3.0-rc.1"
    assert sbom_doc["metadata"]["tools"][0]["version"] == "0.3.0-rc.1"
    assert sbom_doc["metadata"]["component"]["purl"] == "pkg:generic/thumbs-up-kanban@0.3.0-rc.1"

    openapi_doc = json.loads(
        (out_dir / "thumbs-up-kanban-v0.3.0-rc.1-openapi.json").read_text(encoding="utf-8")
    )
    assert openapi_doc["openapi"].startswith("3.1")
    assert openapi_doc["info"]["version"] == "0.3.0-rc.1"
    assert len(openapi_doc["info"]["x-openapi-bundle-hash"]) == 64

    notes_text = (out_dir / "release-notes.md").read_text(encoding="utf-8")
    assert "\u2014" not in notes_text
    assert "\u2013" not in notes_text
    assert "docker pull adamoutler/thumbs-up-kanban:0.3.0-rc.1" in notes_text
    assert "docker pull adamoutler/thumbs-up-kanban:0.3.0-rc.1-runtime-slim" in notes_text
    assert "docker pull adamoutler/thumbs-up-kanban:0.3.0-rc.1-agent-runner" in notes_text
    assert "docker pull adamoutler/thumbs-up-kanban:0.3.0-rc.1-sandbox" in notes_text
    assert "sha256sum -c SHA256SUMS.txt" in notes_text
    assert summary["alembic_head"] in notes_text

    assert pub_mod.main(["--tag", "v0.3.0-rc.1", "--from-dir", str(out_dir), "--dry-run"]) == 0
    staged_summary = json.loads(capsys.readouterr().out)
    assert staged_summary["mode"] == "dry-run-staged"


def test_compose_bundle_normalization_and_determinism(tmp_path: Path) -> None:
    """Positive: compose bundle tarball is normalized (mtime=0, uid=0, gid=0) and reproducible."""
    bundle_1 = tmp_path / "bundle1.tar.gz"
    bundle_2 = tmp_path / "bundle2.tar.gz"
    pub_mod.write_deterministic_compose_bundle(repo_root=REPO_ROOT, dest_path=bundle_1)
    pub_mod.write_deterministic_compose_bundle(repo_root=REPO_ROOT, dest_path=bundle_2)
    assert bundle_1.read_bytes() == bundle_2.read_bytes()

    with tarfile.open(bundle_1, "r:gz") as tf:
        members = tf.getmembers()
        names = [m.name for m in members]
        assert "deploy/compose/docker-compose.yml" in names
        assert "deploy/caddy/Caddyfile" in names
        assert "deploy/seccomp/sandbox-profile.json" in names
        assert "docs/PROMOTION_AND_BACKUP.md" in names
        for member in members:
            assert not member.issym()
            assert not member.islnk()
            assert "deploy/secrets" not in member.name
            assert member.mtime == 0
            assert member.uid == 0
            assert member.gid == 0
            assert member.uname == "root"
            assert member.gname == "root"


# --- 3. Negative, Security & API Error Scrubbing Tests ---


@pytest.mark.parametrize(
    "bad_tag",
    [
        "",
        "v1.2",
        "1.2.3",
        "v1.2.3;rm",
        "../v1.0.0",
        "v01.2.0",
        "v1.2.0-rc.0",
        "v1.2.0\n",
        "v1.2.0-alpha.1",
        "v" + "1." * 35 + "0",
    ],
)
def test_rejects_malformed_and_injection_tags(bad_tag: str) -> None:
    """Negative/Security: malformed tags, traversal, and metacharacters raise ReleaseTagError."""
    with pytest.raises(tag_mod.ReleaseTagError):
        tag_mod.parse_semver_tag(bad_tag)


@pytest.mark.parametrize("bad_ns", ["", "../evil", "UPPER", "ns;id", "ns with space"])
def test_rejects_invalid_dockerhub_namespace(bad_ns: str) -> None:
    """Negative/Security: invalid container namespace raises ReleaseTagError."""
    with pytest.raises(tag_mod.ReleaseTagError):
        tag_mod.compute_release_tags("v1.0.0", namespace=bad_ns, existing_tags=[])


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://api.github.com/repos/ThumbsUp-HQ/kanban/releases",
        "https://evil.example.com/repos/ThumbsUp-HQ/kanban/releases",
        "https://api.github.com.evil.example/repos/ThumbsUp-HQ/kanban/releases",
        "https://user:pass@api.github.com/repos/ThumbsUp-HQ/kanban/releases",
        "https://api.github.com:8443/repos/ThumbsUp-HQ/kanban/releases",
        "https://api.github.com/repos/foo\nbar",
    ],
)
def test_rejects_non_github_api_urls(bad_url: str) -> None:
    """Negative/Security: non-GitHub or malformed API URLs raise ReleasePublishError."""
    with pytest.raises(pub_mod.ReleasePublishError):
        pub_mod.validate_github_api_url(bad_url)


def test_compose_bundle_rejects_symlinks_and_secrets(tmp_path: Path) -> None:
    """Security: compose bundle builder refuses symlinks and deploy/secrets entries."""
    fixture = _copy_compose_fixture_tree(tmp_path / "sym-case")
    caddy = fixture / "deploy" / "caddy" / "Caddyfile"
    caddy.unlink()
    caddy.symlink_to(fixture / "docs" / "PROMOTION_AND_BACKUP.md")

    with pytest.raises(pub_mod.ReleaseBundleError, match="symlink"):
        pub_mod.collect_compose_bundle_files(fixture)

    fixture2 = _copy_compose_fixture_tree(tmp_path / "sec-case")
    (fixture2 / "deploy" / "seccomp" / "secrets").mkdir()
    (fixture2 / "deploy" / "seccomp" / "secrets" / "key.txt").write_text("x", encoding="utf-8")
    with pytest.raises(pub_mod.ReleaseBundleError, match="secret"):
        pub_mod.collect_compose_bundle_files(fixture2)


def test_publish_release_scrubs_tokens_on_http_and_url_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security: HTTPError and URLError scrub GITHUB_RELEASE_TOKEN and Bearer strings."""
    staging, _ = _create_staged_fixture(tmp_path)
    artifacts = pub_mod.load_staged_artifacts("v1.0.0", staging_dir=staging)
    secret_val = "test-release-credential-value-9988"

    def _raise_http_err(_req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        api_url = "https://api.github.com/repos/ThumbsUp-HQ/kanban/releases"
        raise _http_error(
            api_url,
            401,
            f"Authorization: Bearer {secret_val} rejected ({secret_val})".encode(),
        )

    monkeypatch.setattr(urllib.request, "urlopen", _raise_http_err)
    with pytest.raises(pub_mod.ReleasePublishError) as exc_http:
        pub_mod.publish_release(artifacts, prerelease=False, token=secret_val)
    assert secret_val not in str(exc_http.value)
    assert "[REDACTED]" in str(exc_http.value)

    def _raise_url_err(_req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        err_msg = f"proxy failed with Bearer {secret_val}"
        raise urllib.error.URLError(err_msg)

    monkeypatch.setattr(urllib.request, "urlopen", _raise_url_err)
    with pytest.raises(pub_mod.ReleasePublishError) as exc_url:
        pub_mod.publish_release(artifacts, prerelease=False, token=secret_val)
    assert secret_val not in str(exc_url.value)
    assert "[REDACTED]" in str(exc_url.value)


def test_publish_release_creates_new_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive: creates release on 404 lookup and uploads all 4 deterministic assets."""
    staging, _ = _create_staged_fixture(tmp_path)
    artifacts = pub_mod.load_staged_artifacts("v1.0.0", staging_dir=staging)
    auth_val = "test-release-credential-value-1122"

    def _mock_create(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        method = req.get_method()
        url = req.full_url
        if method == "GET" and url.endswith("/tags/v1.0.0"):
            raise _http_error(url, 404, b'{"message":"Not Found"}')
        if method == "POST" and url.endswith("/releases"):
            payload = {
                "id": 42,
                "html_url": "https://github.com/ThumbsUp-HQ/kanban/releases/tag/v1.0.0",
                "upload_url": (
                    "https://uploads.github.com/repos/ThumbsUp-HQ/kanban/releases/42/assets{?name}"
                ),
            }
            return _FakeResponse(201, json.dumps(payload).encode("utf-8"))
        if method == "POST" and urllib.parse.urlsplit(url).hostname == "uploads.github.com":
            return _FakeResponse(201, b'{"id":1}')
        unexpected = f"Unexpected call {method} {url}"
        raise AssertionError(unexpected)

    monkeypatch.setattr(urllib.request, "urlopen", _mock_create)
    res_new = pub_mod.publish_release(
        artifacts,
        prerelease=False,
        token=auth_val,
        target_commitish="deadbeef",
    )
    assert res_new["release_id"] == 42
    assert len(res_new["uploaded_assets"]) == 4


def test_publish_release_idempotency_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negative & Positive: fails closed on mismatch; succeeds on matching retry."""
    staging, sums_p = _create_staged_fixture(tmp_path)
    artifacts = pub_mod.load_staged_artifacts("v1.0.0", staging_dir=staging)
    auth_val = "test-release-credential-value-1122"

    existing_release = {
        "id": 42,
        "draft": False,
        "html_url": "https://github.com/ThumbsUp-HQ/kanban/releases/tag/v1.0.0",
        "upload_url": (
            "https://uploads.github.com/repos/ThumbsUp-HQ/kanban/releases/42/assets{?name}"
        ),
        "assets": [
            {"id": 99, "name": "SHA256SUMS.txt"},
            {"id": 100, "name": "thumbs-up-kanban-v1.0.0-sbom.cdx.json"},
        ],
    }

    def _mock_divergent(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        if req.get_method() == "GET" and req.full_url.endswith("/tags/v1.0.0"):
            return _FakeResponse(200, json.dumps(existing_release).encode("utf-8"))
        if req.get_method() == "GET" and req.full_url.endswith("/releases/assets/99"):
            return _FakeResponse(200, b"0000  tampered\n")
        unexpected = f"Unexpected call {req.get_method()} {req.full_url}"
        raise AssertionError(unexpected)

    monkeypatch.setattr(urllib.request, "urlopen", _mock_divergent)
    with pytest.raises(pub_mod.ReleasePublishError, match="already exists"):
        pub_mod.publish_release(
            artifacts,
            prerelease=False,
            token=auth_val,
            allow_idempotent_retry=False,
        )
    with pytest.raises(pub_mod.ReleasePublishError, match="divergent"):
        pub_mod.publish_release(
            artifacts,
            prerelease=False,
            token=auth_val,
            allow_idempotent_retry=True,
        )

    def _mock_matching(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        if req.get_method() == "GET" and req.full_url.endswith("/tags/v1.0.0"):
            return _FakeResponse(200, json.dumps(existing_release).encode("utf-8"))
        if req.get_method() == "GET" and req.full_url.endswith("/releases/assets/99"):
            return _FakeResponse(200, sums_p.read_bytes())
        if (
            req.get_method() == "POST"
            and urllib.parse.urlsplit(req.full_url).hostname == "uploads.github.com"
        ):
            return _FakeResponse(201, b'{"id":2}')
        unexpected = f"Unexpected call {req.get_method()} {req.full_url}"
        raise AssertionError(unexpected)

    monkeypatch.setattr(urllib.request, "urlopen", _mock_matching)
    res_retry = pub_mod.publish_release(
        artifacts,
        prerelease=False,
        token=auth_val,
        allow_idempotent_retry=True,
    )
    assert res_retry["skipped_existing_assets"] == [
        "SHA256SUMS.txt",
        "thumbs-up-kanban-v1.0.0-sbom.cdx.json",
    ]
    assert set(res_retry["uploaded_assets"]) == {
        "thumbs-up-kanban-v1.0.0-openapi.json",
        "thumbs-up-kanban-v1.0.0-compose-bundle.tar.gz",
    }

    (staging / "thumbs-up-kanban-v1.0.0-openapi.json").write_text(
        '{"tampered":true}\n', encoding="utf-8"
    )
    with pytest.raises(pub_mod.ReleaseBundleError, match="Checksum mismatch"):
        pub_mod.load_staged_artifacts("v1.0.0", staging_dir=staging)

    monkeypatch.delenv("GITHUB_RELEASE_TOKEN", raising=False)
    assert pub_mod.main(["--tag", "v1.0.0", "--api-url", "http://evil.example/releases"]) == 2


# --- 4. Forgejo Release Workflow Contract Tests ---


def _assert_release_job_security(
    job_name: str,
    job: dict[str, Any],
    expected_ref_expr: str,
) -> None:
    """Assert security, runner, checkout ref-pinning, and Dash upload invariants for one job."""
    assert "permissions" not in job, job_name
    assert job["runs-on"] == ["inferrence1"], job_name
    assert 0 < job["timeout-minutes"] <= 20, job_name
    assert job["env"]["CI_JOB_NAME"] == job_name

    steps = cast("list[dict[str, Any]]", job["steps"])
    checkout_steps = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    assert len(checkout_steps) == 1, job_name
    assert checkout_steps[0]["with"]["ref"] == expected_ref_expr, job_name
    assert checkout_steps[0]["with"]["fetch-depth"] == 0, job_name

    for step in steps:
        if "uses" in step:
            assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", step["uses"]), step["uses"]
        step_run = str(step.get("run", ""))
        assert "${{ secrets." not in step_run, (job_name, step.get("name"))
        assert "inputs.tag" not in step_run, (job_name, step.get("name"))
        assert not str(step.get("uses", "")).startswith("actions/upload-artifact@"), job_name

    dash_step = steps[-1]
    assert dash_step["name"] == "Upload logs to Dash", job_name
    assert dash_step["if"] == "always()", job_name
    assert dash_step["env"] == {"DASH_TOKEN": "${{ secrets.DASH_TOKEN }}"}, job_name
    assert dash_step["run"] == f"scripts/ci/upload_dash_log.sh {job_name}", job_name


def _assert_docker_and_publish_jobs(jobs: dict[str, dict[str, Any]]) -> None:
    """Assert Docker multi-target provenance args, README sync, and GitHub release publish."""
    docker_job = jobs["docker-release-push"]
    build_meta_step = next(s for s in docker_job["steps"] if s.get("id") == "build_meta")
    assert "git rev-parse HEAD" in build_meta_step["run"]

    push_steps = [
        s
        for s in docker_job["steps"]
        if str(s.get("uses", "")).startswith("docker/build-push-action@")
    ]
    assert len(push_steps) == 4
    targets = {s["with"]["target"] for s in push_steps}
    assert targets == {"standalone", "runtime-slim", "agent-runner", "sandbox"}
    for step in push_steps:
        assert step["with"]["push"] is True
        build_args = str(step["with"]["build-args"])
        assert "KB_GIT_COMMIT=${{ steps.build_meta.outputs.git_commit }}" in build_args
        assert "github.sha" not in build_args
        assert "GITHUB_SHA" not in build_args
        for arg_name in (
            "KB_VERSION=",
            "KB_GIT_COMMIT=",
            "KB_GIT_COMMIT_COUNT=",
            "KB_BUILD_TIMESTAMP=",
        ):
            assert arg_name in build_args

    sync_step = next(s for s in docker_job["steps"] if s.get("name") == "Sync Docker Hub README")
    assert sync_step["env"]["DOCKERHUB_README_TOKEN"] == "${{ secrets.DOCKERHUB_README_TOKEN }}"
    assert "--allow-insufficient-scope" not in sync_step["run"]

    publish_job = jobs["publish-github-release"]
    publish_step = next(
        s for s in publish_job["steps"] if s.get("name") == "Publish immutable GitHub Release"
    )
    assert "git rev-parse HEAD" in publish_step["run"]
    assert "GITHUB_SHA" not in publish_step["run"]
    assert "github.sha" not in publish_step["run"]


def test_forgejo_release_workflow_security_and_structure() -> None:
    """Workflow Contract: validates release.yml triggers, SHA pins, secrets, and Dash upload."""
    assert RELEASE_WORKFLOW.is_file(), f"Missing {RELEASE_WORKFLOW}"
    raw_text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    assert "\u2014" not in raw_text
    assert "\u2013" not in raw_text

    parsed = cast("dict[str, Any]", yaml.safe_load(raw_text))
    raw_map = cast("dict[Any, Any]", parsed)
    triggers = cast("dict[str, Any]", raw_map.get("on", raw_map.get(True)))
    assert triggers["push"] == {"tags": ["v*"]}
    assert triggers["workflow_dispatch"] == {
        "inputs": {
            "tag": {
                "description": "Existing SemVer Git tag to build and publish (e.g. v0.1.0)",
                "required": True,
                "type": "string",
            }
        }
    }
    expected_ref_expr = (
        "${{ github.event_name == 'workflow_dispatch' && "
        "format('refs/tags/{0}', inputs.tag) || github.ref }}"
    )
    assert parsed["concurrency"] == {
        "group": f"release-{expected_ref_expr}",
        "cancel-in-progress": False,
    }
    assert parsed.get("permissions") == {"contents": "read"}

    jobs = cast("dict[str, dict[str, Any]]", parsed["jobs"])
    assert len(jobs) == 8
    assert "docker-release-push" in jobs
    assert "publish-github-release" in jobs

    for job_name, job in jobs.items():
        _assert_release_job_security(job_name, job, expected_ref_expr)

    for line in raw_text.splitlines():
        if "uses:" in line:
            assert SHA_PIN_LINE_RE.search(line.strip()), line

    _assert_docker_and_publish_jobs(jobs)

    if GITHUB_WORKFLOWS_DIR.exists():
        assert not [p for p in GITHUB_WORKFLOWS_DIR.iterdir() if p.is_file()]
    ci_docs_text = CI_DOCS.read_text(encoding="utf-8")
    assert "\u2014" not in ci_docs_text
    assert "\u2013" not in ci_docs_text
    assert "publish_github_release.py" in ci_docs_text
    assert "compute_release_tags.py" in ci_docs_text
    assert "DOCKERHUB_README_TOKEN" in ci_docs_text
    assert "workflow_dispatch" in ci_docs_text


def test_release_notes_categorize_commits_and_sanitize_dashes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive & Security: release notes categorize commits and strip Unicode dashes."""
    plan = tag_mod.compute_release_tags("v1.2.0", namespace="adamoutler", existing_tags=["v1.1.0"])

    def _fake_git_log(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        stdout = (
            "abc1234\x00feat(api): add release endpoints \u2014 verified\n"
            "def5678\x00fix(auth): guard nonce \u2013 strict\n"
            "1112223\x00security(rls): enforce tenant check\n"
            "4445556\x00misc cleanup commit\n"
        )
        return subprocess.CompletedProcess(["git"], 0, stdout=stdout, stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_git_log)
    commits = pub_mod._collect_commits_since_tag(  # noqa: SLF001
        tmp_path, tag_mod.parse_semver_tag("v1.1.0")
    )
    notes = pub_mod.render_release_notes(
        pub_mod.ReleaseNotesContext(
            plan=plan,
            commits=commits,
            previous_tag=tag_mod.parse_semver_tag("v1.1.0"),
            alembic_head="p6_56_oauth_client_token_auth_lookup",
            openapi_bundle_hash="a" * 64,
            checksums={"SHA256SUMS.txt": "b" * 64},
        )
    )
    assert "\u2014" not in notes
    assert "\u2013" not in notes
    assert "### Features" in notes
    assert "### Bug Fixes" in notes
    assert "### Security" in notes
    assert "### Other Changes" in notes
    assert "Changes Since `v1.1.0`" in notes


def test_compute_release_tags_edge_and_error_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary & Error: SemVerTag comparisons, git tag failures, and CLI edge paths."""
    t1 = tag_mod.parse_semver_tag("v1.0.0")
    assert t1.__lt__("not-a-tag") is NotImplemented
    assert t1.__le__("not-a-tag") is NotImplemented
    assert t1.__gt__("not-a-tag") is NotImplemented
    assert t1.__ge__("not-a-tag") is NotImplemented

    assert tag_mod.strip_tag_ref_prefix("v1.0.0") == "v1.0.0"
    assert tag_mod.strip_tag_ref_prefix("refs/tags/v1.0.0") == "v1.0.0"

    with pytest.raises(tag_mod.ReleaseTagError, match="control"):
        tag_mod.parse_semver_tag("v1.0.0\x00")

    plan = tag_mod.compute_release_tags(
        "v1.2.0",
        existing_tags=[t1, "not-semver", "v1.1.0"],
    )
    assert plan.updates_latest is True

    def _mock_git_ok(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            ["git"], 0, stdout="v0.1.0\n\ninvalid-tag\nv0.2.0-rc.1\n", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", _mock_git_ok)
    listed = tag_mod.list_existing_semver_tags(cwd=tmp_path)
    assert [t.raw for t in listed] == ["v0.1.0", "v0.2.0-rc.1"]

    def _mock_git_fail(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(["git"], 128, stdout="", stderr="not a git repo")

    monkeypatch.setattr(subprocess, "run", _mock_git_fail)
    with pytest.raises(tag_mod.ReleaseTagError, match="git tag --list failed"):
        tag_mod.list_existing_semver_tags(cwd=tmp_path)

    def _mock_git_oserror(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        err_msg = "git missing"
        raise OSError(err_msg)

    monkeypatch.setattr(subprocess, "run", _mock_git_oserror)
    with pytest.raises(tag_mod.ReleaseTagError, match="Failed to list Git tags"):
        tag_mod.list_existing_semver_tags(cwd=tmp_path)


def test_compose_bundle_and_alembic_validation_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary & Error: missing compose/caddy/seccomp files, path escape, alembic fallback."""
    empty_repo = tmp_path / "empty-repo"
    empty_repo.mkdir()
    with pytest.raises(pub_mod.ReleaseBundleError, match="Missing required compose bundle file"):
        pub_mod.collect_compose_bundle_files(empty_repo)

    no_caddy = _copy_compose_fixture_tree(tmp_path / "no-caddy")
    (no_caddy / "deploy" / "caddy" / "Caddyfile").unlink()
    with pytest.raises(pub_mod.ReleaseBundleError, match="Missing Caddyfile"):
        pub_mod.collect_compose_bundle_files(no_caddy)

    no_seccomp = _copy_compose_fixture_tree(tmp_path / "no-seccomp")
    shutil.rmtree(no_seccomp / "deploy" / "seccomp")
    with pytest.raises(pub_mod.ReleaseBundleError, match="Missing required seccomp"):
        pub_mod.collect_compose_bundle_files(no_seccomp)

    empty_seccomp = _copy_compose_fixture_tree(tmp_path / "empty-seccomp")
    (empty_seccomp / "deploy" / "seccomp" / "sandbox-profile.json").unlink()
    with pytest.raises(pub_mod.ReleaseBundleError, match="No regular files"):
        pub_mod.collect_compose_bundle_files(empty_seccomp)

    root_dir = tmp_path / "root"
    root_dir.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(pub_mod.ReleaseBundleError, match="escaping"):
        pub_mod._assert_safe_repo_path(outside, root_dir.resolve())  # noqa: SLF001

    with pytest.raises(pub_mod.ReleaseBundleError, match="Alembic configuration not found"):
        pub_mod.resolve_alembic_head(empty_repo)

    root_ini_repo = tmp_path / "ini-repo"
    root_ini_repo.mkdir()
    (root_ini_repo / "alembic.ini").write_text("[alembic]\n", encoding="utf-8")
    (root_ini_repo / "database" / "migrations" / "versions").mkdir(parents=True)
    with pytest.raises(pub_mod.ReleaseBundleError, match="Expected exactly 1 Alembic head"):
        pub_mod.resolve_alembic_head(root_ini_repo)

    monkeypatch.setenv("KB_BUILD_TIMESTAMP", "2026-12-15T00:00:00Z")
    assert pub_mod._resolve_git_commit_timestamp(empty_repo) == "2026-12-15T00:00:00Z"  # noqa: SLF001
    monkeypatch.delenv("KB_BUILD_TIMESTAMP")
    assert pub_mod._resolve_git_commit_timestamp(empty_repo) is None  # noqa: SLF001
    assert pub_mod._resolve_git_head_sha(empty_repo) is None  # noqa: SLF001


def test_staged_artifacts_and_token_validation(tmp_path: Path) -> None:
    """Boundary & Error: staged artifact validation and token/slug guards."""
    bad_stage = tmp_path / "bad-stage"
    bad_stage.mkdir()
    with pytest.raises(pub_mod.ReleaseBundleError, match="Missing staged release artifact"):
        pub_mod.load_staged_artifacts("v1.0.0", staging_dir=bad_stage)

    (bad_stage / "thumbs-up-kanban-v1.0.0-sbom.cdx.json").write_text("{}", encoding="utf-8")
    (bad_stage / "thumbs-up-kanban-v1.0.0-openapi.json").write_text("{}", encoding="utf-8")
    (bad_stage / "thumbs-up-kanban-v1.0.0-compose-bundle.tar.gz").write_bytes(b"gz")
    (bad_stage / "SHA256SUMS.txt").write_text("malformed-line\n", encoding="utf-8")
    (bad_stage / "release-notes.md").write_text("# notes\n", encoding="utf-8")
    with pytest.raises(pub_mod.ReleaseBundleError, match=r"Malformed SHA256SUMS\.txt"):
        pub_mod.load_staged_artifacts("v1.0.0", staging_dir=bad_stage)

    staging, _ = _create_staged_fixture(tmp_path)
    artifacts = pub_mod.load_staged_artifacts("v1.0.0", staging_dir=staging)
    sample_cred = "test-draft-credential-55"
    bad_ctrl = "val\n1"

    with pytest.raises(pub_mod.ReleasePublishError, match="required"):
        pub_mod.publish_release(artifacts, prerelease=False, token="")
    with pytest.raises(pub_mod.ReleasePublishError, match="control"):
        pub_mod.publish_release(artifacts, prerelease=False, token=bad_ctrl)
    with pytest.raises(pub_mod.ReleasePublishError, match="Invalid GitHub owner"):
        pub_mod.publish_release(artifacts, prerelease=False, token=sample_cred, owner="../bad")


def test_draft_release_reconciliation_and_missing_upload_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Boundary & Error: draft release PATCH+DELETE, missing SHA256SUMS, and missing upload_url."""
    staging, sums_p = _create_staged_fixture(tmp_path)
    artifacts = pub_mod.load_staged_artifacts("v1.0.0", staging_dir=staging)
    sample_cred = "test-draft-credential-55"

    deleted_ids: list[str] = []

    def _mock_draft_flow(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        method = req.get_method()
        url = req.full_url
        if method == "GET" and url.endswith("/tags/v1.0.0"):
            return _FakeResponse(200, json.dumps({"id": 77, "draft": True}).encode("utf-8"))
        if method == "PATCH" and url.endswith("/releases/77"):
            payload = {
                "id": 77,
                "html_url": "https://github.com/ThumbsUp-HQ/kanban/releases/tag/v1.0.0",
                "upload_url": (
                    "https://uploads.github.com/repos/ThumbsUp-HQ/kanban/releases/77/assets{?name}"
                ),
                "assets": [{"id": 501, "name": "thumbs-up-kanban-v1.0.0-sbom.cdx.json"}],
            }
            return _FakeResponse(200, json.dumps(payload).encode("utf-8"))
        if method == "DELETE" and url.endswith("/releases/assets/501"):
            deleted_ids.append("501")
            return _FakeResponse(204, b"")
        if method == "POST" and urllib.parse.urlsplit(url).hostname == "uploads.github.com":
            return _FakeResponse(201, b"{}")
        unexpected = f"Unexpected call {method} {url}"
        raise AssertionError(unexpected)

    monkeypatch.setattr(urllib.request, "urlopen", _mock_draft_flow)
    monkeypatch.setenv("GITHUB_RELEASE_TOKEN", sample_cred)
    assert pub_mod.main(["--tag", "v1.0.0", "--from-dir", str(staging)]) == 0
    assert deleted_ids == ["501"]
    live_out = json.loads(capsys.readouterr().out)
    assert live_out["release_id"] == 77
    assert len(live_out["uploaded_assets"]) == 4

    def _mock_no_sums(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        if req.get_method() == "GET":
            return _FakeResponse(
                200,
                json.dumps({"id": 88, "draft": False, "assets": []}).encode("utf-8"),
            )
        unexpected = "Should fail before upload"
        raise AssertionError(unexpected)

    monkeypatch.setattr(urllib.request, "urlopen", _mock_no_sums)
    with pytest.raises(pub_mod.ReleasePublishError, match=r"without SHA256SUMS\.txt"):
        pub_mod.publish_release(
            artifacts,
            prerelease=False,
            token=sample_cred,
            allow_idempotent_retry=True,
        )

    # Missing upload_url on existing matching release
    def _mock_missing_upload_url(
        req: urllib.request.Request, timeout: float = 30.0
    ) -> _FakeResponse:
        _ = timeout
        if "tags/" in req.full_url:
            body = json.dumps(
                {"id": 9, "draft": False, "assets": [{"id": 1, "name": "SHA256SUMS.txt"}]}
            ).encode("utf-8")
            return _FakeResponse(200, body)
        return _FakeResponse(200, sums_p.read_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", _mock_missing_upload_url)
    with pytest.raises(pub_mod.ReleasePublishError, match="upload_url"):
        pub_mod.publish_release(
            artifacts,
            prerelease=False,
            token=sample_cred,
            allow_idempotent_retry=True,
        )


def test_git_error_fallbacks_and_temp_dry_run_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Boundary: git OSError fallbacks, empty commit notes, HTTP non-dict, and temp dry-run."""

    def _raise_oserror(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        err_msg = "git unavailable"
        raise OSError(err_msg)

    monkeypatch.setattr(subprocess, "run", _raise_oserror)
    assert pub_mod._resolve_git_commit_timestamp(tmp_path) is None  # noqa: SLF001
    assert pub_mod._resolve_git_head_sha(tmp_path) is None  # noqa: SLF001
    assert pub_mod._collect_commits_since_tag(tmp_path, None) == []  # noqa: SLF001

    def _git_bad_format(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(["git"], 0, stdout="no-null-byte\n", stderr="")

    monkeypatch.setattr(subprocess, "run", _git_bad_format)
    assert pub_mod._collect_commits_since_tag(tmp_path, None) == []  # noqa: SLF001

    def _git_fail(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(["git"], 1, stdout="", stderr="err")

    monkeypatch.setattr(subprocess, "run", _git_fail)
    assert pub_mod._collect_commits_since_tag(tmp_path, None) == []  # noqa: SLF001

    t_rc = tag_mod.parse_semver_tag("v1.0.0-rc.1")
    t_final = tag_mod.parse_semver_tag("v1.0.0")
    assert pub_mod._find_previous_semver_tag(t_final, [t_rc]) == t_rc  # noqa: SLF001
    assert pub_mod._find_previous_semver_tag(t_final, []) is None  # noqa: SLF001

    plan = tag_mod.compute_release_tags("v1.0.0", existing_tags=[])
    notes_empty = pub_mod.render_release_notes(
        pub_mod.ReleaseNotesContext(
            plan=plan,
            commits=[],
            previous_tag=None,
            alembic_head="rev1",
            openapi_bundle_hash="h" * 64,
            checksums={"SHA256SUMS.txt": "c" * 64},
        )
    )
    assert "No new commits recorded in range." in notes_empty

    staging, _ = _create_staged_fixture(tmp_path)
    sbom_p = staging / "thumbs-up-kanban-v1.0.0-sbom.cdx.json"
    req_opts = pub_mod._HttpRequestOptions(  # noqa: SLF001
        url="https://api.github.com/repos/ThumbsUp-HQ/kanban/releases",
        method="GET",
        token="local-test-val",  # noqa: S106
    )

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_a, **_kw: _FakeResponse(200, b""),
    )
    assert pub_mod._request_json(req_opts) == {}  # noqa: SLF001
    assert (
        pub_mod._upload_asset(  # noqa: SLF001
            "https://uploads.github.com/repos/ThumbsUp-HQ/kanban/releases/1/assets{?name}",
            sbom_p,
            token="local-test-val",  # noqa: S106
            timeout=5.0,
        )
        == {}
    )

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_a, **_kw: _FakeResponse(200, b"[]"),
    )
    with pytest.raises(pub_mod.ReleasePublishError, match="Unexpected non-object JSON"):
        pub_mod._request_json(req_opts)  # noqa: SLF001

    class _UnreadableHTTPError(urllib.error.HTTPError):
        def read(self, _amt: int = -1) -> bytes:
            err_msg = "broken pipe"
            raise OSError(err_msg)

    def _raise_unreadable(*_a: object, **_kw: object) -> _FakeResponse:
        err_url = "https://api.github.com/repos/ThumbsUp-HQ/kanban/releases"
        raise _UnreadableHTTPError(
            err_url,
            502,
            "Bad Gateway",
            Message(),
            None,
        )

    monkeypatch.setattr(urllib.request, "urlopen", _raise_unreadable)
    with pytest.raises(pub_mod.ReleasePublishError, match="HTTP 502"):
        pub_mod._request_json(req_opts)  # noqa: SLF001

    monkeypatch.undo()
    monkeypatch.setenv("KB_VERSION", "0.3.0-rc.1")
    assert pub_mod.main(["--tag", "v0.3.0-rc.1", "--dry-run"]) == 0
    assert os.environ.get("KB_VERSION") == "0.3.0-rc.1"
    monkeypatch.delenv("KB_VERSION")
    capsys.readouterr()


def test_release_package_lazy_exports_and_runpy_clean() -> None:
    """Positive: package lazy exports work and __getattr__ raises AttributeError on unknown."""
    import scripts.release as release_pkg  # noqa: PLC0415

    assert release_pkg.ReleaseTagError is tag_mod.ReleaseTagError
    assert release_pkg.ReleasePublishError is pub_mod.ReleasePublishError
    with pytest.raises(AttributeError, match="has no attribute"):
        _ = release_pkg.__getattr__("DOES_NOT_EXIST")


def test_sigstore_bundle_upload_and_idempotent_backfill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive & Security: uploads SHA256SUMS.txt.sigstore.json and backfills idempotently."""
    staging, sums_p = _create_staged_fixture(tmp_path, tag="v0.1.0")
    bundle_p = staging / "SHA256SUMS.txt.sigstore.json"
    bundle_p.write_text(
        json.dumps({"mediaType": "application/vnd.dev.sigstore.bundle+json;version=0.3"}),
        encoding="utf-8",
    )

    artifacts = pub_mod.load_staged_artifacts("v0.1.0", staging_dir=staging)
    assert artifacts.sigstore_bundle_path == bundle_p
    assert len(artifacts.upload_paths) == 5
    assert artifacts.upload_paths[-1] == bundle_p

    auth_val = "test-release-credential-sigstore-01"

    # 1. Fresh release uploads all 5 assets including SHA256SUMS.txt.sigstore.json
    uploaded_names: list[str] = []

    def _mock_fresh(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        method = req.get_method()
        url = req.full_url
        if method == "GET" and url.endswith("/tags/v0.1.0"):
            raise _http_error(url, 404, b'{"message":"Not Found"}')
        if method == "POST" and url.endswith("/releases"):
            return _FakeResponse(
                201,
                json.dumps(
                    {
                        "id": 101,
                        "html_url": "https://github.com/ThumbsUp-HQ/kanban/releases/tag/v0.1.0",
                        "upload_url": (
                            "https://uploads.github.com/repos/ThumbsUp-HQ/kanban/releases/101/assets{?name}"
                        ),
                    }
                ).encode("utf-8"),
            )
        if method == "POST" and urllib.parse.urlsplit(url).hostname == "uploads.github.com":
            uploaded_names.append(
                urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["name"][0]
            )
            return _FakeResponse(201, b'{"id":1}')
        unexpected = f"Unexpected call {method} {url}"
        raise AssertionError(unexpected)

    monkeypatch.setattr(urllib.request, "urlopen", _mock_fresh)
    res_fresh = pub_mod.publish_release(artifacts, prerelease=False, token=auth_val)
    assert "SHA256SUMS.txt.sigstore.json" in res_fresh["uploaded_assets"]
    assert len(uploaded_names) == 5

    # 2. Idempotent backfill when 4 core assets exist & SHA256SUMS.txt matches byte-for-byte
    existing_4 = {
        "id": 101,
        "draft": False,
        "html_url": "https://github.com/ThumbsUp-HQ/kanban/releases/tag/v0.1.0",
        "upload_url": (
            "https://uploads.github.com/repos/ThumbsUp-HQ/kanban/releases/101/assets{?name}"
        ),
        "assets": [
            {"id": 11, "name": "SHA256SUMS.txt"},
            {"id": 12, "name": "thumbs-up-kanban-v0.1.0-sbom.cdx.json"},
            {"id": 13, "name": "thumbs-up-kanban-v0.1.0-openapi.json"},
            {"id": 14, "name": "thumbs-up-kanban-v0.1.0-compose-bundle.tar.gz"},
        ],
    }

    def _mock_backfill(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResponse:
        _ = timeout
        if req.get_method() == "GET" and req.full_url.endswith("/tags/v0.1.0"):
            return _FakeResponse(200, json.dumps(existing_4).encode("utf-8"))
        if req.get_method() == "GET" and req.full_url.endswith("/releases/assets/11"):
            return _FakeResponse(200, sums_p.read_bytes())
        if (
            req.get_method() == "POST"
            and urllib.parse.urlsplit(req.full_url).hostname == "uploads.github.com"
        ):
            return _FakeResponse(201, b'{"id":15}')
        unexpected = f"Unexpected call {req.get_method()} {req.full_url}"
        raise AssertionError(unexpected)

    monkeypatch.setattr(urllib.request, "urlopen", _mock_backfill)
    res_backfill = pub_mod.publish_release(
        artifacts,
        prerelease=False,
        token=auth_val,
        allow_idempotent_retry=True,
    )
    assert res_backfill["uploaded_assets"] == ["SHA256SUMS.txt.sigstore.json"]
    assert len(res_backfill["skipped_existing_assets"]) == 4

    # 3. Malformed / empty / symlinked Sigstore bundle fails closed
    bundle_p.write_text("{bad json", encoding="utf-8")
    with pytest.raises(pub_mod.ReleaseBundleError, match="Invalid Sigstore bundle JSON"):
        pub_mod.load_staged_artifacts("v0.1.0", staging_dir=staging)

    bundle_p.write_text("{}", encoding="utf-8")
    with pytest.raises(pub_mod.ReleaseBundleError, match="non-empty JSON object"):
        pub_mod.load_staged_artifacts("v0.1.0", staging_dir=staging)

    bundle_p.unlink()
    bundle_p.symlink_to(sums_p)
    with pytest.raises(pub_mod.ReleaseBundleError, match="symlink"):
        pub_mod.load_staged_artifacts("v0.1.0", staging_dir=staging)
