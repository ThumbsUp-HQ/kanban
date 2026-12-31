# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit, security, and CI parity tests for scripts/ci/python_dep_audit.py (KAN-915)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from scripts.ci.python_dep_audit import (
    OSV_SCANNER_IMAGE,
    OsvFinding,
    PythonDepAuditConfig,
    PythonDepAuditError,
    _default_runner,
    build_osv_scan_cmd,
    cross_check_lock_and_requirements,
    extract_not_affected_waivers,
    filter_findings_with_openvex,
    main,
    parse_and_validate_requirements,
    parse_and_validate_uv_lock,
    parse_osv_json_findings,
    run_python_dep_audit,
    validate_clean_string,
    validate_pinned_osv_image,
)
from scripts.ci.run_trivy_gate import OPENVEX_CONTEXT, TrivyGateError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
HASH_A = "a" * 64
HASH_B = "b" * 64
HASH_C = "c" * 64
HASH_D = "d" * 64


def _make_workspace(
    tmp_path: Path,
    *,
    statements: list[dict[str, Any]] | None = None,
    lock_text: str | None = None,
    req_text: str | None = None,
) -> Path:
    ws = tmp_path / "repo"
    (ws / "security").mkdir(parents=True)
    default_lock = (
        "version = 1\n"
        'requires-python = "==3.12.*"\n\n'
        "[manifest]\n"
        'members = ["kanban-platform"]\n\n'
        "[[package]]\n"
        'name = "kanban-platform"\n'
        'version = "0.0.0"\n'
        'source = { virtual = "." }\n'
        'dependencies = [{ name = "pillow" }, { name = "urllib3" }]\n\n'
        "[[package]]\n"
        'name = "pillow"\n'
        'version = "13.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'sdist = {{ url = "https://example.invalid/pillow.tar.gz", hash = "sha256:{HASH_A}" }}\n'
        f'wheels = [{{ url = "https://example.invalid/pillow.whl", hash = "sha256:{HASH_B}" }}]\n\n'
        "[[package]]\n"
        'name = "urllib3"\n'
        'version = "2.5.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ url = "https://ex.test/u.whl", hash = "sha256:{HASH_C}" }}]\n\n'
        "[[package]]\n"
        'name = "pytest"\n'
        'version = "9.2.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ url = "https://example.invalid/pytest.whl", hash = "sha256:{HASH_D}" }}]\n'
    )
    default_req = (
        "pillow==13.0.0 \\\n"
        f"    --hash=sha256:{HASH_A} \\\n"
        f"    --hash=sha256:{HASH_B}\n"
        "urllib3==2.5.0 ; sys_platform != 'emscripten' \\\n"
        f"    --hash=sha256:{HASH_C}\n"
    )
    (ws / "uv.lock").write_text(default_lock if lock_text is None else lock_text, encoding="utf-8")
    (ws / ".ci-tmp" / "py-dep-audit").mkdir(parents=True)
    (ws / ".ci-tmp" / "py-dep-audit" / "requirements.txt").write_text(
        default_req if req_text is None else req_text, encoding="utf-8"
    )
    vex_doc: dict[str, Any] = {
        "@context": OPENVEX_CONTEXT,
        "@id": "https://github.com/ThumbsUp-HQ/kanban/security/openvex.json",
        "author": "ThumbsUp-HQ Kanban Security Team",
        "timestamp": "2026-12-26T02:00:00Z",
        "version": 2,
        "statements": (
            [
                {
                    "vulnerability": {
                        "name": "CVE-2026-137940",
                        "aliases": ["GHSA-rr9w-vmjp-9cg9"],
                    },
                    "timestamp": "2026-12-26T02:00:00Z",
                    "expiration": "2099-01-01T00:00:00Z",
                    "products": [
                        {
                            "@id": "pkg:pypi/pillow@13.0.0",
                            "identifiers": {"purl": "pkg:pypi/pillow@13.0.0"},
                        }
                    ],
                    "status": "not_affected",
                    "justification": "vulnerable_code_not_in_execute_path",
                    "impact_statement": "PIL.ImageMath is never imported or called.",
                }
            ]
            if statements is None
            else statements
        ),
    }
    (ws / "security" / "openvex.json").write_text(json.dumps(vex_doc), encoding="utf-8")
    return ws


