# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Verification proof model and path invariants for issue workflow (KB-P4-06, KAN-45)."""

from __future__ import annotations

import re
import unicodedata
import urllib.parse
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

__all__ = [
    "ARTIFACT_PATH_REGEX",
    "CI_RUN_URL_REGEX",
    "PASSING_PROOF_GRADES",
    "QA_DIR_REGEX",
    "REPORT_PATH_REGEX",
    "CommittedProofVerificationResult",
    "RealityCheckerProof",
    "VerificationProof",
    "hydrate_verification_proof",
    "validate_ci_run_url",
    "validate_ci_run_url_live",
    "validate_proof_ticket_key",
    "validate_reality_checker_report",
    "verify_committed_verification_proof",
]

PASSING_PROOF_GRADES: Final[frozenset[str]] = frozenset({"A", "A-", "A+"})

QA_DIR_REGEX: Final[str] = r"\Adocs/qa/([A-Z][A-Z0-9]{1,9}-[0-9]{1,18})/?\Z"
ARTIFACT_PATH_REGEX: Final[str] = (
    r"\Adocs/qa/([A-Z][A-Z0-9]{1,9}-[0-9]{1,18})/([A-Za-z0-9._/-]{1,200})\Z"
)
REPORT_PATH_REGEX: Final[str] = (
    r"\Adocs/qa/([A-Z][A-Z0-9]{1,9}-[0-9]{1,18})/reality-checker-report\.md\Z"
)
CI_RUN_URL_REGEX: Final[str] = r"\Ahttps://[A-Za-z0-9\-._~:/?#$!&*+,;=]{1,2048}\Z"

_QA_DIR_PAT: Final[re.Pattern[str]] = re.compile(QA_DIR_REGEX)
_ARTIFACT_PAT: Final[re.Pattern[str]] = re.compile(ARTIFACT_PATH_REGEX)
_REPORT_PAT: Final[re.Pattern[str]] = re.compile(REPORT_PATH_REGEX)
_TICKET_KEY_PAT: Final[re.Pattern[str]] = re.compile(r"\A[A-Z][A-Z0-9]{1,9}-[0-9]{1,18}\Z")
_STRUCTURED_GRADE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?i:grade|overall[ \t]+quality[ \t]+rating|rating)[*_`\[\]\(\)]{0,3}[ \t]*"
    r"[:=][*_`\[\]\(\)]{0,3}[ \t]*[*_`\[\(]{0,3}([A-F][+-]?)(?![A-Za-z0-9+-])"
    r"|\|[ \t]*[*_`\[\]\(\)]{0,3}(?i:(?:final[ \t]+)?grade|overall[ \t]+quality[ \t]+rating|rating)"
    r"[:=]?[*_`\[\]\(\)]{0,3}[ \t]*\|[ \t]*[*_`\[\(]{0,3}([A-F][+-]?)(?![A-Za-z0-9+-])"
    r"|^[ \t]*[-*]?[ \t]*[*_`\[\(]{0,3}"
    r"(?i:(?:final[ \t]+)?grade|overall[ \t]+quality[ \t]+rating|quality[ \t]+rating)"
    r"[*_`\[\]\(\)]{0,3}[ \t]+[*_`\[\(]{0,3}([A-F][+-]?)(?![A-Za-z0-9+-]))",
    re.MULTILINE,
)
_FAIL_CONTRA_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])FAIL(?!(?:[-_]closed|[-_]safe)(?![A-Za-z0-9_-]))(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_STRUCTURED_READY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?i:verdict|production[ \t]+readiness|deployment[ \t]+status|status)"
    r"[*_`\[\]\(\)]{0,3}[ \t]*[:=][*_`\[\]\(\)]{0,3}[ \t]*[*_`\[\(\]]{0,3}READY(?![A-Za-z0-9_-])"
    r"|\|[ \t]*[*_`\[\]\(\)]{0,3}"
    r"(?i:verdict|production[ \t]+readiness|deployment[ \t]+status|status)"
    r"[:=]?[*_`\[\]\(\)]{0,3}[ \t]*\|[ \t]*[*_`\[\(]{0,3}READY(?![A-Za-z0-9_-])"
    r"|^[ \t]*[-*]?[ \t]*[*_`\[\(]{0,3}READY(?![A-Za-z0-9_-]))",
    re.MULTILINE,
)

