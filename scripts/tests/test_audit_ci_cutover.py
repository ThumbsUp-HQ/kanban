# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for scripts/ci/audit_ci_cutover.py (KAN-851)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from http.client import HTTPMessage
from pathlib import Path
from typing import Self

import pytest

from scripts.ci import audit_ci_cutover as mod

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_fake_repo(root: Path) -> None:
    (root / ".forgejo" / "workflows").mkdir(parents=True, exist_ok=True)
    (root / ".forgejo" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    (root / ".forgejo" / "workflows" / "release.yml").write_text(
        "name: release\n", encoding="utf-8"
    )
    (root / "scripts" / "ci").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "release").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "ci" / "upload_dash_log.sh").write_text(
        'DASH_ENDPOINT="https://dash.hackedyour.info"\n'
        'query="provider=forgejo&owner=ThumbsUp-HQ&repo=kanban"\n',
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        "Canonical: https://git.adamoutler.com/ThumbsUp-HQ/kanban\n", encoding="utf-8"
    )
    (root / "deploy" / "dockerhub").mkdir(parents=True, exist_ok=True)
    (root / "deploy" / "dockerhub" / "README.md").write_text(
        "Canonical: adamoutler/thumbs-up-kanban\n", encoding="utf-8"
    )
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "CI.md").write_text(
        (
            "Remediation: --prune-stale-dash-repo "
            + mod.DEFAULT_STALE_DASH_SLUG
            + " --confirm-prune\n"
        ),
        encoding="utf-8",
    )
    (root / "docs" / "ENGINEERING_AND_RELEASE_PROCESS.md").write_text(
        "Prune stale Dash entry: --prune-stale-dash-repo " + mod.DEFAULT_STALE_DASH_SLUG + "\n",
        encoding="utf-8",
    )
    (root / "sonar-project.properties").write_text(
        "sonar.projectKey=ThumbsUp-HQ_kanban\nsonar.host.url=https://sonarcloud.io\n",
        encoding="utf-8",
    )


def test_validate_https_url_allows_only_four_https_hosts() -> None:
    """Allow strictly HTTPS on the 4 cutover hosts and reject smuggling/http/ports."""
    for url in (
        "https://dash.hackedyour.info/api/status",
        "https://hub.docker.com/v2/repositories/adamoutler/thumbs-up-kanban/",
        "https://sonarcloud.io/api/qualitygates/project_status?projectKey=ThumbsUp-HQ_kanban",
        "https://api.github.com/repos/ThumbsUp-HQ/kanban/releases",
    ):
        assert mod.validate_https_url(url) == url

    userinfo = "user" + ":" + "pass"
    bad_urls = (
        "",
        "   ",
        "https://dash.hackedyour.info/api\n",
        "http://dash.hackedyour.info/api/status",
        "https://dash.hackedyour.info@attacker.tld/api/status",
        f"https://{userinfo}@dash.hackedyour.info/api/status",
        "https://dash.hackedyour.info:8443/api/status",
        "https://dash.hackedyour.info.evil.tld/api/status",
        "https://git.adamoutler.com/ThumbsUp-HQ/kanban",
    )
    for bad in bad_urls:
        with pytest.raises(mod.CutoverSecurityError):
            mod.validate_https_url(bad)


def test_redirect_handler_blocks_cross_host_and_http_downgrade() -> None:
    """Block cross-host or http:// redirects and strip Authorization header."""
    handler = mod._StrictHTTPSRedirectHandler()  # noqa: SLF001
    headers = HTTPMessage()

    same_host_req = urllib.request.Request(
        "https://dash.hackedyour.info/api/status",
        headers={"Authorization": "Bearer secret-val"},
    )
    redirected = handler.redirect_request(
        same_host_req,
        io.BytesIO(b""),
        302,
        "Found",
        headers,
        "/api/status?v=2",
    )
    assert redirected is not None
    assert redirected.full_url == "https://dash.hackedyour.info/api/status?v=2"

    cross_req = urllib.request.Request(
        "https://dash.hackedyour.info/api/status",
        headers={"Authorization": "Bearer secret-val"},
    )
    with pytest.raises(mod.CutoverSecurityError, match="Blocked cross-host redirect"):
        handler.redirect_request(
            cross_req,
            io.BytesIO(b""),
            302,
            "Found",
            headers,
            "https://hub.docker.com/v2/",
        )
    assert "Authorization" not in cross_req.headers

    http_req = urllib.request.Request(
        "https://dash.hackedyour.info/api/status",
        headers={"Authorization": "Bearer secret-val"},
    )
    with pytest.raises(mod.CutoverSecurityError, match="non-HTTPS"):
        handler.redirect_request(
            http_req,
            io.BytesIO(b""),
            302,
            "Found",
            headers,
            "http://dash.hackedyour.info/api/status",
        )


