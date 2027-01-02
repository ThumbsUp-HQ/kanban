"""Behavior tests for scripts/ci/upload_dash_log.sh against a local fake Dash server."""

from __future__ import annotations

import base64
import fcntl
import json
import re
import shutil
import stat
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "ci" / "upload_dash_log.sh"
TOKEN = "unit-test-token-value"


class _State:
    posts: list[dict[str, Any]]
    get_log: str
    get_status: int
    get_raw_body: bytes | None
    url: str


@pytest.fixture
def dash(socket_enabled: None) -> Iterator[_State]:  # noqa: ARG001
    """Run a loopback fake Dash that records POSTs and serves one existing log."""
    state = _State()
    state.posts = []
    state.get_log = "previous-job-log"
    state.get_status = 200
    state.get_raw_body = None

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if state.get_raw_body is not None:
                payload = state.get_raw_body
            else:
                payload = json.dumps({"log": state.get_log}).encode()
            self.send_response(state.get_status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            state.posts.append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "body": self.rfile.read(length).decode(),
                }
            )
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


def _run(
    tmp_path: Path,
    *args: str,
    token: str | None = TOKEN,
    url: str = "http://127.0.0.1:1",
    log_dir: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "DASH_URL": url,
        "GITHUB_SHA": "abc123",
        "CI_LOG_DIR": log_dir or str(tmp_path / "logs"),
    }
    if token is not None:
        env["DASH_TOKEN"] = token
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [str(SCRIPT), *args], capture_output=True, text=True, check=False, env=env, cwd=tmp_path
    )


def _write_log(tmp_path: Path, name: str, text: str, code: str) -> None:
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    (logs / f"{name}.log").write_text(text)
    (logs / f"{name}.exit").write_text(code)


def test_uploads_job_log_with_auth_sha_and_existing_log(tmp_path: Path, dash: _State) -> None:
    """Positive: POST carries bearer auth, sha, prior log, job header and exit code."""
    _write_log(tmp_path, "unit-tests", "all green\n", "0\n")
    result = _run(tmp_path, "python-tests", url=dash.url)
    assert result.returncode == 0
    assert len(dash.posts) == 1
    post = dash.posts[0]
    assert post["auth"] == f"Bearer {TOKEN}"
    assert "sha=abc123" in post["path"]
    assert "provider=forgejo" in post["path"]
    assert "previous-job-log" in post["body"]
    assert "##### job: python-tests #####" in post["body"]
    assert "unit-tests.log (exit 0)" in post["body"]
    assert "all green" in post["body"]


def test_token_never_printed(tmp_path: Path, dash: _State) -> None:
    """Security: the bearer token never reaches stdout or stderr."""
    _write_log(tmp_path, "x", "log\n", "0\n")
    result = _run(tmp_path, "lint-type", url=dash.url)
    assert TOKEN not in result.stdout
    assert TOKEN not in result.stderr


def test_missing_token_skips_without_failing(tmp_path: Path, dash: _State) -> None:
    """Negative: no token means no network call and exit 0."""
    _write_log(tmp_path, "x", "log\n", "0\n")
    result = _run(tmp_path, "lint-type", token=None, url=dash.url)
    assert result.returncode == 0
    assert (
        result.stdout.strip() == "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
    )
    assert dash.posts == []


def test_no_logs_skips_without_failing(tmp_path: Path, dash: _State) -> None:
    """Boundary: an empty log dir uploads nothing and exits 0."""
    result = _run(tmp_path, "lint-type", url=dash.url)
    assert result.returncode == 0
    assert "no" in result.stdout
    assert dash.posts == []


def test_unreachable_dash_never_fails_job(tmp_path: Path) -> None:
    """Negative: a Dash outage must not turn the job red."""
    _write_log(tmp_path, "x", "log\n", "1\n")
    result = _run(tmp_path, "lint-type")
    assert result.returncode == 0


