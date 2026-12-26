# Copyright 2026 Kanban Platform Contributors
"""LOD (Level of Detail) tiers and field projection tables (S11.1)."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any, Final

from mcp.errors import KbMcpError, McpErrorCode

__all__ = [
    "SHORT_ETAG_LEN",
    "Lod",
    "_compact_access_manifest",
    "extract_issue_sequence",
    "parse_lod",
    "project_doc",
    "project_entity",
    "project_issue",
    "project_project",
    "project_sticky",
    "short_etag",
    "verify_short_or_full_etag",
]

_ETAG_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12,64}$")

SHORT_ETAG_LEN: Final[int] = 12
_LINK_SUMMARY_THRESHOLD: Final[int] = 4
_STANDARD_COMMENT_WINDOW_MAX: Final[int] = 5
_UUID_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF
_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_C1_CTRL_MIN: Final[int] = 0x80
_C1_CTRL_MAX: Final[int] = 0x9F


def _has_control_or_surrogate(value: str) -> bool:
    """Return True if value contains ASCII/C1 control chars, DEL, or UTF-16 surrogates."""
    for ch in value:
        cp = ord(ch)
        if (
            cp < _ASCII_CTRL_MAX
            or cp == _ASCII_DEL
            or _C1_CTRL_MIN <= cp <= _C1_CTRL_MAX
            or _SURROGATE_MIN <= cp <= _SURROGATE_MAX
        ):
            return True
    return False


def short_etag(raw_etag_or_sha: str | None) -> str:
    """Return the 12-char lowercase hex prefix of an ETag/SHA-256, or '' when empty."""
    if not raw_etag_or_sha:
        return ""
    raw_str = str(raw_etag_or_sha)
    if _has_control_or_surrogate(raw_str):
        return ""
    cleaned = raw_str.strip().strip('"')
    if cleaned.startswith(("W/", "w/")):
        cleaned = cleaned[2:].strip().strip('"')
    cleaned = cleaned.lower()
    if not cleaned:
        return ""
    return cleaned[:SHORT_ETAG_LEN]


def _normalize_strong_caller_etag(prov_obj: object) -> str | None:
    """Validate caller-supplied strong ETag (rejecting weak W/, controls, and surrogates)."""
    if not isinstance(prov_obj, str) or not prov_obj or _has_control_or_surrogate(prov_obj):
        return None
    stripped = prov_obj.strip()
    if stripped.startswith(("W/", "w/")):
        return None
    unquoted = stripped.strip('"')
    if unquoted.startswith(("W/", "w/")):
        return None
    lowered = unquoted.lower()
    return lowered if _ETAG_HEX_RE.fullmatch(lowered) else None


def _normalize_current_etag(curr_obj: object) -> str | None:
    """Normalize current server ETag/SHA-256 (rejecting controls, surrogates, and non-hex)."""
    if not isinstance(curr_obj, str) or not curr_obj or _has_control_or_surrogate(curr_obj):
        return None
    cleaned = curr_obj.strip().strip('"')
    if cleaned.startswith(("W/", "w/")):
        cleaned = cleaned[2:].strip().strip('"')
    lowered = cleaned.lower()
    return lowered if _ETAG_HEX_RE.fullmatch(lowered) else None


def verify_short_or_full_etag(provided_etag: str, current_sha: str) -> bool:
    """Return True if strong 12..64 hex provided_etag matches a prefix of current_sha."""
    clean_provided = _normalize_strong_caller_etag(provided_etag)
    clean_current = _normalize_current_etag(current_sha)
    if clean_provided is None or clean_current is None:
        return False
    return clean_current.startswith(clean_provided)


class Lod(StrEnum):
    """Level of detail for projected MCP entity responses."""

    SUMMARY = "summary"
    STANDARD = "standard"
    FULL = "full"


def parse_lod(value: str | Lod | None) -> Lod:
    """Validate and parse lod parameter, raising VALIDATION_FAILED on invalid value."""
    if value is None:
        return Lod.SUMMARY
    if isinstance(value, Lod):
        return value
    if isinstance(value, str):
        if _has_control_or_surrogate(value):
            msg = "lod contains invalid control or surrogate characters"
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                hint="Pass lod='low' (or 'summary'), lod='standard', or lod='full'",
            )
        val_lower = value.strip().lower()
        if val_lower == "low":
            return Lod.SUMMARY
        for tier in Lod:
            if tier.value == val_lower:
                return tier
    msg = f"Unknown lod '{value}'. Must be one of: low, summary, standard, full"
    raise KbMcpError(
        McpErrorCode.VALIDATION_FAILED,
        msg,
        hint="Pass lod='low' (or 'summary'), lod='standard', or lod='full'",
    )


_SUMMARY_ISSUE_KEYS: Final[tuple[str, ...]] = (
    "key",
    "summary",
    "state",
    "priority",
)

_STANDARD_ISSUE_KEYS: Final[tuple[str, ...]] = (
    *_SUMMARY_ISSUE_KEYS,
    "etag",
    "labels",
    "cycle",
    "modules",
    "start_date",
    "due_date",
    "links",
    "description_markdown",
    "workpad",
    "comments",
)

_FULL_ISSUE_KEYS: Final[tuple[str, ...]] = (
    *_STANDARD_ISSUE_KEYS,
    "custom_fields",
    "latest_gate_verdict",
)


def _parse_seq_from_key(key: str | None) -> int:
    if not key:
        return 0
    if "-" in key:
        part = key.rsplit("-", 1)[-1]
        if part.isdigit():
            return int(part)
    elif key.isdigit():
        return int(key)
    return 0


def extract_issue_sequence(raw: dict[str, Any] | None = None, key: str | None = None) -> int:
    """Extract or parse sequence_number as int from raw dict or issue key."""
    if raw is not None:
        for field in ("sequence_number", "sequence_id"):
            val = raw.get(field)
            if val is not None:
                try:
                    return int(val)
                except (ValueError, TypeError):
                    pass
        if not key:
            raw_key = raw.get("key") or raw.get("issue_key")
            key = str(raw_key) if raw_key is not None else None
    return _parse_seq_from_key(key)


def _project_child_issue(child: dict[str, Any]) -> dict[str, Any]:
    """Project a nested child issue with key, summary, state (or RESTRICTED sentinel)."""
    if child.get("restricted") is True:
        return {
            "restricted": True,
            "label": str(child.get("label") or "🔒 Restricted Child Issue"),
        }
    c_key = str(child.get("key") or child.get("issue_key") or "")
    res: dict[str, Any] = {"key": c_key}
    if "summary" in child:
        res["summary"] = str(child["summary"]) if child["summary"] is not None else ""
    if "state" in child:
        state_val = child["state"]
        if isinstance(state_val, dict):
            res["state"] = str(state_val.get("name") or "")
        else:
            res["state"] = str(state_val) if state_val is not None else ""
    return res


def _project_parent_ref(parent: object) -> object:
    """Project parent ref as key string or RESTRICTED sentinel without leaking restricted info."""
    if parent is None or parent == "":
        return None
    if isinstance(parent, dict):
        if parent.get("restricted") is True:
            return {
                "restricted": True,
                "label": str(parent.get("label") or "🔒 Restricted Parent Issue"),
            }
        return parent.get("key") or parent.get("summary") or None
    return parent


def _normalize_issue_data(raw: dict[str, Any]) -> dict[str, Any]:
    """Ensure key is populated if key/issue_key exists."""
    if "key" not in raw and "issue_key" not in raw:
        return raw
    data = dict(raw)
    data["key"] = str(data.get("key") or data.get("issue_key") or "")
    return data


def _is_gate_pending(gate: object) -> bool:
    """Check if gate status is pending."""
    if isinstance(gate, str):
        return gate.lower() == "pending"
    if isinstance(gate, dict):
        status = gate.get("status")
        return isinstance(status, str) and status.lower() == "pending"
    return False


def _sanitize_link_endpoint(endpoint: object, *, include_summary: bool) -> object:
    if not isinstance(endpoint, dict):
        return endpoint
    if endpoint.get("restricted") is True:
        return {
            "restricted": True,
            "label": str(endpoint.get("label") or "🔒 Restricted Object"),
        }
    compact: dict[str, Any] = {}
    if "key" in endpoint:
        compact["key"] = endpoint["key"]
    if include_summary and endpoint.get("summary"):
        compact["summary"] = endpoint["summary"]
    return compact or endpoint


def _project_link_side(
    items: list[object],
    endpoint_key: str,
    *,
    include_summary: bool,
) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {"link_type": item.get("link_type")}
        if endpoint_key in item:
            entry[endpoint_key] = _sanitize_link_endpoint(
                item[endpoint_key], include_summary=include_summary
            )
        projected.append(entry)
    return projected


def _project_links_field(links_raw: object) -> dict[str, Any] | None:
    """Project links preserving RESTRICTED masking and omitting summary when >4 total links."""
    if not isinstance(links_raw, dict):
        return None
    raw_out = links_raw.get("outbound")
    raw_in = links_raw.get("inbound")
    outbound: list[object] = raw_out if isinstance(raw_out, list) else []
    inbound: list[object] = raw_in if isinstance(raw_in, list) else []
    total = len(outbound) + len(inbound)
    if total == 0:
        return None
    include_summary = total <= _LINK_SUMMARY_THRESHOLD
    projected: dict[str, Any] = {}
    if outbound:
        out_items = _project_link_side(outbound, "target", include_summary=include_summary)
        if out_items:
            projected["outbound"] = out_items
    if inbound:
        in_items = _project_link_side(inbound, "source", include_summary=include_summary)
        if in_items:
            projected["inbound"] = in_items
    if links_raw.get("truncated") is True:
        projected["truncated"] = True
    return projected or None


def _hydrate_cycle_name(cycle_val: object) -> str | None:
    """Return cycle name string, never emitting a raw UUID."""
    if isinstance(cycle_val, dict):
        name = cycle_val.get("name")
        if isinstance(name, str) and name.strip() and not _UUID_RE.match(name.strip()):
            return name.strip()
        return None
    if isinstance(cycle_val, str) and cycle_val.strip() and not _UUID_RE.match(cycle_val.strip()):
        return cycle_val.strip()
    return None


def _hydrate_module_names(modules_val: object) -> list[str] | None:
    """Return list of module name strings, never emitting raw UUIDs."""
    if not isinstance(modules_val, list):
        return None
    names: list[str] = []
    for item in modules_val:
        if isinstance(item, dict):
            name = item.get("name")
            if isinstance(name, str) and name.strip() and not _UUID_RE.match(name.strip()):
                names.append(name.strip())
        elif isinstance(item, str) and item.strip() and not _UUID_RE.match(item.strip()):
            names.append(item.strip())
    return names or None


def _project_issue_summary(raw: dict[str, Any]) -> dict[str, Any]:
    raw_norm = _normalize_issue_data(raw)
    result: dict[str, Any] = {}
    for k in _SUMMARY_ISSUE_KEYS:
        if k in raw_norm and raw_norm[k] is not None:
            result[k] = raw_norm[k]
    assignees = raw_norm.get("assignees")
    if isinstance(assignees, list) and assignees:
        result["assignees"] = assignees
    parent = _project_parent_ref(raw_norm.get("parent"))
    if parent is not None:
        result["parent"] = parent
    if isinstance(raw_norm.get("children"), list) and raw_norm["children"]:
        result["children"] = [
            _project_child_issue(c) if isinstance(c, dict) else c for c in raw_norm["children"]
        ]
    gate = raw_norm.get("gate")
    if _is_gate_pending(gate):
        result["gate"] = gate
    return result


def _project_standard_comments(comments: object) -> list[Any] | None:
    if not isinstance(comments, list) or not comments:
        return None
    if len(comments) > _STANDARD_COMMENT_WINDOW_MAX and not any(
        isinstance(c, dict) and "omitted" in c for c in comments
    ):
        return [
            comments[0],
            {
                "omitted": (
                    f"+{len(comments) - _STANDARD_COMMENT_WINDOW_MAX} "
                    "middle comments; pass lod='full' for all"
                )
            },
            *comments[-4:],
        ]
    return comments


def _populate_standard_metadata(raw_norm: dict[str, Any], result: dict[str, Any]) -> None:
    etag_val = short_etag(
        str(raw_norm.get("etag") or raw_norm.get("description_sha256") or "") or None
    )
    if etag_val:
        result["etag"] = etag_val

    labels = raw_norm.get("labels")
    if isinstance(labels, list) and labels:
        result["labels"] = labels

    cycle_name = _hydrate_cycle_name(raw_norm.get("cycle"))
    if cycle_name:
        result["cycle"] = cycle_name

    module_names = _hydrate_module_names(raw_norm.get("modules"))
    if module_names:
        result["modules"] = module_names

    for date_key in ("start_date", "due_date"):
        if raw_norm.get(date_key) not in (None, ""):
            result[date_key] = raw_norm[date_key]


def _project_issue_standard(raw: dict[str, Any]) -> dict[str, Any]:
    raw_norm = _normalize_issue_data(raw)
    result = _project_issue_summary(raw_norm)
    _populate_standard_metadata(raw_norm, result)

    links = _project_links_field(raw_norm.get("links"))
    if links is not None:
        result["links"] = links

    if "description_markdown" in raw_norm and raw_norm["description_markdown"] is not None:
        result["description_markdown"] = raw_norm["description_markdown"]

    workpad = raw_norm.get("workpad")
    if isinstance(workpad, str) and workpad.strip():
        result["workpad"] = workpad

    projected_comments = _project_standard_comments(raw_norm.get("comments"))
    if projected_comments is not None:
        result["comments"] = projected_comments

    return result


def _compact_manifest_principals(manifest: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Extract and compact users, groups, agents, and principals lists."""
    groups_out: dict[str, list[dict[str, Any]]] = {}
    for p_group in ("users", "groups", "agents", "principals"):
        items = manifest.get(p_group)
        if not isinstance(items, list):
            continue
        compact_list: list[dict[str, Any]] = []
        for p in items:
            if not isinstance(p, dict):
                continue
            entry: dict[str, Any] = {}
            handle = p.get("handle") or p.get("slug") or p.get("name")
            if handle:
                s_handle = str(handle).strip()
                entry["handle"] = s_handle if s_handle.startswith("@") else f"@{s_handle}"
            if p.get("grant_source"):
                entry["grant_source"] = p["grant_source"]
            if p.get("capabilities"):
                entry["capabilities"] = p["capabilities"]
            if entry:
                compact_list.append(entry)
        if compact_list:
            groups_out[p_group] = compact_list
    return groups_out


