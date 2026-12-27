# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the update_ticket MCP tool (KB-P4-05, KB-MCP-AX-05)."""

from __future__ import annotations

import contextlib
import re
from datetime import date as dt_date
from datetime import datetime as dt_datetime
from typing import TYPE_CHECKING, Any, Final

from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.lod import short_etag, verify_short_or_full_etag
from mcp.resolver import EntityResolver
from mcp.surfaces.agent._common import (
    ForwardedArgsDict,
    apply_alias,
    assert_no_surrogates,
    merge_forwarded_args,
    validate_text_field,
)
from mcp.surfaces.agent.read_ticket import _extract_principal_name, _format_assignees
from mcp.surfaces.docs.update import _find_closest_matches, _find_line_hints

if TYPE_CHECKING:
    from mcp.context import McpRequestContext

__all__ = [
    "UPDATE_TICKET_SCHEMA",
    "_extract_principal_name",
    "_format_assignees",
    "pre_validate_update_ticket",
    "update_ticket",
]

_MAX_SUMMARY_LEN: Final[int] = 500
_MAX_DESCRIPTION_BYTES: Final[int] = 1048576
_MAX_WORKPAD_BYTES: Final[int] = 65536
_ETAG_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12,64}$")
_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")
_UUID_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

_FORWARDED_LEGACY_KEYS: Final[tuple[str, ...]] = (
    "start_date",
    "due_date",
    "modules_add",
    "modules_remove",
    "fencing_token",
    "lease_action",
)
_FORWARDED_ALL_KEYS: Final[frozenset[str]] = frozenset(
    (*_FORWARDED_LEGACY_KEYS, "description_mode")
)

UPDATE_TICKET_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "identifier": {"type": "string"},
        "summary": {"type": "string", "minLength": 1, "maxLength": 500},
        "description": {"type": "string"},
        "etag": {"type": "string", "pattern": "^[0-9a-f]{12,64}$"},
        "original_text": {"type": "string", "minLength": 1},
        "replacement_text": {"type": "string"},
        "append": {"type": "string", "minLength": 1},
        "append_after_snippet": {"type": "string", "minLength": 1},
        "workpad": {"type": "string", "maxLength": 65536},
        "assignees_add": {"type": "array", "items": {"type": "string"}},
        "assignees_remove": {"type": "array", "items": {"type": "string"}},
        "priority": {"type": "string"},
        "cycle": {"type": ["string", "null"]},
        "labels_add": {"type": "array", "items": {"type": "string"}},
        "labels_remove": {"type": "array", "items": {"type": "string"}},
        "parent": {"type": ["string", "null"]},
    },
    "required": ["identifier"],
    "additionalProperties": False,
}

_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(UPDATE_TICKET_SCHEMA["properties"].keys())


