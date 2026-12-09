r"""Regression and security tests for SEC-CNTWEB-014 (KAN-688).

Validates closure of push-protection bypasses via default-off allow_markers,
synchronized Rule 14 pre-filter keywords (PASS, PASSWD, PRIVATE_KEY), and
non-backtracking [^\s@]+@ password matching in connection/Redis URI regexes.
"""

from __future__ import annotations

import time
import uuid

import pytest

from kanban.api.problems import ProblemException
from kanban.security.push_protection import (
    DEFAULT_PUSH_PROTECTION_CODE,
    PushProtectionMode,
    calculate_shannon_entropy,
    enforce_secret_push_protection,
    is_exempt_token,
    mask_fingerprint,
    redact_text_findings,
    scan_text_for_secrets,
)

SHORT_SECRET_LEN = 8
UNDER_MIN_LEN = 7
MAX_REDOS_ELAPSED_SEC = 0.5
REPEAT_AT_COUNT = 5000


def _fake_gh_token() -> str:
    return "ghp_" + ("Ab3Cd9Ef1Gh2Ij3Kl4Mn5Op6Qr7St8Uv9Wx0"[:36])


def _fake_pem_block() -> str:
    header = "-----BEGIN " + "RSA PRIVATE KEY-----"
    footer = "-----END " + "RSA PRIVATE KEY-----"
    body = "MIIEowIBAAKCAQEAv7f8" + "k9Pq2Rs5Tu8Vw1Xy4Za" * 4
    return f"{header}\n# kb-allow-secret\n{body}\n{footer}"


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_happy_path_exempt_tokens_and_explicit_marker_opt_in() -> None:
    """UUIDs, issue keys, safe URLs, placeholders, and explicit allow_markers=True pass."""
    safe_prose = (
        f"Ticket KAN-688 ref {uuid.uuid4()} see https://docs.example.com/guide "
        "and PASSWORD=placeholder sha=" + ("a1b2c3d4" * 8)
    )
    assert scan_text_for_secrets(safe_prose) == []
    assert enforce_secret_push_protection(safe_prose, field="description") == safe_prose

    # Explicit opt-in allow_markers=True remains functional for unit-test fixtures
    marked = f"{_fake_gh_token()}  # kb-allow-secret: synthetic fixture"
    assert scan_text_for_secrets(marked, allow_markers=True) == []
    assert enforce_secret_push_protection(marked, field="body", allow_markers=True) == marked


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-014 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_bypass_default_allow_markers_disabled_for_lines_and_pem() -> None:
    """Default enforce_secret_push_protection and scan_text_for_secrets reject markers."""
    tok = _fake_gh_token()
    single_line = f"{tok}  # kb-allow-secret: attacker bypass attempt"
    findings = scan_text_for_secrets(single_line)
    assert len(findings) >= 1

    with pytest.raises(ProblemException) as exc_info:
        enforce_secret_push_protection(single_line, field="description_markdown")
    assert exc_info.value.status == 422
    assert exc_info.value.code == DEFAULT_PUSH_PROTECTION_CODE
    assert tok not in (exc_info.value.detail or "")

    # Multi-line PEM with kb-allow-secret embedded inside must also be blocked by default
    pem_with_marker = _fake_pem_block()
    assert len(scan_text_for_secrets(pem_with_marker)) >= 1
    with pytest.raises(ProblemException) as pem_exc:
        enforce_secret_push_protection(pem_with_marker, field="body_markdown")
    assert pem_exc.value.status == 422


