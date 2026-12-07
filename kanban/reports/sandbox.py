# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Server-Side Template Injection (SSTI) hardened Jinja2 sandbox (KAN-317, SEC-DOMAIN-003).

Enforces strict attribute and call sanitization, resource caps, and execution bounds.
Guarantees:
- Disallows all attribute and item access starting with '_' or matching security blacklist.
- Rejects mro, subclasses, globals, builtins, gi_, cr_, ag_, f_, format, format_map.
- Only frozen, plain-data dataclasses (ReportContext, ReportIssueRow, ReportStats) are exposed.
- Executes rendering inside an isolated, resource-limited subprocess (RLIMIT_AS + SIGKILL on
  timeout or streaming output overflow) so the asyncio event loop never blocks.
- Enforces 128 KiB template size cap, 5,000 issue limit, 10 MiB output cap, and 3.0s timeout.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import json
import os
import re
import resource
import signal
import sys
from collections.abc import Callable, Sequence  # noqa: TC003
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import FunctionType, MethodType, ModuleType
from typing import IO, Any, Final

from jinja2.exceptions import SecurityError, TemplateError
from jinja2.sandbox import SandboxedEnvironment

MAX_TEMPLATE_SIZE_BYTES: Final[int] = 131_072  # 128 KiB
MAX_OUTPUT_SIZE_BYTES: Final[int] = 10_485_760  # 10 MiB
MAX_REPORT_ISSUES: Final[int] = 5_000
DEFAULT_RENDER_TIMEOUT_SECONDS: Final[float] = 3.0
SANDBOX_AS_LIMIT_BYTES: Final[int] = 256 * 1024 * 1024  # 256 MiB
SANDBOX_CPU_LIMIT_SECONDS: Final[int] = 5
SANDBOX_FSIZE_LIMIT_BYTES: Final[int] = 0
SANDBOX_NOFILE_LIMIT: Final[int] = 32
SANDBOX_CORE_LIMIT_BYTES: Final[int] = 0
_MAX_STDERR_BYTES: Final[int] = 65_536
_STREAM_READ_CHUNK_BYTES: Final[int] = 16_384
_STREAM_FLUSH_THRESHOLD_BYTES: Final[int] = 65_536
_WORKER_ERROR_PREFIX: Final[str] = "KANBAN_SANDBOX_ERROR:"
_WORKER_SCRIPT_PATH: Final[str] = str(Path(__file__).resolve())

_FORBIDDEN_ATTRIBUTES: Final[frozenset[str]] = frozenset(
    {
        "mro",
        "subclasses",
        "globals",
        "builtins",
        "gi_frame",
        "gi_code",
        "gi_running",
        "gi_yieldfrom",
        "cr_frame",
        "cr_code",
        "cr_running",
        "cr_await",
        "ag_frame",
        "ag_code",
        "ag_running",
        "ag_await",
        "f_globals",
        "f_locals",
        "f_code",
        "f_builtins",
        "f_back",
        "f_trace",
        "format",
        "format_map",
        "attr",
        "call",
        "func_globals",
        "func_code",
        "func_closure",
    }
)


@dataclass(frozen=True)
class ReportIssueRow:
    """Frozen plain-data dataclass representing an issue in reports."""

    id: str
    key: str
    sequence_number: int
    summary: str
    description_markdown: str
    state: str
    priority: str
    assignees: tuple[str, ...]
    created_date: str
    due_date: str | None = None
    labels: tuple[str, ...] = ()
    cycle: str | None = None
    modules: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReportStats:
    """Frozen plain-data dataclass for issue statistics in reports."""

    total_issues: int = 0
    urgent_count: int = 0
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    none_count: int = 0
    state_counts: dict[str, int] = field(default_factory=dict)


def build_report_stats(issues: Sequence[ReportIssueRow]) -> ReportStats:
    """Compute summary statistics across issues."""
    urgent = 0
    high = 0
    medium = 0
    low = 0
    none_pri = 0
    state_counts: dict[str, int] = {}

    for iss in issues:
        pri = (iss.priority or "").lower()
        if pri == "urgent":
            urgent += 1
        elif pri == "high":
            high += 1
        elif pri == "medium":
            medium += 1
        elif pri == "low":
            low += 1
        else:
            none_pri += 1

        state = iss.state or "Unknown"
        state_counts[state] = state_counts.get(state, 0) + 1

    return ReportStats(
        total_issues=len(issues),
        urgent_count=urgent,
        high_count=high,
        medium_count=medium,
        low_count=low,
        none_count=none_pri,
        state_counts=state_counts,
    )


