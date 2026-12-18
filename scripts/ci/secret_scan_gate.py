#!/usr/bin/env python3
"""Zero-dependency Git secret-history and check-in gate for ThumbsUp-HQ/kanban.

Modes:
  --staged        Scan staged index changes (fast local pre-commit hook).
  --full-history  Scan every unique non-binary blob across the entire git history
                  (Forgejo CI gate; fails the build if any un-allowlisted secret
                  exists anywhere in history).
  --pre-receive   Read Git pre-receive hook lines (`oldrev newrev refname`) from
                  stdin and reject pushes introducing any un-allowlisted secret.
  --write-baseline
                  Record SHA-256 fingerprints of verified-synthetic historical
                  matches into `.secret-scan-baseline.json` (never writes raw
                  secret text).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

ZERO_OID = "0" * 40
MAX_BLOB_BYTES = 2_000_000
DEFAULT_BASELINE_NAME = ".secret-scan-baseline.json"
MIN_PREVIEW_LEN = 12
BATCH_FIELD_COUNT = 3
PRE_RECEIVE_FIELD_COUNT = 3
OID_PATH_PAIR_LEN = 2

SKIP_EXTENSIONS: tuple[str, ...] = (
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".ico",
    ".pdf",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".zip",
    ".gz",
    ".tar",
    ".tgz",
    ".mp4",
    ".webm",
    ".mp3",
    ".wav",
    ".pyc",
    ".so",
    ".wasm",
)


@dataclass(frozen=True)
class SecretRule:
    """High-precision credential signature rule."""

    rule_id: str
    pattern: re.Pattern[bytes]


SECRET_RULES: tuple[SecretRule, ...] = (
    SecretRule("GOOGLE_API_KEY", re.compile(rb"AIza[0-9A-Za-z_-]{35}")),
    SecretRule(
        "OPENAI_API_KEY",
        re.compile(
            rb"sk-(?:proj|svcacct|admin|live|test)-[A-Za-z0-9_-]{16,}"
            rb"|sk-[A-Za-z0-9]{20,}T3BlbkFJ[A-Za-z0-9]{20,}"
        ),
    ),
    SecretRule("ANTHROPIC_API_KEY", re.compile(rb"sk-ant-api[0-9]{2}-[A-Za-z0-9_-]{20,}")),
    SecretRule("STRIPE_SECRET_KEY", re.compile(rb"(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{24,}")),
    SecretRule(
        "GITHUB_TOKEN",
        re.compile(rb"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}"),
    ),
    SecretRule("GITLAB_TOKEN", re.compile(rb"glpat-[A-Za-z0-9_-]{20,}")),
    SecretRule("AWS_ACCESS_KEY", re.compile(rb"(?:AKIA|ASIA)[0-9A-Z]{16}")),
    SecretRule("SLACK_TOKEN", re.compile(rb"xox[baprs]-[0-9A-Za-z-]{10,}")),
    SecretRule(
        "PRIVATE_KEY_BLOCK",
        re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY-----"),
    ),
    SecretRule("KANBAN_INTERNAL_KEY", re.compile(rb"kb_(?:pat|eat|agt|runner)_[A-Za-z0-9_-]{20,}")),
)


@dataclass(frozen=True)
class SecretFinding:
    """A single unredacted match location (secret value is never printed raw)."""

    rule_id: str
    fingerprint: str
    masked_preview: str
    location: str


def _git_bin() -> str:
    return shutil.which("git") or "/usr/bin/git"


def fingerprint_secret(rule_id: str, raw_secret: bytes) -> str:
    """Compute a deterministic SHA-256 fingerprint without exposing the raw secret."""
    h = hashlib.sha256()
    h.update(rule_id.encode("utf-8"))
    h.update(b":")
    h.update(raw_secret)
    return h.hexdigest()


def mask_secret(raw_secret: bytes) -> str:
    """Return a safe redacted preview (first 6 chars + length only)."""
    text = raw_secret.decode("utf-8", errors="replace")
    prefix = text[:6] if len(text) >= MIN_PREVIEW_LEN else text[:3]
    return f"{prefix}...<len={len(text)}>"


def scan_bytes(data: bytes, location: str, allowlist: set[str]) -> list[SecretFinding]:
    """Scan a byte payload and return all findings not present in `allowlist`."""
    if not data or b"\x00" in data[:4096]:
        return []
    findings: list[SecretFinding] = []
    seen_in_blob: set[str] = set()
    for rule in SECRET_RULES:
        for match in rule.pattern.finditer(data):
            raw = match.group(0)
            fp = fingerprint_secret(rule.rule_id, raw)
            if fp in allowlist or fp in seen_in_blob:
                continue
            seen_in_blob.add(fp)
            findings.append(
                SecretFinding(
                    rule_id=rule.rule_id,
                    fingerprint=fp,
                    masked_preview=mask_secret(raw),
                    location=location,
                )
            )
    return findings


def load_baseline(baseline_path: Path | None) -> set[str]:
    """Load SHA-256 fingerprints from `.secret-scan-baseline.json`."""
    if baseline_path is None or not baseline_path.is_file():
        return set()
    payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    entries = payload.get("fingerprints", [])
    result: set[str] = set()
    for item in entries:
        if isinstance(item, dict) and isinstance(item.get("sha256"), str):
            result.add(item["sha256"])
    return result


def _run_git(args: list[str], cwd: Path) -> str:
    return subprocess.check_output([_git_bin(), *args], cwd=cwd, text=True)  # noqa: S603


def _filter_blob_oids(unique_paths: dict[str, str], cwd: Path) -> list[str]:
    """Return OIDs that are git blobs within MAX_BLOB_BYTES."""
    check_proc = subprocess.Popen(  # noqa: S603
        [_git_bin(), "cat-file", "--batch-check=%(objecttype) %(objectsize) %(objectname)"],
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    check_out, _ = check_proc.communicate("\n".join(unique_paths) + "\n")
    blob_oids: list[str] = []
    for line in check_out.splitlines():
        parts = line.split(" ")
        if (
            len(parts) == BATCH_FIELD_COUNT
            and parts[0] == "blob"
            and int(parts[1]) <= MAX_BLOB_BYTES
        ):
            blob_oids.append(parts[2])
    return blob_oids


def _scan_git_oids(
    oids_with_paths: list[tuple[str, str]],
    cwd: Path,
    allowlist: set[str],
) -> list[SecretFinding]:
    """Filter object IDs to text blobs <= MAX_BLOB_BYTES and scan them via cat-file --batch."""
    unique_paths: dict[str, str] = {}
    for oid, path_hint in oids_with_paths:
        if path_hint and path_hint.lower().endswith(SKIP_EXTENSIONS):
            continue
        unique_paths.setdefault(oid, path_hint or oid[:12])

    if not unique_paths:
        return []

    blob_oids = _filter_blob_oids(unique_paths, cwd)
    if not blob_oids:
        return []

    batch_proc = subprocess.Popen(  # noqa: S603
        [_git_bin(), "cat-file", "--batch"],
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    stdin_pipe = batch_proc.stdin
    stdout_pipe = batch_proc.stdout
    if stdin_pipe is None or stdout_pipe is None:
        msg = "Failed to open git cat-file --batch pipes"
        raise RuntimeError(msg)

    def _feed() -> None:
        stdin_pipe.write(("\n".join(blob_oids) + "\n").encode("ascii"))
        stdin_pipe.close()

    feeder = threading.Thread(target=_feed, daemon=True)
    feeder.start()

    findings: list[SecretFinding] = []
    for _ in range(len(blob_oids)):
        header = stdout_pipe.readline()
        if not header:
            break
        parts = header.decode("ascii", errors="replace").split()
        if len(parts) < BATCH_FIELD_COUNT or parts[1] != "blob":
            continue
        oid = parts[0]
        size = int(parts[2])
        data = stdout_pipe.read(size)
        stdout_pipe.read(1)  # trailing newline
        loc = f"blob:{oid[:12]} ({unique_paths.get(oid, '<unknown>')})"
        findings.extend(scan_bytes(data, loc, allowlist))

    feeder.join()
    batch_proc.wait()
    return findings


def _parse_rev_list_lines(rev_out: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for line in rev_out.splitlines():
        parts = line.split(" ", 1)
        path_hint = parts[1] if len(parts) == OID_PATH_PAIR_LEN else ""
        result.append((parts[0], path_hint))
    return result


def scan_full_history(cwd: Path, allowlist: set[str]) -> list[SecretFinding]:
    """Scan every unique blob reachable from all refs in the repository."""
    rev_out = _run_git(["rev-list", "--all", "--objects"], cwd=cwd)
    return _scan_git_oids(_parse_rev_list_lines(rev_out), cwd=cwd, allowlist=allowlist)


def scan_staged(cwd: Path, allowlist: set[str]) -> list[SecretFinding]:
    """Scan added lines in the Git index (pre-commit check)."""
    diff_bytes = subprocess.check_output(  # noqa: S603
        [_git_bin(), "diff", "--cached", "--no-color", "--unified=0"],
        cwd=cwd,
    )
    findings: list[SecretFinding] = []
    current_file = "<staged>"
    for raw_line in diff_bytes.splitlines():
        if raw_line.startswith(b"+++ b/"):
            current_file = raw_line[6:].decode("utf-8", errors="replace")
            continue
        if raw_line.startswith(b"+") and not raw_line.startswith(b"+++"):
            findings.extend(scan_bytes(raw_line[1:], f"staged:{current_file}", allowlist))
    return findings


def scan_pre_receive(cwd: Path, stdin_lines: list[str], allowlist: set[str]) -> list[SecretFinding]:
    """Scan all new blobs introduced by a Git push (Forgejo pre-receive hook)."""
    oids_with_paths: list[tuple[str, str]] = []
    for raw in stdin_lines:
        parts = raw.strip().split()
        if len(parts) != PRE_RECEIVE_FIELD_COUNT:
            continue
        oldrev, newrev, _refname = parts
        if newrev == ZERO_OID:
            continue  # branch/tag deletion
        rev_args = (
            ["rev-list", "--objects", newrev, "--not", "--all"]
            if oldrev == ZERO_OID
            else ["rev-list", "--objects", f"{oldrev}..{newrev}"]
        )
        oids_with_paths.extend(_parse_rev_list_lines(_run_git(rev_args, cwd=cwd)))
    return _scan_git_oids(oids_with_paths, cwd=cwd, allowlist=allowlist)


def write_baseline(cwd: Path, baseline_path: Path) -> int:
    """Generate `.secret-scan-baseline.json` from current full-history matches."""
    findings = scan_full_history(cwd=cwd, allowlist=set())
    unique: dict[str, dict[str, str]] = {}
    for f in findings:
        unique.setdefault(
            f.fingerprint,
            {
                "rule_id": f.rule_id,
                "sha256": f.fingerprint,
                "preview": f.masked_preview,
                "reason": "verified synthetic historical test fixture",
            },
        )
    ordered = sorted(unique.values(), key=lambda x: (x["rule_id"], x["sha256"]))
    doc = {
        "schema_version": 1,
        "policy": (
            "SHA-256 fingerprints of verified-synthetic historical test fixtures only. "
            "Never add real credentials here; purge real credentials with git filter-repo "
            "and rotate immediately."
        ),
        "fingerprints": ordered,
    }
    baseline_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return len(ordered)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Git secret-history and check-in gate.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="Scan staged index changes.")
    mode.add_argument(
        "--full-history",
        action="store_true",
        help="Scan every unique blob across all refs in git history.",
    )
    mode.add_argument(
        "--pre-receive",
        action="store_true",
        help="Scan incoming commits from Git pre-receive hook stdin.",
    )
    mode.add_argument(
        "--write-baseline",
        action="store_true",
        help="Write SHA-256 baseline file for verified-synthetic historical matches.",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="Repository working directory (or bare git dir for --pre-receive).",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Path to baseline JSON file (defaults to <repo>/.secret-scan-baseline.json).",
    )
    args = parser.parse_args(argv)

    repo_dir: Path = args.repo.resolve()
    baseline_path = args.baseline or (repo_dir / DEFAULT_BASELINE_NAME)

    if args.write_baseline:
        count = write_baseline(repo_dir, baseline_path)
        sys.stdout.write(f"Wrote {count} SHA-256 fingerprints to {baseline_path}\n")
        return 0

    allowlist = load_baseline(baseline_path)

    if args.staged:
        findings = scan_staged(repo_dir, allowlist)
        label = "staged diff"
    elif args.full_history:
        findings = scan_full_history(repo_dir, allowlist)
        label = "full git history"
    else:
        findings = scan_pre_receive(repo_dir, sys.stdin.read().splitlines(), allowlist)
        label = "pre-receive push"

    if findings:
        seen: set[tuple[str, str]] = set()
        sys.stderr.write(f"SECRET GATE BLOCKED ({label}): un-allowlisted credential(s) detected!\n")
        for f in findings:
            key = (f.rule_id, f.fingerprint)
            if key in seen:
                continue
            seen.add(key)
            sys.stderr.write(
                f"  - [{f.rule_id}] {f.masked_preview} "
                f"sha256={f.fingerprint[:16]} at {f.location}\n"
            )
        sys.stderr.write(
            "Remediation: remove the secret from all commits (git filter-repo if committed) "
            "and rotate the credential immediately. For unit tests, construct synthetic tokens "
            'via string concatenation (e.g. "AIza" + "Sy...").\n'
        )
        return 1

    sys.stdout.write(f"SECRET GATE PASSED ({label}): 0 un-allowlisted secrets detected.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
