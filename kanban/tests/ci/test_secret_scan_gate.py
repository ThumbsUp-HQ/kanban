"""Verification suite for scripts/ci/secret_scan_gate.py and .secret-scan-baseline.json.

Verifies:
1. Un-allowlisted credentials (all legacy rules plus kb_adm_, kb_doc_, kb_setup_, kb_del_,
   kb_rnr_enroll_, dckr_pat_, squ_, and URI-embedded credentials) fail closed in `--staged`,
   `--full-history`, and `--pre-receive` modes without printing raw secret values.
2. Full-block PEM hashing prevents global header-only bypasses; unclosed PEM blocks hash
   their bounded body; staged diffs scan multi-line added blocks.
3. Baseline validation enforces schema_version==1, strict 64-hex sha256, path/commit/expiry/
   reviewer metadata, symlink rejection (O_NOFOLLOW + lstat parent-walk), and per-(commit,
   path, oid) scoping (so copying a fixture blob to deploy/prod.pem fails closed).
4. Blind spots are closed: NUL bytes and SKIP_EXTENSIONS do not bypass scanning; blobs > 2 MB
   stream with overlap; oversized blobs fail closed; SHA-1/SHA-256 ZERO_OID and malformed
   pre-receive lines fail closed; cat-file errors and truncated streams fail closed.
5. `--write-baseline` refuses to silently overwrite reviewed baseline entries.
6. Repository `.secret-scan-baseline.json` contains only valid scoped v1 SHA-256 entries
   and zero global PEM-header wildcards.
"""

# ruff: noqa: SLF001
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from scripts.ci import secret_scan_gate as ssg

REPO_ROOT = Path(__file__).resolve().parents[3]
GATE_SCRIPT = REPO_ROOT / "scripts" / "ci" / "secret_scan_gate.py"
BASELINE_FILE = REPO_ROOT / ".secret-scan-baseline.json"
PRE_RECEIVE_HOOK = REPO_ROOT / "scripts" / "ci" / "forgejo_pre_receive_secret_gate.sh"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HEX_OID_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
TODAY_UTC = datetime.now(tz=UTC).date()
FUTURE_DATE = (TODAY_UTC + timedelta(days=365)).isoformat()
PAST_DATE = (TODAY_UTC - timedelta(days=1)).isoformat()

