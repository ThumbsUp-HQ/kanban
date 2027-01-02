# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardening and regression tests for push_protection.py (KAN-963 / SEC-PROV-001).

All synthetic credentials are constructed dynamically so static secret scanners
never encounter literal credential signatures.
"""

from __future__ import annotations

import base64
import time

import pytest

from kanban.api.problems import ProblemException
from kanban.security.push_protection import (
    DEFAULT_PUSH_PROTECTION_CODE,
    _is_relative_path_token,
    _is_secret_candidate_token,
    enforce_secret_push_protection,
    is_exempt_token,
    mask_fingerprint,
    redact_text_findings,
    scan_text_for_secrets,
)
from kanban.security.scrubber import SecretKind


def _syn_aws() -> str:
    return "AK" + "IA" + "IOSFODNN7EXAMPLE"


def _syn_ghp() -> str:
    return "gh" + "p_" + ("Ab3dEf5gHi7jKl9mNp1Qr3St5Uv7Wx9Yz0Ab"[:36])


def _syn_shr() -> str:
    return "shr" + "_" + ("k9Xm2Pq7Rv4Lt8Wn1Bc5Df0Gh3Ja6YeUiOzM"[:36])


def _syn_pem() -> str:
    hdr = "-----BEG" + "IN " + "RSA PRI" + "VATE KEY-----"
    ftr = "-----END " + "RSA PRI" + "VATE KEY-----"
    body = "MIIEogIBAAKCAQEA0ABCDEF" + "1234567890abcdefghij" * 2
    return f"{hdr}\n{body}\n{ftr}"


def _syn_cookie(name: str, val: str) -> str:
    return f"{name}={val}"


def _syn_uri(scheme: str, user: str, pwd: str, host: str) -> str:
    return f"{scheme}://{user}:{pwd}@{host}"


def _syn_signed_url(base: str, param: str, val: str) -> str:
    return f"{base}?{param}={val}"


def _syn_basic() -> str:
    return "Basic " + base64.b64encode(b"svc_user:Sup3rS3cretPw!").decode("ascii")


@pytest.mark.parametrize(
    ("label", "evasion"),
    [
        ("zwsp", "\u200b"),
        ("zwnj", "\u200c"),
        ("zwj", "\u200d"),
        ("word_joiner", "\u2060"),
        ("bom", "\ufeff"),
        ("bidi_rlo", "\u202e"),
        ("bidi_lri", "\u2066"),
        ("c1_nel", "\u0085"),
        ("plane14_tag", "\U000e0041"),
        ("ansi_csi_7bit", "\x1b[31m"),
        ("ansi_osc_7bit_bel", "\x1b]0;title\x07"),
        ("ansi_osc_7bit_st", "\x1b]0;title\x1b\\"),
        ("ansi_csi_c1", "\u009b31m"),
        ("ansi_osc_c1_bel", "\u009d0;title\x07"),
        ("ansi_osc_c1_st", "\u009d0;title\u009c"),
        ("lone_surrogate", "\ud800"),
    ],
)
def test_evasion_chars_stripped_before_scan_and_offsets_mapped(label: str, evasion: str) -> None:
    """Evasion chars injected inside tokens cannot evade detection or break span slicing."""
    ghp = _syn_ghp()
    obfuscated = ghp[:6] + evasion + ghp[6:]
    text = f"Header\r\nToken: {obfuscated}\r\nFooter"
    findings = scan_text_for_secrets(text)
    assert len(findings) == 1, f"Bypassed via {label}"
    finding = findings[0]
    assert finding.rule_id == "GITHUB_TOKEN"
    assert finding.kind == SecretKind.GITHUB_TOKEN
    assert finding.line == 2
    assert ghp not in finding.fingerprint

    redacted = redact_text_findings(text, findings)
    assert redacted == "Header\r\nToken: [REDACTED:GITHUB_TOKEN]\r\nFooter"


def test_only_evasion_chars_returns_empty() -> None:
    """Payload containing solely invisible/control chars yields zero findings."""
    assert scan_text_for_secrets("\u200b\u200c\u202e\x1b[31m\u009b0m\U000e0041") == []


def test_rule_sync_shr_basic_cookie_signed_url_and_prefixed_kv() -> None:
    """Synced rules detect shr_*, Basic Auth, Cookies, signed URLs, and prefixed env keys."""
    shr = _syn_shr()
    shr_findings = scan_text_for_secrets(f"Share link token: {shr}")
    assert any(f.rule_id == "PUBLIC_SHARE_TOKEN" for f in shr_findings)

    basic = _syn_basic()
    basic_findings = scan_text_for_secrets(f"Authorization: {basic}")
    assert any(f.rule_id == "BASIC_AUTH" for f in basic_findings)
    assert redact_text_findings(f"Authorization: {basic}", basic_findings) == (
        "Authorization: Basic [REDACTED:BASIC_AUTH]"
    )

    cookie_hdr = (
        "Cook" + "ie: " + _syn_cookie("sess" + "ion", "abcDEF1234567890xyz") + "; theme=dark"
    )
    cookie_findings = scan_text_for_secrets(cookie_hdr)
    assert any(f.rule_id == "COOKIE_HEADER" for f in cookie_findings)

    set_cookie = "Set-Cook" + "ie: " + _syn_cookie("__Host-kb_sess" + "ion", "Zx9Yv8Wu7Ts6Rq5Po4Nm")
    assert any(f.rule_id == "COOKIE_HEADER" for f in scan_text_for_secrets(set_cookie))

    cookie_kv = _syn_cookie("__Host-kb_sess" + "ion", "Zx9Yv8Wu7Ts6Rq5Po4Nm")
    assert any(f.rule_id == "COOKIE_VALUE" for f in scan_text_for_secrets(cookie_kv))

    # AWS SigV4 hex signature MUST NOT be exempted as a SHA-256 hex digest
    sig_hex = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    signed_url = _syn_signed_url("https://s3.example.com/obj", "X-Amz-" + "Signature", sig_hex)
    url_findings = scan_text_for_secrets(signed_url)
    assert any(f.rule_id == "SIGNED_URL_SECRET" for f in url_findings)
    assert redact_text_findings(signed_url, url_findings) == (
        "https://s3.example.com/obj?X-Amz-Signature=[REDACTED:SIGNED_URL_SECRET]"
    )

    for key in (
        "DB_PASSWORD",
        "POSTGRES_PASSWORD",
        "APP_SECRET",
        "MY_API_TOKEN",
        "CLIENT_SECRET",
        "OAUTH_SECRET",
        "JWT_SECRET",
        "SIGNING_KEY",
        "ENCRYPTION_KEY",
    ):
        sample = f"{key}=xK9#mP2q!zR4"
        findings = scan_text_for_secrets(sample)
        assert any(f.rule_id == "ASSIGNED_SECRET" for f in findings), f"Missed {key}"


def test_mask_fingerprint_synced_prefixes() -> None:
    """mask_fingerprint preserves full known prefixes without leaking body."""
    cases = [
        ("shr_", _syn_shr()),
        ("kb_agt_eph_", "kb_agt_eph_" + "1234567890abcdef1234"),
        ("kb_agt_val_", "kb_agt_val_" + "1234567890abcdef1234"),
        ("kb_adm_", "kb_adm_" + "1234567890abcdef1234"),
        ("kb_doc_", "kb_doc_" + "1234567890abcdef1234"),
        ("kb_setup_", "kb_setup_" + "1234567890abcdef1234"),
        ("kb_rnr_enroll_", "kb_rnr_enroll_" + "1234567890abcdef1234"),
    ]
    for prefix, secret in cases:
        masked = mask_fingerprint(secret)
        assert masked.startswith(f"{prefix}..."), f"{masked} did not keep {prefix}"
        assert masked.endswith(secret[-4:])
        assert secret[len(prefix) : -4] not in masked

    # Short secret with long prefix truncates prefix safely
    short_rnr = "kb_rnr_enroll_ab"
    masked_short = mask_fingerprint(short_rnr)
    assert masked_short == "kb_r...ab"


def test_slash_never_exempts_rule13_or_rule14() -> None:
    """Rule 13 DSN passwords and Rule 14 assignments containing '/' are never exempted."""
    cases = [
        "PASSWORD=aB3/dE5/fG7/hI9",
        "API_SECRET=dGhpcyBpcyBhIHNlY3JldA/+/=",
        "DB_PASSWORD=super/secret/pass1",
        _syn_uri("amqp", "broker_usr", "p/w:colon1", "broker.internal:5672/vhost"),
        _syn_uri("postgres", "svc", "abc/def/ghi1", "db.internal:5432/app"),
    ]
    for payload in cases:
        findings = scan_text_for_secrets(payload)
        assert findings, f"Slash exemption bypassed detection on: {payload}"
        with pytest.raises(ProblemException) as exc_info:
            enforce_secret_push_protection(payload, field="description_markdown")
        assert exc_info.value.status == 422
        assert exc_info.value.code == DEFAULT_PUSH_PROTECTION_CODE


def test_single_case_digit_tokens_in_paths_caught_while_benign_paths_pass() -> None:
    """Lower/upper+digit random path segments fail while benign paths/UUIDs/SHAs pass."""
    lower_rand = "q7z9k2x4m6p8r1t3w5y7"
    upper_rand = "Q7Z9K2X4M6P8R1T3W5Y7"
    chunked_lower = "a8k3m9p2/q7x4v1z6/b8n5r0t2c4"

    for bad in (
        f"docs/{lower_rand}",
        f"docs/{upper_rand}",
        chunked_lower,
    ):
        assert scan_text_for_secrets(bad), f"Failed to detect {bad}"
        assert not is_exempt_token(bad), f"Incorrectly exempted {bad}"

    sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    att_uuid = "att_01965a8e-7c12-7000-8000-112233445566"
    for benign in (
        "kanban/web/src/features/drawer/IssueSurfaceSplitMasterDetail.test.tsx",
        "kanban/web/public/docs-images/slice5-workflow-studio-tablet-landscape-1024x768.png",
        "docs/qa/KAN-318/screenshots/1440x900-desktop-light.png",
        f"attachment://{att_uuid}",
        f"sha256/{sha256[:2]}/{sha256[2:4]}/{sha256}",
        "https://docs.example.com/api/v1/guides/security",
        "Basic authentication is enabled for legacy clients",
        "Only supports basic email/password authentication.",
        "Basic WebSocket support",
        "Basic PostgreSQL setup",
        "Basic TypeScript types",
        "Basic Playwright test",
        "Basic OAuth2/OIDC flow",
        "https://k.example/issues?key=KANBA-205",
        "https://k.example/issues?key=01965a8e-7c12-7000-8000-112233445566",
        f"https://k.example/issues?key={att_uuid}",
        "https://k.example/issues?key=sort_order",
        "https://k.example/login?auth=oauth",
        "https://k.example/docs?token=placeholder",
        "PASS: QuickFieldPopover opens cleanly",
        _syn_cookie("sess" + "ion_id", "c8fdfc04-5fea-4094-a90a-d4d7c02c3840"),
        _syn_cookie("sess" + "ion", "api_env.seed,"),
        "OpsSocketServer(run_dir=run_dir, keyring=keyring, "
        + _syn_cookie("auth_" + "token", "ops_token)"),
        'PASSWORD = "alllowercase"',
        "ENUM_VALUE_CONSTANT = SOME_UPPER_SNAKE_CONSTANT",
        "DB_PASSWORD=[REDACTED:ENV_SECRET]",
    ):
        assert scan_text_for_secrets(benign) == [], f"False positive on: {benign}"


def test_redacted_marker_substring_does_not_bypass_detection() -> None:
    """Embedding '[REDACTED:X]' inside a real secret never disables detection."""
    samples = [
        "DB_PASSWORD=myRealSecret99[REDACTED:ENV_SECRET]",
        "Cook" + "ie: realSessionToken99[REDACTED:COOKIE]",
        _syn_signed_url(
            "https://s3.example.com/f", "X-Amz-" + "Signature", "deadbeef99[REDACTED:X]"
        ),
    ]
    for sample in samples:
        assert scan_text_for_secrets(sample), f"Bypassed via partial marker: {sample}"


def test_allow_markers_restricted_to_single_line_findings() -> None:
    """Even with allow_markers=True, multi-line PEM blocks cannot be allowlisted."""
    hdr = "-----BEG" + "IN " + "RSA PRI" + "VATE KEY-----"
    ftr = "-----END " + "RSA PRI" + "VATE KEY-----"
    pem = f"{hdr}\n# kb-allow-secret\nMIIEogIBAAKCAQEA0ABCDEF123456==\n{ftr}"
    assert scan_text_for_secrets(pem, allow_markers=True)
    assert scan_text_for_secrets(pem, allow_markers=False)

    single_line = f"{_syn_aws()}  # kb-allow-secret: test"
    assert scan_text_for_secrets(single_line, allow_markers=True) == []
    assert scan_text_for_secrets(single_line, allow_markers=False)


def test_push_protection_performance_and_redos_sla() -> None:
    """2,000-char median <= 1.0 ms and 100 KiB adversarial ReDoS inputs < 50 ms.

    Explicitly covers _RE_CONNECTION_URI*, _RE_SIGNED_URL_SECRET, and _RE_COOKIE_HEADER.
    """
    sample_2k = (
        "# Service Design\n"
        "See kanban/web/src/features/drawer/IssueSurfaceSplitMasterDetail.test.tsx.\n"
        "Digest: e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855.\n"
        "URL: https://example.com/docs/security.\n"
    ) * 10
    sample_2k = sample_2k[:2000]

    timings: list[float] = []
    for _ in range(50):
        t0 = time.perf_counter()
        assert scan_text_for_secrets(sample_2k) == []
        timings.append((time.perf_counter() - t0) * 1000.0)
    timings.sort()
    assert timings[len(timings) // 2] <= 1.0, f"Median {timings[len(timings) // 2]:.3f} ms"

    adversarial_100k = [
        ("a://:x" * 17_000) + "@!",
        "postgres://u:" + ("a@" * 50_000) + "!",
        "SECRET" * 17_000,
        "   \n" * 26_000,
        "\u009d" * 102_400,
        _syn_signed_url("https://x.test", "tok" + "en", "a" + (")" * 102_400)),
        "Cook" + "ie: " + ("a=b; " * 20_500),
        (" " * 50_000) + "Set-Cook" + "ie" + (" " * 20_000) + ":" + ("x" * 32_400),
        (" " * 102_400) + "Cook" + "ie: x=1",
    ]
    for payload in adversarial_100k:
        t0 = time.perf_counter()
        _ = scan_text_for_secrets(payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 50.0, f"Adversarial 100 KiB scan took {elapsed_ms:.2f} ms"


def test_connection_uri_edge_cases_and_pem_evasion() -> None:
    """Cover PEM evasion mapping and URI edge cases including trailing schemes."""
    pem_evaded = _syn_pem().replace("RSA", "R\u200bSA")
    findings = scan_text_for_secrets(f"Key:\n{pem_evaded}\nEnd")
    assert len(findings) == 1
    assert findings[0].rule_id == "PEM_PRIVATE_KEY"
    assert findings[0].line == 2

    # Unterminated URI with no @ returns cleanly
    assert scan_text_for_secrets("postgres://user:pass_without_at") == []
    # URI with trailing '?' and query '@' stops at first '@' in authority
    uri = _syn_uri(
        "postgres",
        "u",
        "Sup3rPass99",
        "db.local:5432/app?redirect=https://other.example/x@y",
    )
    uri_findings = scan_text_for_secrets(uri)
    assert [f.secret_value for f in uri_findings] == ["Sup3rPass99"]
    # Prefixed UUID is exempt in standalone and assignment positions
    assert is_exempt_token("att_01965a8e-7c12-7000-8000-112233445566") is True
    assert scan_text_for_secrets("TOKEN=att_01965a8e-7c12-7000-8000-112233445566") == []

    # KAN-963 security-engineer audit regressions:
    # (1) Terminated 7-bit/C1 OSC title & OSC 8 hyperlink embedded secrets
    ghp = _syn_ghp()
    sig_hex = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    osc_url = _syn_signed_url("https://s3.example.com/obj", "X-Amz-" + "Signature", sig_hex)
    osc8 = f"\x1b]8;;{osc_url}\x07Click\x1b]8;;\x07"
    osc8_findings = scan_text_for_secrets(osc8)
    assert any(f.rule_id == "SIGNED_URL_SECRET" for f in osc8_findings)
    assert sig_hex not in redact_text_findings(osc8, osc8_findings)

    osc_title = f"\x1b]0;{ghp}\x07Hello"
    assert any(f.rule_id == "GITHUB_TOKEN" for f in scan_text_for_secrets(osc_title))
    c1_osc_title = f"\u009d0;{ghp}\u009cHello"
    assert any(f.rule_id == "GITHUB_TOKEN" for f in scan_text_for_secrets(c1_osc_title))

    # (2a) Embedded DSN inside query parameter of outer URL (including with '@' in outer path)
    embedded_dsn = "https://example.com:8443/cb?dsn=" + _syn_uri(
        "postgres", "svc", "Sup3rS3cretPw!", "db.internal:5432/app"
    )
    emb_findings = scan_text_for_secrets(embedded_dsn)
    assert [f.secret_value for f in emb_findings] == ["Sup3rS3cretPw!"]

    embedded_dsn_with_at = "https://example.com:8443/docs/@team?dsn=" + _syn_uri(
        "postgres", "svc", "Sup3rS3cretPw!", "db.internal:5432/app"
    )
    emb_at_findings = scan_text_for_secrets(embedded_dsn_with_at)
    assert [f.secret_value for f in emb_at_findings] == ["Sup3rS3cretPw!"]

    # (2b) Empty password with invisible char emits no zero-length inverted finding
    empty_pw_zw = "postgres" + "://user:\u200b@localhost:5432/db"
    assert scan_text_for_secrets(empty_pw_zw) == []

    # (2c) Web URL with port and '@' in path is NOT flagged as a DSN password
    assert scan_text_for_secrets("http://localhost:3000/packages/@kanban/web") == []
    assert scan_text_for_secrets("https://app.example.com:8443/docs/@team/page") == []


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("kanban/web/src/features/drawer/Issue.test.tsx", True),
        ("a/b", True),
        ("kanban/../etc/passwd", False),
        ("a//b", False),
        ("/a/b", False),
        ("a/b/", False),
        ("a/b+c", False),
        ("a/b=c", False),
        ("a/b@c", False),
        ("nofslash", False),
    ],
)
def test_relative_path_token_single_regex_matches_segment_rules(
    token: str,
    expected: bool,  # noqa: FBT001
) -> None:
    """The single fullmatch regex keeps the exact segment/traversal/punctuation rules."""
    assert _is_relative_path_token(token) is expected


def test_cached_candidate_token_classifier_is_stable_across_repeated_scans() -> None:
    """Cached token verdicts never change findings between repeated identical scans."""
    benign = "See kanban/web/src/features/drawer/IssueSurfaceSplitMasterDetail.test.tsx here."
    secret = "Key: " + _syn_ghp() + " and shr token " + _syn_shr()
    for _ in range(3):
        assert scan_text_for_secrets(benign) == []
        kinds = {f.kind for f in scan_text_for_secrets(secret)}
        assert {SecretKind.GITHUB_TOKEN, SecretKind.PUBLIC_SHARE_TOKEN} <= kinds
    assert _is_secret_candidate_token("kanban/web/src/features/drawer/Issue.test.tsx") is False
    high_entropy = "Xk9" + "Qm2Zp7Rv4Lt8Wn1Bc5Df0Gh3Ja6YeUiOzM"
    assert _is_secret_candidate_token(high_entropy) is True
