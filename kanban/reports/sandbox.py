# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Server-Side Template Injection (SSTI) hardened Jinja2 sandbox (KAN-317, SEC-DOMAIN-003).

Enforces strict attribute and call sanitization, resource caps, and execution bounds.
Guarantees:
- Disallows all attribute and item access starting with '_' or matching security blacklist.
- Rejects mro, subclasses, globals, builtins, gi_, cr_, ag_, f_, format, format_map.
- Only frozen, plain-data dataclasses (ReportContext, ReportIssueRow, ReportStats) are exposed.
- Executes rendering inside an isolated, resource-limited subprocess (fail-closed POSIX rlimits
  + SIGKILL process group on timeout, cancellation, or streaming output overflow) gated by a
  per-event-loop bounded semaphore so the asyncio event loop never blocks or exhausts workers.
- Enforces 128 KiB UTF-8 template size cap, AST depth/node caps, 64 KiB serialized parameters
  cap, 5,000 issue limit, 10 MiB output cap, and 3.0s timeout.
- Scrubs worker stderr with scrub_text and emits generic errors for unexpected runtime failures.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import json
import logging
import os
import re
import resource
import signal
import sys
import weakref
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import FunctionType, MethodType, ModuleType
from typing import IO, TYPE_CHECKING, Any, Final

from jinja2.exceptions import SecurityError, TemplateError
from jinja2.sandbox import SandboxedEnvironment

from kanban.security.scrubber import scrub_text

if TYPE_CHECKING:
    from jinja2 import nodes

logger = logging.getLogger(__name__)

MAX_TEMPLATE_SIZE_BYTES: Final[int] = 131_072  # 128 KiB
MAX_OUTPUT_SIZE_BYTES: Final[int] = 10_485_760  # 10 MiB
MAX_REPORT_ISSUES: Final[int] = 5_000
MAX_TEMPLATE_AST_DEPTH: Final[int] = 64
MAX_TEMPLATE_AST_NODES: Final[int] = 5_000
MAX_PARAMETERS_SIZE_BYTES: Final[int] = 65_536  # 64 KiB
MAX_PARAMETERS_DEPTH: Final[int] = 16
MAX_PARAMETERS_NODES: Final[int] = 2_000
MAX_CONCURRENT_RENDERS: Final[int] = 4
DEFAULT_RENDER_TIMEOUT_SECONDS: Final[float] = 3.0
DEFAULT_RENDER_QUEUE_TIMEOUT_SECONDS: Final[float] = 2.0
SANDBOX_AS_LIMIT_BYTES: Final[int] = 256 * 1024 * 1024  # 256 MiB
SANDBOX_CPU_LIMIT_SECONDS: Final[int] = 5
SANDBOX_FSIZE_LIMIT_BYTES: Final[int] = 0
SANDBOX_NOFILE_LIMIT: Final[int] = 32
SANDBOX_CORE_LIMIT_BYTES: Final[int] = 0
_MAX_STDERR_BYTES: Final[int] = 65_536
_MAX_ERROR_DETAIL_CHARS: Final[int] = 500
_STREAM_READ_CHUNK_BYTES: Final[int] = 16_384
_STREAM_FLUSH_THRESHOLD_BYTES: Final[int] = 65_536
_WORKER_ERROR_PREFIX: Final[str] = "KANBAN_SANDBOX_ERROR:"
_WORKER_SCRIPT_PATH: Final[str] = str(Path(__file__).resolve())
_RE_INTERNAL_LEAK: Final[re.Pattern[str]] = re.compile(
    r"(?:Traceback \(most recent call last\):|File \"[^\"]+\", line \d+|"
    r"/(?:home|root|var|etc|usr|opt|tmp|app|srv|run)/[^\s'\":,)]+)"
)
_RENDER_SEMAPHORES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


class ReportRenderBusyError(RuntimeError):
    """Raised when the per-event-loop report subprocess pool is saturated."""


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