def pre_validate_update_ticket(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize aliases and forward pruned legacy parameters before schema checks."""
    if isinstance(arguments, ForwardedArgsDict):
        return arguments

    data = dict(arguments)
    forwarded: dict[str, Any] = {}
    for key in _FORWARDED_LEGACY_KEYS:
        if key in data:
            forwarded[key] = data.pop(key)

    apply_alias(data, "if_match", "etag", strip_compare=True)
    apply_alias(data, "workpad_markdown", "workpad")

    raw_mode = data.pop("description_mode", None)
    if "description_markdown" in data:
        if raw_mode == "append" and not data.get("etag"):
            apply_alias(data, "description_markdown", "append")
        else:
            apply_alias(data, "description_markdown", "description")
            if raw_mode is not None:
                forwarded["description_mode"] = raw_mode
    elif raw_mode is not None:
        forwarded["description_mode"] = raw_mode

    if forwarded:
        return ForwardedArgsDict(data, forwarded)
    return data


def _validate_full_replace_op(args: dict[str, Any]) -> None:
    """Validate full description replacement + mandatory ETag."""
    etag_val = args.get("etag")
    if (
        not etag_val
        or not isinstance(etag_val, str)
        or not _ETAG_PATTERN.fullmatch(etag_val.strip().lower())
    ):
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "etag header is required when description is present",
            hint="provide 12- to 64-character hex ETag from read_ticket",
            field="etag",
        )
    mode = args.get("description_mode", "replace")
    if mode not in ("append", "replace"):
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "description_mode must be 'append' or 'replace'",
            field="description_mode",
        )
    validate_text_field(
        args["description"],
        field_name="description",
        max_bytes=_MAX_DESCRIPTION_BYTES,
        allow_empty=True,
        check_secrets=True,
    )


def _validate_patch_op(args: dict[str, Any]) -> None:
    """Validate surgical original_text + replacement_text inputs."""
    if "original_text" not in args or "replacement_text" not in args:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "Both 'original_text' and 'replacement_text' are required for surgical patching",
            field="original_text",
        )
    orig = args["original_text"]
    if not isinstance(orig, str) or not orig:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "original_text must be a non-empty string",
            field="original_text",
        )
    assert_no_surrogates(orig, field="original_text")
    validate_text_field(
        args["replacement_text"],
        field_name="replacement_text",
        max_bytes=_MAX_DESCRIPTION_BYTES,
        allow_empty=True,
        check_secrets=True,
    )


def _validate_append_op(args: dict[str, Any]) -> None:
    """Validate ETag-free append and optional append_after_snippet."""
    if "append" not in args:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "'append_after_snippet' requires 'append'",
            field="append",
        )
    app = args["append"]
    if not isinstance(app, str) or not app:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "append must be a non-empty string",
            field="append",
        )
    validate_text_field(
        app,
        field_name="append",
        max_bytes=_MAX_DESCRIPTION_BYTES,
        allow_empty=True,
        check_secrets=True,
    )
    anchor = args.get("append_after_snippet")
    if "append_after_snippet" in args and anchor is not None:
        if not isinstance(anchor, str) or not anchor:
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                "append_after_snippet must be a non-empty string",
                field="append_after_snippet",
            )
        assert_no_surrogates(anchor, field="append_after_snippet")


def _validate_description_ops(args: dict[str, Any]) -> tuple[bool, bool, bool]:
    """Validate upfront constraints for description, surgical patch, and append inputs."""
    has_desc = "description" in args
    has_patch = "original_text" in args or "replacement_text" in args
    has_append = "append" in args or "append_after_snippet" in args

    if sum((has_desc, has_patch, has_append)) > 1:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "Specify only one description operation: "
            "'description', 'original_text'+'replacement_text', or 'append'",
            field="description",
        )

    if has_desc:
        _validate_full_replace_op(args)
    elif has_patch:
        _validate_patch_op(args)
    elif has_append:
        _validate_append_op(args)

    return has_desc, has_patch, has_append


def _validate_summary_and_workpad(args: dict[str, Any]) -> None:
    """Validate optional summary and workpad text fields."""
    if "summary" in args:
        new_summary = args["summary"]
        if not isinstance(new_summary, str) or not new_summary.strip():
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "summary must be a non-empty string")
        if len(new_summary.strip()) > _MAX_SUMMARY_LEN:
            msg = (
                f"summary length ({len(new_summary.strip())}) exceeds maximum of {_MAX_SUMMARY_LEN}"
            )
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="summary")
        validate_text_field(
            new_summary,
            field_name="summary",
            max_bytes=_MAX_SUMMARY_LEN * 4,
            allow_empty=False,
            check_secrets=True,
        )

    if "workpad" in args and args["workpad"] is not None:
        validate_text_field(
            args["workpad"],
            field_name="workpad",
            max_bytes=_MAX_WORKPAD_BYTES,
            allow_empty=True,
            check_secrets=True,
        )


def _parse_strict_iso_date(value: object, *, field_name: str) -> dt_date:
    """Validate an input date strictly as ISO-8601 YYYY-MM-DD without surrogates."""
    if not isinstance(value, str):
        msg = f"{field_name} must be an ISO-8601 YYYY-MM-DD date string or null"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    assert_no_surrogates(value, field=field_name)
    if not _ISO_DATE_RE.fullmatch(value):
        msg = f"{field_name} must match strict ISO-8601 YYYY-MM-DD format"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    try:
        return dt_date.fromisoformat(value)
    except ValueError as exc:
        msg = f"{field_name} is not a valid calendar date"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name) from exc


def _coerce_snapshot_date(value: object, *, field_name: str) -> dt_date | None:
    """Parse an existing upstream issue date or caller-validated date into datetime.date."""
    if value is None or value == "":
        return None
    if isinstance(value, dt_datetime):
        return value.date()
    if isinstance(value, dt_date):
        return value
    if isinstance(value, str):
        assert_no_surrogates(value, field=field_name)
        date_part = value[:10] if "T" in value else value
        if _ISO_DATE_RE.fullmatch(date_part):
            try:
                return dt_date.fromisoformat(date_part)
            except ValueError as exc:
                msg = f"{field_name} is not a valid calendar date"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name) from exc
    msg = f"{field_name} must match strict ISO-8601 YYYY-MM-DD format"
    raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)


def _validate_dates_upfront(args: dict[str, Any]) -> None:
    """Validate optional start_date/due_date formats and ordering upfront."""
    parsed_dates: dict[str, dt_date | None] = {}
    for date_key in ("start_date", "due_date"):
        if date_key not in args:
            continue
        raw_val = args[date_key]
        if raw_val is None:
            parsed_dates[date_key] = None
        else:
            parsed_dates[date_key] = _parse_strict_iso_date(raw_val, field_name=date_key)

    start_dt = parsed_dates.get("start_date")
    due_dt = parsed_dates.get("due_date")
    if start_dt is not None and due_dt is not None and due_dt < start_dt:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "due_date cannot be earlier than start_date",
            field="due_date",
        )


def _validate_optional_etag(args: dict[str, Any]) -> None:
    """Validate optional caller-supplied etag format when present."""
    if "etag" not in args or args["etag"] is None:
        return
    etag_val = args["etag"]
    if (
        not isinstance(etag_val, str)
        or not etag_val.strip()
        or not _ETAG_PATTERN.fullmatch(etag_val.strip().lower())
    ):
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "etag must be a 12- to 64-character hex string",
            hint="provide 12- to 64-character hex ETag from read_ticket",
            field="etag",
        )


def _validate_assignees_and_collections(args: dict[str, Any]) -> None:
    """Validate assignees_add secrets/surrogates and surrogate safety on string/list fields."""
    for scalar_key in ("identifier", "priority", "cycle", "parent"):
        val = args.get(scalar_key)
        if isinstance(val, str):
            assert_no_surrogates(val, field=scalar_key)

    add_list = args.get("assignees_add")
    if add_list is not None:
        if not isinstance(add_list, list):
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                "assignees_add must be an array of strings",
                field="assignees_add",
            )
        for item in add_list:
            validate_text_field(
                item,
                field_name="assignees_add",
                max_bytes=1024,
                allow_empty=True,
                check_secrets=True,
            )

    for list_key in (
        "assignees_remove",
        "labels_add",
        "labels_remove",
        "modules_add",
        "modules_remove",
    ):
        arr = args.get(list_key)
        if isinstance(arr, list):
            for item in arr:
                if isinstance(item, str):
                    assert_no_surrogates(item, field=list_key)


def _validate_inputs(args: dict[str, Any]) -> tuple[str, bool, bool, bool]:
    """Validate all update_ticket arguments before executing upstream requests."""
    if "custom_fields" in args:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "custom fields not supported",
            hint="custom fields arrive in Phase 5",
        )
    if "state" in args:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "state changes not permitted in update_ticket",
            hint="use transition_ticket",
        )

    allowed = _ALLOWED_KEYS | _FORWARDED_ALL_KEYS
    for key in args:
        if key not in allowed:
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, f"Unknown parameter '{key}'")

    identifier_arg = args.get("identifier")
    if not identifier_arg or not isinstance(identifier_arg, str) or not identifier_arg.strip():
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "identifier must be a non-empty string",
            field="identifier",
        )

    ft = args.get("fencing_token")
    if ft is not None and (not isinstance(ft, int) or isinstance(ft, bool)):
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "fencing_token must be an integer")

    la = args.get("lease_action")
    if la is not None and la not in ("renew", "release", "keep"):
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "lease_action must be 'renew', 'release', or 'keep'",
        )

    _validate_assignees_and_collections(args)
    _validate_dates_upfront(args)
    _validate_summary_and_workpad(args)
    has_desc, has_patch, has_append = _validate_description_ops(args)
    _validate_optional_etag(args)
    return identifier_arg.strip(), has_desc, has_patch, has_append


def _extract_project_ref(curr_issue: dict[str, Any], issue_key: str) -> str | None:
    """Extract project key/UUID context for EntityResolver scoped lookups."""
    proj = curr_issue.get("project")
    if isinstance(proj, dict):
        val = proj.get("key") or proj.get("id")
        if val:
            return str(val)
    elif isinstance(proj, str) and proj.strip():
        return proj.strip()
    if curr_issue.get("project_id"):
        return str(curr_issue["project_id"])
    if "-" in issue_key:
        return issue_key.rsplit("-", 1)[0]
    return None


def _raise_patch_target_error(
    current_desc: str,
    target: str,
    *,
    field: str,
    count: int,
) -> None:
    """Raise structured PATCH_TARGET_NOT_FOUND or PATCH_TARGET_AMBIGUOUS error."""
    if count == 0:
        closest = _find_closest_matches(current_desc, target, top_n=2)
        raise KbMcpError(
            McpErrorCode.PATCH_TARGET_NOT_FOUND,
            f"Target text not found in ticket description for '{field}'",
            extra={"closest_match": closest},
            closest_match=closest,
            field=field,
            hint="Verify exact whitespace and indentation, or inspect closest_match suggestions.",
            fix_hint=(
                "Target text not found in ticket description. "
                "Inspect closest_match suggestions for exact whitespace/indentation."
            ),
        )
    line_hints = _find_line_hints(current_desc, target)
    raise KbMcpError(
        McpErrorCode.PATCH_TARGET_AMBIGUOUS,
        f"Target text appears {count} times in ticket description; include more context",
        extra={"line_hints": line_hints, "count": count},
        field=field,
        hint="Include unique surrounding lines to disambiguate the target region.",
        fix_hint=(
            f"Target text appears {count} times at lines {line_hints}. "
            "Include unique surrounding lines to disambiguate."
        ),
    )


def _apply_append_operation(current_desc: str, append_text: str, anchor: str | None) -> str | None:
    """Apply ETag-free append (with optional anchor and trailing-suffix deduplication)."""
    stripped_append = append_text.strip()
    if anchor is None:
        if stripped_append and current_desc.rstrip().endswith(stripped_append):
            return None
        return f"{current_desc}\n\n{append_text}" if current_desc else append_text

    count = current_desc.count(anchor)
    if count != 1:
        _raise_patch_target_error(current_desc, anchor, field="append_after_snippet", count=count)

    idx = current_desc.index(anchor) + len(anchor)
    prefix = current_desc[:idx]
    suffix = current_desc[idx:]
    if stripped_append and suffix.lstrip("\r\n").startswith(stripped_append):
        return None

    joined = (
        prefix + append_text
        if (prefix.endswith("\n") or append_text.startswith("\n"))
        else f"{prefix}\n{append_text}"
    )
    if suffix and not joined.endswith("\n") and not suffix.startswith("\n"):
        return f"{joined}\n{suffix}"
    return f"{joined}{suffix}"


def _clean_etag_str(raw: object) -> str:
    """Strip quotes and weak ETag prefix (W/ or w/) from a candidate ETag string."""
    if not raw:
        return ""
    val = str(raw).strip().strip('"')
    if val.startswith(("W/", "w/")):
        val = val[2:].strip().strip('"')
    return val


def _raise_etag_conflict(issue_key: str, fresh_etag: str) -> None:
    """Raise standardized CONFLICT_ETAG with short fresh ETag hint."""
    raise KbMcpError(
        McpErrorCode.CONFLICT_ETAG,
        "concurrency conflict: ticket description was modified concurrently",
        hint=f"current etag: {fresh_etag}",
        extra={"current_etag": fresh_etag},
        fix_hint=f"Ticket description was modified concurrently. Retry with ETag: {fresh_etag}",
        cli_example=(
            f'kanban-cli-agent update_ticket --identifier="{issue_key}" --etag="{fresh_etag}"'
        ),
    )


def _match_caller_etag(
    provided: str,
    curr_etag: str,
    curr_sha: str,
    preferred_etag: str,
    issue_key: str,
) -> str:
    """Verify caller-supplied etag against current issue etag/sha256, raising CONFLICT_ETAG."""
    if curr_etag and verify_short_or_full_etag(provided, curr_etag):
        return curr_etag
    if curr_sha and verify_short_or_full_etag(provided, curr_sha):
        return curr_sha
    if (curr_etag and _ETAG_PATTERN.fullmatch(curr_etag.lower())) or (
        curr_sha and _ETAG_PATTERN.fullmatch(curr_sha.lower())
    ):
        _raise_etag_conflict(issue_key, preferred_etag)
    return provided


def _compute_description_patch(
    args: dict[str, Any],
    curr_issue: dict[str, Any],
    issue_key: str,
    ops: tuple[bool, bool, bool],
) -> tuple[str | None, str]:
    """Compute merged description and matched If-Match header value."""
    has_desc, has_patch, has_append = ops
    curr_desc = str(curr_issue.get("description_markdown") or "")
    curr_etag = _clean_etag_str(curr_issue.get("etag"))
    curr_sha = _clean_etag_str(curr_issue.get("description_sha256"))
    preferred_etag = curr_etag or curr_sha
    caller_etag = args.get("etag")

    if has_desc:
        if_match_val = _match_caller_etag(
            str(caller_etag).strip(), curr_etag, curr_sha, preferred_etag, issue_key
        )
        mode = args.get("description_mode", "replace")
        raw_desc = str(args["description"])
        combined = (
            (f"{curr_desc}\n\n{raw_desc}" if curr_desc else raw_desc)
            if mode == "append"
            else raw_desc
        )
        validate_text_field(
            combined,
            field_name="description",
            max_bytes=_MAX_DESCRIPTION_BYTES,
            allow_empty=True,
            check_secrets=True,
        )
        return combined, if_match_val

    if caller_etag is not None:
        preferred_etag = _match_caller_etag(
            str(caller_etag).strip(), curr_etag, curr_sha, preferred_etag, issue_key
        )

    if has_patch:
        orig = str(args["original_text"])
        repl = str(args["replacement_text"])
        count = curr_desc.count(orig)
        if count != 1:
            _raise_patch_target_error(curr_desc, orig, field="original_text", count=count)
        combined = curr_desc.replace(orig, repl, 1)
        validate_text_field(
            combined,
            field_name="description",
            max_bytes=_MAX_DESCRIPTION_BYTES,
            allow_empty=True,
            check_secrets=True,
        )
        return combined, preferred_etag

    if has_append:
        combined_opt = _apply_append_operation(
            curr_desc,
            str(args["append"]),
            args.get("append_after_snippet"),
        )
        if combined_opt is None:
            return None, preferred_etag
        validate_text_field(
            combined_opt,
            field_name="description",
            max_bytes=_MAX_DESCRIPTION_BYTES,
            allow_empty=True,
            check_secrets=True,
        )
        return combined_opt, preferred_etag

    return None, preferred_etag


def _index_current_labels(raw_labels: list[Any]) -> tuple[set[str], dict[str, str]]:
    """Index existing ticket labels into (label_id_set, lowercase_name_to_id)."""
    lbls_set: set[str] = set()
    name_to_id: dict[str, str] = {}
    for lbl in raw_labels:
        if isinstance(lbl, dict) and lbl.get("id"):
            lid = str(lbl["id"])
            lbls_set.add(lid)
            if lbl.get("name"):
                name_to_id[str(lbl["name"]).strip().lower()] = lid
        elif isinstance(lbl, str) and lbl:
            lbls_set.add(lbl)
            name_to_id[lbl.strip().lower()] = lbl
    return lbls_set, name_to_id


async def _apply_labels_add(
    lbl_add: object,
    lbls_set: set[str],
    name_to_id: dict[str, str],
    resolver: EntityResolver,
    project_ref: str | None,
) -> None:
    """Resolve and merge labels_add into lbls_set."""
    if not isinstance(lbl_add, list):
        return
    for lbl_item in lbl_add:
        ref = str(lbl_item).strip()
        if not ref:
            continue
        if _UUID_RE.fullmatch(ref) or ref in lbls_set:
            lbls_set.add(ref)
        elif ref.lower() in name_to_id:
            lbls_set.add(name_to_id[ref.lower()])
        else:
            resolved_lbl = await resolver.resolve("label", ref, project=project_ref)
            lbls_set.add(resolved_lbl.id)


async def _apply_labels_remove(
    lbl_rem: object,
    lbls_set: set[str],
    name_to_id: dict[str, str],
    resolver: EntityResolver,
    project_ref: str | None,
) -> None:
    """Resolve and discard labels_remove from lbls_set."""
    if not isinstance(lbl_rem, list):
        return
    for lbl_item in lbl_rem:
        ref = str(lbl_item).strip()
        if not ref:
            continue
        if ref in lbls_set:
            lbls_set.discard(ref)
        elif ref.lower() in name_to_id:
            lbls_set.discard(name_to_id[ref.lower()])
        elif not _UUID_RE.fullmatch(ref):
            with contextlib.suppress(KbMcpError):
                resolved_lbl = await resolver.resolve("label", ref, project=project_ref)
                lbls_set.discard(resolved_lbl.id)


async def _resolve_cycle_and_labels(
    args: dict[str, Any],
    curr_issue: dict[str, Any],
    resolver: EntityResolver,
    patch_body: dict[str, Any],
    changed_fields: list[str],
) -> None:
    """Resolve cycle and label IDs/names and populate patch_body deltas."""
    issue_key = str(curr_issue.get("key", ""))
    project_ref = _extract_project_ref(curr_issue, issue_key)
    if "cycle" in args:
        raw_cycle = args["cycle"]
        if raw_cycle is None:
            patch_body["cycle_id"] = None
        else:
            cycle_str = str(raw_cycle).strip()
            patch_body["cycle_id"] = (
                cycle_str
                if _UUID_RE.fullmatch(cycle_str)
                else (await resolver.resolve("cycle", cycle_str, project=project_ref)).id
            )
        changed_fields.append("cycle")

    if "labels_add" not in args and "labels_remove" not in args:
        return

    lbls_set, name_to_id = _index_current_labels(curr_issue.get("labels") or [])
    orig_lbls = set(lbls_set)
    await _apply_labels_add(args.get("labels_add"), lbls_set, name_to_id, resolver, project_ref)
    await _apply_labels_remove(
        args.get("labels_remove"), lbls_set, name_to_id, resolver, project_ref
    )
    if lbls_set != orig_lbls:
        patch_body["label_ids"] = list(lbls_set)
        changed_fields.append("labels")


def _is_already_assigned(a_str: str, current_raw_assignees: list[Any]) -> bool:
    """Return True if a_str matches an existing free-text or principal assignee."""
    clean_target = a_str.lower().lstrip("@")
    for ex_a in current_raw_assignees:
        if not isinstance(ex_a, dict):
            continue
        if ex_a.get("kind") == "free_text":
            if str(ex_a.get("free_text", "")).lower() == a_str.lower():
                return True
        else:
            p = ex_a.get("principal", {})
            if isinstance(p, dict):
                h = str(p.get("handle", "")).lower().lstrip("@")
                dn = str(p.get("display_name", "")).lower()
                pid = str(p.get("id", "")).lower()
                if clean_target in (h, dn, pid) or a_str.lower() == pid:
                    return True
    return False


def _matching_assignee_id(a_obj: object, rem_str: str) -> str | None:
    """Return assignee record ID if a_obj matches rem_str."""
    if not isinstance(a_obj, dict) or not a_obj.get("id"):
        return None
    a_id = str(a_obj["id"])
    clean_rem = rem_str.lstrip("@")
    if a_obj.get("kind") == "free_text":
        if str(a_obj.get("free_text", "")).lower() == rem_str:
            return a_id
        return None
    p = a_obj.get("principal", {})
    if isinstance(p, dict):
        h = str(p.get("handle", "")).lower().lstrip("@")
        dn = str(p.get("display_name", "")).lower()
        pid = str(p.get("id", "")).lower()
        if clean_rem in (h, dn, pid) or rem_str == a_id.lower():
            return a_id
    return None


async def _resolve_assignee_payload(a_str: str, ctx: McpRequestContext) -> dict[str, Any]:
    """Build principal or free_text assignee payload for POST /assignees."""
    if a_str.startswith("@") or ctx.client is None:
        return {"principal": a_str}
    try:
        resolved = await ctx.client.request(
            "GET",
            "/api/v1/resolve",
            params={"kind": "user", "ref": a_str},
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        if isinstance(resolved, dict) and "id" in resolved:
            return {"principal": a_str}
    except KbMcpError:
        pass
    validate_text_field(
        a_str,
        field_name="assignees_add",
        max_bytes=1024,
        allow_empty=False,
        check_secrets=True,
    )
    return {"free_text": a_str}


def _apply_dates_and_modules(
    args: dict[str, Any],
    curr_issue: dict[str, Any],
    patch_body: dict[str, Any],
    changed_fields: list[str],
) -> None:
    """Apply ISO-8601 date-order check and module_ids delta against curr_issue."""
    for date_key in ("start_date", "due_date"):
        if date_key in args:
            raw_d = args[date_key]
            if raw_d is not None:
                _parse_strict_iso_date(raw_d, field_name=date_key)
            patch_body[date_key] = raw_d
            changed_fields.append(date_key)
    eff_start = _coerce_snapshot_date(
        patch_body.get("start_date", curr_issue.get("start_date")),
        field_name="start_date",
    )
    eff_due = _coerce_snapshot_date(
        patch_body.get("due_date", curr_issue.get("due_date")),
        field_name="due_date",
    )
    if eff_start is not None and eff_due is not None and eff_due < eff_start:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "due_date cannot be earlier than start_date",
            field="due_date",
        )

    if "modules_add" not in args and "modules_remove" not in args:
        return
    current_mods = list(curr_issue.get("module_ids") or [])
    mods_set = {str(m) for m in current_mods}
    if isinstance(args.get("modules_add"), list):
        mods_set.update(str(m) for m in args["modules_add"])
    if isinstance(args.get("modules_remove"), list):
        mods_set.difference_update(str(m) for m in args["modules_remove"])
    new_mods = list(mods_set)
    if sorted(new_mods) != sorted(str(m) for m in current_mods):
        patch_body["module_ids"] = new_mods
        changed_fields.append("modules")


async def _build_patch_body_and_changes(
    args: dict[str, Any],
    curr_issue: dict[str, Any],
    issue_key: str,
    resolver: EntityResolver,
    desc_ops: tuple[bool, bool, bool],
) -> tuple[dict[str, Any], list[str], str | None, str]:
    """Compute full PATCH payload and changed_fields against a current issue snapshot."""
    changed_fields: list[str] = []
    patch_body: dict[str, Any] = {}

    for scalar_key in ("summary", "priority", "parent"):
        if scalar_key in args:
            patch_body[scalar_key] = args[scalar_key]
            changed_fields.append(scalar_key)

    _apply_dates_and_modules(args, curr_issue, patch_body, changed_fields)

    await _resolve_cycle_and_labels(
        args,
        curr_issue,
        resolver=resolver,
        patch_body=patch_body,
        changed_fields=changed_fields,
    )

    combined_desc, if_match_val = _compute_description_patch(
        args,
        curr_issue,
        issue_key,
        desc_ops,
    )
    if combined_desc is not None:
        patch_body["description_markdown"] = combined_desc
        changed_fields.append("description")

    return patch_body, changed_fields, combined_desc, if_match_val


async def _sync_assignees(
    args: dict[str, Any],
    curr_issue: dict[str, Any],
    *,
    encoded_issue_key: str,
    ctx: McpRequestContext,
) -> bool:
    """Apply assignees_add and assignees_remove deltas, returning True if modified."""
    if ctx.client is None:
        return False
    assignees_modified = False
    add_list = args.get("assignees_add")
    if isinstance(add_list, list):
        current_raw_assignees = curr_issue.get("assignees", [])
        for a_item in add_list:
            a_str = str(a_item).strip()
            if not a_str or _is_already_assigned(a_str, current_raw_assignees):
                continue
            payload = await _resolve_assignee_payload(a_str, ctx)
            await ctx.client.request(
                "POST",
                f"/api/v1/issues/{encoded_issue_key}/assignees",
                json_data=payload,
                subject_token=ctx.subject_token,
                mcp_session_id=ctx.session_id,
            )
            assignees_modified = True

    rem_list = args.get("assignees_remove")
    if isinstance(rem_list, list):
        latest_issue = await ctx.client.request(
            "GET",
            f"/api/v1/issues/{encoded_issue_key}",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        raw_assignees = latest_issue.get("assignees", []) if isinstance(latest_issue, dict) else []
        for rem_item in rem_list:
            rem_str = str(rem_item).strip().lower()
            for a_obj in raw_assignees:
                a_id = _matching_assignee_id(a_obj, rem_str)
                if a_id:
                    encoded_aid = encode_path_segment(
                        a_id, field_name="assignee_id", allow_slash=False
                    )
                    await ctx.client.request(
                        "DELETE",
                        f"/api/v1/issues/{encoded_issue_key}/assignees/{encoded_aid}",
                        subject_token=ctx.subject_token,
                        mcp_session_id=ctx.session_id,
                    )
                    assignees_modified = True

    return assignees_modified


async def update_ticket(arguments: dict[str, Any]) -> dict[str, Any]:  # noqa: C901, PLR0912, PLR0915
    """Execute update_ticket MCP tool with surgical snippet patching and slim receipts."""
    ctx = get_current_mcp_context()
    if ctx is None or ctx.client is None:
        raise KbMcpError(McpErrorCode.INTERNAL, "MCP request context unavailable")

    if arguments.get("identifier") == "help":
        return await build_help(
            "update_ticket",
            client=ctx.client,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    normalized = pre_validate_update_ticket(arguments)
    args = merge_forwarded_args(normalized)
    identifier, has_desc, has_patch, has_append = _validate_inputs(args)

    encoded_identifier = encode_path_segment(identifier, field_name="identifier", allow_slash=False)
    safe_identifier = identifier.replace('"', '\\"')
    try:
        curr_issue = await ctx.client.request(
            "GET",
            f"/api/v1/issues/{encoded_identifier}",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    except KbMcpError as err:
        if err.code == McpErrorCode.NOT_FOUND:
            fix_hint = (
                err.fix_hint
                if err.fix_hint
                and err.fix_hint
                != "Verify identifier or use search tool to discover valid entities."
                else (
                    f"Ticket '{identifier}' was not found or you do not have access. "
                    "Search accessible tickets first."
                )
            )
            cli_example = (
                err.cli_example
                if err.cli_example
                and err.cli_example != 'kanban-cli-agent search_tickets --query=""'
                else f'kanban-cli-agent search_tickets --query="{safe_identifier}"'
            )
            raise KbMcpError(
                McpErrorCode.NOT_FOUND,
                err.message or f"ticket not found: {identifier}",
                field=err.field or "identifier",
                fix_hint=fix_hint,
                cli_example=cli_example,
                closest_match=err.closest_match,
            ) from None
        raise

    if not isinstance(curr_issue, dict):
        raise KbMcpError(
            McpErrorCode.NOT_FOUND,
            f"ticket not found: {identifier}",
            field="identifier",
            fix_hint=(
                f"Ticket '{identifier}' was not found or you do not have access. "
                "Search accessible tickets first."
            ),
            cli_example=f'kanban-cli-agent search_tickets --query="{safe_identifier}"',
        )

    issue_key = str(curr_issue.get("key", identifier))
    encoded_issue_key = encode_path_segment(issue_key, field_name="identifier", allow_slash=False)
    resolver = EntityResolver(
        ctx.client, subject_token=ctx.subject_token, mcp_session_id=ctx.session_id
    )
    desc_ops = (has_desc, has_patch, has_append)
    patch_body, changed_fields, combined_desc, if_match_val = await _build_patch_body_and_changes(
        args,
        curr_issue,
        issue_key,
        resolver,
        desc_ops,
    )

    patched_issue: dict[str, Any] = curr_issue
    has_caller_etag = args.get("etag") is not None
    max_attempts = (
        2 if (has_patch or has_append) and combined_desc is not None and not has_caller_etag else 1
    )
    if patch_body:
        for attempt in range(max_attempts):
            patch_headers: dict[str, str] = {}
            if if_match_val and (has_desc or has_caller_etag or combined_desc is not None):
                patch_headers["If-Match"] = f'"{if_match_val}"'
            if args.get("fencing_token") is not None:
                patch_headers["X-Fencing-Token"] = str(args["fencing_token"])
            try:
                res_patch = await ctx.client.request(
                    "PATCH",
                    f"/api/v1/issues/{encoded_issue_key}",
                    json_data=patch_body,
                    headers=patch_headers,
                    subject_token=ctx.subject_token,
                    mcp_session_id=ctx.session_id,
                )
                if isinstance(res_patch, dict):
                    patched_issue = res_patch
                break
            except KbMcpError as exc:
                if exc.code != McpErrorCode.CONFLICT_ETAG:
                    raise
                fresh_issue = None
                with contextlib.suppress(Exception):
                    fresh_issue = await ctx.client.request(
                        "GET",
                        f"/api/v1/issues/{encoded_issue_key}",
                        subject_token=ctx.subject_token,
                        mcp_session_id=ctx.session_id,
                    )
                if isinstance(fresh_issue, dict) and attempt + 1 < max_attempts:
                    curr_issue = fresh_issue
                    (
                        patch_body,
                        changed_fields,
                        combined_desc,
                        if_match_val,
                    ) = await _build_patch_body_and_changes(
                        args,
                        curr_issue,
                        issue_key,
                        resolver,
                        desc_ops,
                    )
                    if not patch_body:
                        break
                    continue
                fresh_sha = (
                    _clean_etag_str(
                        fresh_issue.get("etag") or fresh_issue.get("description_sha256")
                    )
                    if isinstance(fresh_issue, dict)
                    else _clean_etag_str(
                        curr_issue.get("etag") or curr_issue.get("description_sha256")
                    )
                )
                _raise_etag_conflict(issue_key, fresh_sha)

    if "workpad" in args and args["workpad"] is not None:
        await ctx.client.request(
            "PUT",
            f"/api/v1/issues/{encoded_issue_key}/workpad",
            json_data={"body_markdown": str(args["workpad"])},
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        changed_fields.append("workpad")

    if await _sync_assignees(args, curr_issue, encoded_issue_key=encoded_issue_key, ctx=ctx):
        changed_fields.append("assignees")

    lease_action = args.get("lease_action")
    if lease_action == "renew":
        hb_body: dict[str, Any] = {}
        if args.get("fencing_token") is not None:
            hb_body["fencing_token"] = args["fencing_token"]
        await ctx.client.request(
            "POST",
            f"/api/v1/issues/{encoded_issue_key}/lease/heartbeat",
            json_data=hb_body,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    elif lease_action == "release":
        del_params: dict[str, Any] = {}
        if args.get("fencing_token") is not None:
            del_params["fencing_token"] = args["fencing_token"]
        await ctx.client.request(
            "DELETE",
            f"/api/v1/issues/{encoded_issue_key}/lease",
            params=del_params,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    receipt: dict[str, Any] = {
        "key": issue_key,
        "changed": changed_fields,
    }
    if "description" in changed_fields:
        raw_etag = _clean_etag_str(
            patched_issue.get("etag") or patched_issue.get("description_sha256")
        )
        short = short_etag(raw_etag)
        if short:
            receipt["etag"] = short

    return receipt