def test_bypass_rule14_prefilter_catches_pass_passwd_and_private_key() -> None:
    """Rule 14 detects all 13 _RE_KEY_VALUE_ASSIGNMENT keywords on 8-19 char secrets."""
    keywords = (
        "PASSWORD",
        "PASSWD",
        "PASS",
        "SECRET",
        "SECRET_KEY",
        "TOKEN",
        "API_KEY",
        "API_SECRET",
        "AUTH_TOKEN",
        "PRIVATE_KEY",
        "ACCESS_TOKEN",
        "STRIPE_SECRET_KEY",
        "WEBHOOK_SECRET",
    )
    # All values are 9-10 chars (< 20-char Rule 15 floor) so Rule 14 alone must match
    samples = [f"{kw}=xK9#mP2q!" for kw in keywords] + [
        "pass: mQ8!pZ2xK9",
        "passwd: rT4$vL8wZ",
        "private_key: nB7@qW3zY",
    ]
    for sample in samples:
        findings = scan_text_for_secrets(sample)
        assert any(f.rule_id == "ASSIGNED_SECRET" for f in findings), (
            f"Rule 14 missed assignment for rule sample prefix {sample[:12]}"
        )
        with pytest.raises(ProblemException) as exc_info:
            enforce_secret_push_protection(sample, field="comment")
        assert exc_info.value.status == 422


def test_bypass_connection_uri_nongreedy_no_cross_token_overredaction() -> None:
    """_RE_CONNECTION_URI and _RE_REDIS_URI stop at the first @ across prose and same-token URIs."""
    pwd_pg = "Pg9xK#2mQv7!"
    pg_text = f"postgres://svc:{pwd_pg}@db.internal:5432/app contact ops@example.com"
    pg_findings = scan_text_for_secrets(pg_text)
    assert len(pg_findings) == 1
    assert pg_findings[0].rule_id == "CONNECTION_URI_PASSWORD"
    redacted_pg = redact_text_findings(pg_text, pg_findings)
    assert pwd_pg not in redacted_pg
    assert "@db.internal:5432/app contact ops@example.com" in redacted_pg

    pwd_rd = "Rd8yN!4wLp3#"
    rd_text = f"rediss://:{pwd_rd}@cache.internal:6379/0 notify admin@example.com"
    rd_findings = scan_text_for_secrets(rd_text)
    assert len(rd_findings) == 1
    assert rd_findings[0].rule_id == "CONNECTION_URI_PASSWORD"
    redacted_rd = redact_text_findings(rd_text, rd_findings)
    assert pwd_rd not in redacted_rd
    assert "@cache.internal:6379/0 notify admin@example.com" in redacted_rd