def _get_render_semaphore(
    loop: asyncio.AbstractEventLoop | None = None,
) -> asyncio.Semaphore:
    """Return the per-event-loop bounded semaphore guarding report subprocesses."""
    active_loop = loop if loop is not None else asyncio.get_running_loop()
    sem = _RENDER_SEMAPHORES.get(active_loop)
    if sem is None:
        sem = asyncio.Semaphore(MAX_CONCURRENT_RENDERS)
        _RENDER_SEMAPHORES[active_loop] = sem
    return sem


def _validate_ast_bounds(
    ast_node: nodes.Node,
    *,
    max_depth: int = MAX_TEMPLATE_AST_DEPTH,
    max_nodes: int = MAX_TEMPLATE_AST_NODES,
) -> None:
    """Validate Jinja2 AST nesting depth and node count iteratively."""
    stack: list[tuple[nodes.Node, int]] = [(ast_node, 0)]
    node_count = 0
    while stack:
        current, depth = stack.pop()
        node_count += 1
        if node_count > max_nodes:
            msg = f"Template AST node count exceeds maximum allowed limit of {max_nodes}."
            raise ValueError(msg)
        if depth > max_depth:
            msg = f"Template AST nesting depth exceeds maximum allowed limit of {max_depth}."
            raise ValueError(msg)
        stack.extend((child, depth + 1) for child in current.iter_child_nodes())


def validate_template_syntax(
    template_str: str,
    *,
    max_template_size: int = MAX_TEMPLATE_SIZE_BYTES,
    max_ast_depth: int = MAX_TEMPLATE_AST_DEPTH,
    max_ast_nodes: int = MAX_TEMPLATE_AST_NODES,
) -> None:
    """Validate template UTF-8 byte cap, Jinja2 syntax, and AST depth/node bounds."""
    encoded_len = len(template_str.encode("utf-8"))
    if encoded_len > max_template_size:
        msg = (
            f"Template size {encoded_len} bytes exceeds maximum allowed "
            f"cap of {max_template_size} bytes."
        )
        raise ValueError(msg)

    env = create_sandboxed_environment()
    try:
        ast_node = env.parse(template_str)
    except RecursionError as exc:
        msg = f"Template AST nesting depth exceeds maximum allowed limit of {max_ast_depth}."
        raise ValueError(msg) from exc

    _validate_ast_bounds(ast_node, max_depth=max_ast_depth, max_nodes=max_ast_nodes)


async def validate_template_syntax_async(
    template_str: str,
    *,
    max_template_size: int = MAX_TEMPLATE_SIZE_BYTES,
    max_ast_depth: int = MAX_TEMPLATE_AST_DEPTH,
    max_ast_nodes: int = MAX_TEMPLATE_AST_NODES,
) -> None:
    """Validate template UTF-8 byte size, syntax, and AST bounds off the event loop."""
    encoded_len = len(template_str.encode("utf-8"))
    if encoded_len > max_template_size:
        msg = (
            f"Template size {encoded_len} bytes exceeds maximum allowed "
            f"cap of {max_template_size} bytes."
        )
        raise ValueError(msg)
    await asyncio.to_thread(
        validate_template_syntax,
        template_str,
        max_template_size=max_template_size,
        max_ast_depth=max_ast_depth,
        max_ast_nodes=max_ast_nodes,
    )


def _raise_limit_exceeded(label: str, detail: str) -> None:
    """Raise a standardized ValueError for report payload bound violations."""
    msg = f"Report {label} {detail}"
    raise ValueError(msg)