# Construct synthetic test payloads at runtime so this test file never triggers static scanners.
SYNTHETIC_SECRETS: tuple[tuple[str, str], ...] = (
    ("GOOGLE_API_KEY", "AIza" + "SyZ9876543210zyxwvutsrqponmlkjihgfe"),
    ("OPENAI_API_KEY", "sk-" + "proj-UnitTestGateCheck998877665544332211"),
    ("ANTHROPIC_API_KEY", "sk-ant-" + "api03-UnitTestGateCheck99887766554433"),
    ("STRIPE_SECRET_KEY", "sk_live_" + "UnitTestGateCheck9988776655443322"),
    ("GITHUB_TOKEN", "ghp_" + "UnitTestGateCheck99887766554433221100"),
    ("GITLAB_TOKEN", "glpat-" + "UnitTestGateCheck99887766"),
    ("AWS_ACCESS_KEY", "AKIA" + "UNITTESTGATE9988"),
    ("SLACK_TOKEN", "xoxb-" + "998877665544-UnitTestGateCheck"),
    ("PRIVATE_KEY_BLOCK", "-----BEGIN " + "RSA PRIVATE KEY-----"),
    ("KANBAN_INTERNAL_KEY", "kb_pat_" + "UnitTestGateCheck998877665544"),
    ("KANBAN_INTERNAL_KEY", "kb_adm_" + "UnitTestGateCheck998877665544"),
    ("KANBAN_INTERNAL_KEY", "kb_doc_" + "UnitTestGateCheck998877665544"),
    ("KANBAN_INTERNAL_KEY", "kb_setup_" + "UnitTestGateCheck998877665544"),
    ("KANBAN_INTERNAL_KEY", "kb_del_" + "UnitTestGateCheck998877665544"),
    ("KANBAN_INTERNAL_KEY", "kb_rnr_enroll_" + "UnitTestGateCheck998877665544"),
    ("DOCKER_PAT", "dckr_" + "pat_" + "a1b2c3d4e5f6g7h8i9j0k1l2"),
    ("SONAR_TOKEN", "squ_" + "a1b2c3d4e5f6g7h8i9j0k1l2"),
    ("URI_CREDENTIALS", "https://svcacct:" + "S3cr3tVal99" + "@prod.example.invalid/api"),
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def _init_temp_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "ci-test@example.com")
    _git(repo, "config", "user.name", "CI Test")
    (repo / "README.md").write_text("# clean repo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


def _run_gate(
    repo: Path,
    *args: str,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-B", str(GATE_SCRIPT), "--repo", str(repo), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


def _pem_block(kind: str, body: str) -> str:
    return f"-----BEGIN {kind}PRIVATE KEY-----\n{body}\n-----END {kind}PRIVATE KEY-----"


def _make_baseline_entry(
    rule_id: str,
    sha256: str,
    preview: str,
    scope: tuple[list[str], list[str]],
    **meta: str,
) -> dict[str, Any]:
    paths, commits = scope
    return {
        "rule_id": rule_id,
        "sha256": sha256,
        "preview": preview,
        "reason": meta.get("reason", "verified synthetic fixture"),
        "paths": paths,
        "commits": commits,
        "expires_at": meta.get("expires_at", FUTURE_DATE),
        "reviewer": meta.get("reviewer", "@sec-reviewer"),
    }


def _write_baseline_json(
    path: Path,
    entries: list[dict[str, Any]],
    version: object = 1,
) -> Path:
    path.write_text(
        json.dumps({"schema_version": version, "fingerprints": entries}, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def test_clean_repo_passes_staged_and_full_history(tmp_path: Path) -> None:
    """Clean repository passes both `--staged` and `--full-history`."""
    repo = _init_temp_repo(tmp_path)
    (repo / "app.py").write_text("VALUE = 'hello world'\n", encoding="utf-8")
    _git(repo, "add", "app.py")

    staged = _run_gate(repo, "--staged")
    assert staged.returncode == 0, staged.stderr

    _git(repo, "commit", "-m", "clean change")
    full = _run_gate(repo, "--full-history")
    assert full.returncode == 0, full.stderr


@pytest.mark.parametrize(("rule_id", "secret_value"), SYNTHETIC_SECRETS)
def test_staged_gate_blocks_all_secret_formats(
    tmp_path: Path,
    rule_id: str,
    secret_value: str,
) -> None:
    """Every secret format is rejected on `--staged` without printing raw value."""
    repo = _init_temp_repo(tmp_path)
    (repo / "leak.txt").write_text(f"TOKEN={secret_value}\n", encoding="utf-8")
    _git(repo, "add", "leak.txt")

    res = _run_gate(repo, "--staged")
    assert res.returncode == 1
    assert rule_id in res.stderr
    assert secret_value not in res.stderr


def test_uri_credentials_excludes_placeholders_and_catches_at_in_password() -> None:
    """URI rule ignores template/placeholder passwords and catches `@` inside real passwords."""
    safe_samples = [
        b"https://user:<password>@host.example/db",
        b"https://user:${DB_PASS}@host.example/db",
        b"https://user:{pass}@host.example/db",
        b"https://user:[secret]@host.example/db",
        b"https://user:%s@host.example/db",
        b"https://user:***@host.example/db",
        b"https://user:xxx@host.example/db",
        b"https://user:password@host.example/db",
        b"https://user:changeme@host.example/db",
        b"https://example.com/no-creds",
        b"https://onlyuser@host.example/db",
        b"https://:onlypass@host.example/db",
        b"https://user:@host.example/db",
        b"https://user:pass@",
    ]
    for sample in safe_samples:
        assert ssg.scan_bytes(sample, "test", ssg.BaselineAllowlist.empty()) == [], sample

    assert ssg._is_placeholder_uri_credentials(b"not-a-uri") is True

    real_uri = ("postgresql://app:" + "Pa@ssw0rd99!" + "@db.example.invalid/prod").encode()
    findings = ssg.scan_bytes(real_uri, "cfg.py", ssg.BaselineAllowlist.empty())
    assert len(findings) == 1
    assert findings[0].rule_id == "URI_CREDENTIALS"
    assert findings[0].masked_preview.startswith("postgresql://...<len=")
    assert "Pa@ssw0rd99!" not in findings[0].masked_preview


def test_full_history_blocks_secret_even_after_deletion(tmp_path: Path) -> None:
    """Deleting a leaked key in a later commit still fails `--full-history` until purged."""
    repo = _init_temp_repo(tmp_path)
    leaked = "AIza" + "SyDeletedLater9876543210abcdefghijk"
    (repo / "config.env").write_text(f"GOOGLE_KEY={leaked}\n", encoding="utf-8")
    _git(repo, "add", "config.env")
    _git(repo, "commit", "-m", "accidental leak")

    (repo / "config.env").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "remove config.env")

    res = _run_gate(repo, "--full-history")
    assert res.returncode == 1
    assert "GOOGLE_API_KEY" in res.stderr
    assert leaked not in res.stderr


def test_pem_full_block_hashing_and_scoped_copy_detection(tmp_path: Path) -> None:
    """Full-block PEM hashing blocks new bodies, copied paths, and expired allowances."""
    repo = _init_temp_repo(tmp_path)
    fixture_pem = _pem_block("RSA ", "SYNTHETIC_FIXTURE_BODY_ALPHA_001")
    fixture_path = repo / "tests" / "fixtures" / "foo.pem"
    fixture_path.parent.mkdir(parents=True)
    fixture_path.write_text(fixture_pem + "\n", encoding="utf-8")
    _git(repo, "add", "tests/fixtures/foo.pem")
    _git(repo, "commit", "-m", "add fixture pem")
    c1 = _git(repo, "rev-parse", "HEAD")

    fp_fixture = ssg.fingerprint_secret("PRIVATE_KEY_BLOCK", fixture_pem.encode("utf-8"))
    fp_header_only = ssg.fingerprint_secret(
        "PRIVATE_KEY_BLOCK",
        ("-----BEGIN " + "RSA PRIVATE KEY-----").encode("utf-8"),
    )
    assert fp_fixture != fp_header_only

    # Unclosed PEM blocks also hash their bounded body rather than header alone.
    unclosed_a = ("-----BEGIN " + "EC PRIVATE KEY-----\nBODY_ONE").encode("utf-8")
    unclosed_b = ("-----BEGIN " + "EC PRIVATE KEY-----\nBODY_TWO").encode("utf-8")
    assert ssg.scan_bytes(unclosed_a, "a", set())[0].fingerprint != (
        ssg.scan_bytes(unclosed_b, "b", set())[0].fingerprint
    )

    scoped_baseline = _write_baseline_json(
        tmp_path / "baseline.json",
        [
            _make_baseline_entry(
                "PRIVATE_KEY_BLOCK",
                fp_fixture,
                ssg.mask_secret(fixture_pem.encode("utf-8")),
                (["tests/fixtures/foo.pem"], [c1]),
            )
        ],
    )
    ok = _run_gate(repo, "--full-history", "--baseline", str(scoped_baseline))
    assert ok.returncode == 0, ok.stderr

    # Expired allowance fails closed.
    expired_baseline = _write_baseline_json(
        tmp_path / "expired.json",
        [
            _make_baseline_entry(
                "PRIVATE_KEY_BLOCK",
                fp_fixture,
                ssg.mask_secret(fixture_pem.encode("utf-8")),
                (["tests/fixtures/foo.pem"], [c1]),
                expires_at=PAST_DATE,
            )
        ],
    )
    expired = _run_gate(repo, "--full-history", "--baseline", str(expired_baseline))
    assert expired.returncode == 1
    assert "PRIVATE_KEY_BLOCK" in expired.stderr

    # Staged new key with the SAME header but DIFFERENT body fails closed.
    new_pem = _pem_block("RSA ", "NEW_REAL_LOOKING_BODY_BETA_999")
    (repo / "new.pem").write_text(new_pem + "\n", encoding="utf-8")
    _git(repo, "add", "new.pem")
    staged = _run_gate(repo, "--staged", "--baseline", str(scoped_baseline))
    assert staged.returncode == 1
    assert "PRIVATE_KEY_BLOCK" in staged.stderr
    assert "NEW_REAL_LOOKING_BODY_BETA_999" not in staged.stderr
    _git(repo, "reset", "HEAD", "new.pem")
    (repo / "new.pem").unlink()

    # Copying the EXACT baselined fixture blob OID to deploy/prod.pem MUST fail closed.
    deploy_pem = repo / "deploy" / "prod.pem"
    deploy_pem.parent.mkdir(parents=True)
    deploy_pem.write_text(fixture_pem + "\n", encoding="utf-8")
    _git(repo, "add", "deploy/prod.pem")
    _git(repo, "commit", "-m", "copy fixture to prod")
    copied = _run_gate(repo, "--full-history", "--baseline", str(scoped_baseline))
    assert copied.returncode == 1
    assert "deploy/prod.pem" in copied.stderr


def test_nul_bytes_skip_extensions_and_large_streaming(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scanner does not skip NUL-byte blobs, SKIP_EXTENSIONS, or >2 MB blobs."""
    repo = _init_temp_repo(tmp_path)
    hidden = "dckr_" + "pat_" + "BinaryHiddenToken123456"
    payload = b"\x89PNG\r\n\x1a\n\x00\x00\x00" + (b"\x00" * 5000) + hidden.encode("ascii")
    (repo / "asset.png").write_bytes(payload)
    _git(repo, "add", "asset.png")
    _git(repo, "commit", "-m", "binary with hidden token")

    res = _run_gate(repo, "--full-history")
    assert res.returncode == 1
    assert "DOCKER_PAT" in res.stderr
    assert hidden not in res.stderr

    # Chunk-stream overlap catches secret spanning STREAM_CHUNK_BYTES boundary.
    monkeypatch.setattr(ssg, "STREAM_CHUNK_BYTES", 64)
    monkeypatch.setattr(ssg, "STREAM_OVERLAP_BYTES", 48)
    monkeypatch.setattr(ssg, "MAX_STREAM_BLOB_BYTES", 1024)
    token = ("squ_" + "BoundarySplitToken01234567").encode("ascii")
    blob = (b"a" * 50) + token + (b"b" * 50)
    matches = ssg._scan_blob_stream(io.BytesIO(blob), len(blob), "a" * 40)
    assert any(m[0] == "SONAR_TOKEN" for m in matches)

    # Oversized blobs fail closed with OVERSIZED_BLOB rather than skipping silently.
    monkeypatch.setattr(ssg, "MAX_STREAM_BLOB_BYTES", 32)
    oversized = ssg._scan_blob_stream(io.BytesIO(blob), len(blob), "b" * 40)
    assert oversized[0][0] == ssg.OVERSIZED_BLOB_RULE


def test_scan_staged_ignores_textconv_and_ext_diff(tmp_path: Path) -> None:
    """`scan_staged` runs with --no-textconv --no-ext-diff --text."""
    repo = _init_temp_repo(tmp_path)
    _git(repo, "config", "diff.custom.textconv", "echo CLEAN")
    (repo / ".gitattributes").write_text("*.txt diff=custom\n", encoding="utf-8")
    _git(repo, "add", ".gitattributes")
    _git(repo, "commit", "-m", "attrs")

    leaked = "squ_" + "TextconvBypassAttempt998877"
    (repo / "note.txt").write_text(leaked + "\n", encoding="utf-8")
    _git(repo, "add", "note.txt")

    res = _run_gate(repo, "--staged")
    assert res.returncode == 1
    assert "SONAR_TOKEN" in res.stderr
    assert leaked not in res.stderr


def test_pre_receive_zero_oid_sha1_sha256_and_malformed_lines(tmp_path: Path) -> None:
    """Pre-receive supports SHA-1/SHA-256 ZERO_OID and fails closed on malformed input."""
    repo = _init_temp_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "HEAD")

    # Branch deletions (both 40-hex and 64-hex ZERO_OID) pass cleanly.
    del_sha1 = _run_gate(
        repo,
        "--pre-receive",
        stdin_text=f"\n{base_sha} {ssg.ZERO_OID} refs/heads/old\n",
    )
    assert del_sha1.returncode == 0, del_sha1.stderr
    del_sha256 = _run_gate(
        repo,
        "--pre-receive",
        stdin_text=f"{'a' * 64} {ssg.ZERO_OID_SHA256} refs/heads/old\n",
    )
    assert del_sha256.returncode == 0, del_sha256.stderr

    # Creation with ZERO_OID checks newrev --not --all cleanly.
    create_ok = _run_gate(
        repo,
        "--pre-receive",
        stdin_text=f"{ssg.ZERO_OID} {base_sha} refs/heads/new\n",
    )
    assert create_ok.returncode == 0, create_ok.stderr

    # Malformed lines fail closed with exit 2.
    bad_inputs = [
        "only-two fields\n",
        f"--not {base_sha} refs/heads/main\n",
        f"{'z' * 40} {base_sha} refs/heads/main\n",
        f"{'a' * 40} {'b' * 64} refs/heads/main\n",
        f"{base_sha} {base_sha} --flag-ref\n",
    ]
    for bad in bad_inputs:
        res = _run_gate(repo, "--pre-receive", stdin_text=bad)
        assert res.returncode == 2, (bad, res.stderr)

    # Clean commit passes; secret commit fails; legacy set allowlist suppresses match.
    (repo / "clean.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", "clean.py")
    _git(repo, "commit", "-m", "clean")
    clean_sha = _git(repo, "rev-parse", "HEAD")

    ok = _run_gate(repo, "--pre-receive", stdin_text=f"{base_sha} {clean_sha} refs/heads/main\n")
    assert ok.returncode == 0, ok.stderr

    leaked = "sk-" + "proj-PreReceiveBlocked9876543210abcdef"
    (repo / "bad.py").write_text(f'KEY = "{leaked}"\n', encoding="utf-8")
    _git(repo, "add", "bad.py")
    _git(repo, "commit", "-m", "bad")
    bad_sha = _git(repo, "rev-parse", "HEAD")

    blocked = _run_gate(
        repo, "--pre-receive", stdin_text=f"{clean_sha} {bad_sha} refs/heads/main\n"
    )
    assert blocked.returncode == 1
    assert "OPENAI_API_KEY" in blocked.stderr
    assert leaked not in blocked.stderr

    fp = ssg.fingerprint_secret("OPENAI_API_KEY", leaked.encode("utf-8"))
    assert ssg.scan_pre_receive(repo, [f"{clean_sha} {bad_sha} refs/heads/main"], {fp}) == []
    assert ssg.scan_full_history(repo, {fp}) == []


def test_baseline_symlink_rejection_and_missing_explicit_baseline(tmp_path: Path) -> None:
    """Explicit `--baseline` rejects symlinks, parent symlinks, traversal, dirs, and missing."""
    repo = _init_temp_repo(tmp_path)
    real = _write_baseline_json(tmp_path / "real.json", [])
    link = tmp_path / "link.json"
    link.symlink_to(real)

    assert _run_gate(repo, "--staged", "--baseline", str(link)).returncode == 2
    assert _run_gate(repo, "--staged", "--baseline", str(tmp_path / "missing.json")).returncode == 2
    assert _run_gate(repo, "--staged", "--baseline", str(tmp_path)).returncode == 2

    real_dir = tmp_path / "realdir"
    real_dir.mkdir()
    _write_baseline_json(real_dir / "b.json", [])
    dir_link = tmp_path / "dirlink"
    dir_link.symlink_to(real_dir)
    assert _run_gate(repo, "--staged", "--baseline", str(dir_link / "b.json")).returncode == 2

    traversal = tmp_path / "realdir" / ".." / "real.json"
    with pytest.raises(ssg.SecretGateError, match="Parent traversal"):
        ssg.load_baseline(traversal, required=True)

    assert ssg.load_baseline(None) == ssg.BaselineAllowlist.empty()
    assert ssg.load_baseline(tmp_path / "absent.json", required=False) == (
        ssg.BaselineAllowlist.empty()
    )


def test_baseline_schema_validation_errors(tmp_path: Path) -> None:
    """Strict schema validation rejects malformed baseline documents and metadata."""
    valid_sha = "a" * 64
    valid_commit = "b" * 40
    base_entry = _make_baseline_entry(
        "GOOGLE_API_KEY",
        valid_sha,
        "AIzaSy...<len=39>",
        (["tests/foo.py"], [valid_commit]),
    )

    bad_payloads: list[str] = [
        "{not json",
        "[]",
        json.dumps({"schema_version": True, "fingerprints": []}),
        json.dumps({"schema_version": 2, "fingerprints": []}),
        json.dumps({"schema_version": 1, "fingerprints": {}}),
        json.dumps({"schema_version": 1, "fingerprints": ["not-a-dict"]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "rule_id": "bad"}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "sha256": "xyz"}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "preview": "raw"}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "reason": " "}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "reviewer": ""}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "paths": []}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "paths": [""]}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "paths": ["/abs"]}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "paths": ["a/../b"]}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "paths": ["a/*.py"]}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "commits": []}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "commits": ["bad"]}]}),
        json.dumps({"schema_version": 1, "fingerprints": [{**base_entry, "expires_at": "bad"}]}),
        json.dumps(
            {"schema_version": 1, "fingerprints": [{**base_entry, "expires_at": "2027-02-30"}]}
        ),
    ]
    for idx, text in enumerate(bad_payloads):
        p = tmp_path / f"bad-{idx}.json"
        p.write_text(text, encoding="utf-8")
        with pytest.raises(ssg.SecretGateError):
            ssg.load_baseline(p, required=True)

    # Non-UTF-8 file also fails closed.
    bad_utf8 = tmp_path / "bad-utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe")
    with pytest.raises(ssg.SecretGateError, match="Invalid baseline JSON"):
        ssg.load_baseline(bad_utf8, required=True)

    # Valid entry covers matching occurrence only; direct unit coverage for allows() branches.
    good = _write_baseline_json(tmp_path / "good.json", [base_entry])
    allowlist = ssg.load_baseline(good, required=True)
    assert allowlist.allows("GOOGLE_API_KEY", valid_sha, commit=valid_commit, path="tests/foo.py")
    assert not allowlist.allows("OTHER", valid_sha, commit=valid_commit, path="tests/foo.py")
    assert not allowlist.allows("GOOGLE_API_KEY", valid_sha, commit="", path="tests/foo.py")
    assert not allowlist.allows(
        "GOOGLE_API_KEY", valid_sha, commit=valid_commit, path="deploy/foo.py"
    )
    entry_obj = next(iter(allowlist.by_key.values()))[0]
    assert not entry_obj.allows(
        "OTHER", valid_sha, commit=valid_commit, path="tests/foo.py", today=TODAY_UTC
    )
    assert ssg.mask_secret(b"short") == "sho...<len=5>"
    assert ssg._normalize_repo_path("./a\\b.py") == "a/b.py"
    assert ssg._read_regular_file_nofollow(good).startswith(b"{")
    assert good.is_absolute()


def test_write_baseline_and_refuse_overwriting_reviewed(tmp_path: Path) -> None:
    """`--write-baseline` writes valid v1 entries and refuses to overwrite reviewed files."""
    repo = _init_temp_repo(tmp_path)
    secret = "AIza" + "SyWriteBaselineCheck1234567890abcdef"
    (repo / "fixture.txt").write_text(secret + "\n", encoding="utf-8")
    _git(repo, "add", "fixture.txt")
    _git(repo, "commit", "-m", "fixture")

    out = tmp_path / "out-baseline.json"
    rc = ssg.main(["--write-baseline", "--repo", str(repo), "--baseline", str(out)])
    assert rc == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["schema_version"] == 1
    assert len(doc["fingerprints"]) == 1
    assert doc["fingerprints"][0]["reviewer"] == "unreviewed-operator"
    assert doc["fingerprints"][0]["paths"] == ["fixture.txt"]

    # Refuses to overwrite existing reviewed entries.
    rc2 = ssg.main(["--write-baseline", "--repo", str(repo), "--baseline", str(out)])
    assert rc2 == 2

    # Refuses to overwrite corrupt baseline files.
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{bad", encoding="utf-8")
    with pytest.raises(ssg.SecretGateError):
        ssg.write_baseline(repo, corrupt)

    non_list = tmp_path / "nonlist.json"
    non_list.write_text('{"schema_version": 1, "fingerprints": {}}', encoding="utf-8")
    with pytest.raises(ssg.SecretGateError):
        ssg.write_baseline(repo, non_list)


def test_git_transport_errors_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Subprocess and cat-file stream failures always raise SecretGateError."""
    with pytest.raises(ssg.SecretGateError, match="Truncated"):
        ssg._read_exact(io.BytesIO(b"abc"), 5, "unit")

    assert ssg._filter_blob_oids([], tmp_path) == []

    with pytest.raises(ssg.SecretGateError, match="failed"):
        ssg._run_git(["rev-parse", "--verify", "nonexistent-ref-kan974"], tmp_path)

    class _FakeProc:
        def __init__(
            self,
            *,
            rc: int = 0,
            out: bytes = b"",
            err: bytes = b"",
            streams: tuple[io.BytesIO | None, io.BytesIO | None, io.BytesIO | None] = (
                None,
                None,
                None,
            ),
        ) -> None:
            self.returncode = rc
            self._out = out
            self._err = err
            self.stdin, self.stdout, self.stderr = streams

        def communicate(self, _inp: bytes) -> tuple[bytes, bytes]:
            return (self._out, self._err)

        def poll(self) -> int:
            return self.returncode

        def kill(self) -> None:
            return None

        def wait(self) -> int:
            return self.returncode

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_a, **_kw: _FakeProc(rc=1, err=b"boom"),
    )
    with pytest.raises(ssg.SecretGateError, match="batch-check failed"):
        ssg._filter_blob_oids(["a" * 40], tmp_path)

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_a, **_kw: _FakeProc(rc=0, out=b"only-one\n"),
    )
    with pytest.raises(ssg.SecretGateError, match="returned 1 lines"):
        ssg._filter_blob_oids(["a" * 40, "b" * 40], tmp_path)

    assert ssg._scan_occurrences({}, tmp_path, ssg.BaselineAllowlist.empty()) == []

    # Non-blob OID list returns empty without invoking batch.
    monkeypatch.setattr(ssg, "_filter_blob_oids", lambda _o, _c: [])
    assert (
        ssg._scan_occurrences({"a" * 40: {("c", "p")}}, tmp_path, ssg.BaselineAllowlist.empty())
        == []
    )

    monkeypatch.setattr(ssg, "_filter_blob_oids", lambda oids, _c: oids)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: _FakeProc())
    with pytest.raises(ssg.SecretGateError, match="Failed to open"):
        ssg._scan_occurrences({"a" * 40: {("c", "p")}}, tmp_path, ssg.BaselineAllowlist.empty())

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_a, **_kw: _FakeProc(streams=(io.BytesIO(), io.BytesIO(b""), io.BytesIO(b""))),
    )
    with pytest.raises(ssg.SecretGateError, match="Unexpected EOF"):
        ssg._scan_occurrences({"a" * 40: {("c", "p")}}, tmp_path, ssg.BaselineAllowlist.empty())

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_a, **_kw: _FakeProc(
            streams=(io.BytesIO(), io.BytesIO(b"bad header\n"), io.BytesIO(b""))
        ),
    )
    with pytest.raises(ssg.SecretGateError, match="Malformed"):
        ssg._scan_occurrences({"a" * 40: {("c", "p")}}, tmp_path, ssg.BaselineAllowlist.empty())

    oid = "a" * 40
    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_a, **_kw: _FakeProc(
            streams=(
                io.BytesIO(),
                io.BytesIO(f"{oid} blob 2\nhiX".encode("ascii")),
                io.BytesIO(b""),
            )
        ),
    )
    with pytest.raises(ssg.SecretGateError, match="Missing newline trailer"):
        ssg._scan_occurrences({oid: {("c", "p")}}, tmp_path, ssg.BaselineAllowlist.empty())

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *_a, **_kw: _FakeProc(
            rc=2,
            streams=(
                io.BytesIO(),
                io.BytesIO(f"{oid} blob 2\nhi\n".encode("ascii")),
                io.BytesIO(b"cat-file boom"),
            ),
        ),
    )
    with pytest.raises(ssg.SecretGateError, match="batch failed"):
        ssg._scan_occurrences({oid: {("c", "p")}}, tmp_path, ssg.BaselineAllowlist.empty())


