# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""JSON schema utilities for strict structured outputs and provider compatibility."""

from __future__ import annotations

import copy
import json
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pydantic import BaseModel

__all__ = [
    "clean_gemini_schema",
    "clean_ollama_schema",
    "dereference_json_schema",
    "extract_first_json_object",
    "extract_json_objects",
    "make_strict_json_schema",
    "strip_think_tags",
]

_RE_THINK_TAGS: re.Pattern[str] = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_RE_CODE_FENCE: re.Pattern[str] = re.compile(
    r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE
)
_RE_XML_TAG: re.Pattern[str] = re.compile(r"</?[a-zA-Z][a-zA-Z0-9:_-]*(?:\s+[^>]*)?>")


def strip_think_tags(text: str) -> str:
    """Strip reasoning model <think>...</think> blocks and trim surrounding whitespace."""
    if "<think" not in text.lower():
        return text.strip()
    return _RE_THINK_TAGS.sub("", text).strip()


def _scan_balanced_json_dicts(text: str) -> list[dict[str, Any]]:
    """Scan text for balanced JSON objects using json.JSONDecoder().raw_decode."""
    decoder = json.JSONDecoder()
    results: list[dict[str, Any]] = []
    idx = 0
    length = len(text)
    while idx < length:
        brace_idx = text.find("{", idx)
        if brace_idx == -1:
            break
        try:
            obj, end_idx = decoder.raw_decode(text, brace_idx)
        except json.JSONDecodeError:
            idx = brace_idx + 1
            continue
        if isinstance(obj, dict):
            results.append(obj)
            idx = end_idx
        else:
            idx = brace_idx + 1
    return results


def extract_json_objects(text: str) -> list[dict[str, Any]]:  # noqa: C901
    """Extract balanced JSON dict objects after stripping think tags, fences, and XML."""
    cleaned = strip_think_tags(text)
    if not cleaned:
        return []

    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(obj: dict[str, Any]) -> None:
        canon = json.dumps(obj, sort_keys=True)
        if canon not in seen:
            seen.add(canon)
            found.append(obj)

    # Stage 1: direct parse of cleaned text
    if cleaned.startswith("{") and cleaned.endswith("}"):
        try:
            direct = json.loads(cleaned)
            if isinstance(direct, dict):
                _add(direct)
        except (ValueError, TypeError):
            pass

    # Stage 2: markdown code fences
    for match in _RE_CODE_FENCE.finditer(cleaned):
        for obj in _scan_balanced_json_dicts(match.group(1)):
            _add(obj)

    # Stage 3a: balanced raw_decode scan on unmodified cleaned text
    for obj in _scan_balanced_json_dicts(cleaned):
        _add(obj)

    # Stage 3b: XML wrapper stripping (space replacement) only if nothing found yet
    if not found:
        unwrapped = _RE_XML_TAG.sub(" ", cleaned)
        for obj in _scan_balanced_json_dicts(unwrapped):
            _add(obj)

    return found


def extract_first_json_object(text: str) -> dict[str, Any] | None:
    """Return the first balanced JSON dict extracted from text, or None."""
    objs = extract_json_objects(text)
    return objs[0] if objs else None


def dereference_json_schema(schema: dict[str, Any]) -> dict[str, Any]:  # noqa: C901
    """Inline and dereference all $defs and definitions in a JSON schema.

    Produces a flat, self-contained schema with all $ref pointers resolved,
    eliminating top-level $defs and definitions keywords.
    """
    schema_copy = copy.deepcopy(schema)
    defs: dict[str, Any] = {}
    if "$defs" in schema_copy and isinstance(schema_copy["$defs"], dict):
        defs.update(schema_copy["$defs"])
    if "definitions" in schema_copy and isinstance(schema_copy["definitions"], dict):
        defs.update(schema_copy["definitions"])

    def _resolve_ref(ref_str: str) -> dict[str, Any]:
        prefix_defs = "#/$defs/"
        prefix_definitions = "#/definitions/"
        key = None
        if ref_str.startswith(prefix_defs):
            key = ref_str[len(prefix_defs) :]
        elif ref_str.startswith(prefix_definitions):
            key = ref_str[len(prefix_definitions) :]
        if key and key in defs:
            return copy.deepcopy(defs[key])
        return {}

    def _walk(node: Any, seen_refs: set[str] | None = None) -> Any:  # noqa: ANN401
        if seen_refs is None:
            seen_refs = set()
        if isinstance(node, dict):
            if "$ref" in node and isinstance(node["$ref"], str):
                ref = node["$ref"]
                if ref not in seen_refs:
                    target = _resolve_ref(ref)
                    merged = {k: v for k, v in node.items() if k != "$ref"}
                    resolved = _walk(target, seen_refs | {ref})
                    if isinstance(resolved, dict):
                        merged = {**resolved, **merged}
                    return merged
                return {k: v for k, v in node.items() if k != "$ref"}
            result: dict[str, Any] = {}
            for k, v in node.items():
                if k in ("$defs", "definitions"):
                    continue
                result[k] = _walk(v, seen_refs)
            return result
        if isinstance(node, list):
            return [_walk(item, seen_refs) for item in node]
        return node

    dereferenced = _walk(schema_copy)
    if isinstance(dereferenced, dict):
        dereferenced.pop("$defs", None)
        dereferenced.pop("definitions", None)
        return dereferenced
    return schema_copy