_FORBIDDEN_URL_CHARS: Final[set[str]] = {
    "[",
    "]",
    "(",
    ")",
    "<",
    ">",
    '"',
    "'",
    "`",
    "|",
    "\n",
    "\r",
    "\t",
    " ",
}


def _check_no_traversal(path: str) -> None:
    """Ensure path contains no directory traversal (..) or double slashes (//)."""
    if ".." in path:
        msg = f"Path '{path}' contains forbidden directory traversal '..'"
        raise ValueError(msg)
    if "//" in path:
        msg = f"Path '{path}' contains forbidden double slash '//'"
        raise ValueError(msg)


MAX_CI_RUN_URL_LEN: Final[int] = 2048
_MIN_PORT: Final[int] = 1
_MAX_PORT: Final[int] = 65535
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF


def _validate_ci_url_chars(v: str) -> None:
    """Reject forbidden delimiters, backslashes, control chars, and UTF-16 surrogates."""
    if "\\" in v or any(ch in _FORBIDDEN_URL_CHARS for ch in v):
        msg = f"ci_run_url '{v}' contains forbidden characters or Markdown delimiters"
        raise ValueError(msg)
    for idx, ch in enumerate(v):
        cp = ord(ch)
        if cp <= _ASCII_CTRL_MAX or cp == _ASCII_DEL:
            msg = f"ci_run_url contains forbidden characters (control char at offset {idx})"
            raise ValueError(msg)
        if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
            msg = f"ci_run_url contains invalid UTF-16 lone surrogate at offset {idx}"
            raise ValueError(msg)


def validate_ci_run_url(v: str) -> str:
    """Validate ci_run_url via urllib.parse.urlsplit ensuring safe https and no credentials."""
    if len(v) < 1 or len(v) > MAX_CI_RUN_URL_LEN:
        msg = f"ci_run_url length ({len(v)}) must be between 1 and {MAX_CI_RUN_URL_LEN} characters"
        raise ValueError(msg)
    _validate_ci_url_chars(v)

    parsed = urllib.parse.urlsplit(v)
    if parsed.scheme != "https":
        msg = f"ci_run_url scheme must be 'https', got '{parsed.scheme}'"
        raise ValueError(msg)
    if not parsed.netloc or not parsed.hostname:
        msg = "ci_run_url must contain a non-empty host"
        raise ValueError(msg)
    if (
        parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
        or "%40" in parsed.netloc.lower()
    ):
        msg = "ci_run_url must not contain user credentials"
        raise ValueError(msg)
    try:
        port = parsed.port
    except ValueError as exc:
        msg = f"ci_run_url contains invalid port: {exc}"
        raise ValueError(msg) from exc
    if port is not None and not (_MIN_PORT <= port <= _MAX_PORT):
        msg = f"ci_run_url port {port} must be between {_MIN_PORT} and {_MAX_PORT}"
        raise ValueError(msg)

    return v


async def validate_ci_run_url_live(
    v: str,
    head_sha: str,
    *,
    air_gap_mode: bool = False,
    auth_token: str | None = None,
) -> str:
    """Validate ci_run_url syntax and verify live passing CI check-run status."""
    clean_url = validate_ci_run_url(v)
    from kanban.workflows.attestation_gate import verify_live_ci_check_run  # noqa: PLC0415

    res = await verify_live_ci_check_run(
        clean_url,
        head_sha,
        air_gap_mode=air_gap_mode,
        auth_token=auth_token,
    )
    if not res.verified:
        msg = f"Live CI check-run verification failed: {res.error_detail}"
        raise ValueError(msg)
    return clean_url