def test_repo_baseline_and_pre_receive_hook_integrity() -> None:
    """Verifies `.secret-scan-baseline.json` uses scoped v1 entries with zero PEM wildcards."""
    assert GATE_SCRIPT.is_file(), f"Missing {GATE_SCRIPT}"
    assert PRE_RECEIVE_HOOK.is_file(), f"Missing {PRE_RECEIVE_HOOK}"
    assert BASELINE_FILE.is_file(), f"Missing {BASELINE_FILE}"

    hook_text = PRE_RECEIVE_HOOK.read_text(encoding="utf-8")
    assert '-L "$SCANNER"' in hook_text
    assert '-L "$BASELINE"' in hook_text
    assert "python3 -I -B" in hook_text

    data = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    assert data.get("schema_version") == 1
    entries = data.get("fingerprints")
    assert isinstance(entries, list)
    assert entries, "Baseline must contain scoped synthetic historical fixture fingerprints"

    # Load via the strict validator itself.
    loaded = ssg.load_baseline(BASELINE_FILE, required=True)
    assert loaded.by_key

    header_only_lengths = {"<len=27>", "<len=30>", "<len=31>", "<len=35>"}
    for entry in entries:
        assert SHA256_RE.match(entry["sha256"]), f"Invalid SHA-256 digest: {entry}"
        assert "...<len=" in entry["preview"], f"Preview must be redacted: {entry}"
        assert entry.get("reviewer"), f"Missing reviewer: {entry}"
        assert entry.get("expires_at"), f"Missing expires_at: {entry}"
        assert entry.get("paths"), f"Missing scoped paths: {entry}"
        assert entry.get("commits"), f"Missing scoped commits: {entry}"
        for commit_oid in entry["commits"]:
            assert HEX_OID_RE.match(commit_oid), f"Invalid commit OID: {commit_oid}"
        if entry["rule_id"] == "PRIVATE_KEY_BLOCK":
            assert not any(entry["preview"].endswith(suffix) for suffix in header_only_lengths), (
                f"Global PEM header wildcard forbidden: {entry}"
            )