def test_real_repo_uv_lock_validate_only_and_uv_export_parity(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: real repo uv.lock and security/openvex.json pass validation and export parity."""
    rc = main(["--repo-root", str(REPO_ROOT), "--validate-lock-only"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "uv.lock and OpenVEX validation passed" in out

    # Direct script invocation (as used in Forgejo CI without PYTHONPATH) must succeed.
    direct_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "ci" / "python_dep_audit.py"),
            "--repo-root",
            str(REPO_ROOT),
            "--validate-lock-only",
        ],
        cwd=REPO_ROOT,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert direct_proc.returncode == 0, direct_proc.stderr
    assert "uv.lock and OpenVEX validation passed" in direct_proc.stdout

    uv_bin = shutil.which("uv")
    if uv_bin is not None:
        help_text = subprocess.check_output([uv_bin, "export", "--help"], text=True)
        export_cmd = [
            uv_bin,
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-workspace",
            "--format=requirements-txt",
            "--no-header",
        ]
        if "--no-annotate" in help_text:
            export_cmd.append("--no-annotate")
        exported = subprocess.check_output(
            export_cmd,
            cwd=REPO_ROOT,
            text=True,
        )
        req_file = tmp_path / "exported.txt"
        req_file.write_text(exported, encoding="utf-8")
        lock_data = parse_and_validate_uv_lock(REPO_ROOT / "uv.lock")
        reqs = parse_and_validate_requirements(req_file)
        cross_check_lock_and_requirements(lock_data, reqs)


def test_parse_and_validate_uv_lock_rejects_malformed_and_untrusted_entries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negative & Security: uv.lock parser rejects version/registry/hash/surrogate violations."""
    missing = tmp_path / "missing.lock"
    with pytest.raises(PythonDepAuditError, match="not found"):
        parse_and_validate_uv_lock(missing)

    oversized = tmp_path / "huge.lock"
    oversized.write_bytes(b"a" * (16 * 1024 * 1024 + 1))
    with pytest.raises(PythonDepAuditError, match="exceeds maximum allowed size"):
        parse_and_validate_uv_lock(oversized)

    bad_utf8 = tmp_path / "bad_utf8.lock"
    bad_utf8.write_bytes(b"\xff\xfe")
    with pytest.raises(PythonDepAuditError, match="Failed to read UTF-8"):
        parse_and_validate_uv_lock(bad_utf8)

    stat_err_file = tmp_path / "stat_err.lock"
    stat_err_file.write_text("version = 1\n", encoding="utf-8")
    real_fstat = os.fstat

    def _fail_fstat(fd: int) -> os.stat_result:
        if fd >= 0:
            msg = "stat denied"
            raise OSError(msg)
        return real_fstat(fd)

    with monkeypatch.context() as mp:
        mp.setattr("scripts.ci.run_trivy_gate.os.fstat", _fail_fstat)
        with pytest.raises(PythonDepAuditError, match="Failed to read UTF-8"):
            parse_and_validate_uv_lock(stat_err_file)

    bad_cases: list[tuple[str, str]] = [
        ("version = 2\n", "'version' must equal 1"),
        ("version = true\n", "'version' must equal 1"),
        ("version = 1\n[bad\n", "Invalid TOML"),
        ("version = 1\n", re.escape("missing [manifest]")),
        ("version = 1\n[manifest]\nmembers = []\n", "non-empty list of workspace members"),
        ("version = 1\n[manifest]\nmembers = ['bad!name']\n", "Invalid workspace member"),
        ("version = 1\n[manifest]\nmembers = ['app']\n", re.escape("non-empty [[package]]")),
        ("version = 1\npackage = ['not-dict']\n[manifest]\nmembers = ['app']\n", "TOML table"),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'bad!'\nversion = '1.0'\n"
            ),
            "invalid 'name'",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = ''\n"
            ),
            "missing non-empty 'version'",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\n"
            ),
            "missing required 'source'",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
            ),
            "must use virtual/editable source",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'evil'\nversion = '1.0'\n"
                "source = { git = 'https://evil.example/repo.git' }\n"
            ),
            "must originate from 'https://pypi.org/simple'",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'nohash'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
            ),
            "no sdist or wheel sha256 hashes",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'badhash'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
                "sdist = { url = 'https://x.test/a.tgz', hash = 'md5:1234' }\n"
            ),
            "must use sha256:<64-hex>",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'misssdist'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
                "sdist = { url = 'https://x.test/a.tgz' }\n"
            ),
            "sdist is missing required 'hash'",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'badhashval'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
                "sdist = { url = 'https://x.test/a.tgz', hash = 123 }\n"
            ),
            "hash must be a string",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'badwheel'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
                "wheels = 'not-a-list'\n"
            ),
            "'wheels' must be a list",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'misswheel'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
                "wheels = [{}]\n"
            ),
            "missing required 'hash'",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "dependencies = 'bad'\n"
            ),
            "'dependencies' must be a list",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "dependencies = ['bad']\n"
            ),
            "must be a TOML table",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "dependencies = [{ name = 'bad!' }]\n"
            ),
            "invalid 'name'",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "dependencies = [{ name = 'lib', extra = 'not-list' }]\n"
            ),
            "extra must be a list",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "dependencies = [{ name = 'lib', extra = [''] }]\n"
            ),
            "non-empty string",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "optional-dependencies = 'bad'\n"
            ),
            "'optional-dependencies' must be a table",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[package.optional-dependencies]\n'' = []\n"
            ),
            "optional-dependencies key must be non-empty str",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[package.optional-dependencies]\nmy_extra = []\nmy-extra = []\n"
            ),
            "duplicate optional-dependencies key after PEP 503 normalization",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
                "[[package]]\nname = 'pkg_a'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
                f"wheels = [{{ hash = 'sha256:{HASH_A}' }}]\n"
                "[[package]]\nname = 'pkg-a'\nversion = '1.0'\n"
                "source = { registry = 'https://pypi.org/simple' }\n"
                f"wheels = [{{ hash = 'sha256:{HASH_A}' }}]\n"
            ),
            "Duplicate package entry",
        ),
        (
            (
                "version = 1\n[manifest]\nmembers = ['app', 'missing-member']\n"
                "[[package]]\nname = 'app'\nversion = '1.0'\nsource = { virtual = '.' }\n"
            ),
            re.escape("missing from [[package]]"),
        ),
    ]
    for idx, (content, pattern) in enumerate(bad_cases):
        path = tmp_path / f"bad_{idx}.lock"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(PythonDepAuditError, match=pattern):
            parse_and_validate_uv_lock(path)