def test_invalid_job_name_rejected(tmp_path: Path, dash: _State) -> None:
    """Security: job names outside ^[a-z0-9-]+$ exit 64 and upload nothing."""
    _write_log(tmp_path, "x", "log\n", "0\n")
    for bad in ("../x", "Bad", "a b", ""):
        assert _run(tmp_path, bad, url=dash.url).returncode == 64
    assert dash.posts == []


def test_dash_endpoint_and_workflow_id_validation(tmp_path: Path, dash: _State) -> None:
    """Security: reject untrusted DASH_ENDPOINT or invalid CI_WORKFLOW_ID; allow valid workflow."""
    _write_log(tmp_path, "x", "log\n", "0\n")
    for bad_url in (
        "https://evil.example",
        "http://dash.hackedyour.info",
        "https://dash.hackedyour.info@evil.example",
        "https://dash.hackedyour.info/extra",
    ):
        res = _run(tmp_path, "lint-type", url=bad_url)
        assert res.returncode == 64
    assert dash.posts == []

    for bad_wf in ("ci.yml&evil=1", "../release.yml", "bad space"):
        res = _run(tmp_path, "lint-type", url=dash.url, extra_env={"CI_WORKFLOW_ID": bad_wf})
        assert res.returncode == 64
    assert dash.posts == []

    ok = _run(tmp_path, "lint-type", url=dash.url, extra_env={"CI_WORKFLOW_ID": "release.yml"})
    assert ok.returncode == 0
    assert len(dash.posts) == 1
    assert "workflow_id=release.yml" in dash.posts[0]["path"]


def test_release_workflow_sets_ci_workflow_id() -> None:
    """Contract: release.yml pins CI_WORKFLOW_ID=release.yml so logs do not mix into ci.yml."""
    release_workflow = REPO_ROOT / ".forgejo" / "workflows" / "release.yml"
    parsed = cast("dict[str, Any]", yaml.safe_load(release_workflow.read_text(encoding="utf-8")))
    assert parsed["env"]["CI_WORKFLOW_ID"] == "release.yml"


def test_scrubs_all_seven_secrets_and_multiline_pem_before_upload(
    tmp_path: Path, dash: _State
) -> None:
    """Security: redact all 7 Forgejo secrets and multiline PEM blocks from uploaded logs."""
    pem_begin = "-----BEGIN "
    pem_end = "-----END "
    pem_label = "ENCRYPTED PRIVATE " + "KEY-----"
    pem = f"{pem_begin}{pem_label}\nMIIFLTBXBgkqhkiG9w0BBQ0wSjAp\n{pem_end}{pem_label}"
    secrets = {
        "DASH_TOKEN": "dash_" + "secret_value_1",
        "SONAR_TOKEN": "squ_" + "secret_value_2",
        "DOCKERHUB_TOKEN": "dckr_pat_" + "secret_value_3",
        "DOCKERHUB_README_TOKEN": "dckr_pat_" + "secret_value_4",
        "COSIGN_PRIVATE_KEY": pem,
        "COSIGN_PASSWORD": "cosign_pw_secret_value_5",
        "GITHUB_RELEASE_TOKEN": "github_pat_" + "secret_value_6",
    }
    log_payload = "\n".join(
        [
            f"dash={secrets['DASH_TOKEN']}",
            f"sonar={secrets['SONAR_TOKEN']}",
            f"hub={secrets['DOCKERHUB_TOKEN']}",
            f"readme={secrets['DOCKERHUB_README_TOKEN']}",
            f"key={pem}",
            f"pass={secrets['COSIGN_PASSWORD']}",
            f"gh={secrets['GITHUB_RELEASE_TOKEN']}",
            "extra=" + "ghp_" + "Z" * 36,
        ]
    )
    _write_log(tmp_path, "release", log_payload + "\n", "0\n")
    res = _run(
        tmp_path,
        "publish-github-release",
        token=secrets["DASH_TOKEN"],
        url=dash.url,
        extra_env=secrets,
    )
    assert res.returncode == 0
    assert len(dash.posts) == 1
    uploaded = dash.posts[0]["body"]
    for val in secrets.values():
        assert val not in uploaded
    assert "MIIFLTBXBgkqhkiG9w0BBQ0wSjAp" not in uploaded
    assert ("ghp_" + "Z" * 36) not in uploaded
    assert "[REDACTED]" in uploaded