def test_in_process_cli_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise main(), scan_staged, and scan_pre_receive in-process."""
    repo = _init_temp_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "HEAD")

    assert ssg.main(["--staged", "--repo", str(repo)]) == 0
    assert ssg.main(["--full-history", "--repo", str(repo)]) == 0
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"\n{base_sha} {ssg.ZERO_OID} refs/h/a\n"))
    assert ssg.main(["--pre-receive", "--repo", str(repo)]) == 0
    capsys.readouterr()

    secret = "squ_" + "InProcessCliCheck0123456789"
    (repo / "dup.py").write_text(f'A = "{secret}"\nB = "{secret}"\n', encoding="utf-8")
    _git(repo, "add", "dup.py")
    assert ssg.main(["--staged", "--repo", str(repo)]) == 1
    err = capsys.readouterr().err
    assert "SONAR_TOKEN" in err
    assert secret not in err

    fp = ssg.fingerprint_secret("SONAR_TOKEN", secret.encode("utf-8"))
    assert ssg.scan_staged(repo, {fp}) == []

    _git(repo, "commit", "-m", "dup secret")
    dup_sha = _git(repo, "rev-parse", "HEAD")
    assert ssg.main(["--full-history", "--repo", str(repo)]) == 1
    assert "SONAR_TOKEN" in capsys.readouterr().err

    monkeypatch.setattr(sys, "stdin", io.StringIO("bad-line\n"))
    assert ssg.main(["--pre-receive", "--repo", str(repo)]) == 2
    capsys.readouterr()

    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{base_sha} {dup_sha} refs/heads/main\n"))
    assert ssg.main(["--pre-receive", "--repo", str(repo)]) == 1
    assert "SONAR_TOKEN" in capsys.readouterr().err


def test_in_process_symlink_and_multiline_pem_guards(tmp_path: Path) -> None:
    """Cover symlink guards, pre-receive validation, and multi-line staged PEM hashing."""
    repo = _init_temp_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "HEAD")
    secret = "squ_" + "InProcessDupCheck0123456789"

    real_file = tmp_path / "f.json"
    real_file.write_text("{}", encoding="utf-8")
    sym = tmp_path / "sym.json"
    sym.symlink_to(real_file)
    with pytest.raises(ssg.SecretGateError, match="Symlink"):
        ssg._read_regular_file_nofollow(sym)
    with pytest.raises(ssg.SecretGateError, match="regular file"):
        ssg._read_regular_file_nofollow(tmp_path)
    with pytest.raises(ssg.SecretGateError, match="Unable to open"):
        ssg._read_regular_file_nofollow(tmp_path / "nope.json")

    for bad in (
        "one two\n",
        f"{'x' * 40} {base_sha} refs/heads/main\n",
        f"{'a' * 40} {'b' * 64} refs/heads/main\n",
        f"{base_sha} {base_sha} -bad\n",
    ):
        with pytest.raises(ssg.SecretGateError):
            ssg._validate_pre_receive_line(bad)

    pem = _pem_block("RSA ", "STAGED_MULTILINE_PEM_BODY_12345")
    (repo / "k.pem").write_text(pem + "\n", encoding="utf-8")
    _git(repo, "add", "k.pem")
    pem_findings = ssg.scan_staged(repo, ssg.BaselineAllowlist.empty())
    expected_fp = ssg.fingerprint_secret("PRIVATE_KEY_BLOCK", pem.encode("utf-8"))
    assert any(f.fingerprint == expected_fp for f in pem_findings)

    pem_file_only_baseline = _write_baseline_json(
        tmp_path / "pem-only.json",
        [
            _make_baseline_entry(
                "PRIVATE_KEY_BLOCK",
                expected_fp,
                ssg.mask_secret(pem.encode("utf-8")),
                (["k.pem"], [base_sha]),
            )
        ],
    )
    allow = ssg.load_baseline(pem_file_only_baseline, required=True)
    assert ssg.scan_staged(repo, allow)
    assert len(ssg._scan_raw_matches(f"{secret}\n{secret}".encode("ascii"))) == 1
    assert ssg.scan_bytes(b"", "empty", allow) == []
    assert ssg.scan_bytes(b"clean text", "clean", allow) == []


def test_clean_merge_preserves_baseline_and_evil_merge_fails_closed(tmp_path: Path) -> None:
    """Clean merges do not trip commit-scoped baselines; evil merges introducing secrets fail."""
    repo = _init_temp_repo(tmp_path)
    fixture = "AIza" + "SyMergeFixture9876543210abcdefghijk"
    (repo / "fixture.txt").write_text(fixture + "\n", encoding="utf-8")
    _git(repo, "add", "fixture.txt")
    _git(repo, "commit", "-m", "add fixture")
    c_fixture = _git(repo, "rev-parse", "HEAD")

    fp = ssg.fingerprint_secret("GOOGLE_API_KEY", fixture.encode("utf-8"))
    baseline = _write_baseline_json(
        tmp_path / "merge-base.json",
        [
            _make_baseline_entry(
                "GOOGLE_API_KEY",
                fp,
                ssg.mask_secret(fixture.encode("utf-8")),
                (["fixture.txt"], [c_fixture]),
            )
        ],
    )

    # Branch off BEFORE c_fixture, make unrelated edit, merge cleanly back onto default branch.
    _git(repo, "checkout", "-b", "side", "HEAD~1")
    (repo / "side.txt").write_text("clean side change\n", encoding="utf-8")
    _git(repo, "add", "side.txt")
    _git(repo, "commit", "-m", "side")
    _git(repo, "checkout", "-")
    _git(repo, "merge", "--no-ff", "-m", "clean merge", "side")
    ok = _run_gate(repo, "--full-history", "--baseline", str(baseline))
    assert ok.returncode == 0, ok.stderr

    # Evil merge sneaking a brand-new secret into neither parent MUST fail closed.
    _git(repo, "checkout", "-b", "side2", "HEAD~1")
    (repo / "side2.txt").write_text("clean side2\n", encoding="utf-8")
    _git(repo, "add", "side2.txt")
    _git(repo, "commit", "-m", "side2")
    _git(repo, "checkout", "-")
    subprocess.check_call(
        ["git", "merge", "--no-ff", "--no-commit", "side2"],
        cwd=repo,
        stdout=subprocess.DEVNULL,
    )
    evil = "squ_" + "EvilMergeSneakedToken0123456"
    (repo / "evil.txt").write_text(evil + "\n", encoding="utf-8")
    _git(repo, "add", "evil.txt")
    _git(repo, "commit", "-m", "evil merge")

    blocked = _run_gate(repo, "--full-history", "--baseline", str(baseline))
    assert blocked.returncode == 1
    assert "SONAR_TOKEN" in blocked.stderr
    assert "evil.txt" in blocked.stderr
    assert evil not in blocked.stderr