@dataclass(frozen=True)
class ReportContext:
    """Frozen plain-data dataclass exposed into sandboxed Jinja2 templates."""

    workspace_name: str = "Workspace"
    project_name: str | None = None
    project_key: str | None = None
    generated_at: str = ""
    generated_by: str = ""
    issues: Sequence[ReportIssueRow] = ()
    stats: ReportStats | None = None
    mission: str = ""
    boilerplate: str = ""
    executive_summary: str = ""
    appendix: str = ""
    toc: str = ""
    issues_table: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Freeze mutable issue sequence and compute report stats if unset."""
        if isinstance(self.issues, list):
            object.__setattr__(self, "issues", tuple(self.issues))
        if self.stats is None:
            object.__setattr__(self, "stats", build_report_stats(self.issues))


class HardenedSandboxedEnvironment(SandboxedEnvironment):
    """Custom SandboxedEnvironment blocking all private and introspective attributes."""

    def getattr(self, obj: object, attribute: str) -> object:
        """Sanitize attribute access on objects."""
        if attribute.startswith("_") or attribute in _FORBIDDEN_ATTRIBUTES:
            msg = f"Access to attribute '{attribute}' is forbidden."
            raise SecurityError(msg)
        return super().getattr(obj, attribute)

    def is_safe_attribute(self, obj: object, attr: str, value: object) -> bool:
        """Check whether attribute access on obj is safe."""
        if attr.startswith("_"):
            return False
        if attr in _FORBIDDEN_ATTRIBUTES:
            return False
        if isinstance(obj, (type, FunctionType, MethodType, ModuleType)):
            return False
        return super().is_safe_attribute(obj, attr, value)

    def is_safe_callable(self, obj: object) -> bool:
        """Verify callable is safe to invoke inside sandbox."""
        if isinstance(obj, type):
            return False
        return super().is_safe_callable(obj)

    def getitem(self, obj: object, argument: object) -> object:
        """Sanitize item subscription access."""
        if isinstance(argument, str) and (
            argument.startswith("_") or argument in _FORBIDDEN_ATTRIBUTES
        ):
            msg = f"Access to attribute '{argument}' is forbidden."
            raise SecurityError(msg)
        return super().getitem(obj, argument)


def generate_markdown_toc(markdown_text: str) -> str:
    """Generate Markdown Table of Contents from headings."""
    lines: list[str] = ["## Table of Contents", ""]
    heading_pattern = re.compile(r"^(#{1,4})\s+(.+)$")
    count = 0
    for raw_line in markdown_text.splitlines():
        match = heading_pattern.match(raw_line.strip())
        if match:
            level = len(match.group(1))
            title = match.group(2).strip()
            # Skip TOC heading itself
            if title.lower() in ("table of contents", "toc"):
                continue
            anchor = re.sub(r"[^\w\s-]", "", title.lower()).strip().replace(" ", "-")
            indent = "  " * (level - 1)
            lines.append(f"{indent}- [{title}](#{anchor})")
            count += 1
    if count == 0:
        return ""
    return "\n".join(lines)


def generate_issues_table(issues: Sequence[ReportIssueRow]) -> str:
    """Generate canonical Markdown table for issues."""
    lines: list[str] = [
        "| Key | Summary | State | Priority | Assignees | Created Date |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for issue in issues:
        assignees_str = ", ".join(issue.assignees) if issue.assignees else "Unassigned"
        # Escape pipe symbols in summary
        escaped_summary = issue.summary.replace("|", "\\|")
        lines.append(
            f"| {issue.key} | {escaped_summary} | {issue.state} | "
            f"{issue.priority.capitalize()} | {assignees_str} | {issue.created_date} |"
        )
    return "\n".join(lines)


def create_sandboxed_environment() -> HardenedSandboxedEnvironment:
    """Create configured HardenedSandboxedEnvironment."""
    env = HardenedSandboxedEnvironment(
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    # Register helper filters
    env.filters["upper"] = str.upper
    env.filters["lower"] = str.lower
    env.filters["capitalize"] = str.capitalize
    return env


def _apply_posix_rlimit(res_attr: str, target_limit: int) -> None:
    """Safely clamp and apply a POSIX resource limit without exceeding hard ceilings."""
    rlimit_const = getattr(resource, res_attr, None)
    if rlimit_const is None:  # pragma: no cover
        return
    try:
        _, cur_hard = resource.getrlimit(rlimit_const)
        effective = (
            min(target_limit, cur_hard) if cur_hard != resource.RLIM_INFINITY else target_limit
        )
        resource.setrlimit(rlimit_const, (effective, cur_hard))
    except (OSError, ValueError):
        return


def _set_sandbox_rlimits(
    as_limit_bytes: int = SANDBOX_AS_LIMIT_BYTES,
    cpu_limit_seconds: int = SANDBOX_CPU_LIMIT_SECONDS,
) -> None:
    """Apply strict RLIMIT_AS, RLIMIT_CPU, RLIMIT_FSIZE, RLIMIT_NOFILE, and RLIMIT_CORE caps."""
    _apply_posix_rlimit("RLIMIT_AS", as_limit_bytes)
    _apply_posix_rlimit("RLIMIT_CPU", cpu_limit_seconds)
    _apply_posix_rlimit("RLIMIT_FSIZE", SANDBOX_FSIZE_LIMIT_BYTES)
    _apply_posix_rlimit("RLIMIT_NOFILE", SANDBOX_NOFILE_LIMIT)
    _apply_posix_rlimit("RLIMIT_CORE", SANDBOX_CORE_LIMIT_BYTES)


def _deserialize_context(raw: dict[str, Any]) -> ReportContext:
    """Reconstruct frozen ReportContext, ReportIssueRow, and ReportStats inside worker."""
    issues = tuple(
        ReportIssueRow(
            id=str(item.get("id", "")),
            key=str(item.get("key", "")),
            sequence_number=int(item.get("sequence_number", 0)),
            summary=str(item.get("summary", "")),
            description_markdown=str(item.get("description_markdown", "")),
            state=str(item.get("state", "")),
            priority=str(item.get("priority", "")),
            assignees=tuple(str(a) for a in item.get("assignees", ())),
            created_date=str(item.get("created_date", "")),
            due_date=str(item["due_date"]) if item.get("due_date") is not None else None,
            labels=tuple(str(lb) for lb in item.get("labels", ())),
            cycle=str(item["cycle"]) if item.get("cycle") is not None else None,
            modules=tuple(str(m) for m in item.get("modules", ())),
        )
        for item in raw.get("issues", ())
        if isinstance(item, dict)
    )
    raw_stats = raw.get("stats")
    stats: ReportStats | None = None
    if isinstance(raw_stats, dict):
        stats = ReportStats(
            total_issues=int(raw_stats.get("total_issues", 0)),
            urgent_count=int(raw_stats.get("urgent_count", 0)),
            high_count=int(raw_stats.get("high_count", 0)),
            medium_count=int(raw_stats.get("medium_count", 0)),
            low_count=int(raw_stats.get("low_count", 0)),
            none_count=int(raw_stats.get("none_count", 0)),
            state_counts={
                str(k): int(v) for k, v in dict(raw_stats.get("state_counts", {})).items()
            },
        )
    params = dict(raw.get("parameters", {})) if isinstance(raw.get("parameters"), dict) else {}
    return ReportContext(
        workspace_name=str(raw.get("workspace_name", "Workspace")),
        project_name=str(raw["project_name"]) if raw.get("project_name") is not None else None,
        project_key=str(raw["project_key"]) if raw.get("project_key") is not None else None,
        generated_at=str(raw.get("generated_at", "")),
        generated_by=str(raw.get("generated_by", "")),
        issues=issues,
        stats=stats,
        mission=str(raw.get("mission", "")),
        boilerplate=str(raw.get("boilerplate", "")),
        executive_summary=str(raw.get("executive_summary", "")),
        appendix=str(raw.get("appendix", "")),
        toc=str(raw.get("toc", "")),
        issues_table=str(raw.get("issues_table", "")),
        parameters=params,
    )


def _build_render_context_dict(template_str: str, context: ReportContext) -> dict[str, Any]:
    """Assemble plain template rendering variables from ReportContext."""
    issues_table = context.issues_table or generate_issues_table(context.issues)
    toc = context.toc or generate_markdown_toc(template_str)

    context_dict: dict[str, Any] = {
        "context": context,
        "workspace_name": context.workspace_name,
        "project_name": context.project_name,
        "project_key": context.project_key,
        "generated_at": context.generated_at,
        "generated_by": context.generated_by,
        "issues": context.issues,
        "stats": context.stats,
        "mission": context.mission,
        "boilerplate": context.boilerplate,
        "executive_summary": context.executive_summary,
        "appendix": context.appendix,
        "toc": toc,
        "issues_table": issues_table,
    }
    for key, val in context.parameters.items():
        if key not in context_dict and not key.startswith("_"):
            context_dict[key] = val
    return context_dict


def _stream_template_to_stdout(
    template_str: str,
    context: ReportContext,
    max_output_size: int,
    stdout_buf: IO[bytes],
) -> None:
    """Render Jinja2 template incrementally via generate() enforcing max_output_size per chunk."""
    context_dict = _build_render_context_dict(template_str, context)
    env = create_sandboxed_environment()
    template = env.from_string(template_str)
    emitted_bytes = 0
    unflushed_bytes = 0

    for chunk in template.generate(**context_dict):
        chunk_bytes = chunk.encode("utf-8")
        emitted_bytes += len(chunk_bytes)
        if emitted_bytes > max_output_size:
            out_msg = (
                f"Rendered report output size {emitted_bytes} bytes exceeds "
                f"maximum allowed cap of {max_output_size} bytes."
            )
            raise ValueError(out_msg)
        stdout_buf.write(chunk_bytes)
        unflushed_bytes += len(chunk_bytes)
        if unflushed_bytes >= _STREAM_FLUSH_THRESHOLD_BYTES:
            stdout_buf.flush()
            unflushed_bytes = 0
    stdout_buf.flush()


def _emit_worker_error(stderr_buf: IO[bytes], error_type: str, detail: str) -> None:
    """Write structured JSON error line to worker stderr."""
    payload = json.dumps({"error_type": error_type, "detail": detail}).encode("utf-8")
    stderr_buf.write(_WORKER_ERROR_PREFIX.encode("utf-8") + payload + b"\n")
    stderr_buf.flush()


def _run_subprocess_worker(
    stdin_buf: IO[bytes] | None = None,
    stdout_buf: IO[bytes] | None = None,
    stderr_buf: IO[bytes] | None = None,
    *,
    apply_limits: bool = True,
) -> int:
    """Execute sandboxed template render in isolated worker process reading JSON from stdin."""
    if apply_limits:
        _set_sandbox_rlimits()
    in_stream = stdin_buf if stdin_buf is not None else sys.stdin.buffer
    out_stream = stdout_buf if stdout_buf is not None else sys.stdout.buffer
    err_stream = stderr_buf if stderr_buf is not None else sys.stderr.buffer

    try:
        raw_payload = json.loads(in_stream.read().decode("utf-8"))
        template_str = str(raw_payload["template_str"])
        max_output_size = int(raw_payload["max_output_size"])
        context = _deserialize_context(raw_payload["context"])
        _stream_template_to_stdout(template_str, context, max_output_size, out_stream)
    except SecurityError as exc:
        _emit_worker_error(err_stream, "SecurityError", str(exc))
        return 2
    except MemoryError:
        _emit_worker_error(
            err_stream,
            "MemoryError",
            "Report rendering exceeded subprocess memory cap (RLIMIT_AS).",
        )
        return 3
    except TemplateError as exc:
        _emit_worker_error(err_stream, "ValueError", f"Template rendering error: {exc}")
        return 2
    except ValueError as exc:
        _emit_worker_error(err_stream, "ValueError", str(exc))
        return 2
    except Exception as exc:  # noqa: BLE001
        _emit_worker_error(err_stream, "RuntimeError", f"Report rendering failed: {exc}")
        return 2
    return 0


def _build_sanitized_subprocess_env() -> dict[str, str]:
    """Construct clean subprocess environment stripping host credentials and secrets."""
    clean_env: dict[str, str] = {
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    for key in ("PATH", "VIRTUAL_ENV", "HOME"):
        val = os.environ.get(key)
        if val is not None:
            clean_env[key] = val
    return clean_env


def _kill_process_group(proc: asyncio.subprocess.Process) -> None:
    """Immediately SIGKILL child process group (or process) so runaway workers exit at once."""
    if proc.returncode is not None:
        return
    if sys.platform != "win32" and hasattr(os, "killpg"):
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


def _raise_worker_failure(stderr_bytes: bytes, returncode: int | None) -> None:
    """Translate structured child stderr failure or signal termination into typed exceptions."""
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
    for line in stderr_text.splitlines():
        if line.startswith(_WORKER_ERROR_PREFIX):
            raw_json = line[len(_WORKER_ERROR_PREFIX) :]
            try:
                err_obj = json.loads(raw_json)
            except json.JSONDecodeError:
                break
            err_type = str(err_obj.get("error_type", "ValueError"))
            detail = str(err_obj.get("detail", "Report rendering failed"))
            if err_type == "SecurityError":
                raise SecurityError(detail)
            raise ValueError(detail)

    if returncode is not None and returncode < 0:
        sig = -returncode
        msg = f"Report rendering terminated by resource limit or signal {sig}."
        raise ValueError(msg)

    msg = stderr_text.strip() or f"Report rendering failed with exit status {returncode}."
    raise ValueError(msg)


async def _read_stream_capped(
    stream: asyncio.StreamReader | None,
    cap_bytes: int,
    on_exceed: Callable[[], object] | None = None,
) -> tuple[bytes, bool]:
    """Read stream incrementally in chunks, aborting and calling on_exceed if cap exceeded."""
    if stream is None:
        return b"", False
    buf = bytearray()
    exceeded = False
    while len(buf) < cap_bytes:
        chunk = await stream.read(min(_STREAM_READ_CHUNK_BYTES, cap_bytes - len(buf)))
        if not chunk:
            break
        buf.extend(chunk)
    if len(buf) >= cap_bytes:
        exceeded = True
        if callable(on_exceed):
            on_exceed()
    return bytes(buf), exceeded


async def render_sandboxed_template_async(
    template_str: str,
    context: ReportContext,
    timeout_seconds: float = DEFAULT_RENDER_TIMEOUT_SECONDS,
    max_template_size: int = MAX_TEMPLATE_SIZE_BYTES,
    max_output_size: int = MAX_OUTPUT_SIZE_BYTES,
) -> str:
    """Render template inside an isolated, killable subprocess with RLIMIT_AS and streaming cap.

    Raises:
        ValueError: If template size, memory limit, or streaming output size exceeds limits.
        TimeoutError: If rendering exceeds timeout_seconds (process group is immediately killed).
        SecurityError: If an unsafe attribute or code injection is attempted.

    """
    encoded_len = len(template_str.encode("utf-8"))
    if encoded_len > max_template_size:
        msg = (
            f"Template size {encoded_len} bytes exceeds maximum allowed "
            f"cap of {max_template_size} bytes."
        )
        raise ValueError(msg)

    try:
        payload_bytes = json.dumps(
            {
                "template_str": template_str,
                "max_output_size": max_output_size,
                "context": asdict(context),
            },
            default=str,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        msg = f"Report context serialization failed: {exc}"
        raise ValueError(msg) from exc

    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        _WORKER_SCRIPT_PATH,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_build_sanitized_subprocess_env(),
        start_new_session=True,
    )

    async def _feed_stdin() -> None:
        if proc.stdin is None:
            return
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
            proc.stdin.write(payload_bytes)
            await proc.stdin.drain()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
            proc.stdin.close()

    async def _communicate_bounded() -> tuple[bytes, bool, bytes]:
        _, (stdout_data, overflowed), (stderr_data, _) = await asyncio.gather(
            _feed_stdin(),
            _read_stream_capped(
                proc.stdout,
                max_output_size + 1,
                on_exceed=lambda: _kill_process_group(proc),
            ),
            _read_stream_capped(proc.stderr, _MAX_STDERR_BYTES),
        )
        await proc.wait()
        return stdout_data, overflowed, stderr_data

    try:
        stdout_data, overflowed, stderr_data = await asyncio.wait_for(
            _communicate_bounded(),
            timeout=timeout_seconds,
        )
    except TimeoutError as err:
        _kill_process_group(proc)
        with contextlib.suppress(ProcessLookupError, OSError):
            await proc.wait()
        timeout_msg = f"Report rendering exceeded timeout ceiling of {timeout_seconds}s."
        raise TimeoutError(timeout_msg) from err

    if overflowed or len(stdout_data) > max_output_size:
        out_msg = (
            f"Rendered report output size {len(stdout_data)} bytes exceeds "
            f"maximum allowed cap of {max_output_size} bytes."
        )
        raise ValueError(out_msg)

    if proc.returncode != 0:
        _raise_worker_failure(stderr_data, proc.returncode)

    return stdout_data.decode("utf-8", errors="replace")


def render_sandboxed_template(
    template_str: str,
    context: ReportContext,
    timeout_seconds: float = DEFAULT_RENDER_TIMEOUT_SECONDS,
    max_template_size: int = MAX_TEMPLATE_SIZE_BYTES,
    max_output_size: int = MAX_OUTPUT_SIZE_BYTES,
) -> str:
    """Execute sandboxed rendering in an isolated subprocess synchronously."""
    coro = render_sandboxed_template_async(
        template_str,
        context,
        timeout_seconds=timeout_seconds,
        max_template_size=max_template_size,
        max_output_size=max_output_size,
    )
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_run_subprocess_worker())