def test_parse_and_validate_uv_lock_traverses_optional_dependencies(tmp_path: Path) -> None:
    """Positive: active optional-dependencies extras are required; unused extras are excluded."""
    lock_path = tmp_path / "opt.lock"
    lock_path.write_text(
        "version = 1\n"
        "[manifest]\n"
        'members = ["app"]\n\n'
        "[[package]]\n"
        'name = "app"\n'
        'version = "0.0.0"\n'
        'source = { virtual = "." }\n'
        'dependencies = [{ name = "svc", extra = ["Async_Mode"] }]\n\n'
        "[[package]]\n"
        'name = "svc"\n'
        'version = "1.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ hash = "sha256:{HASH_A}" }}]\n'
        "[package.optional-dependencies]\n"
        'async-mode = [{ name = "greenlet" }, { name = "sub", extra = ["fast"] }]\n'
        'unused = [{ name = "never-needed" }]\n\n'
        "[[package]]\n"
        'name = "greenlet"\n'
        'version = "3.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ hash = "sha256:{HASH_B}" }}]\n\n'
        "[[package]]\n"
        'name = "sub"\n'
        'version = "1.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ hash = "sha256:{HASH_C}" }}]\n'
        "[package.optional-dependencies]\n"
        'fast = [{ name = "fast-dep" }, { name = "svc", extra = ["async.mode"] }]\n\n'
        "[[package]]\n"
        'name = "fast-dep"\n'
        'version = "1.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ hash = "sha256:{HASH_D}" }}]\n\n'
        "[[package]]\n"
        'name = "never-needed"\n'
        'version = "1.0.0"\n'
        'source = { registry = "https://pypi.org/simple" }\n'
        f'wheels = [{{ hash = "sha256:{HASH_D}" }}]\n',
        encoding="utf-8",
    )
    lock_data = parse_and_validate_uv_lock(lock_path)
    assert lock_data.required_non_dev == frozenset({"svc", "greenlet", "sub", "fast-dep"})
    assert "never-needed" not in lock_data.required_non_dev


def test_parse_and_validate_requirements_rejects_hostile_directives(
    tmp_path: Path,
) -> None:
    """Security: reject -e, index-url, find-links, VCS/direct URLs, ranges, missing hash, ctrl."""
    valid_req = tmp_path / "valid.txt"
    valid_req.write_text(
        f"# header comment\npillow==13.0.0 \\\n    --hash=sha256:{HASH_A} # inline comment\n",
        encoding="utf-8",
    )
    parsed = parse_and_validate_requirements(valid_req)
    assert len(parsed) == 1
    assert parsed[0].normalized_name == "pillow"
    assert parsed[0].version == "13.0.0"

    bad_inputs: list[tuple[str, str]] = [
        ("", "zero pinned package entries"),
        ("pillow==13.0.0 \\\n", "unterminated line continuation"),
        (f"-e ./local --hash=sha256:{HASH_A}\n", "forbidden pip option"),
        ("-r other.txt\n", "forbidden pip option"),
        ("-c constraints.txt\n", "forbidden pip option"),
        (f"--index-url https://evil.test/simple\npillow==13.0.0 --hash=sha256:{HASH_A}\n", "URL"),
        ("--extra-index-url=https://evil.test/simple\n", "URL"),
        ("-i https://evil.test/simple\n", "URL"),
        ("--find-links /tmp/wheels\n", "forbidden pip option"),
        ("-f /tmp/wheels\n", "forbidden pip option"),
        (f"pkg @ https://evil.test/a.whl --hash=sha256:{HASH_A}\n", "VCS or direct URL"),
        (f"git+https://evil.test/repo.git#egg=pkg --hash=sha256:{HASH_A}\n", "VCS or direct URL"),
        (f"hg+https://evil.test/repo#egg=pkg --hash=sha256:{HASH_A}\n", "VCS or direct URL"),
        (f"svn+svn://evil.test/repo#egg=pkg --hash=sha256:{HASH_A}\n", "VCS or direct URL"),
        (f"bzr+lp:evil#egg=pkg --hash=sha256:{HASH_A}\n", "VCS or direct URL"),
        (f"file:///tmp/evil.whl --hash=sha256:{HASH_A}\n", "VCS or direct URL"),
        (f"file:./local.whl --hash=sha256:{HASH_A}\n", "VCS or direct URL"),
        (
            f"# comment \\\n-e ./evil\npillow==13.0.0 --hash=sha256:{HASH_A}\n",
            "forbidden comment line continuation",
        ),
        (
            f"pillow==13.0.0 --hash=sha256:{HASH_A} # note \\\n-r other.txt\n",
            "forbidden comment line continuation",
        ),
        (
            f"pillow==13.0.0 \\\n    # nested comment \\\n    --hash=sha256:{HASH_A}\n",
            "forbidden comment line continuation",
        ),
        (f"pillow>=13.0.0 --hash=sha256:{HASH_A}\n", "strictly pinned"),
        (f"pillow~=13.0 --hash=sha256:{HASH_A}\n", "strictly pinned"),
        (f"pillow[webp]==13.0.0 --hash=sha256:{HASH_A}\n", "strictly pinned"),
        ("pillow==13.0.0\n", "missing required --hash"),
        ("pillow==13.0.0 --hash=sha512:abcd\n", "must use sha256:<64-hex>"),
        (
            (f"pillow==13.0.0 --hash=sha256:{HASH_A}\nPillow==13.0.0 --hash=sha256:{HASH_A}\n"),
            "Duplicate package requirement",
        ),
        (f"pillow==13.0.0 --hash=sha256:{HASH_A}\x00\n", "forbidden control character"),
        (f"pillow==13.0.0 --hash=sha256:{HASH_A}\x7f\n", "forbidden control character"),
        (f"pillow==13.0.0 --hash=sha256:{HASH_A}\x85\n", "forbidden control character"),
        (
            f"pillow==13.0.0 --hash=sha256:{HASH_A}\u2028-e ./evil\n",
            "forbidden Unicode line separator U\\+2028",
        ),
        (
            f"pillow==13.0.0 --hash=sha256:{HASH_A}\u2029-e ./evil\n",
            "forbidden Unicode line separator U\\+2029",
        ),
    ]
    for idx, (text, pattern) in enumerate(bad_inputs):
        req_file = tmp_path / f"bad_req_{idx}.txt"
        req_file.write_text(text, encoding="utf-8")
        with pytest.raises(PythonDepAuditError, match=pattern):
            parse_and_validate_requirements(req_file)

    with pytest.raises(PythonDepAuditError, match="lone surrogate"):
        validate_clean_string("bad\ud800text", label="req")
    with pytest.raises(PythonDepAuditError, match="U\\+2028"):
        validate_clean_string("bad\u2028text", label="req", allow_newlines=True)
    with pytest.raises(PythonDepAuditError, match="U\\+2029"):
        validate_clean_string("bad\u2029text", label="req", allow_newlines=True)