def _compact_inherited_scope(inh: object) -> object:
    """Compact inherited scope object, retaining only kind, scope_label, project_key."""
    if not isinstance(inh, dict):
        return inh
    compact_inh: dict[str, Any] = {}
    for k in ("kind", "scope_label", "project_key"):
        if inh.get(k) is not None:
            compact_inh[k] = inh[k]
    return compact_inh or None


def _compact_access_manifest(manifest: object) -> object:
    """Compact access_manifest by stripping internal UUIDs, zero counts, and redundant keys."""
    if not isinstance(manifest, dict):
        return manifest

    compact: dict[str, Any] = {}
    if manifest.get("pill_label"):
        compact["pill_label"] = manifest["pill_label"]

    eg_count = manifest.get("explicit_grant_count")
    if isinstance(eg_count, int) and eg_count > 0:
        compact["explicit_grant_count"] = eg_count

    red_count = manifest.get("redacted_count")
    if isinstance(red_count, int) and red_count > 0:
        compact["redacted_count"] = red_count

    if "inherited_scope" in manifest:
        compact_inh = _compact_inherited_scope(manifest["inherited_scope"])
        if compact_inh is not None:
            compact["inherited_scope"] = compact_inh

    compact.update(_compact_manifest_principals(manifest))

    if manifest.get("caller_capabilities"):
        compact["caller_capabilities"] = manifest["caller_capabilities"]
    if manifest.get("scope"):
        compact["scope"] = manifest["scope"]

    return compact or manifest