def _check_json_structure(
    value: Any,  # noqa: ANN401
    *,
    label: str,
    max_bytes: int,
    max_depth: int,
    max_nodes: int,
) -> None:
    """Walk JSON-like input iteratively to reject deep, wide, or oversized structures early."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    node_count = 0
    estimated_bytes = 0
    cap_msg = f"size exceeds maximum allowed cap of {max_bytes} bytes."
    node_msg = f"node count exceeds maximum allowed limit of {max_nodes}."

    while stack:
        current, depth = stack.pop()
        node_count += 1
        if node_count > max_nodes:
            _raise_limit_exceeded(label, node_msg)
        if depth > max_depth:
            _raise_limit_exceeded(
                label, f"nesting depth exceeds maximum allowed limit of {max_depth}."
            )

        if isinstance(current, str):
            if len(current) > max_bytes:
                _raise_limit_exceeded(label, cap_msg)
            estimated_bytes += len(current.encode("utf-8")) + 2
        elif isinstance(current, Mapping):
            estimated_bytes += _push_mapping_entries(
                stack,
                current,
                depth,
                label=label,
                max_bytes=max_bytes,
                max_nodes=max_nodes,
                node_count=node_count,
                estimated_bytes=estimated_bytes,
            )
        elif isinstance(current, (list, tuple)):
            estimated_bytes += _push_sequence_items(
                stack,
                current,
                depth,
                label=label,
                max_nodes=max_nodes,
                node_count=node_count,
            )
        else:
            estimated_bytes += 8

        if estimated_bytes > max_bytes:
            _raise_limit_exceeded(label, cap_msg)


def _push_sequence_items(  # noqa: PLR0913
    stack: list[tuple[Any, int]],
    seq: list[Any] | tuple[Any, ...],
    depth: int,
    *,
    label: str,
    max_nodes: int,
    node_count: int,
) -> int:
    """Validate sequence width and push child elements onto traversal stack."""
    node_msg = f"node count exceeds maximum allowed limit of {max_nodes}."
    for item in seq:
        if node_count + len(stack) >= max_nodes:
            _raise_limit_exceeded(label, node_msg)
        stack.append((item, depth + 1))
    return 2


def _push_mapping_entries(  # noqa: PLR0913
    stack: list[tuple[Any, int]],
    mapping: Mapping[Any, Any],
    depth: int,
    *,
    label: str,
    max_bytes: int,
    max_nodes: int,
    node_count: int,
    estimated_bytes: int,
) -> int:
    """Validate mapping keys and push child values onto traversal stack."""
    delta = 2
    cap_msg = f"size exceeds maximum allowed cap of {max_bytes} bytes."
    node_msg = f"node count exceeds maximum allowed limit of {max_nodes}."
    for key, val in mapping.items():
        key_str = str(key)
        if len(key_str) > max_bytes:
            _raise_limit_exceeded(label, cap_msg)
        delta += len(key_str.encode("utf-8")) + 4
        if estimated_bytes + delta > max_bytes:
            _raise_limit_exceeded(label, cap_msg)
        if node_count + len(stack) >= max_nodes:
            _raise_limit_exceeded(label, node_msg)
        stack.append((val, depth + 1))
    return delta


def _check_json_encoded_size(value: Any, *, label: str, max_bytes: int) -> None:  # noqa: ANN401
    """Stream JSON encoding chunk-by-chunk and abort as soon as UTF-8 bytes exceed max_bytes."""
    encoder = json.JSONEncoder(default=str)
    encoded_bytes = 0
    try:
        for chunk in encoder.iterencode(value):
            encoded_bytes += len(chunk.encode("utf-8"))
            if encoded_bytes > max_bytes:
                _raise_limit_exceeded(
                    label, f"size exceeds maximum allowed cap of {max_bytes} bytes."
                )
    except (TypeError, ValueError) as exc:
        if "exceeds maximum allowed" in str(exc):
            raise
        msg = f"Report {label} serialization failed."
        raise ValueError(msg) from exc


def validate_json_payload_size(
    value: Any,  # noqa: ANN401
    *,
    label: str = "parameters",
    max_bytes: int = MAX_PARAMETERS_SIZE_BYTES,
    max_depth: int = MAX_PARAMETERS_DEPTH,
    max_nodes: int = MAX_PARAMETERS_NODES,
) -> None:
    """Enforce depth, node-count, and UTF-8 JSON size caps without materializing large buffers."""
    _check_json_structure(
        value, label=label, max_bytes=max_bytes, max_depth=max_depth, max_nodes=max_nodes
    )
    _check_json_encoded_size(value, label=label, max_bytes=max_bytes)


def _apply_posix_rlimit(res_attr: str, target_limit: int) -> None:
    """Clamp and apply a POSIX resource limit; fail closed on any enforcement error."""
    rlimit_const = getattr(resource, res_attr, None)
    if rlimit_const is None:
        msg = f"Required POSIX resource limit '{res_attr}' is unavailable."
        raise RuntimeError(msg)
    try:
        _, cur_hard = resource.getrlimit(rlimit_const)
        effective = (
            min(target_limit, cur_hard) if cur_hard != resource.RLIM_INFINITY else target_limit
        )
        resource.setrlimit(rlimit_const, (effective, cur_hard))
    except (OSError, ValueError) as exc:
        msg = f"Failed to enforce sandbox resource limit {res_attr}."
        raise RuntimeError(msg) from exc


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
    try:
        ast_node = env.parse(template_str)
    except RecursionError as exc:
        msg = (
            f"Template AST nesting depth exceeds maximum allowed limit of {MAX_TEMPLATE_AST_DEPTH}."
        )
        raise ValueError(msg) from exc
    _validate_ast_bounds(ast_node)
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


def _sanitize_error_detail(detail: str, fallback: str) -> str:
    """Scrub secrets and suppress tracebacks or filesystem paths from error details."""
    cleaned = scrub_text(detail).strip()
    if not cleaned or "\n" in cleaned or _RE_INTERNAL_LEAK.search(cleaned):
        return fallback
    if len(cleaned) > _MAX_ERROR_DETAIL_CHARS:
        return cleaned[:_MAX_ERROR_DETAIL_CHARS]
    return cleaned


def _run_subprocess_worker(
    stdin_buf: IO[bytes] | None = None,
    stdout_buf: IO[bytes] | None = None,
    stderr_buf: IO[bytes] | None = None,
    *,
    apply_limits: bool = True,
) -> int:
    """Execute sandboxed template render in isolated worker process reading JSON from stdin."""
    in_stream = stdin_buf if stdin_buf is not None else sys.stdin.buffer
    out_stream = stdout_buf if stdout_buf is not None else sys.stdout.buffer
    err_stream = stderr_buf if stderr_buf is not None else sys.stderr.buffer

    if apply_limits:
        try:
            _set_sandbox_rlimits()
        except RuntimeError:
            _emit_worker_error(
                err_stream,
                "RuntimeError",
                "Report sandbox resource limits could not be enforced.",
            )
            return 4

    exit_code = 0
    try:
        raw_payload = json.loads(in_stream.read().decode("utf-8"))
        template_str = str(raw_payload["template_str"])
        max_output_size = int(raw_payload["max_output_size"])
        context = _deserialize_context(raw_payload["context"])
        validate_json_payload_size(context.parameters, label="parameters")
        _stream_template_to_stdout(template_str, context, max_output_size, out_stream)
    except SecurityError as exc:
        _emit_worker_error(err_stream, "SecurityError", scrub_text(str(exc)))
        exit_code = 2
    except MemoryError:
        _emit_worker_error(
            err_stream,
            "MemoryError",
            "Report rendering exceeded subprocess memory cap (RLIMIT_AS).",
        )
        exit_code = 3
    except TemplateError as exc:
        _emit_worker_error(
            err_stream,
            "ValueError",
            f"Template rendering error: {scrub_text(str(exc))}",
        )
        exit_code = 2
    except ValueError as exc:
        _emit_worker_error(err_stream, "ValueError", scrub_text(str(exc)))
        exit_code = 2
    except Exception:  # noqa: BLE001
        _emit_worker_error(err_stream, "RuntimeError", "Report rendering failed unexpectedly.")
        exit_code = 2
    return exit_code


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
    """Translate structured child stderr failure or signal termination into safe exceptions."""
    scrubbed_stderr = scrub_text(stderr_bytes.decode("utf-8", errors="replace"))
    for line in scrubbed_stderr.splitlines():
        if line.startswith(_WORKER_ERROR_PREFIX):
            raw_json = line[len(_WORKER_ERROR_PREFIX) :]
            try:
                err_obj = json.loads(raw_json)
            except json.JSONDecodeError:
                break
            err_type = str(err_obj.get("error_type", "ValueError"))
            detail = str(err_obj.get("detail", "Report rendering failed."))
            if err_type == "SecurityError":
                raise SecurityError(
                    _sanitize_error_detail(detail, "Template violated security sandbox policy.")
                )
            if err_type == "MemoryError":
                msg = "Report rendering exceeded subprocess memory cap (RLIMIT_AS)."
                raise ValueError(msg)
            if err_type == "RuntimeError":
                logger.warning("Report worker runtime failure: %s", scrubbed_stderr[:1000])
                msg = "Report rendering failed unexpectedly."
                raise ValueError(msg)
            raise ValueError(_sanitize_error_detail(detail, "Report rendering failed."))

    if returncode is not None and returncode < 0:
        sig = -returncode
        msg = f"Report rendering terminated by resource limit or signal {sig}."
        raise ValueError(msg)

    if scrubbed_stderr.strip():
        logger.warning(
            "Report worker exited with status %s: %s",
            returncode,
            scrubbed_stderr[:1000],
        )
    msg = f"Report rendering failed with exit status {returncode}."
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


async def _execute_worker_subprocess(
    payload_bytes: bytes,
    timeout_seconds: float,
    max_output_size: int,
) -> tuple[bytes, bool, bytes, int | None]:
    """Spawn isolated report worker subprocess with timeout and cancellation process-group kill."""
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
    except asyncio.CancelledError:
        _kill_process_group(proc)
        with contextlib.suppress(ProcessLookupError, OSError):
            await proc.wait()
        raise
    except TimeoutError as err:
        _kill_process_group(proc)
        with contextlib.suppress(ProcessLookupError, OSError):
            await proc.wait()
        timeout_msg = f"Report rendering exceeded timeout ceiling of {timeout_seconds}s."
        raise TimeoutError(timeout_msg) from err

    return stdout_data, overflowed, stderr_data, proc.returncode


async def render_sandboxed_template_async(  # noqa: PLR0913
    template_str: str,
    context: ReportContext,
    timeout_seconds: float = DEFAULT_RENDER_TIMEOUT_SECONDS,
    max_template_size: int = MAX_TEMPLATE_SIZE_BYTES,
    max_output_size: int = MAX_OUTPUT_SIZE_BYTES,
    *,
    queue_timeout_seconds: float = DEFAULT_RENDER_QUEUE_TIMEOUT_SECONDS,
    max_parameters_size: int = MAX_PARAMETERS_SIZE_BYTES,
) -> str:
    """Render template inside a bounded, killable subprocess with fail-closed rlimits.

    Raises:
        ReportRenderBusyError: If the per-event-loop subprocess pool is saturated.
        ValueError: If template size, AST bounds, parameters size, memory, or output exceed caps.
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

    validate_json_payload_size(
        context.parameters,
        label="parameters",
        max_bytes=max_parameters_size,
    )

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
        msg = "Report context serialization failed."
        raise ValueError(msg) from exc

    semaphore = _get_render_semaphore()
    acquired = False
    try:
        try:
            async with asyncio.timeout(queue_timeout_seconds):
                await semaphore.acquire()
            acquired = True
        except TimeoutError as err:
            busy_msg = "Report renderer is currently busy. Please retry shortly."
            raise ReportRenderBusyError(busy_msg) from err

        stdout_data, overflowed, stderr_data, returncode = await _execute_worker_subprocess(
            payload_bytes, timeout_seconds, max_output_size
        )
    finally:
        if acquired:
            semaphore.release()

    if overflowed or len(stdout_data) > max_output_size:
        out_msg = (
            f"Rendered report output size {len(stdout_data)} bytes exceeds "
            f"maximum allowed cap of {max_output_size} bytes."
        )
        raise ValueError(out_msg)

    if returncode != 0:
        _raise_worker_failure(stderr_data, returncode)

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