def test_scrubs_kb_prefixes_encodings_db_password_and_keeps_dockerhub_username(
    tmp_path: Path, dash: _State
) -> None:
    """Security: redact kb_* prefixes, URL/base64 secrets, DB password; keep repo slug intact."""
    db_pw = "db+pw/with=special chars!"
    db_pw_q_up = urllib.parse.quote(db_pw, safe="")
    db_pw_q_lo = re.sub(r"%[0-9A-Fa-f]{2}", lambda m: m.group(0).lower(), db_pw_q_up)
    db_pw_qp = urllib.parse.quote_plus(db_pw)
    db_pw_b64 = base64.b64encode(db_pw.encode("utf-8")).decode("ascii")
    db_pw_b64_nopad = db_pw_b64.rstrip("=")
    db_pw_b64_url = base64.urlsafe_b64encode(db_pw.encode("utf-8")).decode("ascii")
    db_pw_b64_q = urllib.parse.quote(db_pw_b64, safe="")

    kb_tokens = [
        f"kb_{prefix}_" + "x" * 24
        for prefix in ("pat", "eat", "agt", "runner", "adm", "doc", "setup", "del", "rnr_enroll")
    ]
    basic_hdr = "Authorization: Basic " + base64.b64encode(b"user:pass_val").decode("ascii")
    log_lines = [
        "image=myorg/thumbs-up-kanban@sha256:abc123",
        f"raw={db_pw}",
        f"qup={db_pw_q_up}",
        f"qlo={db_pw_q_lo}",
        f"qp={db_pw_qp}",
        f"b64={db_pw_b64}",
        f"b64np={db_pw_b64_nopad}",
        f"b64url={db_pw_b64_url}",
        f"b64q={db_pw_b64_q}",
        basic_hdr,
        "hdr=bearer%20" + "tokval123456",
        *kb_tokens,
    ]
    _write_log(tmp_path, "scrub", "\n".join(log_lines) + "\n", "0\n")
    res = _run(
        tmp_path,
        "lint-type",
        url=dash.url,
        extra_env={
            "KANBAN_DB_PASSWORD": db_pw,
            "DOCKERHUB_USERNAME": "myorg",
            "DOCKERHUB_TOKEN": "dckr_pat_" + "z" * 20,
        },
    )
    assert res.returncode == 0
    assert len(dash.posts) == 1
    uploaded = dash.posts[0]["body"]
    assert "myorg/thumbs-up-kanban@sha256:abc123" in uploaded
    for forbidden in (
        db_pw,
        db_pw_q_up,
        db_pw_q_lo,
        db_pw_qp,
        db_pw_b64,
        db_pw_b64_nopad,
        db_pw_b64_url,
        db_pw_b64_q,
        base64.b64encode(b"user:pass_val").decode("ascii"),
        "tokval123456",
        *kb_tokens,
    ):
        assert forbidden not in uploaded


def test_rejects_traversal_and_symlinked_log_dir(tmp_path: Path, dash: _State) -> None:
    """Security: reject traversal, root, symlink dir, and symlinked parent segments."""
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    (real_dir / "a.log").write_text("hi\n", encoding="utf-8")
    sym_dir = tmp_path / "symdir"
    sym_dir.symlink_to(real_dir)

    for bad_dir in (
        "../escape",
        f"{tmp_path}/a/../real",
        "/",
        str(sym_dir),
        str(sym_dir / "nested"),
    ):
        assert _run(tmp_path, "lint-type", url=dash.url, log_dir=bad_dir).returncode == 64
    assert dash.posts == []