def test_bypass_same_token_multi_at_stops_at_first_at() -> None:
    """Two @ signs in one whitespace-free URI redact only the password before the first @."""
    pwd_pg = "MyStr0ngDbPass99"
    multi_at_pg = f"postgres://admin:{pwd_pg}@db1.internal:5432/app?peer=readonly@db2.internal"
    pg_findings = scan_text_for_secrets(multi_at_pg)
    assert len(pg_findings) == 1
    assert pg_findings[0].rule_id == "CONNECTION_URI_PASSWORD"
    assert pg_findings[0].secret_value == pwd_pg
    redacted_pg = redact_text_findings(multi_at_pg, pg_findings)
    assert redacted_pg == (
        "postgres://admin:[REDACTED:CONNECTION_URI]@db1.internal:5432/app"
        "?peer=readonly@db2.internal"
    )

    pwd_rd = "Rd9zQ#7vKm2!"
    multi_at_rd = f"rediss://:{pwd_rd}@cache1.internal:6379/0?peer=replica@cache2.internal"
    rd_findings = scan_text_for_secrets(multi_at_rd)
    assert len(rd_findings) == 1
    assert rd_findings[0].rule_id == "CONNECTION_URI_PASSWORD"
    assert rd_findings[0].secret_value == pwd_rd
    redacted_rd = redact_text_findings(multi_at_rd, rd_findings)
    assert redacted_rd == (
        "rediss://:[REDACTED:CONNECTION_URI]@cache1.internal:6379/0?peer=replica@cache2.internal"
    )

    # Comma-separated whitespace-free URIs and JSON-quoted URIs redact independently
    comma_uris = (
        "postgres://u:Sup3rS3cr3tP4ss!@db1.example.com/app,"
        "postgres://u2:Pl4inSecr3t99!@db2.example.com"
    )
    comma_findings = scan_text_for_secrets(comma_uris)
    assert [f.secret_value for f in comma_findings] == [
        "Sup3rS3cr3tP4ss!",
        "Pl4inSecr3t99!",
    ]
    assert redact_text_findings(comma_uris, comma_findings) == (
        "postgres://u:[REDACTED:CONNECTION_URI]@db1.example.com/app,"
        "postgres://u2:[REDACTED:CONNECTION_URI]@db2.example.com"
    )

    quoted_json = '"url":"postgres://u:Sup3rS3cr3tP4ss!@db.local/app","email":"alice@example.com"'
    quoted_findings = scan_text_for_secrets(quoted_json)
    assert [f.secret_value for f in quoted_findings] == ["Sup3rS3cr3tP4ss!"]
    assert redact_text_findings(quoted_json, quoted_findings) == (
        '"url":"postgres://u:[REDACTED:CONNECTION_URI]@db.local/app","email":"alice@example.com"'
    )

    # Unencoded @ inside authority userinfo (e.g. s3cr3tP@ssw0rd99!) is still caught cleanly
    unencoded_pg = "postgresql://admin:s3cr3tP@ssw0rd99!@db.internal:5432/prod"
    unencoded_pg_findings = scan_text_for_secrets(unencoded_pg)
    assert [f.secret_value for f in unencoded_pg_findings] == ["s3cr3tP@ssw0rd99!"]
    assert redact_text_findings(unencoded_pg, unencoded_pg_findings) == (
        "postgresql://admin:[REDACTED:CONNECTION_URI]@db.internal:5432/prod"
    )

    unencoded_rd = "redis://:s3cr3tP@ssw0rd99!@localhost:6379/0"
    unencoded_rd_findings = scan_text_for_secrets(unencoded_rd)
    assert [f.secret_value for f in unencoded_rd_findings] == ["s3cr3tP@ssw0rd99!"]


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_mode_parity_block_redact_on_write_and_empty_inputs() -> None:
    """BLOCK, REDACT_ON_WRITE, None/empty, and workspace_id kwarg retain parity."""
    assert enforce_secret_push_protection(None, field="notes") is None
    assert enforce_secret_push_protection("", field="notes") == ""

    payload = "db PASSWD=" + "Zx9!kL2pQr" + " # kb-allow-secret"
    redacted = enforce_secret_push_protection(
        payload,
        field="notes",
        mode=PushProtectionMode.REDACT_ON_WRITE,
        workspace_id=uuid.uuid4(),
    )
    assert redacted is not None
    assert "Zx9!kL2pQr" not in redacted
    assert "[REDACTED:" in redacted


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_boundary_redos_resistance_and_length_thresholds() -> None:
    """Repeated @ in malformed DSNs runs in linear time; min-length threshold enforced."""
    adversarial_pg = "postgres://u:" + ("a@" * REPEAT_AT_COUNT) + "db.internal/app"
    adversarial_redis = "redis://:" + ("a@" * REPEAT_AT_COUNT) + "cache.internal"

    start = time.monotonic()
    _ = scan_text_for_secrets(adversarial_pg)
    _ = scan_text_for_secrets(adversarial_redis)
    elapsed = time.monotonic() - start
    assert elapsed < MAX_REDOS_ELAPSED_SEC

    # Length boundary for Rule 14 / exempt checks: 7 chars skipped, 8 mixed chars detected
    too_short = "PASS=" + ("a1B!" * 2)[:UNDER_MIN_LEN]
    assert scan_text_for_secrets(too_short) == []

    at_min = "PASS=" + ("a1B!c2D@"[:SHORT_SECRET_LEN])
    assert len(scan_text_for_secrets(at_min)) == 1

    assert is_exempt_token("x" * UNDER_MIN_LEN) is True
    assert mask_fingerprint("short") == "*****"
    assert calculate_shannon_entropy("") == 0.0
