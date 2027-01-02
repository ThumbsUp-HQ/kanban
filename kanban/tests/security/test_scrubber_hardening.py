# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardening and regression tests for scrubber.py (KAN-963 / SEC-PROV-001).

All synthetic credentials are constructed dynamically so static secret scanners
never encounter literal credential signatures.
"""

from __future__ import annotations

import base64
import time

import pytest

from kanban.security.scrubber import (
    SecretKind,
    _redact_env_secrets,
    _scan_connection_uris,
    _split_signed_url_trailing,
    _strip_ansi_escapes,
    _strip_evasion_chars_and_osc_bodies,
    _strip_evasion_chars_with_map,
    contains_lone_surrogates,
    outbound_secret_scrubber,
    scrub_transcript_payload,
    scrub_transcript_text,
)


def _syn_ghp() -> str:
    return "gh" + "p_" + ("Ab3dEf5gHi7jKl9mNp1Qr3St5Uv7Wx9Yz0Ab"[:36])


def _syn_shr() -> str:
    return "shr" + "_" + ("k9Xm2Pq7Rv4Lt8Wn1Bc5Df0Gh3Ja6YeUiOzM"[:36])


def _syn_basic() -> str:
    return "Basic " + base64.b64encode(b"svc_user:Sup3rS3cretPw!").decode("ascii")


def _syn_cookie(name: str, val: str) -> str:
    return f"{name}={val}"


def _syn_uri(scheme: str, user: str, pwd: str, host: str) -> str:
    return f"{scheme}://{user}:{pwd}@{host}"


def _syn_signed_url(base: str, param: str, val: str) -> str:
    return f"{base}?{param}={val}"


@pytest.mark.parametrize(
    ("label", "evasion"),
    [
        ("zwsp", "\u200b"),
        ("zwnj", "\u200c"),
        ("zwj", "\u200d"),
        ("word_joiner", "\u2060"),
        ("bom", "\ufeff"),
        ("bidi_rlo", "\u202e"),
        ("bidi_fsi", "\u2068"),
        ("c1_nel", "\u0085"),
        ("plane14_tag", "\U000e007f"),
        ("ansi_csi_7bit", "\x1b[31m"),
        ("ansi_osc_7bit_bel", "\x1b]0;title\x07"),
        ("ansi_osc_7bit_st", "\x1b]0;title\x1b\\"),
        ("ansi_csi_c1", "\u009b31m"),
        ("ansi_osc_c1_bel", "\u009d0;title\x07"),
        ("ansi_osc_c1_st", "\u009d0;title\u009c"),
        ("ansi_2byte", "\x1bM"),
        ("lone_surrogate", "\ud800"),
    ],
)
def test_scrubber_strips_evasion_chars_in_outbound_and_transcript(label: str, evasion: str) -> None:
    """Both outbound_secret_scrubber and scrub_transcript_text defeat evasion splitting."""
    ghp = _syn_ghp()
    payload = f"Line1\r\nKey: {ghp[:5]}{evasion}{ghp[5:]}\r\nLine3"

    out_res = outbound_secret_scrubber(payload)
    assert out_res.redacted is True, f"outbound missed {label}"
    assert out_res.text == "Line1\r\nKey: [REDACTED:GITHUB_TOKEN]\r\nLine3"
    assert ghp not in out_res.text
    assert outbound_secret_scrubber(out_res.text).redacted is False

    tx_out = scrub_transcript_text(payload)
    assert "[REDACTED:GITHUB_TOKEN]" in tx_out, f"transcript missed {label}"
    assert evasion not in tx_out
    assert ghp not in tx_out


def test_strip_ansi_escapes_edge_cases() -> None:
    """Cover malformed CSI, trailing ESC, unterminated OSC, and C1 sequences."""
    assert _strip_ansi_escapes("plain") == "plain"
    assert _strip_ansi_escapes("end\x1b") == "end\x1b"
    assert _strip_ansi_escapes("bad\x1b[123") == "bad\x1b[123"
    assert _strip_ansi_escapes("unk\x1b#x") == "unk\x1b#x"
    assert _strip_ansi_escapes("osc\x1b]0;no_end") == "osc0;no_end"
    assert _strip_ansi_escapes("osc_next\x1b]0;x\x1b[31mOK\x1b[0m") == "osc_next0;xOK"
    assert _strip_ansi_escapes("c1\u009b31;1mHI\u009b0m") == "c1HI"
    assert _strip_ansi_escapes("c1_osc\u009d0;title\u009cOK") == "c1_oscOK"
    assert _strip_ansi_escapes("c1_bad\u009b12") == "c1_bad12"


def test_outbound_scrubber_synced_rules_and_idempotence() -> None:
    """outbound_secret_scrubber covers shr_*, Basic, Cookies, signed URLs, and env secrets."""
    shr = _syn_shr()
    basic = _syn_basic()
    samples = [
        (f"share={shr}", "[REDACTED:PUBLIC_SHARE_TOKEN]", SecretKind.PUBLIC_SHARE_TOKEN),
        (f"Authorization: {basic}", "[REDACTED:BASIC_AUTH]", SecretKind.BASIC_AUTH),
        (
            "Cook" + "ie: " + _syn_cookie("sess" + "ion", "abcDEF1234567890"),
            "[REDACTED:COOKIE]",
            SecretKind.COOKIE,
        ),
        (
            "Set-Cook" + "ie: " + _syn_cookie("sid", "xyz123456789"),
            "[REDACTED:COOKIE]",
            SecretKind.COOKIE,
        ),
        (
            _syn_cookie("sess" + "ion_id", "abcDEF1234567890"),
            "[REDACTED:COOKIE]",
            SecretKind.COOKIE,
        ),
        (
            _syn_signed_url("https://s3.example.com/a", "X-Amz-" + "Signature", "deadbeef123456"),
            "[REDACTED:SIGNED_URL_SECRET]",
            SecretKind.SIGNED_URL_SECRET,
        ),
        ("DB_PASSWORD=sup3rS3cretPw!", "[REDACTED:ENV_SECRET]", SecretKind.ENV_SECRET),
        ("export APP_SECRET=mySecretVal99", "[REDACTED:ENV_SECRET]", SecretKind.ENV_SECRET),
        ("SERVICE_TOKEN=tok1234567890", "[REDACTED:ENV_SECRET]", SecretKind.ENV_SECRET),
    ]
    for raw, placeholder, kind in samples:
        res = outbound_secret_scrubber(raw)
        assert res.redacted is True, f"Missed {raw}"
        assert placeholder in res.text
        assert any(f.kind == kind for f in res.findings)
        # Idempotence: second pass must not redact again
        res2 = outbound_secret_scrubber(res.text)
        assert res2.redacted is False, f"Not idempotent on {res.text}"
        assert res2.count == 0
        assert res2.text == res.text

    # Prose guards, code-expression guards, and non-bypass of partial [REDACTED: marker
    for benign_basic in (
        "Basic authentication is enabled",
        "Only basic email/password authentication.",
        "Basic WebSocket support",
        "Basic PostgreSQL setup",
        "Basic TypeScript types",
        "Basic Playwright test",
        "Basic OAuth2/OIDC flow",
    ):
        assert outbound_secret_scrubber(benign_basic).redacted is False, benign_basic
        assert scrub_transcript_text(benign_basic) == benign_basic, benign_basic

    for benign_env in (
        "NORMAL_VAR=hello_world",
        "SECRET_SCAN_EXIT=0",
        "token_body = match.group(1)",
        'HIGH_ENTROPY_SECRET = "HIGH_ENTROPY_SECRET"',
        "token = None",
        'password = ""',
        "fencing_token = 1",
        "eff_token = resolve_fencing_token(body)",
        'api_key = os.environ["API_KEY"]',
        'PASSWORD = "placeholder"',
        'PASSWORD = ""',
        'API_KEY = os.environ["API_KEY"]',
        "TOKEN = settings.token",
        'TOKEN = cfg["token"]',
        "DB_PASSWORD = 01965a8e-7c12-7000-8000-112233445566",
        "SECRET_MODE = DEFAULT_SECRET_MODE",
    ):
        assert outbound_secret_scrubber(benign_env).redacted is False, benign_env

    for benign_url in (
        "https://k.example/issues?key=KANBA-205",
        "https://k.example/issues?key=01965a8e-7c12-7000-8000-112233445566",
        "https://k.example/issues?key=att_01965a8e-7c12-7000-8000-112233445566",
        "https://k.example/issues?key=sort_order",
        "https://k.example/login?auth=oauth",
        "https://k.example/docs?token=placeholder",
        _syn_cookie("sess" + "ion", "api_env.seed,"),
        "OpsSocketServer(run_dir=run_dir, keyring=keyring, "
        + _syn_cookie("auth_" + "token", "ops_token)"),
        _syn_cookie("sess" + "ion_id", "c8fdfc04-5fea-4094-a90a-d4d7c02c3840"),
    ):
        assert outbound_secret_scrubber(benign_url).redacted is False, benign_url

    # Real generic key=/auth= signed URL secrets and quoted uppercase env secrets still redact
    assert (
        outbound_secret_scrubber(
            _syn_signed_url("https://x.example/f", "k" + "ey", "aB3dE5gH7jK9mN1pQ3")
        ).redacted
        is True
    )
    assert (
        outbound_secret_scrubber(
            _syn_signed_url("https://x.example/f", "au" + "th", "aB3dE5gH7jK9mN1pQ3")
        ).redacted
        is True
    )
    assert outbound_secret_scrubber('DB_PASSWORD="sup3rS3cretPw!"').redacted is True
    assert outbound_secret_scrubber(f"standalone {basic}").redacted is True

    bypass = "DB_PASSWORD=myRealSecret99[REDACTED:ENV_SECRET]"
    bypass_res = outbound_secret_scrubber(bypass)
    assert bypass_res.redacted is True
    assert "myRealSecret99" not in bypass_res.text


def test_scrub_recursive_max_depth_and_cycles_and_shared_dag() -> None:
    """_scrub_recursive fails closed on max_depth, breaks cycles, and scrubs shared DAG nodes."""
    ghp = _syn_ghp()

    # 1. max_depth=0 fails closed on string secrets (never returns unscrubbed!)
    assert scrub_transcript_payload(ghp, max_depth=0) == "[REDACTED:MAX_DEPTH_EXCEEDED]"

    # 2. Deeply nested structure exceeding max_depth replaces excess subtrees
    deep: object = {"secret": ghp}
    for _ in range(10):
        deep = {"next": deep}
    scrubbed_deep = scrub_transcript_payload(deep, max_depth=4)
    serialized = repr(scrubbed_deep)
    assert ghp not in serialized
    assert "[REDACTED:MAX_DEPTH_EXCEEDED]" in serialized

    # 3. Direct self-referential dict & list cycles
    cyclic_dict: dict[str, object] = {"tok": ghp}
    cyclic_dict["self"] = cyclic_dict
    res_dict = scrub_transcript_payload(cyclic_dict)
    assert res_dict["tok"] == "[REDACTED:GITHUB_TOKEN]"
    assert res_dict["self"] == "[REDACTED:CYCLE]"

    cyclic_list: list[object] = [ghp]
    cyclic_list.append(cyclic_list)
    res_list = scrub_transcript_payload(cyclic_list)
    assert res_list[0] == "[REDACTED:GITHUB_TOKEN]"
    assert res_list[1] == "[REDACTED:CYCLE]"

    # 4. Shared non-cyclic DAG sibling is scrubbed in BOTH branches (not marked as cycle)
    shared = {"token": ghp}
    dag = {"left": shared, "right": shared}
    res_dag = scrub_transcript_payload(dag)
    assert res_dag["left"] == {"token": "[REDACTED:GITHUB_TOKEN]"}
    assert res_dag["right"] == {"token": "[REDACTED:GITHUB_TOKEN]"}

    # 5. Image payload dict respects max_depth and cycles
    b64_png = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
        "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )
    img_dict: dict[str, object] = {
        "mime_type": "image/png",
        "path": b"dir/shot.png",
        "width": True,
        "height": False,
        "data_base64": b64_png,
        "nested": {"secret": ghp},
    }
    img_dict["self"] = img_dict
    res_img = scrub_transcript_payload(img_dict, max_depth=3)
    assert "data_base64" not in res_img
    assert "width" not in res_img
    assert "height" not in res_img
    assert res_img["self"] == "[REDACTED:CYCLE]"
    assert ghp not in repr(res_img)

    # 6. contains_lone_surrogates handles cycles and fails closed at max_depth
    cyc_s: list[object] = []
    cyc_s.append(cyc_s)
    assert contains_lone_surrogates(cyc_s) is False
    deep_s: object = "\ud800"
    for _ in range(5):
        deep_s = [deep_s]
    assert contains_lone_surrogates(deep_s, max_depth=3) is True
    deep_clean: object = "ok"
    for _ in range(5):
        deep_clean = [deep_clean]
    assert contains_lone_surrogates(deep_clean, max_depth=3) is True
    assert contains_lone_surrogates(None, max_depth=0) is False
    assert contains_lone_surrogates(42, max_depth=0) is False
    assert contains_lone_surrogates("ok", max_depth=0) is False


def test_scrubber_performance_and_redos_sla() -> None:
    """2,000-char median <= 1.0 ms and 100 KiB adversarial inputs < 50 ms.

    Explicitly covers _RE_CONNECTION_URI*, _RE_SIGNED_URL_SECRET, and _RE_COOKIE_HEADER.
    """
    sample_2k = (
        "def compute_hash(payload: str) -> str:\n"
        "    # Context prefix for inline completion\n" + "    x = 42\n" * 70 + "    return 'done'\n"
    )[:2000]

    timings: list[float] = []
    for _ in range(50):
        t0 = time.perf_counter()
        assert outbound_secret_scrubber(sample_2k).redacted is False
        timings.append((time.perf_counter() - t0) * 1000.0)
    timings.sort()
    assert timings[len(timings) // 2] <= 1.0, f"Median {timings[len(timings) // 2]:.3f} ms"

    adversarial_100k = [
        ("a://:x" * 17_000) + "@!",
        "postgres://u:" + ("a@" * 50_000) + "!",
        "SECRET" * 17_000,
        "   \n" * 26_000,
        "\u009d" * 102_400,
        _syn_signed_url("https://x.test", "tok" + "en", "a" + (")" * 102_400) + ("]" * 10_000)),
        "Cook" + "ie: " + ("a=b; " * 20_500),
        (" " * 50_000) + "Set-Cook" + "ie" + (" " * 20_000) + ":" + ("x" * 32_400),
        (" " * 102_400) + "Cook" + "ie: x=1",
    ]
    for payload in adversarial_100k:
        t0 = time.perf_counter()
        _ = outbound_secret_scrubber(payload)
        outbound_ms = (time.perf_counter() - t0) * 1000.0
        assert outbound_ms < 50.0, f"Adversarial 100 KiB outbound took {outbound_ms:.2f} ms"

        t1 = time.perf_counter()
        _ = scrub_transcript_text(payload)
        tx_ms = (time.perf_counter() - t1) * 1000.0
        assert tx_ms < 50.0, f"Adversarial 100 KiB transcript took {tx_ms:.2f} ms"


def test_connection_uri_edge_cases_in_scrubber() -> None:
    """Cover slash/hash in password, query-string '@' guard, and multiple schemes."""
    slash_pw = _syn_uri("amqp", "broker_usr", "p/w:colon1", "broker.internal:5672/vhost")
    assert (
        outbound_secret_scrubber(slash_pw).text
        == "amqp://broker_usr:[REDACTED:CONNECTION_URI]@broker.internal:5672/vhost"
    )
    hash_pw = _syn_uri(
        "postgres", "svc", "Pg9xK#2mQv7!", "db.internal:5432/app?peer=ro@db2.internal"
    )
    assert outbound_secret_scrubber(hash_pw).text == (
        "postgres://svc:[REDACTED:CONNECTION_URI]@db.internal:5432/app?peer=ro@db2.internal"
    )
    # Trailing scheme without '@' does not false-positive
    assert outbound_secret_scrubber("https://example.com/a://b").redacted is False
    # Redacted URI is idempotent
    assert (
        outbound_secret_scrubber(
            "postgres://svc:[REDACTED:CONNECTION_URI]@db.internal:5432/app"
        ).redacted
        is False
    )
    # Query param '@' without password '@' does not false-positive
    assert (
        outbound_secret_scrubber("https://example.com/path?email=alice@example.com").redacted
        is False
    )
    # Invalid host after '@' and URI with trailing punctuation on host
    assert (
        outbound_secret_scrubber(_syn_uri("postgres", "u", "pw", "!badhost/db")).redacted is False
    )
    assert outbound_secret_scrubber(_syn_uri("postgres", "u", "p/w", "not!host")).redacted is False
    assert (
        outbound_secret_scrubber(_syn_uri("postgres", "u", "p/w", "db.internal:5432.")).text
        == "postgres://u:[REDACTED:CONNECTION_URI]@db.internal:5432."
    )
    # Additional URI/evasion/placeholder/image branches
    assert _strip_evasion_chars_with_map("") == ("", None)
    assert _strip_ansi_escapes("tail\x1b]0;abc") == "tail0;abc"
    assert _redact_env_secrets("NORMAL_FLAG=123") == "NORMAL_FLAG=123"
    assert (
        _redact_env_secrets("DB_PASSWORD=val12345\nOK=1")
        == "DB_PASSWORD=[REDACTED:ENV_SECRET]\nOK=1"
    )
    assert outbound_secret_scrubber("Authorization: Basic placeholder").redacted is False
    assert scrub_transcript_text(
        _syn_signed_url("https://x.test", "tok" + "en", "[REDACTED:SIGNED_URL_SECRET]")
    ) == _syn_signed_url("https://x.test", "tok" + "en", "[REDACTED:SIGNED_URL_SECRET]")
    assert scrub_transcript_payload({"k": "v"}, ephemeral_token=b"") == {"k": "v"}
    b64_png = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
        "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )
    no_path_img = scrub_transcript_payload({"data_base64": b64_png})
    assert "path" not in no_path_img
    assert no_path_img["bytes"] > 0
    bad_b64 = scrub_transcript_payload({"data_base64": "!!!not_base64!!!"})
    assert bad_b64["bytes"] >= 0
    assert (
        outbound_secret_scrubber(_syn_uri("postgres", "u", "p/a", "b:notport/c?k=v@d")).redacted
        is False
    )

    # KAN-963 security-engineer audit regressions


def test_scrubber_osc_and_embedded_dsn_regressions() -> None:
    """Cover OSC-embedded secrets, embedded DSNs (with/without '@'), empty pw, and web ports."""
    # (1) Terminated 7-bit/C1 OSC title & OSC 8 hyperlink embedded secrets
    ghp = _syn_ghp()
    sig_hex = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    osc_url = _syn_signed_url("https://s3.example.com/obj", "X-Amz-" + "Signature", sig_hex)
    osc8 = f"\x1b]8;;{osc_url}\x07Click\x1b]8;;\x07"
    osc8_res = outbound_secret_scrubber(osc8)
    assert osc8_res.redacted is True
    assert sig_hex not in osc8_res.text
    assert "[REDACTED:SIGNED_URL_SECRET]" in osc8_res.text

    osc_title = f"\x1b]0;{ghp}\x07Hello"
    assert ghp not in outbound_secret_scrubber(osc_title).text
    c1_osc_title = f"\u009d0;{ghp}\u009cHello"
    assert ghp not in outbound_secret_scrubber(c1_osc_title).text

    # (2a) Embedded DSN inside query parameter of outer URL (including with '@' in outer path)
    embedded_dsn = "https://example.com:8443/cb?dsn=" + _syn_uri(
        "postgres", "svc", "Sup3rS3cretPw!", "db.internal:5432/app"
    )
    emb_res = outbound_secret_scrubber(embedded_dsn)
    assert emb_res.redacted is True
    assert "Sup3rS3cretPw!" not in emb_res.text
    assert "[REDACTED:CONNECTION_URI]" in emb_res.text

    embedded_dsn_with_at = "https://example.com:8443/docs/@team?dsn=" + _syn_uri(
        "postgres", "svc", "Sup3rS3cretPw!", "db.internal:5432/app"
    )
    emb_at_res = outbound_secret_scrubber(embedded_dsn_with_at)
    assert emb_at_res.redacted is True
    assert "Sup3rS3cretPw!" not in emb_at_res.text
    assert "[REDACTED:CONNECTION_URI]" in emb_at_res.text

    # (2b) Empty password with invisible char emits no zero-length inverted finding
    empty_pw_zw = "postgres" + "://user:\u200b@localhost:5432/db"
    assert outbound_secret_scrubber(empty_pw_zw).redacted is False

    # (2c) Web URL with port and '@' in path is NOT flagged as a DSN password
    assert outbound_secret_scrubber("http://localhost:3000/packages/@kanban/web").redacted is False
    assert (
        outbound_secret_scrubber("https://app.example.com:8443/docs/@team/page").redacted is False
    )


# ---------------------------------------------------------------------------
# CI run 1458 perf remediation: C-level strip/scan paths must stay semantically identical.
# ---------------------------------------------------------------------------

_SEP = ":" + "/" + "/"


@pytest.mark.parametrize(
    ("raw", "cleaned", "osc_bodies"),
    [
        ("a\x1b[31mb\x1b[0mc", "abc", []),
        ("x\x9d\x9d\x9dy", "xy", []),
        ("x\x1b\x1b\x9bz", "x", []),
        ("x\x1b\x1b\x9b9y", "x", []),
        ("t\x1b]0;title\x07u", "tu", [(3, 10)]),
        ("t\x9d0;link\x9cu", "tu", [(2, 8)]),
        ("t\x1b]0;a\x1b\\u", "tu", [(3, 6)]),
        ("a\x1b]0;x", "a0;x", []),
        ("\x1b[0\x1b[0", "[0[0", []),
        ("a\x1b]\x07b", "ab", []),
        ("a\u200bb\ud800c\x00d\ufeffe", "abcde", []),
        ("no\u200bpe\x1bMk", "nopek", []),
    ],
)
def test_strip_evasion_c_level_tokenizer_semantics(
    raw: str, cleaned: str, osc_bodies: list[tuple[int, int]]
) -> None:
    """Tokenizer output, OSC interior spans, and index maps match the per-char reference."""
    scan_text, orig_indices, bodies = _strip_evasion_chars_and_osc_bodies(raw)
    assert scan_text == cleaned
    assert bodies == osc_bodies
    assert orig_indices is not None
    assert len(orig_indices) == len(cleaned)
    assert all(raw[i] == ch for i, ch in zip(orig_indices, cleaned, strict=True))
    assert _strip_evasion_chars_and_osc_bodies("plain ascii") == ("plain ascii", None, [])
    assert _strip_evasion_chars_and_osc_bodies("") == ("", None, [])


def test_scan_connection_uris_skips_noop_starts_without_changing_spans() -> None:
    """Skipping URI starts that precede the first '@' keeps the exact reference spans."""
    filler = ("a" + _SEP + ":x") * 3_000
    text = filler + "b" + _SEP + "user:pw@host"
    spans = _scan_connection_uris(text)
    assert [text[s:e] for s, e in spans] == ["pw"]
    assert outbound_secret_scrubber(text).text.endswith(
        "b" + _SEP + "user:[REDACTED:CONNECTION_URI]@host"
    )
    # No '@' at all after the first URI start: nothing to find, nothing skipped incorrectly.
    assert _scan_connection_uris(filler) == []
    # Token delimiters between a URI start and the first '@' keep the sequential semantics.
    assert _scan_connection_uris("http" + _SEP + "u:http" + _SEP + "<:5432&@h+@h)") == []
    # A userinfo colon may double as the first character of the next '://'.
    overlap = (
        "pw@+a" + _SEP + "pwa" + _SEP + "a" + _SEP + "ws" + _SEP + "ws" + _SEP + "&+@localhost"
    )
    assert [overlap[s:e] for s, e in _scan_connection_uris(overlap)] == ["/" + "/&+"]
    chained = (
        "&)&b-ca.b" + _SEP + ":a" + _SEP + "postgres" + _SEP + "postgres" + _SEP + ":5432@localhost"
    )
    assert [chained[s:e] for s, e in _scan_connection_uris(chained)] == ["//:5432"]


@pytest.mark.parametrize(
    ("raw", "kept", "trailing"),
    [
        ("secret", "secret", ""),
        ("secret.,;:", "secret", ".,;:"),
        ("sec(ret)", "sec(ret)", ""),
        ("secret))", "secret", "))"),
        ("a(b))", "a(b)", ")"),
        ("secret]]", "secret", "]]"),
        ("a[b]]", "a[b]", "]"),
        ("tok.)).;", "tok", ".)).;"),
        (")))", ")", "))"),
        ("a", "a", ""),
    ],
)
def test_split_signed_url_trailing_peels_runs_linearly(raw: str, kept: str, trailing: str) -> None:
    """Trailing punctuation and unmatched closers are peeled while keeping >= 1 character."""
    assert _split_signed_url_trailing(raw) == (kept, trailing)
    huge = "a" + (")" * 200_000) + ("]" * 20_000)
    start = time.perf_counter()
    assert _split_signed_url_trailing(huge) == ("a", huge[1:])
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize(
    "prefix",
    [
        "shr_",
        "kb_agt_eph_",
        "kb_agt_val_",
        "kb_adm_",
        "kb_doc_",
        "kb_setup_",
        "kb_rnr_enroll_",
    ],
)
def test_mask_fingerprint_shared_between_scrubber_and_push_protection(prefix: str) -> None:
    """scrubber.mask_fingerprint and push_protection.mask_fingerprint stay in sync."""
    from kanban.security.push_protection import (  # noqa: PLC0415
        mask_fingerprint as pp_mask_fingerprint,
    )
    from kanban.security.scrubber import (  # noqa: PLC0415
        mask_fingerprint as scrubber_mask_fingerprint,
    )

    assert pp_mask_fingerprint is scrubber_mask_fingerprint
    sample = f"{prefix}{'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6'}"
    masked = scrubber_mask_fingerprint(sample)
    assert masked == f"{prefix}...O5p6"
    assert "A1b2C3d4" not in masked