def _pydantic_pattern(rx: str) -> str:
    r"""Convert Python \Z anchor to Rust-compatible \z for Pydantic validation."""
    return rx.replace(r"\Z", r"\z")


class RealityCheckerProof(BaseModel):
    """Reality-checker forensic report proof block."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["READY", "NEEDS_WORK"]
    grade: Annotated[str, Field(pattern=r"^[A-F][+-]?$")]
    report_path: Annotated[
        str,
        Field(pattern=_pydantic_pattern(REPORT_PATH_REGEX)),
    ]

    @field_validator("report_path", mode="before")
    @classmethod
    def _pre_validate_report_path(cls, v: object) -> object:
        if isinstance(v, str) and "//" in v:
            msg = f"Path '{v}' contains forbidden double slash '//'"
            raise ValueError(msg)
        return v

    @field_validator("report_path")
    @classmethod
    def _validate_report_path(cls, v: str) -> str:
        _check_no_traversal(v)
        if not _REPORT_PAT.match(v):
            msg = f"report_path '{v}' does not match canonical reality-checker-report.md path"
            raise ValueError(msg)
        return v


class VerificationProof(BaseModel):
    """Pydantic model representing structured forensic verification proof packet."""

    model_config = ConfigDict(extra="forbid")

    qa_dir: Annotated[str, Field(pattern=_pydantic_pattern(QA_DIR_REGEX))]
    artifacts: Annotated[
        list[
            Annotated[
                str,
                Field(pattern=_pydantic_pattern(ARTIFACT_PATH_REGEX)),
            ]
        ],
        Field(min_length=1, max_length=50),
    ]
    reality_checker: RealityCheckerProof | None = None
    ci_run_url: Annotated[str, Field(pattern=_pydantic_pattern(CI_RUN_URL_REGEX))]

    @model_validator(mode="after")
    def _reject_smuggled_reality_checker_report(self) -> VerificationProof:
        if self.reality_checker is None:
            for item in self.artifacts:
                if item.lower().endswith("/reality-checker-report.md"):
                    msg = (
                        f"Artifact '{item}' cannot be included in artifacts[] when "
                        "reality_checker is omitted"
                    )
                    raise ValueError(msg)
        return self

    @field_validator("qa_dir")
    @classmethod
    def _validate_qa_dir(cls, v: str) -> str:
        _check_no_traversal(v)
        return v

    @field_validator("artifacts")
    @classmethod
    def _validate_artifacts(cls, v: list[str]) -> list[str]:
        if len(v) < 1:
            msg = "VerificationProof.artifacts must contain at least 1 artifact"
            raise ValueError(msg)
        for item in v:
            _check_no_traversal(item)
            if item.endswith("/"):
                msg = f"Artifact path '{item}' cannot end with a trailing slash"
                raise ValueError(msg)
            segments = item.split("/")
            if any(seg in (".", "..") for seg in segments):
                msg = f"Artifact path '{item}' contains forbidden dot segments"
                raise ValueError(msg)
        return v

    @field_validator("ci_run_url")
    @classmethod
    def _validate_ci_run_url(cls, v: str) -> str:
        return validate_ci_run_url(v)


_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F


def _validate_raw_path_chars(item: str, *, label: str = "Artifact path") -> None:
    """Reject control characters, UTF-16 lone surrogates, and '%' in a path string."""
    for idx, ch in enumerate(item):
        cp = ord(ch)
        if cp < _ASCII_CTRL_MAX or cp == _ASCII_DEL:
            msg = f"{label} '{item}' contains forbidden control character"
            raise ValueError(msg)
        if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
            msg = f"{label} '{item}' contains invalid UTF-16 lone surrogate at offset {idx}"
            raise ValueError(msg)
    if "%" in item:
        msg = f"{label} '{item}' contains forbidden percent '%' character"
        raise ValueError(msg)


def _validate_raw_path_entry(item: object, *, label: str = "Artifact path") -> str:
    """Validate a raw path entry against traversal, delimiters, spaces, and control/% chars."""
    if not isinstance(item, str):
        msg = f"{label} must be a string"
        raise TypeError(msg)
    if not item or not item.strip():
        msg = f"{label} cannot be empty"
        raise ValueError(msg)
    if item != item.strip():
        msg = f"{label} '{item}' cannot contain leading or trailing whitespace"
        raise ValueError(msg)
    _validate_raw_path_chars(item, label=label)
    for bad_seq, bad_label in (
        ("\\", "forbidden backslash"),
        ("//", "forbidden double slash '//'"),
        (":", "forbidden colon ':'"),
    ):
        if bad_seq in item:
            msg = f"{label} '{item}' contains {bad_label}"
            raise ValueError(msg)
    if item.startswith("/") or item.endswith("/"):
        msg = f"{label} '{item}' cannot start or end with '/'"
        raise ValueError(msg)
    if any(seg in (".", "..") for seg in item.split("/")):
        msg = f"{label} '{item}' contains forbidden dot segments"
        raise ValueError(msg)
    return item


def _validate_raw_artifact_entry(item: object) -> str:
    """Validate a raw artifact path before docs/qa/<KEY>/ hydration."""
    return _validate_raw_path_entry(item, label="Artifact path")


def _hydrate_qa_dir(raw_qa_dir: object, clean_key: str) -> str:
    """Validate or default qa_dir for hydrate_verification_proof."""
    if raw_qa_dir is None:
        return f"docs/qa/{clean_key}/"
    if not isinstance(raw_qa_dir, str):
        msg = "qa_dir must be a string"
        raise TypeError(msg)
    if not raw_qa_dir or not raw_qa_dir.strip():
        msg = "qa_dir cannot be empty"
        raise ValueError(msg)
    if raw_qa_dir != raw_qa_dir.strip():
        msg = f"qa_dir '{raw_qa_dir}' cannot contain leading or trailing whitespace"
        raise ValueError(msg)
    _validate_raw_path_entry(raw_qa_dir.removesuffix("/"), label="qa_dir")
    m_dir = _QA_DIR_PAT.match(raw_qa_dir)
    if not m_dir:
        msg = f"qa_dir '{raw_qa_dir}' does not match canonical docs/qa/<KEY>/ format"
        raise ValueError(msg)
    if m_dir.group(1) != clean_key:
        msg = f"qa_dir '{raw_qa_dir}' does not match expected ticket key '{clean_key}'"
        raise ValueError(msg)
    return raw_qa_dir


def _hydrate_reality_checker_proof(raw_rc: object, clean_key: str) -> dict[str, Any]:
    """Validate and hydrate optional reality_checker proof sub-dictionary."""
    if not isinstance(raw_rc, dict):
        msg = "reality_checker must be a dictionary"
        raise TypeError(msg)
    rc_copy = dict(raw_rc)
    raw_rep = rc_copy.get("report_path")
    if raw_rep is None:
        rc_copy["report_path"] = f"docs/qa/{clean_key}/reality-checker-report.md"
    else:
        clean_rep = _validate_raw_path_entry(raw_rep, label="report_path")
        m_rep = _REPORT_PAT.match(clean_rep)
        if not m_rep:
            msg = (
                f"report_path '{clean_rep}' does not match canonical "
                "docs/qa/<KEY>/reality-checker-report.md format"
            )
            raise ValueError(msg)
        if m_rep.group(1) != clean_key:
            msg = f"report_path '{clean_rep}' does not match expected ticket key '{clean_key}'"
            raise ValueError(msg)
    return rc_copy


def _hydrate_artifact_list(raw_artifacts: object, clean_key: str) -> list[str]:
    """Validate and hydrate artifact paths, enforcing exact ticket-key parity."""
    if not isinstance(raw_artifacts, list):
        msg = "artifacts must be a list of strings"
        raise TypeError(msg)
    hydrated_artifacts: list[str] = []
    for raw_art in raw_artifacts:
        clean_art = _validate_raw_artifact_entry(raw_art)
        if clean_art.startswith("docs/qa/"):
            m_art = _ARTIFACT_PAT.match(clean_art)
            if not m_art or m_art.group(1) != clean_key:
                msg = f"artifact '{clean_art}' does not match expected ticket key '{clean_key}'"
                raise ValueError(msg)
            hydrated_artifacts.append(clean_art)
        else:
            hydrated_artifacts.append(f"docs/qa/{clean_key}/{clean_art}")
    return hydrated_artifacts


def hydrate_verification_proof(
    raw_proof: object,
    canonical_ticket_key: str,
) -> dict[str, Any]:
    """Hydrate slim verification_proof fields (qa_dir, artifacts, report_path) safely.

    Rejects invalid canonical_ticket_key values, empty strings, control/surrogate chars,
    any '%' character, backslashes, double slashes, leading/trailing slashes, colons,
    dot segments, and invalid or mismatched-ticket-key qa_dir/report_path/artifacts
    BEFORE prepending ``docs/qa/<KEY>/``.
    """
    if not isinstance(raw_proof, dict):
        msg = "Argument 'verification_proof' must be a dictionary"
        raise TypeError(msg)
    key_obj: object = canonical_ticket_key
    if not isinstance(key_obj, str):
        msg = "canonical_ticket_key must be a string"
        raise TypeError(msg)
    if not key_obj or not key_obj.strip():
        msg = "canonical_ticket_key must be non-empty"
        raise ValueError(msg)
    if key_obj != key_obj.strip():
        msg = "canonical_ticket_key cannot contain leading or trailing whitespace"
        raise ValueError(msg)
    clean_key = key_obj
    _validate_raw_path_chars(clean_key, label="canonical_ticket_key")
    if not _TICKET_KEY_PAT.fullmatch(clean_key):
        msg = f"canonical_ticket_key '{clean_key}' must match canonical KEY-123 format"
        raise ValueError(msg)

    hydrated: dict[str, Any] = dict(raw_proof)
    hydrated["qa_dir"] = _hydrate_qa_dir(hydrated.get("qa_dir"), clean_key)
    hydrated["artifacts"] = _hydrate_artifact_list(hydrated.get("artifacts"), clean_key)

    if hydrated.get("reality_checker") is not None:
        hydrated["reality_checker"] = _hydrate_reality_checker_proof(
            hydrated["reality_checker"], clean_key
        )

    return hydrated


def validate_proof_ticket_key(proof: VerificationProof, expected_ticket_key: str) -> None:
    """Assert all paths in verification proof target the exact issue key."""
    m_dir = _QA_DIR_PAT.match(proof.qa_dir)
    if not m_dir or m_dir.group(1) != expected_ticket_key:
        msg = f"qa_dir '{proof.qa_dir}' does not match expected ticket key '{expected_ticket_key}'"
        raise ValueError(msg)

    if proof.reality_checker is not None:
        m_rep = _REPORT_PAT.match(proof.reality_checker.report_path)
        if not m_rep or m_rep.group(1) != expected_ticket_key:
            msg = (
                f"report_path '{proof.reality_checker.report_path}' does not match "
                f"expected ticket key '{expected_ticket_key}'"
            )
            raise ValueError(msg)

    for item in proof.artifacts:
        m_art = _ARTIFACT_PAT.match(item)
        if not m_art or m_art.group(1) != expected_ticket_key:
            msg = f"artifact '{item}' does not match expected ticket key '{expected_ticket_key}'"
            raise ValueError(msg)


def _normalize_h2_heading(h2_text: str) -> str:
    """Strip leading decorative symbols, emojis, and whitespace from an H2 heading."""
    idx = 0
    while idx < len(h2_text):
        cat = unicodedata.category(h2_text[idx])
        if cat[0] in ("S", "C", "Z") or h2_text[idx].isspace():
            idx += 1
            continue
        break
    return h2_text[idx:].strip()


_MAX_COMMONMARK_FENCE_INDENT: Final[int] = 3


def _strip_commonmark_fence_indent(line: str) -> str | None:
    """Strip up to 3 leading spaces per CommonMark; return None if indented >= 4 spaces or tab."""
    spaces = 0
    while spaces < len(line) and line[spaces] == " ":
        spaces += 1
        if spaces > _MAX_COMMONMARK_FENCE_INDENT:
            return None
    if spaces < len(line) and line[spaces] == "\t":
        return None
    return line[spaces:]


def _extract_opening_fence(text: str) -> str | None:
    """Return exact opening fence run ('```...' or '~~~...', len >= 3), or None."""
    if not text.startswith(("```", "~~~")):
        return None
    fence_ch = text[0]
    run_len = len(text) - len(text.lstrip(fence_ch))
    if fence_ch == "`" and "`" in text[run_len:]:
        return None
    return fence_ch * run_len


def validate_reality_checker_report(  # noqa: C901, PLR0912, PLR0915
    markdown: str,
    *,
    require_ready: bool = False,
) -> None:
    """Validate reality-checker report structure in deterministic O(N) linear time."""
    if not markdown or not markdown.strip():
        msg = "Reality-checker report markdown cannot be empty"
        raise ValueError(msg)

    # 1. Reject UTF-16 lone surrogates (0xD800..0xDFFF)
    for idx, ch in enumerate(markdown):
        cp = ord(ch)
        if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
            msg = f"Invalid UTF-16 lone surrogate character at offset {idx}: U+{cp:04X}"
            raise ValueError(msg)

    # 2. Parse lines with NFKD normalization (stripping Cf/Mn), skipping code blocks/comments
    lines = markdown.splitlines()
    in_code_block: str | None = None
    in_html_comment = False

    has_h1 = False
    canonical_h2_order: Final[list[str]] = [
        "Reality Check Validation",
        "Complete System Evidence",
        "Integration Testing Results",
        "Comprehensive Issue Assessment",
        "Realistic Quality Certification",
        "Deployment Readiness Assessment",
    ]
    sections_found: dict[str, list[str]] = {name: [] for name in canonical_h2_order}
    h2_order_seen: list[str] = []
    current_section: str | None = None

    for raw_line in lines:
        line = "".join(
            ch
            for ch in unicodedata.normalize("NFKD", raw_line)
            if unicodedata.category(ch) not in ("Cf", "Mn")
        )

        # Strip fenced code blocks before HTML comments so comments inside code fences
        # never leak comment state into surrounding markdown.
        if in_code_block is not None:
            closing_cand = _strip_commonmark_fence_indent(line)
            if (
                closing_cand is not None
                and closing_cand.startswith(in_code_block)
                and not closing_cand.lstrip(in_code_block[0]).strip()
            ):
                in_code_block = None
            continue

        # Handle HTML comment state spanning lines
        if in_html_comment:
            end_comment = line.find("-->")
            if end_comment != -1:
                line = line[end_comment + 3 :]
                in_html_comment = False
            else:
                continue

        # Start of fenced code block before any HTML comment on this line (CommonMark <= 3 spaces)
        opening_cand = _strip_commonmark_fence_indent(line)
        opening_fence = _extract_opening_fence(opening_cand) if opening_cand is not None else None
        if opening_fence is not None:
            in_code_block = opening_fence
            continue

        # Strip intra-line HTML comments
        while "<!--" in line:
            start_idx = line.find("<!--")
            end_idx = line.find("-->", start_idx + 4)
            if end_idx != -1:
                line = line[:start_idx] + line[end_idx + 3 :]
            else:
                line = line[:start_idx]
                in_html_comment = True
                break

        stripped = line.strip()
        if not stripped:
            continue

        # Fenced code block following an inline HTML comment on the same line (<= 3 spaces)
        post_cand = _strip_commonmark_fence_indent(line)
        post_comment_fence = _extract_opening_fence(post_cand) if post_cand is not None else None
        if post_comment_fence is not None:
            in_code_block = post_comment_fence
            continue

        # Check H1 header
        if stripped.startswith("# ") and not stripped.startswith("## "):
            h1_text = stripped[2:].strip()
            if h1_text == "Integration Agent Reality-Based Report":
                has_h1 = True
                current_section = None
                continue

        # Check H2 headers
        if stripped.startswith("## "):
            h2_norm = _normalize_h2_heading(stripped[3:].strip())
            matched_name: str | None = None
            for c_name in canonical_h2_order:
                if h2_norm == c_name:
                    matched_name = c_name
                    break
            if matched_name is not None:
                h2_order_seen.append(matched_name)
            current_section = matched_name
            continue

        if current_section is not None:
            sections_found[current_section].append(stripped)

    if not has_h1:
        msg = "Missing required '# Integration Agent Reality-Based Report' H1 header"
        raise ValueError(msg)

    # 3. Verify all 6 H2 sections exist with non-empty body lines
    for c_name in canonical_h2_order:
        body_lines = sections_found[c_name]
        if not body_lines:
            msg = f"Missing required canonical section '## {c_name}' or section body is empty"
            raise ValueError(msg)

    # 4. Verify canonical relative order
    if h2_order_seen != canonical_h2_order:
        msg = (
            f"Canonical H2 sections are out of order or repeated: expected {canonical_h2_order}, "
            f"got {h2_order_seen}"
        )
        raise ValueError(msg)

    # 5. Check anti-fantasy contradiction markers inside certification/readiness sections
    cert_body = "\n".join(sections_found["Realistic Quality Certification"])
    ready_body = "\n".join(sections_found["Deployment Readiness Assessment"])
    combined_check = f"{cert_body}\n{ready_body}"

    contradiction_markers: Final[list[str]] = [
        "NEEDS WORK",
        "NEEDS-WORK",
        "NEEDS_WORK",
        "NEEDSWORK",
        "FAILED",
        "NOT READY",
        "NOT-READY",
        "NOT_READY",
        "NOTREADY",
        "REJECT",
        "REJECTED",
        "HOLD",
        "BLOCKED",
    ]
    for marker in contradiction_markers:
        if " " in marker:
            pat = (
                rf"(?<![A-Za-z0-9]){r'\s+'.join(re.escape(part) for part in marker.split())}"
                r"(?![A-Za-z0-9])"
            )
        else:
            pat = rf"(?<![A-Za-z0-9]){re.escape(marker)}(?![A-Za-z0-9])"
        if re.search(pat, combined_check, re.IGNORECASE):
            msg = (
                f"Contradiction marker '{marker}' found in certification or deployment "
                "readiness assessment"
            )
            raise ValueError(msg)
    if _FAIL_CONTRA_RE.search(combined_check):
        msg = (
            "Contradiction marker 'FAIL' found in certification or deployment readiness assessment"
        )
        raise ValueError(msg)

    grades_found = [
        next(g for g in m.groups() if g is not None)
        for m in _STRUCTURED_GRADE_RE.finditer(combined_check)
    ]
    non_passing_grades = [g for g in grades_found if g not in PASSING_PROOF_GRADES]
    has_passing_grade = any(g in PASSING_PROOF_GRADES for g in grades_found)
    has_ready_status = bool(_STRUCTURED_READY_RE.search(combined_check))

    if has_ready_status and non_passing_grades:
        msg = f"Contradictory grade '{non_passing_grades[0]}' cannot accompany READY certification"
        raise ValueError(msg)

    claims_ready = has_ready_status and has_passing_grade and not non_passing_grades
    if require_ready and not claims_ready:
        msg = (
            "Reality-checker report summary_markdown must certify READY with grade A "
            "in realistic quality certification or deployment readiness assessment"
        )
        raise ValueError(msg)


class CommittedProofVerificationResult(BaseModel):
    """Structured outcome of pre-loop git-tree verification for a VerificationProof packet."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    valid: bool
    checked_paths: list[str] = Field(default_factory=list)
    missing_paths: list[str] = Field(default_factory=list)
    invalid_findings: list[str] = Field(default_factory=list)
    report_error: str | None = None
    summary_markdown: str


