"""Regression and security tests for SEC-CNTWEB-013 (KAN-687).

Validates closure of SVG sanitizer RecursionError DoS via iterative XML depth
checking, viewBox NaN/Inf bypasses, physical-unit coordinate multipliers, and
CSS comment-split evasions in presentation attributes.
"""

from __future__ import annotations

import pytest

from kanban.content.svg_dag import SvgSanitizeError
from kanban.content.svg_sanitizer import (
    ERR_SVG_COMPLEXITY_EXCEEDED,
    ERR_SVG_DIMENSIONS_INVALID,
    MAX_XML_DEPTH,
    _decode_css_escapes,
    sanitize_svg,
    sanitize_svg_with_report,
)

DEEP_DOS_NESTING = 1500
VALID_INCHES_AT_BOUNDARY = 341
EXCESSIVE_INCHES_AT_BOUNDARY = 342
VALID_CM_AT_BOUNDARY = 866
EXCESSIVE_CM_AT_BOUNDARY = 868


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_happy_path_valid_physical_units_and_css_preserved() -> None:
    """Valid SVG with physical/percentage units and safe local url(#id) passes cleanly."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600" '
        'width="10in" height="20cm">'
        '<defs><linearGradient id="g1"><stop offset="0%" stop-color="#112233"/>'
        "</linearGradient></defs>"
        '<rect width="100%" height="50mm" fill="url(#g1)"/>'
        "</svg>"
    )
    report = sanitize_svg_with_report(svg)
    assert report.stripped_elements == 0
    assert report.stripped_attrs == 0
    assert 'fill="url(#g1)"' in report.output_svg
    assert 'width="10in"' in report.output_svg


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-013 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_bypass_deep_xml_nesting_raises_complexity_without_recursion_error() -> None:
    """1500 nested elements raise SVG_COMPLEXITY_EXCEEDED rather than RecursionError."""
    deep_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        + ("<g>" * DEEP_DOS_NESTING)
        + '<rect width="1" height="1"/>'
        + ("</g>" * DEEP_DOS_NESTING)
        + "</svg>"
    )
    with pytest.raises(SvgSanitizeError) as exc_info:
        sanitize_svg_with_report(deep_svg)
    assert exc_info.value.code == ERR_SVG_COMPLEXITY_EXCEEDED


def test_bypass_viewbox_nan_inf_and_physical_unit_multipliers_rejected() -> None:
    """NaN/Infinity in viewBox and physical-unit dimension bombs fail closed."""
    bad_viewboxes = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 NaN NaN"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 inf 100"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-inf 0 100 100"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 NaN 100 100"><rect/></svg>',
    ]
    for svg in bad_viewboxes:
        with pytest.raises(SvgSanitizeError) as exc_info:
            sanitize_svg(svg)
        assert exc_info.value.code == ERR_SVG_DIMENSIONS_INVALID

    physical_bombs = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000in"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" height="342in"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000cm"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" height="10000mm"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="30000pt"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" height="2500pc"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="2500em"><rect/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" height="2500rem"><rect/></svg>',
    ]
    for svg in physical_bombs:
        with pytest.raises(SvgSanitizeError) as exc_info:
            sanitize_svg(svg)
        assert exc_info.value.code == ERR_SVG_DIMENSIONS_INVALID


def test_bypass_css_comment_evasion_and_combined_hex_escapes_stripped() -> None:
    """CSS comment-split tokens and combined hex+comment escapes are stripped."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<rect id="r1" width="10" height="10" '
        'fill="u/*c*/rl(https://evil.example/a)" '
        'stroke="ex/*comment*/pression(alert(1))" '
        'color="j/*c*/avascript:alert(1)" '
        'stop-color="u\\72/*c*/l(https://evil.example/b)" '
        'fill-rule="\\40/*c*/import url(https://evil.example/c)" '
        'marker-end="url(/*unclosed"/>'
        "</svg>"
    )
    report = sanitize_svg_with_report(svg)
    assert report.stripped_attrs >= 6
    for forbidden in ("evil.example", "expression", "javascript:", "@import", "url("):
        assert forbidden not in report.output_svg.lower()


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_mode_parity_str_bytes_and_doctype_enforced_identically() -> None:
    """str/bytes inputs and benign DOCTYPE SVGs enforce all SEC-CNTWEB-013 checks."""
    valid_str = (
        '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
        '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
        '<svg xmlns="http://www.w3.org/2000/svg" width="10in" height="10in">'
        '<rect width="5cm" height="5cm" fill="blue"/></svg>'
    )
    out_str = sanitize_svg(valid_str)
    out_bytes = sanitize_svg(valid_str.encode("utf-8"))
    assert out_str == out_bytes
    assert 'fill="blue"' in out_str

    hostile_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 NaN 10"><rect/></svg>'
    with pytest.raises(SvgSanitizeError) as exc_info:
        sanitize_svg(hostile_bytes)
    assert exc_info.value.code == ERR_SVG_DIMENSIONS_INVALID


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_boundary_xml_depth_and_physical_unit_pixel_thresholds() -> None:
    """Exact XML depth (64 vs 65), physical-unit caps, and CSS escape bounds work cleanly."""
    # Root <svg> is depth 1, so (MAX_XML_DEPTH - 1) nested <g> = exact depth 64
    ok_depth_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        + ("<g>" * (MAX_XML_DEPTH - 1))
        + ("</g>" * (MAX_XML_DEPTH - 1))
        + "</svg>"
    )
    report = sanitize_svg_with_report(ok_depth_svg)
    assert report.output_bytes > 0

    bad_depth_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        + ("<g>" * MAX_XML_DEPTH)
        + ("</g>" * MAX_XML_DEPTH)
        + "</svg>"
    )
    with pytest.raises(SvgSanitizeError) as exc_info:
        sanitize_svg(bad_depth_svg)
    assert exc_info.value.code == ERR_SVG_COMPLEXITY_EXCEEDED

    # Physical unit pixel boundary: 341in = 32736px (ok), 342in = 32832px (exceeds 32768px)
    assert sanitize_svg(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{VALID_INCHES_AT_BOUNDARY}in"/>'
    )
    with pytest.raises(SvgSanitizeError):
        sanitize_svg(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{EXCESSIVE_INCHES_AT_BOUNDARY}in"/>'
        )

    assert sanitize_svg(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{VALID_CM_AT_BOUNDARY}cm"/>'
    )
    with pytest.raises(SvgSanitizeError):
        sanitize_svg(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{EXCESSIVE_CM_AT_BOUNDARY}cm"/>'
        )

    # Out-of-range and surrogate CSS escapes safely stripped without ValueError or surrogates
    assert _decode_css_escapes(r"\d800") == ""
    assert _decode_css_escapes(r"\ffffff") == ""
    assert _decode_css_escapes(r"\0") == ""