def test_skips_symlink_log_and_validates_exit_file(tmp_path: Path, dash: _State) -> None:
    """Security: skip symlinked .log, ignore symlinked .exit, and validate .exit format."""
    logs = tmp_path / "logs"
    logs.mkdir()
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("DO_NOT_LEAK_CONTENT\n", encoding="utf-8")

    (logs / "sym.log").symlink_to(secret_file)
    res_only_sym = _run(tmp_path, "lint-type", url=dash.url)
    assert res_only_sym.returncode == 0
    assert dash.posts == []

    (logs / "ok.log").write_text("safe output\n", encoding="utf-8")
    (logs / "ok.exit").symlink_to(secret_file)
    res_sym_exit = _run(tmp_path, "lint-type", url=dash.url)
    assert res_sym_exit.returncode == 0
    assert len(dash.posts) == 1
    body_sym = dash.posts[-1]["body"]
    assert "DO_NOT_LEAK_CONTENT" not in body_sym
    assert "ok.log (exit ?)" in body_sym

    (logs / "ok.exit").unlink()
    for bad_exit in ("0; injected-secret\n", "9999\n", "abc\n", "-1\n"):
        (logs / "ok.exit").write_text(bad_exit, encoding="utf-8")
        assert _run(tmp_path, "lint-type", url=dash.url).returncode == 0
        body_bad = dash.posts[-1]["body"]
        assert "injected-secret" not in body_bad
        assert "ok.log (exit ?)" in body_bad

    (logs / "ok.exit").write_text("127\n", encoding="utf-8")
    assert _run(tmp_path, "lint-type", url=dash.url).returncode == 0
    assert "ok.log (exit 127)" in dash.posts[-1]["body"]


def test_http_404_starts_fresh_while_errors_abort_without_overwrite(
    tmp_path: Path, dash: _State
) -> None:
    """Security: only verified HTTP 404 treats prior log as empty; errors abort fail-closed."""
    _write_log(tmp_path, "step", "new-line\n", "0\n")

    dash.get_status = 404
    dash.get_raw_body = b"not found"
    res_404 = _run(tmp_path, "lint-type", url=dash.url)
    assert res_404.returncode == 0
    assert len(dash.posts) == 1
    assert "new-line" in dash.posts[0]["body"]

    dash.posts.clear()
    for status in (401, 403, 429, 500, 502, 503):
        dash.get_status = status
        dash.get_raw_body = b'{"log":"ignored"}'
        res = _run(tmp_path, "lint-type", url=dash.url)
        assert res.returncode == 0
    assert dash.posts == []

    for bad_body in (
        b"not-json",
        b'["list"]',
        b'{"log": null}',
        b'{"log": 123}',
        b'{"missing_key": "x"}',
        b'{"log": "' + (b"a" * (16 * 1024 * 1024 + 32)) + b'"}',
    ):
        dash.get_status = 200
        dash.get_raw_body = bad_body
        res = _run(tmp_path, "lint-type", url=dash.url)
        assert res.returncode == 0
    assert dash.posts == []


def test_prior_log_with_forgejo_notice_substring_is_preserved(tmp_path: Path, dash: _State) -> None:
    """Correctness: substring match inside prior logs must never wipe earlier job output."""
    _write_log(tmp_path, "step", "job-two-line\n", "0\n")
    dash.get_log = (
        "##### job: job-one #####\n"
        "note: Forgejo/Gitea logs are not natively available in test fixture\n"
        "job-one-line\n"
    )
    res = _run(tmp_path, "lint-type", url=dash.url)
    assert res.returncode == 0
    assert len(dash.posts) == 1
    uploaded = dash.posts[0]["body"]
    assert "##### job: job-one #####" in uploaded
    assert "job-one-line" in uploaded
    assert "job-two-line" in uploaded