def test_cross_check_lock_and_requirements_detects_all_drift(tmp_path: Path) -> None:
    """Negative: missing pkg, workspace leak, version drift, hash drift, and missing runtime dep."""
    ws = _make_workspace(tmp_path)
    lock_data = parse_and_validate_uv_lock(ws / "uv.lock")
    good_reqs = parse_and_validate_requirements(
        ws / ".ci-tmp" / "py-dep-audit" / "requirements.txt"
    )
    cross_check_lock_and_requirements(lock_data, good_reqs)

    extra_req = tmp_path / "extra.txt"
    extra_req.write_text(f"unknown-pkg==1.0.0 --hash=sha256:{HASH_A}\n", encoding="utf-8")
    with pytest.raises(PythonDepAuditError, match=re.escape("missing from uv.lock")):
        cross_check_lock_and_requirements(lock_data, parse_and_validate_requirements(extra_req))

    ws_req = tmp_path / "ws_leak.txt"
    ws_req.write_text(f"kanban-platform==0.0.0 --hash=sha256:{HASH_A}\n", encoding="utf-8")
    with pytest.raises(PythonDepAuditError, match="Workspace member"):
        cross_check_lock_and_requirements(lock_data, parse_and_validate_requirements(ws_req))

    ver_req = tmp_path / "ver_drift.txt"
    ver_req.write_text(
        f"pillow==13.0.1 --hash=sha256:{HASH_A} --hash=sha256:{HASH_B}\n"
        f"urllib3==2.5.0 --hash=sha256:{HASH_C}\n",
        encoding="utf-8",
    )
    with pytest.raises(PythonDepAuditError, match="Version drift"):
        cross_check_lock_and_requirements(lock_data, parse_and_validate_requirements(ver_req))

    hash_req = tmp_path / "hash_drift.txt"
    hash_req.write_text(
        f"pillow==13.0.0 --hash=sha256:{HASH_A}\nurllib3==2.5.0 --hash=sha256:{HASH_C}\n",
        encoding="utf-8",
    )
    with pytest.raises(PythonDepAuditError, match="SHA256 hash drift"):
        cross_check_lock_and_requirements(lock_data, parse_and_validate_requirements(hash_req))

    miss_req = tmp_path / "miss_dep.txt"
    miss_req.write_text(
        f"pillow==13.0.0 --hash=sha256:{HASH_A} --hash=sha256:{HASH_B}\n",
        encoding="utf-8",
    )
    with pytest.raises(PythonDepAuditError, match=re.escape("missing from requirements.txt")):
        cross_check_lock_and_requirements(lock_data, parse_and_validate_requirements(miss_req))


