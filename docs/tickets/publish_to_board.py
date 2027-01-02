#!/usr/bin/env python3
"""Idempotent bulk publisher for docs/tickets/KB-*.md -> Plane Kanban board.

Usage:
  1. Dry-run verification (zero network calls):
       python3 docs/tickets/publish_to_board.py --dry-run

  2. Publish to Plane (reads KANBAN_SERVER, KANBAN_WORKSPACE, KANBAN_PROJECT from
     env or ~/.gemini/config/mcp_config.json, and reads the API key strictly from
     KANBAN_API_KEY env var or KANBAN_API_KEY_FILE secret file pointer):
       KANBAN_API_KEY=... python3 docs/tickets/publish_to_board.py --workspace kanban --project KANBA

Safety guarantees:
  - Hard-blocks publishing if target project resolves to canonical key 'NETALERTXN'.
  - Rejects non-HTTPS server URLs (except loopback HTTP) and refuses all redirects
    so API keys are never leaked across redirects.
  - Publishes Epics (KB-E0..KB-E6) first, then all 144 granular tickets in
    strict Kahn topological order so every dependency already has a real board key.
  - Immediately PATCHes each created ticket's description so `<TICKET_ID>` is
    replaced with its own real board key (e.g. `docs/qa/KANBA-14/`) and every
    `KB-*` prerequisite reference includes its real board key, plus links
    `parent` to the Phase Epic UUID.
  - Checkpoints progress after every single ticket in `docs/tickets/board_mapping.json`
    and updates `docs/tickets/INDEX.md` so interrupted runs resume cleanly.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import errno
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import yaml

TICKETS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TICKETS_DIR.parent.parent
MAPPING_FILE = TICKETS_DIR / "board_mapping.json"
INDEX_FILE = TICKETS_DIR / "INDEX.md"
MCP_CONFIG_PATH = Path.home() / ".gemini" / "config" / "mcp_config.json"

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_ERROR_BYTES = 16 * 1024
MAX_SECRET_FILE_BYTES = 4096
MAX_RETRY_AFTER_SECONDS = 60.0
_ASCII_INT_RE = re.compile(r"\A[0-9]+\Z")
_WORKSPACE_SLUG_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_SURROGATE_MIN = 0xD800
_SURROGATE_MAX = 0xDFFF


def _has_surrogates_or_controls(value: str) -> bool:
    """Return True if value contains ASCII/C1 controls, DEL, or UTF-16 surrogates."""
    for ch in value:
        code = ord(ch)
        if code < 0x20 or (0x7F <= code <= 0x9F) or (_SURROGATE_MIN <= code <= _SURROGATE_MAX):
            return True
    return False


def redact_secret(text: str, secret: str) -> str:
    """Scrub any occurrence of secret from diagnostic text."""
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def _reject_symlink_path(path: Path, *, label: str) -> None:
    """Refuse symlinks on the target path or any existing parent component."""
    if path.is_symlink():
        msg = f"Symlink refused for {label}: {path}"
        raise RuntimeError(msg)
    for parent in path.parents:
        if parent in {Path(), Path(parent.anchor)}:
            continue
        if parent.is_symlink():
            msg = f"Symlink parent directory refused for {label}: {parent}"
            raise RuntimeError(msg)


def _read_text_nofollow(path: Path, *, label: str, max_bytes: int = MAX_RESPONSE_BYTES) -> str:
    """Open path with O_NOFOLLOW, verify regular file, and read bounded UTF-8 text."""
    _reject_symlink_path(path, label=label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"Symlink refused for {label}: {path}"
            raise RuntimeError(msg) from exc
        msg = f"Unable to read {label}: {exc}"
        raise RuntimeError(msg) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"{label} is not a regular file: {path}"
            raise RuntimeError(msg)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                msg = f"{label} exceeds maximum allowed size ({max_bytes} bytes)"
                raise RuntimeError(msg)
            chunks.append(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks).decode("utf-8")


def _write_text_nofollow_atomic(path: Path, content: str, *, label: str) -> None:
    """Atomically write UTF-8 text using O_NOFOLLOW temp creation and symlink checks."""
    _reject_symlink_path(path, label=label)
    path.parent.mkdir(parents=True, exist_ok=True)
    parent_st = os.lstat(path.parent)
    if stat.S_ISLNK(parent_st.st_mode) or not stat.S_ISDIR(parent_st.st_mode):
        msg = f"Invalid parent directory for {label}: {path.parent}"
        raise RuntimeError(msg)
    tmp_path = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, flags, 0o600)
    fd_owned = False
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd_owned = True
        with handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        _reject_symlink_path(path, label=label)
        tmp_path.replace(path)
    except BaseException:
        if not fd_owned:
            os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise


def validate_server_url(raw_url: str) -> str:
    """Require HTTPS URLs (or loopback-only HTTP) with no embedded credentials."""
    clean = raw_url.strip()
    if not clean or _has_surrogates_or_controls(clean):
        msg = "Invalid server URL."
        raise ValueError(msg)
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme not in {"http", "https"}:
        msg = f"Unsupported server URL scheme: {parsed.scheme or '<empty>'}"
        raise ValueError(msg)
    if not parsed.netloc or not parsed.hostname:
        msg = "Server URL must include a hostname."
        raise ValueError(msg)
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        msg = "Server URL must not embed credentials."
        raise ValueError(msg)
    if parsed.query or parsed.fragment:
        msg = "Server URL must not include query or fragment components."
        raise ValueError(msg)
    try:
        _ = parsed.port
    except ValueError as exc:
        msg = "Server URL contains an invalid port."
        raise ValueError(msg) from exc
    host_lower = parsed.hostname.lower().strip("[]")
    if parsed.scheme == "http" and host_lower not in LOOPBACK_HOSTS:
        msg = (
            "Insecure http:// server URL is only allowed for loopback hosts "
            f"(127.0.0.1, localhost, ::1), got: {host_lower}"
        )
        raise ValueError(msg)
    return clean.rstrip("/")


def validate_workspace_slug(raw_workspace: str) -> str:
    """Validate workspace slug against path traversal and URL injection."""
    clean = raw_workspace.strip()
    if not _WORKSPACE_SLUG_RE.fullmatch(clean):
        msg = f"Invalid workspace slug: {clean!r}"
        raise ValueError(msg)
    return clean


def load_api_key() -> str:
    """Load API key strictly from KANBAN_API_KEY_FILE pointer or KANBAN_API_KEY env var."""
    key_file = os.environ.get("KANBAN_API_KEY_FILE", "").strip()
    if key_file:
        if _has_surrogates_or_controls(key_file):
            msg = "Invalid KANBAN_API_KEY_FILE path."
            raise ValueError(msg)
        raw = _read_text_nofollow(
            Path(key_file),
            label="KANBAN_API_KEY_FILE",
            max_bytes=MAX_SECRET_FILE_BYTES,
        ).strip()
        if not raw or _has_surrogates_or_controls(raw) or any(ch.isspace() for ch in raw):
            msg = "KANBAN_API_KEY_FILE must contain a single non-empty key token."
            raise ValueError(msg)
        return raw
    env_key = os.environ.get("KANBAN_API_KEY", "").strip()
    if env_key and (_has_surrogates_or_controls(env_key) or any(ch.isspace() for ch in env_key)):
        msg = "KANBAN_API_KEY contains invalid control or whitespace characters."
        raise ValueError(msg)
    return env_key


def load_mcp_defaults() -> dict[str, str]:
    """Load non-secret target defaults from env or user MCP config (never repo-local settings)."""
    defaults = {
        "server": os.environ.get("KANBAN_SERVER", ""),
        "workspace": os.environ.get("KANBAN_WORKSPACE", ""),
        "project": os.environ.get("KANBAN_PROJECT", ""),
    }
    if MCP_CONFIG_PATH.exists() and not MCP_CONFIG_PATH.is_symlink():
        cfg = json.loads(MCP_CONFIG_PATH.read_text(encoding="utf-8"))
        env = cfg.get("mcpServers", {}).get("kanban", {}).get("env", {})
        for k, env_k in [
            ("server", "KANBAN_SERVER"),
            ("workspace", "KANBAN_WORKSPACE"),
            ("project", "KANBAN_PROJECT"),
        ]:
            if not defaults[k] and env.get(env_k):
                defaults[k] = str(env[env_k])
    if not defaults["server"]:
        defaults["server"] = "https://kanban.hackedyour.info"
    return defaults


def markdown_to_html(md: str) -> str:
    """Render GFM markdown to HTML via sandboxed pandoc."""
    proc = subprocess.run(
        ["/usr/bin/pandoc", "--sandbox", "-f", "gfm", "-t", "html", "--no-highlight"],
        input=md.encode("utf-8"),
        capture_output=True,
        timeout=10,
        check=True,
    )
    return proc.stdout.decode("utf-8").strip() or "<p></p>"


def load_all_tickets() -> tuple[
    dict[str, tuple[dict[str, Any], str]], dict[str, tuple[dict[str, Any], str]], list[list[str]]
]:
    epics: dict[str, tuple[dict[str, Any], str]] = {}
    tickets: dict[str, tuple[dict[str, Any], str]] = {}
    for path in sorted(TICKETS_DIR.glob("KB-*.md")):
        raw = _read_text_nofollow(path, label=path.name)
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
        if not m:
            raise ValueError(f"Missing YAML frontmatter in {path}")
        fm = yaml.safe_load(m.group(1))
        body = m.group(2).strip()
        tid = fm["id"]
        if tid.startswith("KB-E"):
            epics[tid] = (fm, body)
        else:
            tickets[tid] = (fm, body)

    in_deg = {t: len(tickets[t][0].get("depends_on", [])) for t in tickets}
    dependents: dict[str, list[str]] = defaultdict(list)
    for t, (fm, _) in tickets.items():
        for dep in fm.get("depends_on", []):
            if dep not in tickets:
                raise ValueError(f"{t} depends on unknown {dep}")
            dependents[dep].append(t)

    waves: list[list[str]] = []
    ready = sorted([t for t, d in in_deg.items() if d == 0])
    seen = 0
    while ready:
        waves.append(ready)
        seen += len(ready)
        nxt = []
        for u in ready:
            for v in dependents[u]:
                in_deg[v] -= 1
                if in_deg[v] == 0:
                    nxt.append(v)
        ready = sorted(nxt)

    if seen != len(tickets):
        raise ValueError(f"Cycle detected in ticket DAG ({seen}/{len(tickets)})")
    return epics, tickets, waves


def render_final_markdown(
    local_id: str, real_key: str, body: str, mapping: dict[str, dict[str, Any]]
) -> str:
    rendered = body.replace("<TICKET_ID>", real_key)

    def repl_kb(match: re.Match[str]) -> str:
        ref = match.group(0)
        if ref == local_id:
            return f"{real_key} ({local_id})"
        if ref in mapping:
            return f"{mapping[ref]['key']} ({ref})"
        return ref

    rendered = re.sub(r"\bKB-(?:E\d+|P\d+-\d+[ab]?)\b", repl_kb, rendered)
    header = (
        f"> **Architect Spec ID:** `{local_id}` | **Source File:** `docs/tickets/{local_id}.md`\n\n"
    )
    return header + rendered


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all HTTP redirects so x-api-key headers are never forwarded cross-origin."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        del req, fp, headers, newurl
        err_msg = f"HTTP redirect ({code} {msg}) refused for security"
        raise RuntimeError(err_msg)


def _parse_retry_after_seconds(raw_header: str | None, attempt: int) -> float:
    """Parse strict ASCII integer Retry-After capped at MAX_RETRY_AFTER_SECONDS."""
    if raw_header is not None:
        cleaned = raw_header.strip()
        if _ASCII_INT_RE.fullmatch(cleaned):
            if len(cleaned) > 6:
                return MAX_RETRY_AFTER_SECONDS
            return min(MAX_RETRY_AFTER_SECONDS, float(int(cleaned)) + 1.0)
    return min(MAX_RETRY_AFTER_SECONDS, 15.0 * (attempt + 1))


class PlaneClient:
    """Minimal hardened Plane REST API client."""

    def __init__(self, server: str, workspace: str, project_ident: str, api_key: str) -> None:
        safe_server = validate_server_url(server)
        safe_workspace = validate_workspace_slug(workspace)
        self.base = f"{safe_server}/api/v1/workspaces/{safe_workspace}"
        self.project_ident = project_ident
        self.api_key = api_key
        self.project_id: str | None = None
        self.actual_identifier: str = project_ident
        self.states: dict[str, str] = {}
        self.opener = urllib.request.build_opener(NoRedirectHandler())

    def _redact(self, text: str) -> str:
        return redact_secret(text, self.api_key)

    def call(
        self, endpoint: str, method: str = "GET", data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        url = f"{self.base}/{endpoint.lstrip('/')}"
        headers = {
            "x-api-key": self.api_key,
            "Content-Type": "application/json",
            "User-Agent": "KanbanArchitectPublisher/1.0",
        }
        payload = json.dumps(data).encode("utf-8") if data is not None else None
        for attempt in range(12):
            req = urllib.request.Request(url, data=payload, headers=headers, method=method)
            try:
                with self.opener.open(req, timeout=20) as resp:
                    raw_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
                    if len(raw_bytes) > MAX_RESPONSE_BYTES:
                        raise RuntimeError(
                            self._redact(
                                f"Response exceeded {MAX_RESPONSE_BYTES} bytes on {method} {url}"
                            )
                        )
                    raw = raw_bytes.decode("utf-8")
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 11:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    exc.close()
                    wait_s = _parse_retry_after_seconds(retry_after, attempt)
                    print(
                        f"  [rate-limit 429] sleeping {wait_s:.1f}s before retry {attempt + 1}/11...",
                        flush=True,
                    )
                    time.sleep(wait_s)
                    continue
                err_bytes = exc.read(MAX_ERROR_BYTES + 1)
                exc.close()
                err = err_bytes[:MAX_ERROR_BYTES].decode("utf-8", errors="replace")
                msg = self._redact(f"HTTP {exc.code} on {method} {url}: {err}")
                raise RuntimeError(msg) from None
            except urllib.error.URLError as exc:
                msg = self._redact(f"Network error on {method} {url}: {exc.reason}")
                raise RuntimeError(msg) from None
        raise RuntimeError(self._redact(f"Exhausted retries on {method} {url}"))

    def resolve_project_and_states(self) -> None:
        self.project_id = None
        self.actual_identifier = self.project_ident
        res = self.call("projects/")
        for proj in res.get("results", []):
            if (
                proj.get("identifier") == self.project_ident
                or proj.get("name") == self.project_ident
            ):
                self.project_id = proj["id"]
                self.actual_identifier = str(proj["identifier"])
                break
        if not self.project_id:
            avail = [(p.get("identifier"), p.get("name")) for p in res.get("results", [])]
            raise RuntimeError(f"Project '{self.project_ident}' not found. Available: {avail}")
        if self.actual_identifier.strip().upper() == "NETALERTXN":
            self.project_id = None
            raise RuntimeError(
                "ABORTED: Refusing to publish Kanban platform tickets into project 'NETALERTXN'."
            )
        st_res = self.call(f"projects/{self.project_id}/states/")
        for st in st_res.get("results", []):
            self.states[st["name"].strip().lower()] = st["id"]


def update_index_md(mapping: dict[str, dict[str, Any]]) -> None:
    if not INDEX_FILE.exists() and not INDEX_FILE.is_symlink():
        return
    txt = _read_text_nofollow(INDEX_FILE, label="INDEX_FILE")
    for local_id, info in mapping.items():
        key = info["key"]
        txt = re.sub(
            rf"(\| (?:`{re.escape(local_id)}`|\[\`{re.escape(local_id)}\`\]\(\./{re.escape(local_id)}\.md\)) \| )`TBD`",
            rf"\1`{key}`",
            txt,
        )
    _write_text_nofollow_atomic(INDEX_FILE, txt, label="INDEX_FILE")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Bulk-publish drafted Kanban tickets in topological order."
    )
    parser.add_argument("--server", default=None)
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--project", default=None)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate DAG, pandoc HTML rendering, and order without API calls.",
    )
    parser.add_argument(
        "--delay-ms",
        type=int,
        default=1080,
        help="Polite inter-request pacing in ms (Plane limit is 60 req/min).",
    )
    args = parser.parse_args()

    defaults = load_mcp_defaults()
    server = args.server if args.server is not None else defaults["server"]
    workspace = args.workspace if args.workspace is not None else defaults["workspace"]
    project = args.project if args.project is not None else defaults["project"]

    epics, tickets, waves = load_all_tickets()
    ordered_ids = sorted(epics.keys()) + [tid for wave in waves for tid in wave]

    if args.dry_run:
        sample_html = markdown_to_html(tickets["KB-P0-01"][1])
        print(
            f"[DRY-RUN OK] Verified {len(epics)} Epics + {len(tickets)} Tickets "
            f"({len(ordered_ids)} total items across {len(waves)} parallel waves). "
            f"Pandoc HTML check passed ({len(sample_html)} bytes)."
        )
        print(f"Configured target: server={server} workspace={workspace!r} project={project!r}")
        if project.strip().upper() == "NETALERTXN":
            print(
                "NOTE: Target project is still 'NETALERTXN' - repoint "
                "KANBAN_WORKSPACE/KANBAN_PROJECT before live run."
            )
        return 0

    try:
        api_key = load_api_key()
        safe_server = validate_server_url(server)
        safe_workspace = validate_workspace_slug(workspace) if workspace else ""
    except (ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if not safe_workspace or not project or not api_key:
        print(
            "ERROR: --workspace, --project, and KANBAN_API_KEY (or KANBAN_API_KEY_FILE) "
            "are required.",
            file=sys.stderr,
        )
        return 2
    if project.strip().upper() == "NETALERTXN":
        print(
            "ABORTED: Refusing to publish Kanban platform tickets into project 'NETALERTXN'.",
            file=sys.stderr,
        )
        return 2

    mapping: dict[str, dict[str, Any]] = (
        json.loads(_read_text_nofollow(MAPPING_FILE, label="MAPPING_FILE"))
        if (MAPPING_FILE.exists() or MAPPING_FILE.is_symlink())
        else {}
    )
    client = PlaneClient(safe_server, safe_workspace, project, api_key)
    try:
        client.resolve_project_and_states()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if client.actual_identifier.strip().upper() == "NETALERTXN":
        print(
            "ABORTED: Refusing to publish Kanban platform tickets into project 'NETALERTXN'.",
            file=sys.stderr,
        )
        return 2
    backlog_state = client.states.get("backlog") or next(iter(client.states.values()), None)

    last_seq = max(
        (
            int(info["key"].rsplit("-", 1)[-1])
            for info in mapping.values()
            if "-" in info.get("key", "")
        ),
        default=0,
    )

    for idx, local_id in enumerate(ordered_ids, 1):
        if local_id in mapping:
            continue

        fm, body = epics[local_id] if local_id in epics else tickets[local_id]
        title = fm["title"]
        state_id = client.states.get(str(fm.get("state", "Backlog")).lower(), backlog_state)
        predicted_key = (
            f"{client.actual_identifier}-{last_seq + 1}" if last_seq > 0 else "<TICKET_ID>"
        )
        initial_md = render_final_markdown(local_id, predicted_key, body, mapping)
        create_payload: dict[str, Any] = {
            "name": title,
            "description_html": markdown_to_html(initial_md),
        }
        if state_id:
            create_payload["state"] = state_id
        epic_id = fm.get("epic")
        if epic_id and epic_id in mapping:
            create_payload["parent"] = mapping[epic_id]["uuid"]

        created = client.call(
            f"projects/{client.project_id}/issues/", method="POST", data=create_payload
        )
        actual_seq = int(created["sequence_id"])
        last_seq = actual_seq
        real_key = f"{client.actual_identifier}-{actual_seq}"
        issue_uuid = created["id"]
        mapping[local_id] = {"key": real_key, "uuid": issue_uuid, "title": title}

        if real_key != predicted_key:
            time.sleep(args.delay_ms / 1000.0)
            final_md = render_final_markdown(local_id, real_key, body, mapping)
            client.call(
                f"projects/{client.project_id}/issues/{issue_uuid}/",
                method="PATCH",
                data={"description_html": markdown_to_html(final_md)},
            )
        _write_text_nofollow_atomic(
            MAPPING_FILE,
            json.dumps(mapping, indent=2, sort_keys=True) + "\n",
            label="MAPPING_FILE",
        )
        print(f"[{idx}/{len(ordered_ids)}] CREATED {local_id} -> {real_key}: {title}", flush=True)
        time.sleep(args.delay_ms / 1000.0)

    # Final pass: update Epic descriptions so child tables show their newly created board keys too
    for eid in sorted(epics.keys()):
        fm, body = epics[eid]
        info = mapping[eid]
        final_md = render_final_markdown(eid, info["key"], body, mapping)
        client.call(
            f"projects/{client.project_id}/issues/{info['uuid']}/",
            method="PATCH",
            data={"description_html": markdown_to_html(final_md)},
        )
        time.sleep(args.delay_ms / 1000.0)

    update_index_md(mapping)
    print(f"COMPLETE: Published {len(mapping)} items and updated {INDEX_FILE}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