def _format_provenance_handle(val: object) -> str | None:
    """Format provenance creator as clean @handle string."""
    if isinstance(val, dict):
        h = val.get("handle") or val.get("name") or val.get("id")
        if h is not None:
            s = str(h).strip()
            return s if s.startswith("@") else f"@{s}"
        return None
    if isinstance(val, str) and val.strip():
        s = val.strip()
        return s if s.startswith("@") else f"@{s}"
    return None


def _get_raw_provenance_dict(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Extract dictionary representation of provenance from issue data."""
    if "provenance" in raw:
        prov_val = raw["provenance"]
        if isinstance(prov_val, dict):
            return prov_val
        return None
    prov_dict: dict[str, Any] = {}
    for pkey in ("created_by", "original_created_by", "creator_modified_by", "overridden"):
        if pkey in raw and raw[pkey] is not None:
            prov_dict[pkey] = raw[pkey]
    return prov_dict or None


def _extract_provenance(raw: dict[str, Any]) -> dict[str, Any] | None:
    if "provenance" in raw and not isinstance(raw["provenance"], dict) and raw["provenance"]:
        return {"raw": raw["provenance"]}

    prov_dict = _get_raw_provenance_dict(raw)
    if not prov_dict:
        return None

    result: dict[str, Any] = {}
    created_by = _format_provenance_handle(prov_dict.get("created_by"))
    if created_by:
        result["created_by"] = created_by

    is_overridden_false = prov_dict.get("overridden") is False
    if not is_overridden_false:
        orig = _format_provenance_handle(prov_dict.get("original_created_by"))
        if orig:
            result["original_created_by"] = orig
        if prov_dict.get("overridden") is True:
            result["overridden"] = True

    if prov_dict.get("creator_modified_by") is not None:
        mod = _format_provenance_handle(prov_dict["creator_modified_by"])
        if mod:
            result["creator_modified_by"] = mod

    if prov_dict.get("source"):
        result["source"] = prov_dict["source"]

    return result or None


def _project_issue_full(raw: dict[str, Any]) -> dict[str, Any]:
    raw_norm = _normalize_issue_data(raw)
    result = _project_issue_standard(raw_norm)
    comments = raw_norm.get("comments")
    if isinstance(comments, list) and comments:
        result["comments"] = comments
    custom_fields = raw_norm.get("custom_fields")
    if isinstance(custom_fields, dict) and custom_fields:
        result["custom_fields"] = custom_fields
    if raw_norm.get("latest_gate_verdict") is not None:
        result["latest_gate_verdict"] = raw_norm["latest_gate_verdict"]
    return result


def project_issue(raw: dict[str, Any], lod: Lod | str) -> dict[str, Any]:
    """Project issue dictionary according to specified LOD tier."""
    tier = parse_lod(lod)
    if tier == Lod.SUMMARY:
        return _project_issue_summary(raw)
    if tier == Lod.STANDARD:
        return _project_issue_standard(raw)
    return _project_issue_full(raw)


def project_doc(raw: dict[str, Any], lod: Lod | str) -> dict[str, Any]:
    """Project doc dictionary according to specified LOD tier."""
    tier = parse_lod(lod)
    summary_keys = ("id", "key", "title", "project", "state", "updated_at")
    standard_keys = (*summary_keys, "content_markdown", "parent", "labels", "etag", "access")
    full_keys = (*standard_keys, "access_manifest", "comments", "activity", "provenance")

    active_keys: tuple[str, ...]
    if tier == Lod.SUMMARY:
        active_keys = summary_keys
    elif tier == Lod.STANDARD:
        active_keys = standard_keys
    else:
        active_keys = full_keys

    result: dict[str, Any] = {}
    for k in active_keys:
        if k in ("comments", "activity") and tier == Lod.FULL:
            items = raw.get(k)
            if isinstance(items, list):
                result[k] = items[-50:]
            elif k in raw:
                result[k] = raw[k]
        elif k in raw:
            result[k] = raw[k]
    return result


def project_sticky(raw: dict[str, Any], lod: Lod | str) -> dict[str, Any]:
    """Project sticky dictionary according to specified LOD tier."""
    tier = parse_lod(lod)
    summary_keys = ("id", "project", "color", "content", "position")
    standard_keys = (*summary_keys, "content_markdown", "author", "updated_at", "access")
    full_keys = (*standard_keys, "access_manifest", "promoted_to_doc_id", "provenance")

    active_keys: tuple[str, ...]
    if tier == Lod.SUMMARY:
        active_keys = summary_keys
    elif tier == Lod.STANDARD:
        active_keys = standard_keys
    else:
        active_keys = full_keys

    result: dict[str, Any] = {}
    for k in active_keys:
        if k in raw:
            result[k] = raw[k]
    return result


def project_project(raw: dict[str, Any], lod: Lod | str) -> dict[str, Any]:
    """Project project dictionary according to specified LOD tier."""
    tier = parse_lod(lod)
    summary_keys = ("id", "key", "name", "status")
    standard_keys = (
        *summary_keys,
        "description",
        "modules_enabled",
        "feature_overrides",
        "effective_features",
        "lead",
        "created_at",
        "access",
    )
    full_keys = (*standard_keys, "access_manifest", "members", "cycle_count", "issue_count")

    active_keys: tuple[str, ...]
    if tier == Lod.SUMMARY:
        active_keys = summary_keys
    elif tier == Lod.STANDARD:
        active_keys = standard_keys
    else:
        active_keys = full_keys

    result: dict[str, Any] = {}
    for k in active_keys:
        if k in raw:
            result[k] = raw[k]
    return result


def project_entity(kind: str, raw: dict[str, Any], lod: Lod | str) -> dict[str, Any]:
    """Dispatch projection for any entity kind."""
    normalized_kind = kind.lower().strip()
    if normalized_kind == "issue":
        return project_issue(raw, lod)
    if normalized_kind == "doc":
        return project_doc(raw, lod)
    if normalized_kind == "sticky":
        return project_sticky(raw, lod)
    if normalized_kind == "project":
        return project_project(raw, lod)

    # Fallback generic projection
    tier = parse_lod(lod)
    if tier == Lod.SUMMARY:
        return {k: raw[k] for k in ("id", "key", "title", "name") if k in raw}
    return raw
