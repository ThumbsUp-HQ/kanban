# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pydantic v2 schemas and validators for scripted & editable custom fields (KB-P5-11, KAN-577)."""

from __future__ import annotations

import math
import re
import unicodedata
import urllib.parse
from datetime import date
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast

if TYPE_CHECKING:
    from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from kanban.content.normalize import normalize_to_markdown
from kanban.content.unicode_guard import (
    SURROGATE_MAX,
    SURROGATE_MIN,
    ContentNormalizeError,
    strip_invisible_and_control_chars,
)
from kanban.security.scrubber import scrub_text

MAX_BADGE_LABEL_LEN = 64
MAX_SEVERITY_SCORE = 10.0
MAX_SEVERITY_LABEL_LEN = 32
MAX_EDITABLE_TEXT_LEN = 2000
MAX_EDITABLE_URL_LEN = 2048
MAX_SELECT_OPTIONS = 50
MAX_MULTI_SELECT_ITEMS = 50

OUTPUT_FORMAT_TYPES = (
    "text",
    "number",
    "badge",
    "markdown_snippet",
    "url",
    "json_table",
    "severity_pill",
)

EDITABLE_FORMAT_TYPES = (
    "text",
    "url",
    "number",
    "select",
    "multi_select",
    "date",
    "boolean",
)

OutputFormatType = Literal[
    "text",
    "number",
    "badge",
    "markdown_snippet",
    "url",
    "json_table",
    "severity_pill",
]

EditableOutputFormatType = Literal[
    "text",
    "url",
    "number",
    "select",
    "multi_select",
    "date",
    "boolean",
]

AllOutputFormatType = Literal[
    "text",
    "number",
    "badge",
    "markdown_snippet",
    "url",
    "json_table",
    "severity_pill",
    "select",
    "multi_select",
    "date",
    "boolean",
]

BadgeColorToken = Literal["neutral", "info", "success", "warning", "danger", "accent"]