def test_build_osv_scan_cmd_hardening_and_dind_volumes_from(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security: hardened Docker flags, :ro mount, DinD --volumes-from, and digest pin."""
    ws = _make_workspace(tmp_path)
    req_path = ws / ".ci-tmp" / "py-dep-audit" / "requirements.txt"

    with pytest.raises(PythonDepAuditError, match="SHA256-pinned"):
        validate_pinned_osv_image("ghcr.io/google/osv-scanner:latest")

    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(PythonDepAuditError, match="must live inside repository root"):
        build_osv_scan_cmd(
            repo_root=ws,
            requirements_path=outside,
            osv_image=OSV_SCANNER_IMAGE,
        )

    host_cmd = build_osv_scan_cmd(
        repo_root=ws,
        requirements_path=req_path,
        osv_image=OSV_SCANNER_IMAGE,
        use_volumes_from=False,
    )
    assert host_cmd[:4] == ["docker", "run", "--rm", "--security-opt=no-new-privileges:true"]
    assert "--cap-drop=ALL" in host_cmd
    assert "--pids-limit=512" in host_cmd
    assert "--read-only" in host_cmd
    assert "/tmp:rw,noexec,nosuid,nodev,size=64m" in host_cmd
    assert f"{ws.resolve()}:/workspace:ro" in host_cmd
    assert "requirements.txt:/workspace/.ci-tmp/py-dep-audit/requirements.txt" in host_cmd
    assert OSV_SCANNER_IMAGE in host_cmd

    monkeypatch.setattr("scripts.ci.python_dep_audit.socket.gethostname", lambda: "runner-42")
    dind_cmd = build_osv_scan_cmd(
        repo_root=ws,
        requirements_path=req_path,
        osv_image=OSV_SCANNER_IMAGE,
        use_volumes_from=True,
    )
    assert "--volumes-from" in dind_cmd
    assert "runner-42:ro" in dind_cmd
    assert f"requirements.txt:{req_path.resolve()}" in dind_cmd
    assert not any(arg == "runner-42" for arg in dind_cmd)


def test_openvex_exact_filtering_and_offline_json_modes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive & Negative: OpenVEX filters exact (ID, pkg, ver) only; others fail closed."""
    ws = _make_workspace(
        tmp_path,
        statements=[
            {
                "vulnerability": {
                    "name": "CVE-2026-137940",
                    "aliases": ["GHSA-rr9w-vmjp-9cg9"],
                },
                "timestamp": "2026-12-26T02:00:00Z",
                "expiration": "2099-01-01T00:00:00Z",
                "products": [
                    {
                        "@id": "pkg:pypi/Pillow@13.0.0",
                        "identifiers": {"purl": "pkg:pypi/Pillow@13.0.0"},
                    }
                ],
                "status": "not_affected",
                "justification": "vulnerable_code_not_in_execute_path",
                "impact_statement": "ImageMath unused.",
            },
            {
                "vulnerability": {"name": "CVE-2026-8888"},
                "timestamp": "2026-12-26T02:00:00Z",
                "products": [
                    {
                        "@id": "pkg:pypi/urllib3@2.5.0",
                        "identifiers": {"purl": "pkg:pypi/urllib3@2.5.0"},
                    }
                ],
                "status": "under_investigation",
            },
        ],
    )
    waivers = extract_not_affected_waivers(
        json.loads((ws / "security" / "openvex.json").read_text(encoding="utf-8"))
    )
    assert ("CVE-2026-137940", "pillow", "13.0.0") in waivers
    assert ("GHSA-rr9w-vmjp-9cg9", "pillow", "13.0.0") in waivers
    assert ("CVE-2026-8888", "urllib3", "2.5.0") not in waivers

    # Defensive PURL, expiration, wildcard, and alias-mismatch edge cases
    assert extract_not_affected_waivers({"statements": "not-list"}) == set()
    edge_waivers = extract_not_affected_waivers(
        {
            "statements": [
                {
                    "status": "not_affected",
                    "expiration": "2099-01-01T00:00:00Z",
                    "vulnerability": {"name": "CVE-1", "aliases": [123, "", "CVE-*"]},
                    "products": [
                        "not-a-dict",
                        {
                            "@id": "pkg:npm/lodash@4.17.21",
                            "identifiers": {"purl": "pkg:npm/lodash@4.17.21"},
                        },
                        {
                            "@id": "pkg:pypi/no-version",
                            "identifiers": {"purl": "pkg:pypi/no-version"},
                        },
                        {
                            "@id": "pkg:pypi/empty@",
                            "identifiers": {"purl": "pkg:pypi/empty@"},
                        },
                        {
                            "@id": "pkg:pypi/mismatch@1.0.0",
                            "identifiers": {"purl": "pkg:pypi/other@1.0.0"},
                        },
                        {
                            "@id": "pkg:pypi/good@1.2.3?arch=x86",
                            "identifiers": {"purl": "pkg:pypi/good@1.2.3?arch=x86"},
                        },
                    ],
                },
                {
                    "status": "not_affected",
                    "expiration": "2020-01-01T00:00:00Z",
                    "vulnerability": {"name": "CVE-EXPIRED"},
                    "products": [
                        {
                            "@id": "pkg:pypi/expired@1.0.0",
                            "identifiers": {"purl": "pkg:pypi/expired@1.0.0"},
                        }
                    ],
                },
                {
                    "status": "not_affected",
                    "expiration": "2099-01-01T00:00:00",
                    "vulnerability": {"name": "CVE-NAIVE"},
                    "products": [
                        {
                            "@id": "pkg:pypi/naive@1.0.0",
                            "identifiers": {"purl": "pkg:pypi/naive@1.0.0"},
                        }
                    ],
                },
                {
                    "status": "not_affected",
                    "expiration": "2099-01-01T00:00:00Z",
                    "vulnerability": "bad",
                    "products": [],
                },
            ]
        }
    )
    assert edge_waivers == {("CVE-1", "good", "1.2.3")}

    waived_json = tmp_path / "waived.json"
    waived_json.write_text(
        json.dumps(
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "pillow",
                                    "version": "13.0.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [
                                    {
                                        "id": "GHSA-rr9w-vmjp-9cg9",
                                        "aliases": ["CVE-2026-137940"],
                                    }
                                ],
                            }
                        ]
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rc_ok = main(
        ["--repo-root", str(ws), "--offline-json", str(waived_json)],
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr", "GITHUB_EVENT_NAME": "pull_request"},
    )
    assert rc_ok == 0
    assert "0 unwaived, 1 waived via OpenVEX" in capsys.readouterr().out

    unwaived = filter_findings_with_openvex(
        [
            OsvFinding(
                "GHSA-rr9w-vmjp-9cg9",
                ("CVE-2026-137940",),
                "pillow",
                "pillow",
                "13.0.1",
                "PyPI",
            ),
            OsvFinding("CVE-2026-8888", (), "urllib3", "urllib3", "2.5.0", "PyPI"),
            OsvFinding(
                "CVE-2026-137940",
                ("GHSA-rr9w-vmjp-9cg9",),
                "pillow",
                "pillow",
                "13.0.0",
                "npm",
            ),
            # Exact vuln_id match required; alias expansion must NOT waive an unwaived vuln_id.
            OsvFinding(
                "CVE-2026-UNWAIVED",
                ("CVE-2026-137940",),
                "pillow",
                "pillow",
                "13.0.0",
                "PyPI",
            ),
        ],
        waivers,
    )
    assert len(unwaived) == 4

    unwaived_json = tmp_path / "unwaived.json"
    unwaived_json.write_text(
        json.dumps(
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [{"id": "CVE-2026-8888"}],
                            }
                        ]
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rc_fail = main(
        ["--repo-root", str(ws), "--offline-json", str(unwaived_json)],
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
    )
    assert rc_fail == 1
    assert "VULNERABILITY: CVE-2026-8888 in urllib3==2.5.0" in capsys.readouterr().err

    # Valid OSV-Scanner output with groups[] matching vulnerabilities[] avoids duplicates,
    # while an unlisted group id is still emitted fail-closed.
    grouped = parse_osv_json_findings(
        json.dumps(
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "pillow",
                                    "version": "13.0.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [
                                    {
                                        "id": "GHSA-rr9w-vmjp-9cg9",
                                        "aliases": ["CVE-2026-137940"],
                                        "affected": [
                                            {
                                                "package": {
                                                    "name": "pillow",
                                                    "ecosystem": "PyPI",
                                                }
                                            }
                                        ],
                                    }
                                ],
                                "groups": [
                                    {
                                        "ids": ["GHSA-rr9w-vmjp-9cg9"],
                                        "aliases": ["CVE-2026-137940", "GHSA-rr9w-vmjp-9cg9"],
                                    },
                                    {
                                        "ids": ["GHSA-extra-9999"],
                                        "aliases": ["CVE-2026-9999", "GHSA-extra-9999"],
                                    },
                                ],
                            }
                        ]
                    }
                ]
            }
        )
    )
    assert [f.vuln_id for f in grouped] == ["GHSA-rr9w-vmjp-9cg9", "GHSA-extra-9999"]
    assert grouped[1].aliases == ("CVE-2026-9999",)

    # Fail-closed JSON schema validation across results, packages, vulnerabilities,
    # affected, and groups.
    with pytest.raises(PythonDepAuditError, match="Failed to parse OSV-Scanner JSON"):
        parse_osv_json_findings("{bad")
    with pytest.raises(PythonDepAuditError, match="containing a 'results' list"):
        parse_osv_json_findings("{}")

    malformed_payloads: list[tuple[dict[str, Any], str]] = [
        ({"results": ["bad"]}, "results\\[0\\] must be an object"),
        ({"results": [{"packages": "bad"}]}, "packages must be a list"),
        ({"results": [{"packages": ["bad"]}]}, "packages\\[0\\] must be an object"),
        ({"results": [{"packages": [{"package": "bad"}]}]}, "missing valid 'package' object"),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {"name": "urllib3", "version": "2.5.0"},
                                "vulnerabilities": [],
                            }
                        ]
                    }
                ]
            },
            "package.ecosystem must be a non-empty string",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": "bad",
                            }
                        ]
                    }
                ]
            },
            "vulnerabilities' must be a list",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": ["bad"],
                            }
                        ]
                    }
                ]
            },
            "vulnerabilities\\[0\\] must be an object",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [{"id": "CVE-1", "aliases": "bad"}],
                            }
                        ]
                    }
                ]
            },
            "aliases must be a list of non-empty strings",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [{"id": "CVE-1", "aliases": [123]}],
                            }
                        ]
                    }
                ]
            },
            "aliases\\[0\\] must be a non-empty string",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [{"id": "CVE-1", "affected": "bad"}],
                            }
                        ]
                    }
                ]
            },
            "affected must be a list",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [{"id": "CVE-1", "affected": ["bad"]}],
                            }
                        ]
                    }
                ]
            },
            "affected\\[0\\] must be an object",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [
                                    {"id": "CVE-1", "affected": [{"package": "bad"}]}
                                ],
                            }
                        ]
                    }
                ]
            },
            "affected\\[0\\].package must be an object",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "vulnerabilities": [
                                    {
                                        "id": "CVE-1",
                                        "affected": [{"package": {"name": "urllib3"}}],
                                    }
                                ],
                            }
                        ]
                    }
                ]
            },
            "affected\\[0\\].package.ecosystem must be a non-empty string",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "groups": "bad",
                            }
                        ]
                    }
                ]
            },
            "groups must be a list",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "groups": ["bad"],
                            }
                        ]
                    }
                ]
            },
            "groups\\[0\\] must be an object",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "groups": [{"ids": []}],
                            }
                        ]
                    }
                ]
            },
            "groups\\[0\\].ids must be non-empty",
        ),
        (
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {
                                    "name": "urllib3",
                                    "version": "2.5.0",
                                    "ecosystem": "PyPI",
                                },
                                "groups": [{"ids": ["CVE-1"], "aliases": None}],
                            }
                        ]
                    }
                ]
            },
            "groups\\[0\\].aliases must be a list",
        ),
    ]
    for payload, pattern in malformed_payloads:
        with pytest.raises(PythonDepAuditError, match=pattern):
            parse_osv_json_findings(json.dumps(payload))

    for bad_pkg, bad_vuln in (
        ({"name": "urllib3", "version": "2.5.0", "ecosystem": "PyPI"}, {"id": ""}),
        ({"name": "urllib3", "version": "2.5.0", "ecosystem": "PyPI"}, {"id": None}),
        ({"name": None, "version": "2.5.0", "ecosystem": "PyPI"}, {"id": "CVE-2026-1"}),
        ({"name": "urllib3", "version": None, "ecosystem": "PyPI"}, {"id": "CVE-2026-1"}),
        ({"name": 123, "version": "2.5.0", "ecosystem": "PyPI"}, {"id": "CVE-2026-1"}),
        ({"name": "urllib3", "version": "2.5.0", "ecosystem": None}, {"id": "CVE-2026-1"}),
    ):
        with pytest.raises(PythonDepAuditError, match="must be a non-empty string"):
            parse_osv_json_findings(
                json.dumps(
                    {
                        "results": [
                            {
                                "packages": [
                                    {
                                        "package": bad_pkg,
                                        "vulnerabilities": [bad_vuln],
                                    }
                                ]
                            }
                        ]
                    }
                )
            )


