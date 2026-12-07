# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-724 (SEC-PERIM-001, CWE-532).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Normal technical log messages, status icons, benign URLs/paths, cookie attribute names,
     and full PEM private keys pass/redact with intact surrounding telemetry
2. Exploit / Bypass Closure (SEC-PERIM-001 Negative Security Invariant):
   - Truncated / unclosed PEM private keys in INFO logs, exception tracebacks, and escaped
     newline strings redact full base64 bodies without leaking raw key material
   - Compound snake_case keys (db_password, webhook_secret, totp_secret, api_key,
     access_token, user_passwd, refresh_token) redacted in KV and JSON logs
   - HTTP Basic auth, generic Cookie / Set-Cookie headers, and signed-URL secrets redacted
     in scrub_log_secrets()
   - Public share tokens (shr_...) redacted by outbound_secret_scrubber()
3. Environment & Mode Compatibility Parity:
   - INFO single-line formatter vs DEBUG multiline formatter parity, JSON-escaped PEM strings,
     and CRLF/ANSI log injection payloads paired with secrets
4. Resource, Concurrency & Boundary Limits:
   - Concurrent mixed redaction threads/tasks remain isolated and >16KB PEM cutoff bounds
     terminate deterministically in linear time
"""

from __future__ import annotations

import asyncio
import io
import logging
import time

import pytest

from kanban.logging import (
    KanbanLogFilter,
    KanbanLogFormatter,
    sanitize_log_text,
    scrub_log_secrets,
)
from kanban.security.scrubber import (
    SecretKind,
    _find_base64_body_end,
    outbound_secret_scrubber,
    scrub_text,
    scrub_transcript_payload,
)


def _fake_pem_body() -> str:
    return (
        "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7FakeBody11\n"
        "ABCD1234EFGH5678IJKL9012MNOP3456QRST7890UVWX1234YZab5678cdef90==\n"
    )


def _fake_share_token(suffix: str = "A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6") -> str:
    return "shr_" + suffix


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_case_1_authorized_happy_path_non_regression() -> None:
    """Legitimate log lines, URLs without secrets, and benign outbound prose stay intact."""
    benign_log = (
        "GET /api/v1/projects/KAN/issues?status=done 200 OK "
        "https://docs.example.test/guide?section=overview&page=2"
    )
    sanitized = sanitize_log_text(benign_log)
    assert sanitized == benign_log

    outbound = outbound_secret_scrubber(
        "Project summary for issue KAN-724 completed cleanly with SHA deadbeef."
    )
    assert outbound.redacted is False
    assert outbound.count == 0
    assert outbound.findings == ()

    # Complete PEM key still redacted cleanly
    full_pem = f"-----BEGIN RSA PRIVATE KEY-----\n{_fake_pem_body()}-----END RSA PRIVATE KEY-----"
    full_res = outbound_secret_scrubber(full_pem)
    assert full_res.redacted is True
    assert full_res.text == "[REDACTED:PRIVATE_KEY]"

    # Empty strings return cleanly
    assert sanitize_log_text("") == ""
    assert scrub_log_secrets("") == ""
    assert scrub_text("") == ""


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-PERIM-001, CWE-532)
# ---------------------------------------------------------------------------


def _assert_kv_and_headers_redacted() -> None:
    kv_samples = [
        ("db_password=fake_db_pw_9988", "fake_db_pw_9988"),
        ("user_passwd=fake_user_pw_7766", "fake_user_pw_7766"),
        ("webhook_secret=fake_whsec_5544", "fake_whsec_5544"),
        ("totp_secret=FAKE_TOTP_BASE32_SECRET", "FAKE_TOTP_BASE32_SECRET"),
        ('{"api_key": "fake_api_key_3322", "access_token": "fake_tok_1100"}', "fake_api_key_3322"),
        ("refresh_token=fake_ref_4455 auth_token=fake_auth_6677", "fake_ref_4455"),
    ]
    for sample, secret_val in kv_samples:
        red = scrub_log_secrets(sample)
        assert secret_val not in red
        assert "[REDACTED:SECRET]" in red

    red_basic = scrub_log_secrets("Authorization: Basic ZmFrZV91c2VyOmZha2VfcGFzc3dvcmQ=")
    assert "ZmFrZV91c2Vy" not in red_basic
    assert "[REDACTED:BASIC_AUTH]" in red_basic

    cookie_hdr = (
        "Request Cookie: custom_session=fake_cookie_val_abc; second_tok=fake_second_xyz "
        "Database DSN: postgresql://u:fake_db_p@db/k"
    )
    red_cookie = scrub_log_secrets(cookie_hdr)
    assert "fake_cookie_val_abc" not in red_cookie
    assert "fake_second_xyz" not in red_cookie
    assert "fake_db_p" not in red_cookie
    assert "[REDACTED:COOKIE]" in red_cookie
    assert "[REDACTED:PASSWORD]" in red_cookie

    red_set_cookie = scrub_log_secrets(
        "Set-Cookie: sid=fake_set_cookie_123; Path=/; HttpOnly; SameSite=Lax"
    )
    assert "fake_set_cookie_123" not in red_set_cookie
    assert red_set_cookie == "Set-Cookie: [REDACTED:COOKIE]"

    red_mid_set_cookie = scrub_log_secrets(
        "Response Set-Cookie: sid=fake_set_cookie_123; Path=/; HttpOnly; SameSite=Lax"
    )
    assert "fake_set_cookie_123" not in red_mid_set_cookie
    assert "Path=/" in red_mid_set_cookie
    assert "SameSite=Lax" in red_mid_set_cookie

    signed_url = (
        "https://storage.example.test/obj?X-Amz-Signature=fake_sig_987654&"
        "X-Amz-Security-Token=fake_sts_tok_4321&token=fake_url_tok_999."
    )
    red_url = scrub_log_secrets(signed_url)
    for tok in ("fake_sig_987654", "fake_sts_tok_4321", "fake_url_tok_999"):
        assert tok not in red_url
    assert "[REDACTED:SIGNED_URL_SECRET]" in red_url


def test_case_2_exploit_bypass_closure_sec_perim_001() -> None:
    """Close truncated escaped PEM leaks, snake_case KV bypasses, Basic/Cookie/URL, and shr_."""
    body_line_1 = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7FakeBody11"
    body_line_2 = "ABCD1234EFGH5678IJKL9012MNOP3456QRST7890UVWX1234YZab5678cdef90=="
    trunc_pem = (
        f"-----BEGIN RSA PRIVATE KEY-----\n{body_line_1}\n{body_line_2}\nnormal trailing msg"
    )

    # 2a. INFO-level formatter (multiline_exceptions=False) must NOT leak truncated PEM body
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(KanbanLogFormatter(multiline_exceptions=False))
    handler.addFilter(KanbanLogFilter())
    test_log = logging.getLogger("test_sec_perim_001_info")
    test_log.setLevel(logging.INFO)
    test_log.handlers.clear()
    test_log.addHandler(handler)
    test_log.propagate = False

    try:
        raise ValueError(trunc_pem)  # noqa: TRY301
    except ValueError:
        test_log.info("Truncated key in message: %s", trunc_pem, exc_info=True)

    output = stream.getvalue()
    assert output.count("\n") == 1
    assert body_line_1 not in output
    assert body_line_2 not in output
    assert "[REDACTED:PRIVATE_KEY]" in output
    assert "normal trailing msg" in output

    # 2b. Pre-escaped PEM strings (\\n and \\r\\n) in outbound scrubber & log scrubber
    escaped_pem = (
        "-----BEGIN EC PRIVATE KEY-----\\r\\n"
        "Proc-Type: 4,ENCRYPTED\\n"
        f"{body_line_1}\\n{body_line_2}\\nend of log context"
    )
    scrub_escaped = outbound_secret_scrubber(escaped_pem)
    assert scrub_escaped.redacted is True
    assert body_line_1 not in scrub_escaped.text
    assert body_line_2 not in scrub_escaped.text
    assert scrub_escaped.text.endswith("\\nend of log context")

    inline_escaped = f"-----BEGIN PRIVATE KEY-----{body_line_1} trailing"
    inline_res = outbound_secret_scrubber(inline_escaped)
    assert body_line_1 not in inline_res.text
    assert "trailing" in inline_res.text

    # 2c-2d. Snake_case KV, JSON secrets, Basic auth, cookies, and signed-URL parameters
    _assert_kv_and_headers_redacted()

    # 2e. Outbound secret scrubber catches shr_* public share tokens
    share_tok = _fake_share_token()
    shr_res = outbound_secret_scrubber(f"Share link token is {share_tok} for project KAN.")
    assert shr_res.redacted is True
    assert shr_res.count == 1
    assert shr_res.findings[0].kind == SecretKind.PUBLIC_SHARE_TOKEN
    assert share_tok not in shr_res.text
    assert "[REDACTED:PUBLIC_SHARE_TOKEN]" in shr_res.text


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_case_3_environment_and_mode_compatibility_parity() -> None:
    """Verify DEBUG multiline, INFO single-line, ANSI injection, and transcript payload parity."""
    body_line = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7FakeBody22"
    ansi_and_pem = f"\x1b[31mLeak:\x1b[0m \ud800-----BEGIN PRIVATE KEY-----\n{body_line}\nend"

    sanitized_single = sanitize_log_text(ansi_and_pem)
    assert "\x1b" not in sanitized_single
    assert "\ud800" not in sanitized_single
    assert body_line not in sanitized_single
    assert "[REDACTED:PRIVATE_KEY]" in sanitized_single

    # DEBUG multiline formatter preserves multi-line structure while redacting PEM & share tokens
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(KanbanLogFormatter(multiline_exceptions=True))
    handler.addFilter(KanbanLogFilter())
    dbg_log = logging.getLogger("test_sec_perim_001_debug")
    dbg_log.setLevel(logging.DEBUG)
    dbg_log.handlers.clear()
    dbg_log.addHandler(handler)
    dbg_log.propagate = False

    share_tok = _fake_share_token("Z9Y8X7W6V5U4T3S2R1Q0P9O8N7M6L5K4")
    try:
        err_msg = f"Share={share_tok}\n-----BEGIN RSA PRIVATE KEY-----\n{body_line}"
        raise RuntimeError(err_msg)  # noqa: TRY301
    except RuntimeError:
        dbg_log.error("Failure with webhook_secret=fake_wh_001", exc_info=True)

    dbg_out = stream.getvalue()
    assert body_line not in dbg_out
    assert share_tok not in dbg_out
    assert "fake_wh_001" not in dbg_out

    # Transcript payload parity includes shr_* and escaped PEM redaction
    payload = scrub_transcript_payload(
        {
            "share": share_tok,
            "pem": f"-----BEGIN RSA PRIVATE KEY-----\\n{body_line}",
            "headers": ("Cookie: s=fake_transcript_cookie",),
        }
    )
    assert share_tok not in payload["share"]
    assert body_line not in payload["pem"]
    assert "fake_transcript_cookie" not in payload["headers"][0]


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """Linear scaling across >16KB unclosed PEM cutoff and concurrent scrub tasks."""
    oversized_body = ("ABCD1234EFGH5678IJKL9012MNOP3456\n" * 600).rstrip("\n")
    huge_pem = f"-----BEGIN RSA PRIVATE KEY-----\n{oversized_body}"

    t0 = time.perf_counter()
    res = outbound_secret_scrubber(huge_pem)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res.redacted is True
    assert elapsed_ms < 250.0
    # Cutoff stops deterministically at 16KB window
    assert res.findings[0].end - res.findings[0].start <= 16500

    # Trailing empty delimiter & empty segment coverage on _find_base64_body_end
    text_trailing_empty = "-----BEGIN PRIVATE KEY-----\n\nABCD1234\n"
    idx_start = len("-----BEGIN PRIVATE KEY-----")
    end_idx = _find_base64_body_end(text_trailing_empty, idx_start, len(text_trailing_empty))
    assert text_trailing_empty[idx_start:end_idx].endswith("ABCD1234")

    # No-delimiter EOF single segment
    eof_text = "-----BEGIN PRIVATE KEY-----\nABCD1234"
    eof_end = _find_base64_body_end(eof_text, idx_start, len(eof_text))
    assert eof_end == len(eof_text)

    # Concurrent scrubbing tasks stay isolated
    share_tok = _fake_share_token()

    async def _worker(idx: int) -> tuple[str, str]:
        s = await asyncio.to_thread(
            sanitize_log_text,
            f"idx={idx} db_password=secret_{idx} -----BEGIN EC PRIVATE KEY-----\nFakeKey{idx}AA==",
        )
        o = await asyncio.to_thread(scrub_text, f"idx={idx} tok={share_tok}")
        return s, o

    outputs = await asyncio.gather(*[_worker(i) for i in range(12)])
    for i, (log_out, out_out) in enumerate(outputs):
        assert f"secret_{i}" not in log_out
        assert f"FakeKey{i}AA==" not in log_out
        assert share_tok not in out_out