_OLLAMA_STRIP: frozenset[str] = frozenset({"$defs", "definitions", "title", "default", "$schema"})
_GEMINI_STRIP: frozenset[str] = _OLLAMA_STRIP | {"additionalProperties"}


def _collapse_nullable(node: dict[str, Any]) -> dict[str, Any]:
    """Collapse anyOf unions with null branches into the single remaining branch."""
    branches = node.get("anyOf")
    if not isinstance(branches, list):
        return node
    non_null = [b for b in branches if not (isinstance(b, dict) and b.get("type") == "null")]
    if len(non_null) == 1 and isinstance(non_null[0], dict):
        rest = {k: v for k, v in node.items() if k != "anyOf"}
        return {**non_null[0], **rest}
    if len(non_null) != len(branches) and non_null:
        return {**{k: v for k, v in node.items() if k != "anyOf"}, "anyOf": non_null}
    return node


def _strip_node(node: Any, strip: frozenset[str]) -> Any:  # noqa: ANN401
    if isinstance(node, dict):
        cleaned: dict[str, Any] = {}
        for k, v in node.items():
            if k in strip:
                continue
            if k == "properties" and isinstance(v, dict):
                cleaned[k] = {pk: _strip_node(pv, strip) for pk, pv in v.items()}
            else:
                cleaned[k] = _strip_node(v, strip)
        return _collapse_nullable(cleaned)
    if isinstance(node, list):
        return [_strip_node(i, strip) for i in node]
    return node


def _clean(raw: dict[str, Any], strip: frozenset[str]) -> dict[str, Any]:
    res = _strip_node(dereference_json_schema(raw), strip)
    return res if isinstance(res, dict) else {}


def clean_ollama_schema(schema: dict[str, Any] | type[BaseModel]) -> dict[str, Any]:
    """Produce flat Ollama-safe schema: no $defs/$ref/title/default/$schema/nullable anyOf."""
    if isinstance(schema, dict):
        return _clean(schema, _OLLAMA_STRIP)
    if hasattr(schema, "model_json_schema"):
        return _clean(schema.model_json_schema(), _OLLAMA_STRIP)
    msg = "Expected dict or BaseModel class"
    raise TypeError(msg)


def clean_gemini_schema(schema: dict[str, Any] | type[BaseModel]) -> dict[str, Any]:
    """Produce Gemini-compatible OpenAPI subset schema without $defs, $ref, title, or default."""
    if isinstance(schema, dict):
        raw_schema: dict[str, Any] = schema
    elif hasattr(schema, "model_json_schema"):
        raw_schema = schema.model_json_schema()
    else:
        msg = "Expected dict or BaseModel class"
        raise TypeError(msg)

    return _clean(raw_schema, _GEMINI_STRIP)


def _enforce_strict_dict(node: dict[str, Any]) -> None:
    """Enforce strict structured output rules on dictionary schema node."""
    if node.get("type") == "object" or "properties" in node:
        node["additionalProperties"] = False
        props = node.setdefault("properties", {})
        if isinstance(props, dict):
            req_list = node.setdefault("required", [])
            for prop in props:
                if prop not in req_list:
                    req_list.append(prop)
    for v in node.values():
        _enforce_strict(v)


def _enforce_strict(node: object) -> None:
    """Recursively enforce additionalProperties=False and required fields."""
    if isinstance(node, dict):
        _enforce_strict_dict(node)
    elif isinstance(node, list):
        for item in node:
            _enforce_strict(item)


def make_strict_json_schema(model: type[BaseModel], *, dereference: bool = False) -> dict[str, Any]:
    """Generate OpenAI-compliant strict JSON schema with additionalProperties=False.

    If dereference=True, inlines any $defs or $ref references.
    """
    raw_schema = model.model_json_schema()
    if dereference:
        raw_schema = dereference_json_schema(raw_schema)
    _enforce_strict(raw_schema)
    return raw_schema