async def verify_committed_verification_proof(  # noqa: C901, PLR0912, PLR0913
    raw_proof: VerificationProof | dict[str, Any],
    *,
    expected_ticket_key: str | None = None,
    head_commit: str | None = None,
    path_exists: Callable[[str], Awaitable[bool]],
    read_text: Callable[[str], Awaitable[str]],
    require_reality_checker_report: bool = False,
) -> CommittedProofVerificationResult:
    """Verify verification_proof paths exist at head_commit and optionally validate report_path."""
    commit_label = head_commit[:12] if head_commit else "HEAD"
    try:
        proof = (
            raw_proof
            if isinstance(raw_proof, VerificationProof)
            else VerificationProof.model_validate(raw_proof)
        )
    except (ValidationError, ValueError) as exc:
        err_msg = f"Invalid verification_proof schema: {exc}"
        return CommittedProofVerificationResult(
            valid=False,
            invalid_findings=[err_msg],
            report_error=str(exc),
            summary_markdown=(
                f"PRE-LOOP PROOF VERIFICATION FAILED at {commit_label}:\n"
                f"- {err_msg}\n"
                "Grade: F - verification_proof packet failed schema validation."
            ),
        )

    findings: list[str] = []
    if expected_ticket_key:
        try:
            validate_proof_ticket_key(proof, expected_ticket_key)
        except ValueError as exc:
            findings.append(str(exc))

    report_path: str | None = None
    if proof.reality_checker is not None:
        if (
            proof.reality_checker.verdict != "READY"
            or proof.reality_checker.grade not in PASSING_PROOF_GRADES
        ):
            findings.append(
                "reality_checker verdict/grade must be READY with grade A, A-, or A+ "
                f"(got {proof.reality_checker.verdict} / {proof.reality_checker.grade})"
            )
        report_path = proof.reality_checker.report_path
        unique_paths: list[str] = list(dict.fromkeys([report_path, *proof.artifacts]))
    else:
        if require_reality_checker_report:
            findings.append(
                "reality_checker proof block is required when require_reality_checker_report=True"
            )
        unique_paths = list(dict.fromkeys(proof.artifacts))

    checked_paths: list[str] = []
    missing_paths: list[str] = []
    for relpath in unique_paths:
        checked_paths.append(relpath)
        try:
            exists = await path_exists(relpath)
        except Exception as exc:  # noqa: BLE001
            exists = False
            findings.append(f"Error checking committed path '{relpath}' at {commit_label}: {exc}")
        if not exists:
            missing_paths.append(relpath)
            findings.append(f"Missing committed proof artifact at {commit_label}: {relpath}")

    report_error: str | None = None
    if report_path is not None and report_path not in missing_paths:
        try:
            report_markdown = await read_text(report_path)
            validate_reality_checker_report(report_markdown, require_ready=True)
        except Exception as exc:  # noqa: BLE001
            report_error = str(exc)
            findings.append(
                f"Committed reality-checker report '{report_path}' failed validation: {exc}"
            )

    if not missing_paths and not findings and report_error is None:
        detail_suffix = f" including {report_path}" if report_path is not None else ""
        return CommittedProofVerificationResult(
            valid=True,
            checked_paths=checked_paths,
            missing_paths=[],
            invalid_findings=[],
            report_error=None,
            summary_markdown=(
                f"PRE-LOOP PROOF VERIFICATION PASSED at {commit_label}: "
                f"verified {len(checked_paths)} committed paths{detail_suffix}."
            ),
        )

    bullet_lines = "\n".join(f"- {item}" for item in findings)
    summary = (
        f"PRE-LOOP PROOF VERIFICATION FAILED at {commit_label}:\n"
        f"{bullet_lines}\n"
        "Grade: F - submitted verification_proof references missing or invalid repo artifacts."
    )
    return CommittedProofVerificationResult(
        valid=False,
        checked_paths=checked_paths,
        missing_paths=missing_paths,
        invalid_findings=findings,
        report_error=report_error,
        summary_markdown=summary,
    )