def test_default_http_transport_scrubs_http_and_network_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default transport scrubs secrets from HTTPError and URLError messages."""
    secret_tok = "dash_" + "tok_secret_999"
    monkeypatch.setenv("DASH_TOKEN", secret_tok)

    class _OkResp:
        status = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"ok": true}'

    class _OkOpener:
        def open(self, _req: urllib.request.Request, timeout: float = 15.0) -> _OkResp:
            assert timeout == 5.0
            return _OkResp()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: _OkOpener())
    code, body = mod._default_http_transport(  # noqa: SLF001
        "https://dash.hackedyour.info/api/status",
        method="GET",
        headers={},
        body=None,
        timeout=5.0,
    )
    assert code == 200
    assert json.loads(body) == {"ok": True}

    class _HttpErrOpener:
        def open(self, req: urllib.request.Request, timeout: float = 15.0) -> _OkResp:  # noqa: ARG002
            raise urllib.error.HTTPError(
                req.full_url,
                403,
                "Forbidden",
                HTTPMessage(),
                io.BytesIO(f"bad token {secret_tok}".encode()),
            )

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: _HttpErrOpener())
    with pytest.raises(mod.CutoverAuditError) as err_info:
        mod._default_http_transport(  # noqa: SLF001
            "https://dash.hackedyour.info/api/repos",
            method="DELETE",
            headers={"Authorization": f"Bearer {secret_tok}"},
            body=b"{}",
            timeout=5.0,
        )
    assert err_info.value.status_code == 403
    assert secret_tok not in str(err_info.value)
    assert "[REDACTED]" in str(err_info.value)

    class _BrokenBytesIO(io.BytesIO):
        def read(self, size: int | None = -1, /) -> bytes:  # noqa: ARG002
            err_msg = "closed"
            raise OSError(err_msg)

    class _HttpErrUnreadableOpener:
        def open(self, req: urllib.request.Request, timeout: float = 15.0) -> _OkResp:  # noqa: ARG002
            raise urllib.error.HTTPError(
                req.full_url,
                502,
                "Bad Gateway",
                HTTPMessage(),
                _BrokenBytesIO(),
            )

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: _HttpErrUnreadableOpener())
    with pytest.raises(mod.CutoverAuditError) as unreadable_err:
        mod._default_http_transport(  # noqa: SLF001
            "https://dash.hackedyour.info/api/status",
            method="GET",
            headers={},
            body=None,
            timeout=5.0,
        )
    assert unreadable_err.value.status_code == 502

    class _UrlErrOpener:
        def open(self, _req: urllib.request.Request, timeout: float = 15.0) -> _OkResp:  # noqa: ARG002
            reason = f"tunnel failed for {secret_tok}"
            raise urllib.error.URLError(reason)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a: _UrlErrOpener())
    with pytest.raises(mod.CutoverAuditError) as url_err:
        mod._default_http_transport(  # noqa: SLF001
            "https://dash.hackedyour.info/api/status",
            method="GET",
            headers={},
            body=None,
            timeout=5.0,
        )
    assert secret_tok not in str(url_err.value)
    assert "[REDACTED]" in str(url_err.value)


def test_scrub_secrets_redacts_all_seven_secrets_and_pem_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scrub all 7 env secrets, multiline PEM blocks, Bearer headers, and token prefixes."""
    pem_begin = "-----BEGIN "
    pem_end = "-----END "
    pem_label = "ENCRYPTED PRIVATE " + "KEY-----"
    pem_block = f"{pem_begin}{pem_label}\r\nMIIFLTBXBgkqhkiG9w0BBQ0wSjAp\r\n{pem_end}{pem_label}"
    env_vals = {
        "DASH_TOKEN": "dash_val_" + "123456",
        "SONAR_TOKEN": "squ_" + "sonar_secret_value",
        "DOCKERHUB_TOKEN": "dckr_pat_" + "hub_secret_value",
        "DOCKERHUB_README_TOKEN": "dckr_pat_" + "readme_secret_value",
        "COSIGN_PRIVATE_KEY": pem_block,
        "COSIGN_PASSWORD": "cosign_pass_secret_value",
        "GITHUB_RELEASE_TOKEN": "github_pat_" + "rel_secret_value_12345",
        "GITHUB_TOKEN": "ghp_" + "A" * 36,
    }
    for k, v in env_vals.items():
        monkeypatch.setenv(k, v)

    raw_text = (
        f"Authorization: Bearer bearer_raw_tok\n"
        f"dash={env_vals['DASH_TOKEN']}\n"
        f"sonar={env_vals['SONAR_TOKEN']}\n"
        f"hub={env_vals['DOCKERHUB_TOKEN']}\n"
        f"readme={env_vals['DOCKERHUB_README_TOKEN']}\n"
        f"key={pem_block}\n"
        f"escaped={pem_block.replace(chr(13) + chr(10), chr(92) + 'n')}\n"
        f"pass={env_vals['COSIGN_PASSWORD']}\n"
        f"gh_rel={env_vals['GITHUB_RELEASE_TOKEN']}\n"
        f"gh={env_vals['GITHUB_TOKEN']}\n"
        f"extra=prefix_{'ghp_' + 'Z' * 20}\n"
    )
    scrubbed = mod.scrub_secrets(raw_text, extra_secrets=("extra_tok_xyz",))
    for secret in env_vals.values():
        assert secret not in scrubbed
    assert "bearer_raw_tok" not in scrubbed
    assert "MIIFLTBXBgkqhkiG9w0BBQ0wSjAp" not in scrubbed
    assert "[REDACTED]" in scrubbed


