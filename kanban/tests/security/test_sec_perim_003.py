# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security boundary tests for KAN-726 / SEC-PERIM-003 (CWE-532)."""

from __future__ import annotations

import base64
import hashlib
import json

import pytest

from kanban.security.scrubber import (
    contains_lone_surrogates,
    scrub_transcript_payload,
)

_FAKE_PNG_BYTES = b"\x89PNG\r\n\x1a\nvalid-png-test-payload-123456"
_FAKE_PNG_B64 = base64.b64encode(_FAKE_PNG_BYTES).decode("ascii")
_FAKE_PNG_SHA256 = hashlib.sha256(_FAKE_PNG_BYTES).hexdigest()


# ---------------------------------------------------------------------------
# Test 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_sec_perim_003_happy_path_image_payload_metadata_preserved() -> None:
    """Authorized clean image base64 and data_url payloads preserve expected metadata."""
    payload = {
        "base64_shot": {
            "path": "docs/qa/KAN-726/screenshots/clean.png",
            "mime_type": "image/png",
            "width": 1280,
            "height": 720,
            "data_base64": _FAKE_PNG_B64,
            "note": "Clean UI capture",
        },
        "data_url_shot": {
            "path": "docs/qa/KAN-726/screenshots/clean-web.webp",
            "width": 800,
            "height": 600,
            "data_url": f"data:image/webp;base64,{_FAKE_PNG_B64}",
        },
    }

    scrubbed = scrub_transcript_payload(payload)

    b64_res = scrubbed["base64_shot"]
    assert "data_base64" not in b64_res
    assert b64_res["path"] == "docs/qa/KAN-726/screenshots/clean.png"
    assert b64_res["mime_type"] == "image/png"
    assert b64_res["width"] == 1280
    assert b64_res["height"] == 720
    assert b64_res["bytes"] == len(_FAKE_PNG_BYTES)
    assert b64_res["sha256"] == _FAKE_PNG_SHA256
    assert b64_res["note"] == "Clean UI capture"

    url_res = scrubbed["data_url_shot"]
    assert "data_url" not in url_res
    assert url_res["path"] == "docs/qa/KAN-726/screenshots/clean-web.webp"
    assert url_res["mime_type"] == "image/webp"
    assert url_res["width"] == 800
    assert url_res["height"] == 600
    assert url_res["bytes"] == len(_FAKE_PNG_BYTES)
    assert url_res["sha256"] == _FAKE_PNG_SHA256


# ---------------------------------------------------------------------------
# Test 2: Exploit / Bypass Closure (SEC-PERIM-003 CWE-532)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("blob_field", ["data_base64", "image_base64", "base64"])
def test_sec_perim_003_base64_branch_scrubs_path_mime_and_dict_keys(blob_field: str) -> None:
    """Base64 image branch scrubs path, mime_type, and dict keys without raw overwrite."""
    eph_tok = "ephemeral-secret-tok-alpha-987654"
    nonce = "verdict-nonce-beta-654321"
    kb_key = "kb_agt_deadbeef1234567890abcdef"
    bearer = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZG1pbiJ9.sig1234567890abcd"

    payload = {
        blob_field: _FAKE_PNG_B64,
        "path": f"/tmp/\ud800\x1b[31m{eph_tok}/Bearer {bearer}/shot.png\x00\u202e",
        "mime_type": f"image/png; token={kb_key}; nonce={nonce}\udfff\x1b[0m",
        "media_type": f"image/png; extra={eph_tok}",
        f"key_{eph_tok}": "nested-value",
        f"hdr {kb_key}": f"Bearer {bearer}",
        f"surrogate_\ud800_ansi_\x1b[33m_key_{nonce}": "should-be-scrubbed",
    }

    scrubbed = scrub_transcript_payload(
        payload,
        ephemeral_token=eph_tok,
        verdict_nonce=nonce,
    )

    assert blob_field not in scrubbed
    assert contains_lone_surrogates(scrubbed) is False

    serialized = json.dumps(scrubbed, ensure_ascii=False)
    for leaked in (eph_tok, nonce, kb_key, bearer, "\ud800", "\udfff", "\x1b", "\u202e", "\x00"):
        assert leaked not in serialized

    assert "[REDACTED:TRANSCRIPT_SECRET]" in scrubbed["path"]
    assert "[REDACTED:" in scrubbed["mime_type"]
    assert "[REDACTED:" in scrubbed["media_type"]
    assert scrubbed["bytes"] == len(_FAKE_PNG_BYTES)
    assert scrubbed["sha256"] == _FAKE_PNG_SHA256