def test_lock_dir_safety_timeout_and_temp_cleanup(tmp_path: Path, dash: _State) -> None:
    """Security: validate TMPDIR fallback dir, abort on lock timeout, clean temp files."""
    _write_log(tmp_path, "step", "ok\n", "0\n")
    iso_tmp = tmp_path / "tmp"
    iso_tmp.mkdir()
    base_env = {"TMPDIR": str(iso_tmp), "CI_IGNORE_DEFAULT_LOCKS": "1"}

    # Fresh fallback lock dir is created 0700 and cleaned of temp files after upload.
    res_ok = _run(tmp_path, "lint-type", url=dash.url, extra_env=base_env)
    assert res_ok.returncode == 0
    assert len(dash.posts) == 1
    fallback = iso_tmp / "kanban-ci-locks"
    assert fallback.is_dir()
    assert stat.S_IMODE(fallback.stat().st_mode) == 0o700
    leftovers = [p.name for p in iso_tmp.iterdir() if p.name != "kanban-ci-locks"]
    assert leftovers == []

    # Group/world-writable fallback lock dir aborts without POST.
    dash.posts.clear()
    for bad_mode in (0o775, 0o777):
        fallback.chmod(bad_mode)
        res_mode = _run(tmp_path, "lint-type", url=dash.url, extra_env=base_env)
        assert res_mode.returncode == 0
    assert dash.posts == []

    # Symlinked fallback lock dir aborts without POST.
    shutil.rmtree(fallback)
    real_lock = tmp_path / "real-lock"
    real_lock.mkdir(mode=0o700)
    fallback.symlink_to(real_lock)
    res_sym_dir = _run(tmp_path, "lint-type", url=dash.url, extra_env=base_env)
    assert res_sym_dir.returncode == 0
    assert dash.posts == []

    # Symlinked lock file aborts without POST.
    fallback.unlink()
    fallback.mkdir(mode=0o700)
    lock_file = fallback / "dash-upload-abc123.lock"
    victim = tmp_path / "victim.lock"
    victim.write_text("v", encoding="utf-8")
    lock_file.symlink_to(victim)
    res_sym_file = _run(tmp_path, "lint-type", url=dash.url, extra_env=base_env)
    assert res_sym_file.returncode == 0
    assert dash.posts == []

    # Lock timeout aborts without overwriting prior log.
    lock_file.unlink()
    lock_file.touch()
    with lock_file.open("r+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        res_timeout = _run(
            tmp_path,
            "lint-type",
            url=dash.url,
            extra_env={**base_env, "CI_LOCK_TIMEOUT": "1"},
        )
    assert res_timeout.returncode == 0
    assert dash.posts == []


def test_docker_lock_hardening_and_failure_abort(tmp_path: Path, dash: _State) -> None:
    """Security: docker flock runs hardened and aborts upload cleanly on lock unavailability."""
    script_text = SCRIPT.read_text(encoding="utf-8")
    assert "--security-opt=no-new-privileges:true" in script_text
    assert "--cap-drop=ALL" in script_text
    assert "trap '_cleanup_dash_temp' EXIT" in script_text
    assert "trap '_cleanup_dash_temp; exit 130' INT" in script_text
    assert "trap '_cleanup_dash_temp; exit 143' TERM" in script_text

    _write_log(tmp_path, "step", "ok\n", "0\n")
    iso_tmp = tmp_path / "tmp"
    iso_tmp.mkdir()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_stub = fake_bin / "docker"
    docker_stub.write_text(
        '#!/usr/bin/env bash\nif [[ "${1:-}" == "info" ]]; then exit 0; fi\nexit 1\n',
        encoding="utf-8",
    )
    docker_stub.chmod(0o700)

    res = _run(
        tmp_path,
        "lint-type",
        url=dash.url,
        extra_env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "TMPDIR": str(iso_tmp),
            "CI_USE_DOCKER_LOCK": "1",
        },
    )
    assert res.returncode == 0
    assert dash.posts == []
    assert list(iso_tmp.iterdir()) == []