def test_cli_rejects_secret_flags_in_argv() -> None:
    """Zero CLI secret flags exist; credentials come strictly from os.environ."""
    parser = mod._build_parser()  # noqa: SLF001
    for flag in ("--dash-token", "--token", "--sonar-token", "--github-token"):
        with pytest.raises(SystemExit):
            parser.parse_args([flag, "val"])


def test_validate_json_out_path_containment_and_blocks(tmp_path: Path) -> None:
    """Allow safe repo-relative paths and reject symlinks, traversal, .git/*, and .env*."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "docs" / "qa").mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")

    safe_out = mod.validate_json_out_path("./docs/qa/KAN-851/report.json", repo)
    assert safe_out == (repo / "docs" / "qa" / "KAN-851" / "report.json").resolve()
    assert safe_out.is_relative_to(repo.resolve(strict=True))

    symlink_dir = repo / "docs" / "linked"
    symlink_dir.symlink_to(tmp_path)
    symlink_leaf = repo / "docs" / "leaf.json"
    symlink_leaf.symlink_to(outside)
    (repo / "dir_target").mkdir()

    bad_paths = (
        "",
        "   ",
        "docs/\nbad.json",
        str(outside),
        "../outside.json",
        ".",
        "docs/linked/out.json",
        "docs/leaf.json",
        ".git/config",
        ".env",
        ".env.production",
        "sub/.env.local",
        "dir_target",
    )
    for bad in bad_paths:
        with pytest.raises(mod.CutoverSecurityError):
            mod.validate_json_out_path(bad, repo)


def test_offline_audit_live_repo_has_zero_leaks() -> None:
    """Offline audit on the live repository completes with 0 leaks and all checks passing."""
    res = mod.run_offline_audit(REPO_ROOT)
    assert res.status == "passed"
    assert res.leak_count == 0
    assert all(res.canonical_checks.values())
    assert "scripts/ci/audit_ci_cutover.py" in res.scanned_files
    assert "docs/CI.md" in res.scanned_files
    assert "docs/ENGINEERING_AND_RELEASE_PROCESS.md" in res.scanned_files


def test_offline_audit_detects_active_leaks_and_exempts_remediation(tmp_path: Path) -> None:
    """Detect retired URLs, Dash queries, and active slugs while exempting remediation docs."""
    repo = tmp_path / "repo"
    _make_fake_repo(repo)
    # Files under docs/tickets and docs/qa must not fail offline audit
    (repo / "docs" / "tickets").mkdir()
    (repo / "docs" / "tickets" / "old.md").write_text(
        "https://git.adamoutler.com/" + mod.DEFAULT_STALE_DASH_SLUG + "\n", encoding="utf-8"
    )
    assert mod.run_offline_audit(repo).status == "passed"

    # Active retired URL inside CI doc or workflow is still flagged
    (repo / ".forgejo" / "workflows" / "ci.yml").write_text(
        "url: https://git.adamoutler.com/" + mod.DEFAULT_STALE_DASH_SLUG + "/actions\n",
        encoding="utf-8",
    )
    res_url = mod.run_offline_audit(repo)
    assert res_url.status == "failed"
    assert res_url.leaks[0].kind == "retired_url"

    # Restore clean workflow, inject Dash query leak in upload_dash_log.sh
    (repo / ".forgejo" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    (repo / "scripts" / "ci" / "upload_dash_log.sh").write_text(
        "query='owner=" + "AI&repo=" + "thumbs-up-kanban'\n", encoding="utf-8"
    )
    res_query = mod.run_offline_audit(repo)
    assert res_query.status == "failed"
    assert any(leak.kind == "retired_dash_query" for leak in res_query.leaks)
    assert not res_query.canonical_checks["upload_dash_log_canonical"]

    # Restore upload_dash_log.sh, inject bare retired slug in README.md and verify CLI exit 1
    _make_fake_repo(repo)
    (repo / "README.md").write_text("Repo: " + mod.DEFAULT_STALE_DASH_SLUG + "\n", encoding="utf-8")
    res_slug = mod.run_offline_audit(repo)
    assert res_slug.status == "failed"
    assert res_slug.leaks[0].kind == "retired_slug"
    assert mod.main(["--repo-root", str(repo)]) == 1

    # Missing upload_dash_log.sh and missing sonar-project.properties branches
    empty_repo = tmp_path / "empty-repo"
    empty_repo.mkdir()
    res_empty = mod.run_offline_audit(empty_repo)
    assert res_empty.status == "failed"
    assert not res_empty.canonical_checks["upload_dash_log_canonical"]
    assert res_empty.canonical_checks["sonar_project_canonical"]

    # Non-remediation line inside docs/CI.md with bare retired slug is still flagged
    _make_fake_repo(repo)
    (repo / "docs" / "CI.md").write_text(
        "Repo slug: " + mod.DEFAULT_STALE_DASH_SLUG + "\n", encoding="utf-8"
    )
    assert mod.run_offline_audit(repo).status == "failed"


def test_probe_dash_and_probe_all_with_fail_on_stale(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probe Dash and all 4 hosts, reporting stale entries and respecting --fail-on-stale."""
    repo = tmp_path / "repo"
    _make_fake_repo(repo)
    monkeypatch.setenv("SONAR_TOKEN", "squ_" + "test_sonar")
    monkeypatch.setenv("GITHUB_RELEASE_TOKEN", "github_pat_" + "test_gh")

    stale_owner = "AI"
    stale_repo = "thumbs-up-kanban"
    dash_entries = [
        {"provider": "forgejo", "owner": "ThumbsUp-HQ", "repo": "kanban", "status": "success"},
        {
            "provider": "jenkins",
            "owner": "",
            "repo": "Updates/thumbs-up-kanban/main",
            "status": "success",
        },
        {
            "provider": "forgejo",
            "owner": stale_owner,
            "repo": stale_repo,
            "status": "error",
            "workflow_id": "any",
        },
    ]

    seen_urls: list[str] = []

    def fake_transport(
        url: str,
        *,
        method: str,
        headers: dict[str, str],  # noqa: ARG001
        body: bytes | None,  # noqa: ARG001
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        assert method == "GET"
        seen_urls.append(url)
        if url.startswith("https://dash.hackedyour.info/"):
            return 200, json.dumps(dash_entries)
        if url.startswith("https://hub.docker.com/"):
            return 200, json.dumps({"full_description": "Verified overview"})
        if url.startswith("https://sonarcloud.io/"):
            return 200, json.dumps({"projectStatus": {"status": "OK"}})
        if url.startswith("https://api.github.com/"):
            return 200, json.dumps([{"tag_name": "v0.1.0"}])
        raise AssertionError(url)

    rc_probe_only = mod.main(
        ["--repo-root", str(repo), "--probe-dash", "--json-out", "docs/qa/out.json"],
        transport=fake_transport,
    )
    assert rc_probe_only == 0
    written = json.loads((repo / "docs" / "qa" / "out.json").read_text(encoding="utf-8"))
    assert written["probes"]["dash"]["stale_count"] == 1
    assert len(written["probes"]["dash"]["canonical_entries"]) == 2

    rc_fail_stale = mod.main(
        ["--repo-root", str(repo), "--probe-all", "--fail-on-stale"],
        transport=fake_transport,
    )
    assert rc_fail_stale == 1
    assert any(u.startswith("https://hub.docker.com/") for u in seen_urls)
    assert any(u.startswith("https://sonarcloud.io/") for u in seen_urls)
    assert any(u.startswith("https://api.github.com/") for u in seen_urls)

    # Bad JSON and unexpected Dash payload shapes fail cleanly
    def bad_json_transport(
        url: str,  # noqa: ARG001
        *,
        method: str,  # noqa: ARG001
        headers: dict[str, str],  # noqa: ARG001
        body: bytes | None,  # noqa: ARG001
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        return 200, "{not-json"

    with pytest.raises(mod.CutoverAuditError, match="invalid JSON"):
        mod.probe_dash(transport=bad_json_transport)

    def non_list_transport(
        url: str,  # noqa: ARG001
        *,
        method: str,  # noqa: ARG001
        headers: dict[str, str],  # noqa: ARG001
        body: bytes | None,  # noqa: ARG001
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        return 200, '"unexpected"'

    with pytest.raises(mod.CutoverAuditError, match="Unexpected JSON payload type"):
        mod.probe_dash(transport=non_list_transport)

    def dict_bad_entries_transport(
        url: str,  # noqa: ARG001
        *,
        method: str,  # noqa: ARG001
        headers: dict[str, str],  # noqa: ARG001
        body: bytes | None,  # noqa: ARG001
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        return 200, json.dumps({"statuses": "not-a-list"})

    with pytest.raises(mod.CutoverAuditError, match="Unexpected entries field type"):
        mod.probe_dash(transport=dict_bad_entries_transport)

    def dict_wrapped_transport(
        url: str,  # noqa: ARG001
        *,
        method: str,  # noqa: ARG001
        headers: dict[str, str],  # noqa: ARG001
        body: bytes | None,  # noqa: ARG001
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        return 200, json.dumps({"statuses": ["ignored-non-dict", dash_entries[0]]})

    monkeypatch.setenv("DASH_TOKEN", "dash_" + "tok_probe")
    wrapped_res = mod.probe_dash(transport=dict_wrapped_transport)
    assert wrapped_res["total_entries"] == 1
    assert wrapped_res["stale_count"] == 0


def test_prune_protects_canonical_slugs_requires_confirm_and_verifies_readback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refuse canonical slugs with ValueError, require --confirm-prune, and verify readback."""
    called = False

    def fail_transport(
        url: str,  # noqa: ARG001
        *,
        method: str,  # noqa: ARG001
        headers: dict[str, str],  # noqa: ARG001
        body: bytes | None,  # noqa: ARG001
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        nonlocal called
        called = True
        msg = "No HTTP call allowed when guard rejects"
        raise AssertionError(msg)

    for protected in (
        "ThumbsUp-HQ/kanban",
        "thumbsup-hq/kanban.git",
        "THUMBSUP-HQ/KANBAN.GIT/",
        "Updates/thumbs-up-kanban/main",
        "updates/thumbs-up-kanban/main.git",
        "Updates/thumbs-up-kanban",
    ):
        with pytest.raises(ValueError, match="protected canonical slug"):
            mod.prune_stale_dash_repo(protected, confirm_prune=True, transport=fail_transport)
    assert not called

    for bad_slug in ("", "   ", "AI/bad?x=1", "AI/../bad", "single-segment", "AI/bad\n"):
        with pytest.raises(mod.CutoverSecurityError):
            mod.normalize_and_validate_prune_slug(bad_slug)

    # Missing --confirm-prune refuses execution with zero HTTP requests
    with pytest.raises(ValueError, match="--confirm-prune"):
        mod.prune_stale_dash_repo(
            mod.DEFAULT_STALE_DASH_SLUG,
            confirm_prune=False,
            transport=fail_transport,
        )
    assert not called

    repo = tmp_path / "repo"
    _make_fake_repo(repo)
    assert (
        mod.main(
            ["--repo-root", str(repo), "--prune-stale-dash-repo", mod.DEFAULT_STALE_DASH_SLUG],
            transport=fail_transport,
        )
        == 1
    )
    assert not called

    # Missing DASH_TOKEN refuses execution
    monkeypatch.delenv("DASH_TOKEN", raising=False)
    with pytest.raises(mod.CutoverAuditError, match="DASH_TOKEN"):
        mod.prune_stale_dash_repo(
            mod.DEFAULT_STALE_DASH_SLUG,
            confirm_prune=True,
            transport=fail_transport,
        )
    assert not called

    # Valid confirmed prune performs DELETE + GET /api/status readback
    dash_tok = "dash_" + "prune_tok_123"
    monkeypatch.setenv("DASH_TOKEN", dash_tok)
    requests_seen: list[tuple[str, str, str | None]] = []
    entries_state = [
        {"provider": "forgejo", "owner": "ThumbsUp-HQ", "repo": "kanban", "status": "success"},
        {"provider": "forgejo", "owner": "AI", "repo": "thumbs-up-kanban", "status": "error"},
    ]

    def prune_transport(
        url: str,
        *,
        method: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        requests_seen.append((method, url, headers.get("Authorization")))
        if method == "DELETE":
            assert url.startswith("https://dash.hackedyour.info/api/repos?")
            assert body is not None
            entries_state[:] = [e for e in entries_state if e["owner"] != "AI"]
            return 200, '{"deleted": true}'
        if method == "GET":
            assert url == "https://dash.hackedyour.info/api/status"
            return 200, json.dumps(entries_state)
        raise AssertionError(method)

    rc = mod.main(
        [
            "--repo-root",
            str(repo),
            "--prune-stale-dash-repo",
            mod.DEFAULT_STALE_DASH_SLUG,
            "--confirm-prune",
        ],
        transport=prune_transport,
    )
    assert rc == 0
    assert requests_seen[0][0] == "DELETE"
    assert requests_seen[0][2] == f"Bearer {dash_tok}"
    assert requests_seen[1][0] == "GET"

    # If post-delete readback still contains stale entry, fail closed
    def sticky_transport(
        url: str,  # noqa: ARG001
        *,
        method: str,
        headers: dict[str, str],  # noqa: ARG001
        body: bytes | None,  # noqa: ARG001
        timeout: float,  # noqa: ARG001
    ) -> tuple[int, str]:
        if method == "DELETE":
            return 200, "{}"
        return 200, json.dumps(
            [{"provider": "forgejo", "owner": "AI", "repo": "thumbs-up-kanban", "status": "error"}]
        )

    with pytest.raises(mod.CutoverAuditError, match="Post-delete Dash readback still shows"):
        mod.prune_stale_dash_repo(
            mod.DEFAULT_STALE_DASH_SLUG,
            confirm_prune=True,
            transport=sticky_transport,
        )

    with pytest.raises(mod.CutoverSecurityError, match="Invalid Dash provider"):
        mod.prune_stale_dash_repo(
            mod.DEFAULT_STALE_DASH_SLUG,
            confirm_prune=True,
            provider="bad!provider",
            transport=fail_transport,
        )