_COLUMN_KEY_REGEX = re.compile(r"^[a-z0-9_]{1,32}$")
_BADGE_DISALLOWED_CSS = re.compile(r"[;{}#]|url\(|<[^>]*>", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NESTED_QUANTIFIER_RE = re.compile(r"\([^)]*[+*][^)]*\)[+*?{]")


def check_no_surrogates(value: object) -> None:
    """Reject UTF-16 lone surrogates (0xD800..0xDFFF) recursively across JSON scalars/containers."""
    if isinstance(value, str):
        for ch in value:
            if SURROGATE_MIN <= ord(ch) <= SURROGATE_MAX:
                err_code = "INVALID_UTF8_SURROGATE"
                raise ContentNormalizeError(err_code)
    elif isinstance(value, (list, tuple)):
        for item in value:
            check_no_surrogates(item)
    elif isinstance(value, dict):
        for k, v in value.items():
            check_no_surrogates(k)
            check_no_surrogates(v)


def scrub_editable_field_value(value: Any) -> Any:  # noqa: ANN401
    """Scrub secret patterns on outbound read of persisted editable custom field values."""
    if isinstance(value, str):
        return scrub_text(value) if value else value
    if isinstance(value, list):
        return [scrub_text(item) if isinstance(item, str) and item else item for item in value]
    return value


class TableColumn(BaseModel):
    """Specification for a single column in json_table format."""

    model_config = ConfigDict(extra="forbid", strict=True)

    key: str = Field(min_length=1, max_length=32, pattern=r"^[a-z0-9_]{1,32}$")
    label: str = Field(min_length=1, max_length=64)


class TextFormatMetadata(BaseModel):
    """Configuration for text custom field output."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["text"] = "text"
    max_length: int = Field(default=280, ge=1, le=280)
    prefix: str | None = Field(default=None, max_length=16)
    monospace: bool = False


class NumberFormatMetadata(BaseModel):
    """Configuration for numeric custom field output."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["number"] = "number"
    maximum_fraction_digits: int = Field(default=2, ge=0, le=6)
    unit_suffix: str | None = Field(default=None, max_length=12)
    min_value: float | None = None
    max_value: float | None = None

    @field_validator("min_value", "max_value")
    @classmethod
    def check_finite(cls, v: float | None) -> float | None:
        """Reject non-finite float bounds."""
        if v is not None and not math.isfinite(v):
            msg = "Bound values must be finite numbers"
            raise ValueError(msg)
        return v


class BadgeFormatMetadata(BaseModel):
    """Configuration for colored badge custom field output."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["badge"] = "badge"
    color_token: BadgeColorToken
    allowed_labels: list[str] | None = Field(default=None, max_length=32)

    @field_validator("allowed_labels")
    @classmethod
    def check_allowed_labels(cls, labels: list[str] | None) -> list[str] | None:
        """Ensure allowed labels do not contain arbitrary CSS or script tags."""
        if labels is not None:
            for lbl in labels:
                if len(lbl) < 1 or len(lbl) > MAX_BADGE_LABEL_LEN:
                    msg = "Badge label length must be between 1 and 64 characters"
                    raise ValueError(msg)
                if _BADGE_DISALLOWED_CSS.search(lbl):
                    msg = f"Badge label '{lbl}' contains forbidden CSS or markup characters"
                    raise ValueError(msg)
        return labels


class MarkdownSnippetFormatMetadata(BaseModel):
    """Configuration for sanitized markdown snippet output."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["markdown_snippet"] = "markdown_snippet"
    max_chars: int = Field(default=2000, ge=1, le=2000)


class UrlFormatMetadata(BaseModel):
    """Configuration for URL custom field output."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["url"] = "url"
    allowed_schemes: list[Literal["https", "http"]] = Field(default=["https"])
    allowed_host_suffixes: list[str] | None = None


class JsonTableFormatMetadata(BaseModel):
    """Configuration for tabular JSON custom field output."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["json_table"] = "json_table"
    columns: list[TableColumn] = Field(min_length=1, max_length=10)
    max_rows: int = Field(default=50, ge=1, le=50)


class SeverityPillFormatMetadata(BaseModel):
    """Configuration for vulnerability/incident severity pill output."""

    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal["severity_pill"] = "severity_pill"


OutputFormatMetadata = Annotated[
    TextFormatMetadata
    | NumberFormatMetadata
    | BadgeFormatMetadata
    | MarkdownSnippetFormatMetadata
    | UrlFormatMetadata
    | JsonTableFormatMetadata
    | SeverityPillFormatMetadata,
    Field(discriminator="format"),
]

_METADATA_ADAPTER = TypeAdapter(OutputFormatMetadata)


# ---------------------------------------------------------------------------
# Editable Custom Field Metadata Schemas (KAN-577)
# ---------------------------------------------------------------------------


class SelectOptionItem(BaseModel):
    """Option item for select and multi_select editable custom fields."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=64)
    label: str | None = Field(default=None, max_length=64)
    color_token: BadgeColorToken = "neutral"  # noqa: S105

    @model_validator(mode="after")
    def _normalize_option(self) -> SelectOptionItem:
        check_no_surrogates(self.value)
        cleaned_val = self.value.strip()
        if not cleaned_val or len(cleaned_val) > MAX_BADGE_LABEL_LEN:
            msg = "Select option value must be 1..64 non-whitespace characters"
            raise ValueError(msg)
        if _BADGE_DISALLOWED_CSS.search(cleaned_val):
            msg = f"Select option '{cleaned_val}' contains forbidden CSS or markup characters"
            raise ValueError(msg)
        self.value = cleaned_val

        raw_label = self.label if self.label is not None else cleaned_val
        check_no_surrogates(raw_label)
        cleaned_lbl = raw_label.strip() or cleaned_val
        if len(cleaned_lbl) > MAX_BADGE_LABEL_LEN or _BADGE_DISALLOWED_CSS.search(cleaned_lbl):
            msg = f"Select option label '{cleaned_lbl}' is invalid"
            raise ValueError(msg)
        self.label = cleaned_lbl
        return self


def _validate_unique_options(options: list[SelectOptionItem]) -> list[SelectOptionItem]:
    seen: set[str] = set()
    for opt in options:
        if opt.value in seen:
            msg = f"Duplicate select option value '{opt.value}'"
            raise ValueError(msg)
        seen.add(opt.value)
    return options


class EditableTextFormatMetadata(BaseModel):
    """Configuration for editable text custom field."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["text"] = "text"
    max_length: int = Field(default=MAX_EDITABLE_TEXT_LEN, ge=1, le=MAX_EDITABLE_TEXT_LEN)
    placeholder: str | None = Field(default=None, max_length=120)
    prefix: str | None = Field(default=None, max_length=16)
    monospace: bool = False
    pattern: str | None = Field(default=None, max_length=256)

    @field_validator("pattern")
    @classmethod
    def _validate_pattern(cls, pat: str | None) -> str | None:
        if pat is None or pat == "":
            return None
        check_no_surrogates(pat)
        if _NESTED_QUANTIFIER_RE.search(pat):
            msg = "Regex pattern contains potentially unsafe nested quantifiers"
            raise ValueError(msg)
        try:
            re.compile(pat)
        except re.error as exc:
            msg = f"Invalid regular expression pattern: {exc}"
            raise ValueError(msg) from exc
        return pat


class EditableUrlFormatMetadata(BaseModel):
    """Configuration for editable URL custom field."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["url"] = "url"
    allowed_schemes: list[Literal["https", "http"]] = Field(
        default=["https", "http"], min_length=1, max_length=2
    )
    allowed_host_suffixes: list[str] | None = None
    placeholder: str | None = Field(default=None, max_length=120)


class EditableNumberFormatMetadata(BaseModel):
    """Configuration for editable number custom field."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["number"] = "number"
    maximum_fraction_digits: int = Field(default=2, ge=0, le=6)
    unit_suffix: str | None = Field(default=None, max_length=12)
    min_value: float | None = None
    max_value: float | None = None
    placeholder: str | None = Field(default=None, max_length=120)

    @field_validator("min_value", "max_value")
    @classmethod
    def _check_finite(cls, v: float | None) -> float | None:
        if v is not None and not math.isfinite(v):
            msg = "Bound values must be finite numbers"
            raise ValueError(msg)
        return v

    @model_validator(mode="after")
    def _check_min_max_order(self) -> EditableNumberFormatMetadata:
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            msg = "min_value cannot exceed max_value"
            raise ValueError(msg)
        return self


class EditableSelectFormatMetadata(BaseModel):
    """Configuration for single-select editable custom field."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["select"] = "select"
    options: list[SelectOptionItem] = Field(min_length=1, max_length=MAX_SELECT_OPTIONS)

    @field_validator("options")
    @classmethod
    def _check_options(cls, opts: list[SelectOptionItem]) -> list[SelectOptionItem]:
        return _validate_unique_options(opts)


class EditableMultiSelectFormatMetadata(BaseModel):
    """Configuration for multi-select editable custom field."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["multi_select"] = "multi_select"
    options: list[SelectOptionItem] = Field(min_length=1, max_length=MAX_SELECT_OPTIONS)
    max_selections: int = Field(default=MAX_MULTI_SELECT_ITEMS, ge=1, le=MAX_MULTI_SELECT_ITEMS)

    @field_validator("options")
    @classmethod
    def _check_options(cls, opts: list[SelectOptionItem]) -> list[SelectOptionItem]:
        return _validate_unique_options(opts)


class EditableDateFormatMetadata(BaseModel):
    """Configuration for editable ISO-8601 date custom field."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["date"] = "date"
    min_date: str | None = None
    max_date: str | None = None

    @field_validator("min_date", "max_date")
    @classmethod
    def _check_iso_date(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if not _ISO_DATE_RE.fullmatch(v):
            msg = "Date bound must match YYYY-MM-DD"
            raise ValueError(msg)
        date.fromisoformat(v)
        return v

    @model_validator(mode="after")
    def _check_date_order(self) -> EditableDateFormatMetadata:
        if self.min_date and self.max_date and self.min_date > self.max_date:
            msg = "min_date cannot be after max_date"
            raise ValueError(msg)
        return self


class EditableBooleanFormatMetadata(BaseModel):
    """Configuration for editable boolean custom field."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["boolean"] = "boolean"
    true_label: str | None = Field(default=None, max_length=32)
    false_label: str | None = Field(default=None, max_length=32)


EditableFormatMetadata = Annotated[
    EditableTextFormatMetadata
    | EditableUrlFormatMetadata
    | EditableNumberFormatMetadata
    | EditableSelectFormatMetadata
    | EditableMultiSelectFormatMetadata
    | EditableDateFormatMetadata
    | EditableBooleanFormatMetadata,
    Field(discriminator="format"),
]

_EDITABLE_METADATA_ADAPTER = TypeAdapter(EditableFormatMetadata)


def parse_output_format_metadata(
    output_format: str, raw_metadata: dict[str, Any]
) -> OutputFormatMetadata:
    """Parse and validate scripted output format metadata against strict discriminated union."""
    if output_format not in OUTPUT_FORMAT_TYPES:
        msg = f"Invalid output_format '{output_format}'; must be one of {OUTPUT_FORMAT_TYPES}"
        raise ValueError(msg)

    check_no_surrogates(raw_metadata)
    meta_dict = dict(raw_metadata)
    meta_dict["format"] = output_format
    return _METADATA_ADAPTER.validate_python(meta_dict)


def parse_editable_format_metadata(
    output_format: str, raw_metadata: dict[str, Any]
) -> EditableFormatMetadata:
    """Parse and validate editable custom field metadata against strict discriminated union."""
    if output_format not in EDITABLE_FORMAT_TYPES:
        msg = (
            f"Invalid editable output_format '{output_format}'; "
            f"must be one of {EDITABLE_FORMAT_TYPES}"
        )
        raise ValueError(msg)

    check_no_surrogates(raw_metadata)
    meta_dict = dict(raw_metadata)
    meta_dict["format"] = output_format
    return _EDITABLE_METADATA_ADAPTER.validate_python(meta_dict)


def _strip_control_chars(text: str) -> str:
    """Strip C0 and C1 control characters except newline and tab."""
    return "".join(c for c in text if unicodedata.category(c)[0] != "C" or c in ("\t", "\n", "\r"))


def _validate_text(metadata: OutputFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected str for 'text' output format, got {type(value).__name__}"
        raise TypeError(msg)
    meta = cast("TextFormatMetadata", metadata)
    cleaned = _strip_control_chars(value)
    if len(cleaned) > meta.max_length:
        msg = f"Text length ({len(cleaned)}) exceeds configured max_length ({meta.max_length})"
        raise ValueError(msg)
    return cleaned


def _validate_number(metadata: OutputFormatMetadata, value: object) -> int | float:
    # Reject bool explicitly because isinstance(True, int) is True in Python
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        msg = f"Expected numeric value for 'number' output format, got {type(value).__name__}"
        raise TypeError(msg)
    if not math.isfinite(value):
        msg = f"Numeric value must be finite; rejected {value}"
        raise ValueError(msg)
    meta = cast("NumberFormatMetadata", metadata)
    if meta.min_value is not None and value < meta.min_value:
        msg = f"Value {value} is less than minimum allowed value {meta.min_value}"
        raise ValueError(msg)
    if meta.max_value is not None and value > meta.max_value:
        msg = f"Value {value} is greater than maximum allowed value {meta.max_value}"
        raise ValueError(msg)
    return round(value, meta.maximum_fraction_digits)


def _validate_badge(metadata: OutputFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected str for 'badge' output format, got {type(value).__name__}"
        raise TypeError(msg)
    lbl = value.strip()
    if len(lbl) < 1 or len(lbl) > MAX_BADGE_LABEL_LEN:
        msg = "Badge label length must be between 1 and 64 characters"
        raise ValueError(msg)
    if _BADGE_DISALLOWED_CSS.search(lbl):
        msg = f"Badge label '{lbl}' contains disallowed CSS or markup injection"
        raise ValueError(msg)
    meta = cast("BadgeFormatMetadata", metadata)
    if meta.allowed_labels is not None and lbl not in meta.allowed_labels:
        msg = f"Badge label '{lbl}' is not in allowed_labels: {meta.allowed_labels}"
        raise ValueError(msg)
    return lbl


def _validate_markdown_snippet(metadata: OutputFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected str for 'markdown_snippet' output format, got {type(value).__name__}"
        raise TypeError(msg)
    meta = cast("MarkdownSnippetFormatMetadata", metadata)
    norm = normalize_to_markdown(value)
    norm = re.sub(r"!\[.*?\]\(.*?\)", "", norm)
    norm = re.sub(r"<[^>]*>", "", norm).strip()
    if len(norm) > meta.max_chars:
        msg = f"Markdown snippet length ({len(norm)}) exceeds max_chars ({meta.max_chars})"
        raise ValueError(msg)
    return norm


def _validate_url(metadata: OutputFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected str for 'url' output format, got {type(value).__name__}"
        raise TypeError(msg)
    raw_url = value.strip()
    parsed = urllib.parse.urlsplit(raw_url)
    meta = cast("UrlFormatMetadata", metadata)
    if not parsed.scheme or parsed.scheme.lower() not in meta.allowed_schemes:
        msg = f"URL scheme '{parsed.scheme}' not allowed; allowed schemes: {meta.allowed_schemes}"
        raise ValueError(msg)
    if parsed.username or parsed.password:
        msg = "URL with embedded credentials is strictly prohibited"
        raise ValueError(msg)
    if not parsed.hostname:
        msg = "URL must include a valid hostname"
        raise ValueError(msg)
    if meta.allowed_host_suffixes:
        h = parsed.hostname.lower()
        matched = any(
            h == s.lower() or h.endswith("." + s.lower().lstrip("."))
            for s in meta.allowed_host_suffixes
        )
        if not matched:
            msg = (
                f"Hostname '{parsed.hostname}' does not match "
                f"allowed host suffixes: {meta.allowed_host_suffixes}"
            )
            raise ValueError(msg)
    return raw_url


def _clean_table_cell(k: str, v: object, idx: int) -> object:
    if isinstance(v, (dict, list)):
        msg = f"Row {idx} key '{k}' contains nested structure; only scalars permitted"
        raise TypeError(msg)
    if isinstance(v, float) and not math.isfinite(v):
        msg = f"Row {idx} key '{k}' contains non-finite float {v}"
        raise ValueError(msg)
    cell_val = v
    if isinstance(cell_val, str):
        if "<script" in cell_val.lower():
            msg = f"Row {idx} key '{k}' contains forbidden script tag"
            raise ValueError(msg)
        cell_val = _strip_control_chars(cell_val)
    return cell_val


def _validate_json_table(metadata: OutputFormatMetadata, value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        msg = f"Expected list of dicts for 'json_table' output format, got {type(value).__name__}"
        raise TypeError(msg)
    meta = cast("JsonTableFormatMetadata", metadata)
    if len(value) > meta.max_rows:
        msg = f"Row count ({len(value)}) exceeds configured max_rows ({meta.max_rows})"
        raise ValueError(msg)
    valid_keys = {col.key for col in meta.columns}
    cleaned_rows: list[dict[str, object]] = []
    for idx, row in enumerate(value):
        if not isinstance(row, dict):
            msg = f"Row {idx} must be a dict, got {type(row).__name__}"
            raise TypeError(msg)
        cleaned_row: dict[str, object] = {}
        for k, v in row.items():
            if k not in valid_keys:
                continue
            cleaned_row[k] = _clean_table_cell(k, v, idx)
        cleaned_rows.append(cleaned_row)
    return cleaned_rows


def _check_severity_score(score: object) -> float:
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        msg = f"Expected numeric score, got {type(score).__name__}"
        raise TypeError(msg)
    if not math.isfinite(score) or score < 0.0 or score > MAX_SEVERITY_SCORE:
        msg = f"Severity score must be finite and between 0.0 and 10.0, got {score}"
        raise ValueError(msg)
    return float(score)


def _check_severity_label(label: object) -> str:
    if not isinstance(label, str) or len(label) > MAX_SEVERITY_LABEL_LEN:
        msg = "Severity label must be a string of at most 32 characters"
        raise ValueError(msg)
    if "<" in label or ">" in label:
        msg = "Severity label cannot contain HTML markup"
        raise ValueError(msg)
    return label


def _validate_severity_pill(_metadata: OutputFormatMetadata, value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = f"Expected dict for 'severity_pill' output format, got {type(value).__name__}"
        raise TypeError(msg)
    level = value.get("level")
    if level not in ("low", "medium", "high", "critical"):
        msg = (
            f"Invalid severity level '{level}'; "
            "must be one of ('low', 'medium', 'high', 'critical')"
        )
        raise ValueError(msg)
    res: dict[str, object] = {"level": level}
    if "score" in value and value["score"] is not None:
        res["score"] = _check_severity_score(value["score"])
    if "label" in value and value["label"] is not None:
        res["label"] = _check_severity_label(value["label"])
    return res


_VALIDATORS: dict[str, Callable[[OutputFormatMetadata, object], object]] = {
    "text": _validate_text,
    "number": _validate_number,
    "badge": _validate_badge,
    "markdown_snippet": _validate_markdown_snippet,
    "url": _validate_url,
    "json_table": _validate_json_table,
    "severity_pill": _validate_severity_pill,
}


def validate_field_output_value(
    output_format: str,
    metadata: OutputFormatMetadata,
    value: object,
) -> object:
    """Validate a computed custom field value against its configured metadata schema."""
    validator = _VALIDATORS.get(output_format)
    if validator is None:
        msg = f"Unsupported output format: '{output_format}'"
        raise ValueError(msg)
    return validator(metadata, value)


# ---------------------------------------------------------------------------
# Editable Per-Type Value Validators (KAN-577)
# ---------------------------------------------------------------------------


def _validate_editable_text(metadata: EditableFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected string for 'text' field, got {type(value).__name__}"
        raise TypeError(msg)
    check_no_surrogates(value)
    cleaned, _zw, _ctrl = strip_invisible_and_control_chars(value, max_input_bytes=16384)
    cleaned = cleaned.strip()
    meta = cast("EditableTextFormatMetadata", metadata)
    eff_max = min(meta.max_length, MAX_EDITABLE_TEXT_LEN)
    if len(cleaned) > eff_max:
        msg = f"Text length ({len(cleaned)}) exceeds maximum allowed ({eff_max})"
        raise ValueError(msg)
    if meta.pattern and cleaned and not re.fullmatch(meta.pattern, cleaned):
        msg = f"Value does not match required pattern '{meta.pattern}'"
        raise ValueError(msg)
    return cleaned


def _assert_allowed_url_host(hostname: str, allowed_suffixes: list[str] | None) -> None:
    if not allowed_suffixes:
        return
    host_l = hostname.lower()
    matched = any(
        host_l == s.lower() or host_l.endswith("." + s.lower().lstrip("."))
        for s in allowed_suffixes
    )
    if not matched:
        msg = f"Hostname '{hostname}' does not match allowed host suffixes: {allowed_suffixes}"
        raise ValueError(msg)


def _validate_editable_url(metadata: EditableFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected string for 'url' field, got {type(value).__name__}"
        raise TypeError(msg)
    check_no_surrogates(value)
    cleaned, _zw, _ctrl = strip_invisible_and_control_chars(value, max_input_bytes=16384)
    raw_url = cleaned.strip()
    if not raw_url or len(raw_url) > MAX_EDITABLE_URL_LEN:
        msg = f"URL must be 1..{MAX_EDITABLE_URL_LEN} non-whitespace characters"
        raise ValueError(msg)
    if any(ch.isspace() for ch in raw_url) or raw_url.startswith("//"):
        msg = "URL cannot contain whitespace or use protocol-relative ('//...') syntax"
        raise ValueError(msg)

    parsed = urllib.parse.urlsplit(raw_url)
    scheme = parsed.scheme.lower()
    meta = cast("EditableUrlFormatMetadata", metadata)
    if scheme not in ("http", "https") or scheme not in meta.allowed_schemes:
        msg = f"URL scheme '{parsed.scheme}' not allowed; allowed schemes: {meta.allowed_schemes}"
        raise ValueError(msg)
    if parsed.username or parsed.password or "@" in parsed.netloc:
        msg = "URL with embedded credentials is strictly prohibited"
        raise ValueError(msg)
    if not parsed.hostname:
        msg = "URL must include a valid hostname"
        raise ValueError(msg)
    _assert_allowed_url_host(parsed.hostname, meta.allowed_host_suffixes)
    return raw_url


def _validate_editable_number(metadata: EditableFormatMetadata, value: object) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        msg = f"Expected numeric value for 'number' field, got {type(value).__name__}"
        raise TypeError(msg)
    if not math.isfinite(value):
        msg = f"Numeric value must be finite; rejected {value}"
        raise ValueError(msg)
    meta = cast("EditableNumberFormatMetadata", metadata)
    if meta.min_value is not None and value < meta.min_value:
        msg = f"Value {value} is less than minimum allowed value {meta.min_value}"
        raise ValueError(msg)
    if meta.max_value is not None and value > meta.max_value:
        msg = f"Value {value} is greater than maximum allowed value {meta.max_value}"
        raise ValueError(msg)
    if meta.maximum_fraction_digits == 0:
        return round(value)
    if isinstance(value, int):
        return value
    return round(value, meta.maximum_fraction_digits)


def _validate_editable_select(metadata: EditableFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected string option for 'select' field, got {type(value).__name__}"
        raise TypeError(msg)
    check_no_surrogates(value)
    cleaned = value.strip()
    meta = cast("EditableSelectFormatMetadata", metadata)
    allowed = {opt.value for opt in meta.options}
    if cleaned not in allowed:
        msg = f"Option '{cleaned}' is not in configured options: {sorted(allowed)}"
        raise ValueError(msg)
    return cleaned


def _validate_editable_multi_select(metadata: EditableFormatMetadata, value: object) -> list[str]:
    if not isinstance(value, list):
        msg = f"Expected list of strings for 'multi_select' field, got {type(value).__name__}"
        raise TypeError(msg)
    check_no_surrogates(value)
    meta = cast("EditableMultiSelectFormatMetadata", metadata)
    allowed = {opt.value for opt in meta.options}
    deduped: list[str] = []
    seen: set[str] = set()
    for idx, item in enumerate(value):
        if not isinstance(item, str):
            msg = f"multi_select item at index {idx} must be a string, got {type(item).__name__}"
            raise TypeError(msg)
        cleaned = item.strip()
        if cleaned not in allowed:
            msg = f"Option '{cleaned}' is not in configured options: {sorted(allowed)}"
            raise ValueError(msg)
        if cleaned not in seen:
            seen.add(cleaned)
            deduped.append(cleaned)
    cap = min(meta.max_selections, MAX_MULTI_SELECT_ITEMS)
    if len(deduped) > cap:
        msg = f"Selection count ({len(deduped)}) exceeds maximum allowed ({cap})"
        raise ValueError(msg)
    return deduped


def _validate_editable_date(metadata: EditableFormatMetadata, value: object) -> str:
    if not isinstance(value, str):
        msg = f"Expected YYYY-MM-DD string for 'date' field, got {type(value).__name__}"
        raise TypeError(msg)
    check_no_surrogates(value)
    cleaned = value.strip()
    if not _ISO_DATE_RE.fullmatch(cleaned):
        msg = "Date value must strictly match YYYY-MM-DD"
        raise ValueError(msg)
    parsed_date = date.fromisoformat(cleaned)
    iso_str = parsed_date.isoformat()
    meta = cast("EditableDateFormatMetadata", metadata)
    if meta.min_date and iso_str < meta.min_date:
        msg = f"Date {iso_str} is earlier than minimum allowed date {meta.min_date}"
        raise ValueError(msg)
    if meta.max_date and iso_str > meta.max_date:
        msg = f"Date {iso_str} is later than maximum allowed date {meta.max_date}"
        raise ValueError(msg)
    return iso_str


def _validate_editable_boolean(_metadata: EditableFormatMetadata, value: object) -> bool:
    if not isinstance(value, bool):
        msg = f"Expected strict boolean for 'boolean' field, got {type(value).__name__}"
        raise TypeError(msg)
    return value


_EDITABLE_VALIDATORS: dict[str, Callable[[EditableFormatMetadata, object], object]] = {
    "text": _validate_editable_text,
    "url": _validate_editable_url,
    "number": _validate_editable_number,
    "select": _validate_editable_select,
    "multi_select": _validate_editable_multi_select,
    "date": _validate_editable_date,
    "boolean": _validate_editable_boolean,
}


def validate_editable_field_value(
    output_format: str,
    metadata: EditableFormatMetadata,
    value: object,
) -> object:
    """Validate an editable custom field value against its configured schema."""
    check_no_surrogates(value)
    validator = _EDITABLE_VALIDATORS.get(output_format)
    if validator is None:
        msg = f"Unsupported editable format: '{output_format}'"
        raise ValueError(msg)
    return validator(metadata, value)