def test_sec_perim_003_data_url_branch_scrubs_path_mime_and_dict_keys() -> None:
    """data:image/ data_url branch scrubs path, mime_type, and dict keys without overwrite."""
    eph_tok = "ephemeral-dataurl-tok-777888"
    nonce = "verdict-dataurl-nonce-999111"
    kb_key = "kb_pat_secretkeyabcdef1234567890"
    sub_secret = "tok123secret"

    payload = {
        "data_url": f"data:image/{sub_secret}+png;base64,{_FAKE_PNG_B64}",
        "path": f"shots/{kb_key}/{eph_tok}/\ud800capture.png\x1b[31m\u202e",
        f"meta_{nonce}": f"Bearer {kb_key}",
        f"key_surrogate_\udfff_{eph_tok}": "ok",
    }

    scrubbed = scrub_transcript_payload(
        payload,
        ephemeral_token=bytearray(eph_tok.encode("utf-8")),
        verdict_nonce=nonce,
        extra_secrets=(sub_secret,),
    )

    assert "data_url" not in scrubbed
    assert contains_lone_surrogates(scrubbed) is False

    serialized = json.dumps(scrubbed, ensure_ascii=False)
    for leaked in (eph_tok, nonce, kb_key, sub_secret, "\ud800", "\udfff", "\x1b", "\u202e"):
        assert leaked not in serialized

    assert "[REDACTED:TRANSCRIPT_SECRET]" in scrubbed["mime_type"]
    assert "[REDACTED:" in scrubbed["path"]
    assert scrubbed["bytes"] == len(_FAKE_PNG_BYTES)
    assert scrubbed["sha256"] == _FAKE_PNG_SHA256

    # Non-base64 data:image/ URL falls through to standard recursive key/value scrubbing
    malformed = {
        "data_url": f"data:image/svg+xml,token={eph_tok}",
        f"raw_{nonce}": "val",
    }
    scrubbed_malformed = scrub_transcript_payload(
        malformed,
        ephemeral_token=eph_tok,
        verdict_nonce=nonce,
    )
    mal_json = json.dumps(scrubbed_malformed)
    assert eph_tok not in mal_json
    assert nonce not in mal_json


# ---------------------------------------------------------------------------
# Test 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_sec_perim_003_media_type_fallback_bytes_path_and_non_bool_dims() -> None:
    """Verify media_type fallback, bytes path decoding, and bool width/height rejection."""
    eph_tok = "ephemeral-compat-tok-555"
    payload = {
        "image_base64": _FAKE_PNG_B64,
        "media_type": f"image/jpeg; auth={eph_tok}",
        "path": f"artifacts/{eph_tok}/frame.jpg".encode(),
        "width": True,
        "height": False,
        "data_url": "data:image/png;base64,not_used_when_b64_present",
    }

    scrubbed = scrub_transcript_payload(payload, ephemeral_token=eph_tok)
    assert "image_base64" not in scrubbed
    assert "data_url" not in scrubbed
    assert scrubbed["mime_type"] == "image/jpeg; auth=[REDACTED:TRANSCRIPT_SECRET]"
    assert scrubbed["path"] == "artifacts/[REDACTED:TRANSCRIPT_SECRET]/frame.jpg"
    assert "width" not in scrubbed
    assert "height" not in scrubbed


# ---------------------------------------------------------------------------
# Test 4: Resource, Invalid Base64 & Idempotence Boundary Conditions
# ---------------------------------------------------------------------------


def test_sec_perim_003_boundary_invalid_b64_tuple_and_idempotence() -> None:
    """Verify invalid base64, nested container normalization, and scrubbed idempotence."""
    secret = "ephemeral-boundary-secret-4242"
    payload = {
        "nested": [
            (
                {
                    "base64": "!!!not-valid-base64!!!\ud800",
                    "path": f"nested/{secret}/x.png",
                    f"k_{secret}": b"raw_bytes_" + secret.encode("utf-8"),
                },
            ),
        ],
    }

    scrubbed_once = scrub_transcript_payload(payload, ephemeral_token=secret)
    scrubbed_twice = scrub_transcript_payload(scrubbed_once, ephemeral_token=secret)

    assert scrubbed_twice == scrubbed_once
    assert contains_lone_surrogates(scrubbed_once) is False
    dumped = json.dumps(scrubbed_once)
    assert secret not in dumped
    entry = scrubbed_once["nested"][0][0]
    assert entry["bytes"] >= 0
    assert len(entry["sha256"]) == 64