def test_run_python_dep_audit_live_runner_and_fail_closed_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive & Negative: live Docker runner paths, DinD auto-detect, and fail-closed errors."""
    ws = _make_workspace(tmp_path)
    req_path = ws / ".ci-tmp" / "py-dep-audit" / "requirements.txt"
    fake_dockerenv = tmp_path / ".dockerenv"
    fake_dockerenv.write_text("", encoding="utf-8")
    monkeypatch.setattr("scripts.ci.python_dep_audit.DOCKERENV_PATH", fake_dockerenv)
    monkeypatch.setattr("scripts.ci.python_dep_audit.socket.gethostname", lambda: "dind-host")

    # Verify _default_runner executes real argv vector safely without shell
    proc_ok = _default_runner([sys.executable, "-c", "print('ok')"], cwd=ws, env={})
    assert proc_ok.returncode == 0
    assert proc_ok.stdout.strip() == "ok"

    seen_cmds: list[list[str]] = []

    def _pass_runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        seen_cmds.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), 0, '{"results": []}', "")

    rc_pass = main(
        ["--repo-root", str(ws), "--requirements", str(req_path)],
        env={"CI": "true", "CI_RUNNER_SANDBOX_MODE": "trusted-push", "GITHUB_EVENT_NAME": "push"},
        runner=_pass_runner,
    )
    assert rc_pass == 0
    assert "--volumes-from" in seen_cmds[0]

    # Default --requirements resolution (omitting --requirements uses .ci-tmp/py-dep-audit)
    rc_default_req = main(
        ["--repo-root", str(ws)],
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        runner=_pass_runner,
    )
    assert rc_default_req == 0

    waived_payload = json.dumps(
        {
            "results": [
                {
                    "packages": [
                        {
                            "package": {"name": "pillow", "version": "13.0.0", "ecosystem": "PyPI"},
                            "vulnerabilities": [{"id": "CVE-2026-137940"}],
                        }
                    ]
                }
            ]
        }
    )

    def _waived_exit1(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 1, waived_payload, "")

    assert (
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=req_path,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                use_volumes_from=False,
            ),
            runner=_waived_exit1,
        )
        == 0
    )

    def _empty_exit0(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 0, "", "")

    with pytest.raises(PythonDepAuditError, match="exited 0 with empty JSON output"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=req_path,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                use_volumes_from=False,
            ),
            runner=_empty_exit0,
        )

    def _malformed_exit0(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 0, "{not-json", "")

    with pytest.raises(PythonDepAuditError, match="Failed to parse OSV-Scanner JSON"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=req_path,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                use_volumes_from=False,
            ),
            runner=_malformed_exit0,
        )

    def _malformed_exit1(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 1, "{not-json", "")

    with pytest.raises(PythonDepAuditError, match="Failed to parse OSV-Scanner JSON"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=req_path,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                use_volumes_from=False,
            ),
            runner=_malformed_exit1,
        )

    def _empty_exit1(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 1, "", "scanner error")

    with pytest.raises(PythonDepAuditError, match="empty JSON output"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=req_path,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                use_volumes_from=False,
            ),
            runner=_empty_exit1,
        )

    def _zero_findings_exit1(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 1, '{"results": []}', "")

    with pytest.raises(PythonDepAuditError, match="zero parseable findings"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=req_path,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                use_volumes_from=False,
            ),
            runner=_zero_findings_exit1,
        )

    def _err_127(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 127, "", "docker error")

    with pytest.raises(PythonDepAuditError, match="unexpected exit code 127"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=req_path,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                use_volumes_from=False,
            ),
            runner=_err_127,
        )

    rc_bad_sandbox = main(
        ["--repo-root", str(ws), "--validate-lock-only"],
        env={"CI_RUNNER_SANDBOX_MODE": "trusted-push", "GITHUB_EVENT_NAME": "pull_request"},
    )
    assert rc_bad_sandbox == 1


def test_run_python_dep_audit_guards_and_sandbox_enforcement(tmp_path: Path) -> None:
    """Security: run_python_dep_audit enforces sandbox mode, path containment, and symlinks."""
    ws = _make_workspace(tmp_path)
    with pytest.raises(PythonDepAuditError, match="requirements_path is required"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=None,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
            )
        )

    # Direct API call to run_python_dep_audit enforces resolve_sandbox_mode and rejects mismatch.
    with pytest.raises(TrivyGateError, match="does not match"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=None,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="trusted-push",
                validate_lock_only=True,
            ),
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr", "GITHUB_EVENT_NAME": "push"},
        )
    with pytest.raises(TrivyGateError, match="does not match"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=None,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="trusted-push",
                validate_lock_only=True,
            ),
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr", "GITHUB_EVENT_NAME": "pull_request"},
        )

    # Path containment guards reject missing repo_root, traversal, and symlink escapes.
    with pytest.raises(PythonDepAuditError, match="Repository root directory not found"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=tmp_path / "does-not-exist",
                lock_path=ws / "uv.lock",
                requirements_path=None,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                validate_lock_only=True,
            ),
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )

    outside_req = tmp_path / "outside-req.txt"
    outside_req.write_text(f"pillow==13.0.0 --hash=sha256:{HASH_A}\n", encoding="utf-8")
    with pytest.raises(PythonDepAuditError, match="must live inside repository root"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=ws / ".." / "outside-req.txt",
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                validate_lock_only=True,
            ),
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )

    escape_link = ws / ".ci-tmp" / "py-dep-audit" / "escape.txt"
    escape_link.symlink_to(outside_req)
    with pytest.raises(PythonDepAuditError, match="must live inside repository root"):
        run_python_dep_audit(
            PythonDepAuditConfig(
                repo_root=ws,
                lock_path=ws / "uv.lock",
                requirements_path=escape_link,
                openvex_path=ws / "security" / "openvex.json",
                osv_image=OSV_SCANNER_IMAGE,
                sandbox_mode="ephemeral-pr",
                validate_lock_only=True,
            ),
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )


def test_run_python_dep_audit_subprocess_errors_and_unwaived_exit1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Negative: exit 1 unwaived finding, TimeoutExpired, and FileNotFoundError fail closed."""
    ws = _make_workspace(tmp_path)
    req_path = ws / ".ci-tmp" / "py-dep-audit" / "requirements.txt"
    cfg = PythonDepAuditConfig(
        repo_root=ws,
        lock_path=ws / "uv.lock",
        requirements_path=req_path,
        openvex_path=ws / "security" / "openvex.json",
        osv_image=OSV_SCANNER_IMAGE,
        sandbox_mode="ephemeral-pr",
        use_volumes_from=False,
    )

    with pytest.raises(PythonDepAuditError, match="Failed to execute subprocess"):
        _default_runner(["definitely-missing-osv-scanner-bin-kan915"], cwd=ws, env={})

    def _raise_timeout(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        _ = (args, kwargs)
        raise subprocess.TimeoutExpired(cmd=["docker"], timeout=300)

    with monkeypatch.context() as mp:
        mp.setattr("scripts.ci.python_dep_audit.subprocess.run", _raise_timeout)
        with pytest.raises(PythonDepAuditError, match="timed out after"):
            _default_runner(["docker", "run"], cwd=ws, env={})

    unwaived_payload = json.dumps(
        {
            "results": [
                {
                    "packages": [
                        {
                            "package": {"name": "urllib3", "version": "2.5.0", "ecosystem": "PyPI"},
                            "vulnerabilities": [{"id": "CVE-2026-9999"}],
                        }
                    ]
                }
            ]
        }
    )

    def _unwaived_exit1(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        return subprocess.CompletedProcess(list(cmd), 1, unwaived_payload, "")

    rc_unwaived = run_python_dep_audit(
        cfg,
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        runner=_unwaived_exit1,
    )
    assert rc_unwaived == 1
    assert "VULNERABILITY: CVE-2026-9999 in urllib3==2.5.0" in capsys.readouterr().err

    def _runner_timeout(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        raise subprocess.TimeoutExpired(cmd=list(cmd), timeout=300)

    with pytest.raises(PythonDepAuditError, match="OSV-Scanner subprocess timed out"):
        run_python_dep_audit(
            cfg,
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
            runner=_runner_timeout,
        )

    def _runner_missing(
        cmd: Sequence[str], *, cwd: Path, env: Mapping[str, str], check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        _ = (cmd, cwd, env, check)
        msg = "docker not found"
        raise FileNotFoundError(msg)

    rc_missing = main(
        ["--repo-root", str(ws), "--requirements", str(req_path)],
        env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        runner=_runner_missing,
    )
    assert rc_missing == 1
    assert "Failed to execute OSV-Scanner subprocess: docker not found" in capsys.readouterr().err


def test_osv_image_pin_ci_override_symlinks_and_pr_base_ref(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Security: enforce OSV registry pin, CI override block, symlink checks, and PR_BASE_SHA."""
    ws = _make_workspace(tmp_path)
    req_path = ws / ".ci-tmp" / "py-dep-audit" / "requirements.txt"

    # Wrong registry/repo prefix rejected even with valid sha256 digest.
    other_digest = "f" * 64
    with pytest.raises(PythonDepAuditError, match=r"ghcr\.io/google/osv-scanner"):
        validate_pinned_osv_image(f"evil.example/osv-scanner@sha256:{other_digest}")

    # Valid prefix with different digest rejected in CI.
    other_osv = f"ghcr.io/google/osv-scanner@sha256:{other_digest}"
    assert validate_pinned_osv_image(other_osv, env={}) == other_osv
    with pytest.raises(PythonDepAuditError, match="forbidden in CI"):
        validate_pinned_osv_image(other_osv, env={"CI": "true"})
    with pytest.raises(PythonDepAuditError, match="forbidden in CI"):
        validate_pinned_osv_image(other_osv, env={"GITHUB_ACTIONS": "true"})

    # Symlink on offline_json rejected.
    real_json = tmp_path / "real.json"
    real_json.write_text('{"results": []}', encoding="utf-8")
    sym_json = tmp_path / "sym.json"
    sym_json.symlink_to(real_json)
    assert (
        main(
            ["--repo-root", str(ws), "--offline-json", str(sym_json)],
            env={"CI_RUNNER_SANDBOX_MODE": "ephemeral-pr"},
        )
        == 1
    )

    # PR mode in CI without --openvex or PR_BASE_SHA fails closed.
    assert (
        main(
            ["--repo-root", str(ws), "--requirements", str(req_path)],
            env={"CI": "true", "GITHUB_EVENT_NAME": "pull_request"},
        )
        == 1
    )

    # PR_BASE_SHA loads trusted OpenVEX bytes in memory.
    vex_bytes = (ws / "security" / "openvex.json").read_bytes()
    monkeypatch.setattr(
        "scripts.ci.run_trivy_gate.subprocess.run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=vex_bytes, stderr=b""),
    )
    assert (
        main(
            [
                "--repo-root",
                str(ws),
                "--requirements",
                str(req_path),
                "--offline-json",
                str(real_json),
            ],
            env={"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_SHA": "b" * 40},
        )
        == 0
    )

    # Invalid JSON from PR_BASE_SHA fails closed.
    monkeypatch.setattr(
        "scripts.ci.run_trivy_gate.subprocess.run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=b"{bad", stderr=b""),
    )
    assert (
        main(
            [
                "--repo-root",
                str(ws),
                "--requirements",
                str(req_path),
                "--offline-json",
                str(real_json),
            ],
            env={"GITHUB_EVENT_NAME": "pull_request", "PR_BASE_SHA": "b" * 40},
        )
        == 1
    )

    # PR / ephemeral-pr mode never uses --volumes-from even if override=True and .dockerenv exists.
    fake_dockerenv = tmp_path / ".dockerenv"
    fake_dockerenv.write_text("", encoding="utf-8")
    monkeypatch.setattr("scripts.ci.python_dep_audit.DOCKERENV_PATH", fake_dockerenv)
    seen_pr_cmds: list[list[str]] = []

    def _record_pr_runner(
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        _ = (cwd, env, check)
        seen_pr_cmds.append(list(cmd))
        return subprocess.CompletedProcess(list(cmd), 0, '{"results": []}', "")

    rc_pr = run_python_dep_audit(
        PythonDepAuditConfig(
            repo_root=ws,
            lock_path=ws / "uv.lock",
            requirements_path=req_path,
            openvex_path=ws / "security" / "openvex.json",
            osv_image=OSV_SCANNER_IMAGE,
            sandbox_mode="ephemeral-pr",
            use_volumes_from=True,
        ),
        env={"CI": "true", "GITHUB_EVENT_NAME": "pull_request"},
        runner=_record_pr_runner,
    )
    assert rc_pr == 0
    assert "--volumes-from" not in seen_pr_cmds[0]
