# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & ReDoS/over-redaction security tests for KAN-754 / SEC-PERIM-006 (CWE-1333)."""

from __future__ import annotations

import time

from kanban.logging import sanitize_log_text
from kanban.security.scrubber import (
    SecretKind,
    outbound_secret_scrubber,
    scrub_transcript_text,
)

# ---------------------------------------------------------------------------
# Test 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_sec_perim_006_happy_path_uri_and_dsn_redaction() -> None:
    """Authorized PostgreSQL, Redis/Valkey, and AMQP URI passwords redact cleanly."""
    pg_uri = "postgresql+asyncpg://svc_user:sup3rS3cretPw@db.internal:5432/kanban"
    redacted_pg = outbound_secret_scrubber(pg_uri)
    assert redacted_pg.redacted is True
    assert "sup3rS3cretPw" not in redacted_pg.text
    assert "[REDACTED:CONNECTION_URI]" in redacted_pg.text
    assert "db.internal:5432/kanban" in redacted_pg.text
    assert redacted_pg.findings[0].kind == SecretKind.CONNECTION_URI

    redis_uri = "redis://:valkey_secret_99@127.0.0.1:6379/0"
    redacted_redis = outbound_secret_scrubber(redis_uri)
    assert "valkey_secret_99" not in redacted_redis.text
    assert redacted_redis.text == "redis://:[REDACTED:CONNECTION_URI]@127.0.0.1:6379/0"

    amqp_uri = "amqp://broker_usr:p/w:colon1@broker.internal:5672/vhost"
    redacted_amqp = scrub_transcript_text(amqp_uri)
    assert "p/w:colon1" not in redacted_amqp
    assert redacted_amqp == "amqp://broker_usr:[REDACTED:CONNECTION_URI]@broker.internal:5672/vhost"

    log_line = sanitize_log_text(pg_uri)
    assert "sup3rS3cretPw" not in log_line
    assert "[REDACTED:PASSWORD]" in log_line
    assert "db.internal:5432/kanban" in log_line


# ---------------------------------------------------------------------------
# Test 2: Exploit / Bypass Closure (Cross-Field Over-Redaction & ReDoS)
# ---------------------------------------------------------------------------


def test_sec_perim_006_cross_field_over_redaction_and_redos_blocked() -> None:
    """URI regexes must not span whitespace/@ to redact unrelated emails or trigger O(N^2) stall."""
    multi_at_line = (
        "db=postgres://app:dbpass123@db.internal:5432/kanban "
        "contact=alice@example.com owner=bob@corp.example"
    )
    out = outbound_secret_scrubber(multi_at_line)
    assert "dbpass123" not in out.text
    assert "db.internal:5432/kanban" in out.text
    assert "contact=alice@example.com" in out.text
    assert "owner=bob@corp.example" in out.text

    # JSON / CSV / bracket delimiters block cross-field over-redaction without whitespace,
    # while still allowing '@' inside the password itself.
    json_payload = '"url":"postgres://u:p@db.local","email":"alice@example.com"'
    json_out = outbound_secret_scrubber(json_payload)
    assert json_out.text == (
        '"url":"postgres://u:[REDACTED:CONNECTION_URI]@db.local","email":"alice@example.com"'
    )

    at_pw_json = '"url":"postgres://u:p@ssw0rd@db.local/app","email":"alice@example.com"'
    at_pw_out = outbound_secret_scrubber(at_pw_json)
    assert at_pw_out.text == (
        '"url":"postgres://u:[REDACTED:CONNECTION_URI]@db.local/app","email":"alice@example.com"'
    )

    csv_payload = "postgres://u:p@1.2.3.4:5432/db,alice@example.com;bob@example.org"
    csv_out = scrub_transcript_text(csv_payload)
    assert csv_out == (
        "postgres://u:[REDACTED:CONNECTION_URI]@1.2.3.4:5432/db,alice@example.com;bob@example.org"
    )

    # Logging _RE_DSN_PASSWORD must not bridge spaces/other URIs via [^:\s@]+
    dsn_multi = "user_url=postgres://alice note=ok mail=eve@attacker.example:1"
    sanitized_multi = sanitize_log_text(dsn_multi)
    assert sanitized_multi == dsn_multi

    # ReDoS payloads containing repeated '://' and '@!' must complete cleanly in sub-second time
    payload_repeat_scheme = ("a://:x" * 10_000) + "@!"
    payload_empty_user = ("a://:" * 10_000) + "@!"
    payload_dsn = ("postgres://u:" * 10_000) + "@db"

    t0 = time.perf_counter()
    res1 = outbound_secret_scrubber(payload_repeat_scheme)
    res2 = scrub_transcript_text(payload_empty_user)
    res3 = sanitize_log_text(payload_dsn)
    elapsed = time.perf_counter() - t0

    assert res1.redacted is False
    assert res2 == payload_empty_user
    assert "[REDACTED:PASSWORD]" in res3
    assert elapsed < 0.5


# ---------------------------------------------------------------------------
# Test 3: Environment & Mode Parity (Edge Hosts, Protocols & Idempotence)
# ---------------------------------------------------------------------------


def test_sec_perim_006_host_variants_and_idempotence() -> None:
    """Verify localhost, IPv4, already-redacted markers, and multi-pass idempotence."""
    samples = [
        "http://usr:pw1@localhost:8080/health",
        "postgresql://usr:pw2@10.20.30.40:5432/prod?sslmode=require",
        "valkeys://svc:pw3@valkey.internal:6379/2",
    ]
    for sample in samples:
        once_tx = scrub_transcript_text(sample)
        twice_tx = scrub_transcript_text(once_tx)
        assert once_tx == twice_tx
        assert "[REDACTED:CONNECTION_URI]" in once_tx

        once_log = sanitize_log_text(sample)
        twice_log = sanitize_log_text(once_log)
        assert once_log == twice_log

    # Already-redacted URI is not flagged again
    already = outbound_secret_scrubber("postgres://app:[REDACTED:CONNECTION_URI]@localhost:5432/kb")
    assert already.redacted is False


# ---------------------------------------------------------------------------
# Test 4: Resource & Linear Scaling Bounds
# ---------------------------------------------------------------------------


def test_sec_perim_006_linear_scaling_bounds_at_180kb() -> None:
    """180 KiB adversarial repeated-scheme payload completes linearly without backtracking stall."""
    small = ("a://:x" * 3_000) + "@!"
    large = ("a://:x" * 30_000) + "@!"

    t0 = time.perf_counter()
    assert outbound_secret_scrubber(small).redacted is False
    t_small = time.perf_counter() - t0

    t1 = time.perf_counter()
    assert outbound_secret_scrubber(large).redacted is False
    t_large = time.perf_counter() - t1

    payload_multi_at = "postgres://u:" + ("a@" * 50_000) + "!"
    t2 = time.perf_counter()
    assert outbound_secret_scrubber(payload_multi_at).redacted is False
    t_multi_at = time.perf_counter() - t2

    # 10x input growth completes well under 0.5s (vs quadratic >100x growth)
    assert t_small < 0.25
    assert t_large < 0.5
    assert t_multi_at < 0.5
