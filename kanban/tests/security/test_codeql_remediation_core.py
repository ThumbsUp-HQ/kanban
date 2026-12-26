# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression tests for CodeQL security remediation across backend core modules."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import logging
import os
import stat
import urllib.parse
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest import mock

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from kanban.api.problems import ProblemException
from kanban.api.v1.admin.imports import (
    _load_generic_data,
    _load_generic_dir,
    _read_bounded_import_file,
    _resolve_bundle_path,
    _validate_plane_bundle_tree,
)
from kanban.auth.identity import ExternalIdentityAssertion, IdentityResolver, ResolvedLogin
from kanban.auth.oidc.flow import OidcFlow
from kanban.custom_fields.executor import build_issue_context
from kanban.logging import KanbanLogFormatter, sanitize_log_arg
from kanban.runners.hub import ConnectedRunner, RunnerWssHub
from kanban.security.envelope import StaticKekProvider, seal_card_secret
from kanban.security.keys import KeyMaterial, derive_subkey
from kanban.security.url_utils import extract_url_hostname, url_matches_host

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from starlette.requests import Request


@contextlib.contextmanager
def _capture_logger(
    caplog: pytest.LogCaptureFixture,
    logger_name: str,
    level: int,
) -> Iterator[None]:
    """Attach caplog handler directly so capture works even when kanban.propagate is False."""
    target = logging.getLogger(logger_name)
    prev_level = target.level
    target.setLevel(level)
    target.addHandler(caplog.handler)
    try:
        yield
    finally:
        target.removeHandler(caplog.handler)
        target.setLevel(prev_level)


class _RecordingResolver(IdentityResolver):
    async def resolve(
        self,
        _assertion: ExternalIdentityAssertion,
        _request: Request,
        _link_intent_id: uuid.UUID | None = None,
    ) -> ResolvedLogin:
        return ResolvedLogin(
            principal_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            aal_level=1,
            mfa_pending=False,
        )


def test_extract_url_hostname_normalization_and_fail_closed() -> None:
    """extract_url_hostname normalizes valid URLs and fails closed on invalid inputs."""
    assert extract_url_hostname("https://API.GITHUB.COM./user") == "api.github.com"
    assert extract_url_hostname("  https://[::1]:8443/v1  ") == "::1"
    assert extract_url_hostname("http://127.0.0.1:8080/health") == "127.0.0.1"
    assert (
        extract_url_hostname(
            "https://api.github.com/user",
            allowed_schemes=frozenset({"HTTPS"}),
        )
        == "api.github.com"
    )

    assert extract_url_hostname(None) is None
    assert extract_url_hostname(12345) is None
    assert extract_url_hostname(b"https://api.github.com") is None
    assert extract_url_hostname("") is None
    assert extract_url_hostname("   ") is None
    assert extract_url_hostname("https://api.github.com\n/user") is None
    assert extract_url_hostname("https://api.github.com\x7f/user") is None
    assert extract_url_hostname("https://[::1") is None
    # Backslash host-confusion, whitespace, and userinfo must fail closed
    assert extract_url_hostname("https://evil.com\\@trusted.com/path") is None
    assert url_matches_host("https://evil.com\\@trusted.com/path", "trusted.com") is False
    assert extract_url_hostname("https://user:pass@trusted.com/path") is None
    assert extract_url_hostname("https://trusted.com /path") is None
    assert extract_url_hostname("https://api.github.com:notaport/user") is None
    assert extract_url_hostname("https://api.github.com:99999/user") is None
    assert extract_url_hostname("//api.github.com/user") is None
    assert extract_url_hostname("ftp://api.github.com/user") is None
    assert extract_url_hostname("javascript:alert(1)") is None
    assert (
        extract_url_hostname(
            "http://api.github.com/user",
            allowed_schemes=frozenset({"https"}),
        )
        is None
    )
    assert extract_url_hostname("https:///path") is None
    assert extract_url_hostname("https://./path") is None


def test_url_matches_host_strict_and_spoof_resistance() -> None:
    """url_matches_host enforces exact/subdomain host matching and rejects spoofed URLs."""
    https_only = frozenset({"https"})
    assert url_matches_host(
        "https://api.github.com/user", "api.github.com", allowed_schemes=https_only
    )
    assert url_matches_host(
        "https://API.GITHUB.COM./user", "[api.github.com].", allowed_schemes=https_only
    )
    assert url_matches_host("https://[::1]:443/cb", "::1", allowed_schemes=https_only)

    # Host spoofing and scheme downgrade cases must return False
    assert not url_matches_host(
        "https://api.github.com.evil.com/userinfo",
        "api.github.com",
        allowed_schemes=https_only,
    )
    assert not url_matches_host(
        "http://api.github.com/userinfo",
        "api.github.com",
        allowed_schemes=https_only,
    )
    assert not url_matches_host(
        "https://evil.com/api.github.com",
        "api.github.com",
        allowed_schemes=https_only,
    )
    assert not url_matches_host(
        "https://notapi.github.com/userinfo",
        "api.github.com",
        allow_subdomains=True,
        allowed_schemes=https_only,
    )
    assert not url_matches_host(
        "https://api.github.com.evil.com/userinfo",
        "api.github.com",
        allow_subdomains=True,
        allowed_schemes=https_only,
    )
    assert url_matches_host(
        "https://uploads.api.github.com/user",
        "api.github.com",
        allow_subdomains=True,
        allowed_schemes=https_only,
    )

    assert not url_matches_host("https://api.github.com", "")
    assert not url_matches_host("https://api.github.com", "   ")
    assert not url_matches_host("invalid-url", "api.github.com")


def test_sanitize_log_arg_strips_crlf_ansi_and_secrets() -> None:
    """sanitize_log_arg neutralizes CRLF/ANSI/controls; KanbanLogFormatter scrubs secrets."""
    assert sanitize_log_arg(None) == ""
    assert sanitize_log_arg("") == ""
    assert sanitize_log_arg(42) == "42"

    injected = "card-slug\r\nFAKE LOG ENTRY\x1b[31mred\x1b[0m\u2028next\x00"
    cleaned = sanitize_log_arg(injected)
    assert "\r" not in cleaned
    assert "\n" not in cleaned
    assert "\x1b" not in cleaned
    assert "\x00" not in cleaned
    assert "card-slug" in cleaned

    # Formatter scrubs secrets when sanitized args are emitted via logging
    synthetic_setup = "kb_setup_" + "abcdefghijklmnopqrstuvwxyz123456"
    sanitized_arg = sanitize_log_arg(f"{synthetic_setup}\r\nnext")
    assert "\r" not in sanitized_arg
    assert "\n" not in sanitized_arg
    rec = logging.LogRecord(
        name="kanban.test",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="Rejected token %s",
        args=(sanitized_arg,),
        exc_info=None,
    )
    formatted = KanbanLogFormatter().format(rec)
    assert "abcdefghijklmnopqrstuvwxyz" not in formatted
    assert "[REDACTED:SETUP_TOKEN]" in formatted

    kv_arg = sanitize_log_arg("prefix password=my_secret_pass\nnext")
    assert "\n" not in kv_arg
    kv_rec = logging.LogRecord(
        name="kanban.test",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="Rejected input %s",
        args=(kv_arg,),
        exc_info=None,
    )
    formatted_kv = KanbanLogFormatter().format(kv_rec)
    assert "my_secret_pass" not in formatted_kv
    assert "[REDACTED:SECRET]" in formatted_kv


@pytest.mark.asyncio
async def test_probe_provider_rejects_path_traversal_and_invalid_ports() -> None:
    """AIProviderConfigService.probe_provider blocks path traversal, bad chars, and bad ports."""
    from kanban.ai_config.service import AIProviderConfigService  # noqa: PLC0415

    fake_session = mock.MagicMock()
    kek = StaticKekProvider(keys={"kek-v1": b"k" * 32}, current="kek-v1")
    svc = AIProviderConfigService(fake_session, kek)

    bad_urls = [
        "https://api.openai.com/v1/../admin",
        "https://api.openai.com/v1/.",
        "https://api.openai.com/v1//v2",
        "https://api.openai.com/v1/%2f",
        "https://api.openai.com/v1/@evil",
        "https://api.openai.com/a/b/c/d/e/f/g/h/i",
        "https://api.openai.com/v1/bad\\seg",
        "https://api.openai.com/v1/bad seg",
        "http://127.0.0.1:0/v1",
        "http://127.0.0.1:70000/v1",
    ]
    for bad_url in bad_urls:
        with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
            res = await svc.probe_provider(
                provider_kind="openai",
                base_url=bad_url,
                api_key="sk-test",
            )
        assert res["ok"] is False, f"Expected failure for {bad_url}"
        assert res["error_code"] == "INVALID_BASE_URL", f"Unexpected code for {bad_url}: {res}"
        mock_get.assert_not_called()


@pytest.mark.asyncio
async def test_probe_provider_rebuilds_clean_ipv6_and_trailing_slash_url() -> None:
    """probe_provider reconstructs clean literal IPv6 URLs and normalizes trailing slashes."""
    from kanban.ai_config.service import AIProviderConfigService  # noqa: PLC0415

    fake_session = mock.MagicMock()
    kek = StaticKekProvider(keys={"kek-v1": b"k" * 32}, current="kek-v1")
    svc = AIProviderConfigService(fake_session, kek)

    mock_resp = mock.MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"models": [{"name": "llama3:8b"}]}

    async def ipv6_resolver(_host: str, _port: int) -> list[str]:
        return ["::1"]

    with (
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_get.return_value = mock_resp
        mock_post.return_value = mock.MagicMock(spec=httpx.Response, status_code=404)
        res = await svc.probe_provider(
            provider_kind="ollama",
            base_url="http://localhost:11434/",
            resolver=ipv6_resolver,
        )
    assert res["ok"] is True
    assert mock_get.call_args[0][0] == "http://[::1]:11434/api/tags"


def test_imports_resolve_bundle_path_confinement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify _resolve_bundle_path enforces realpath + scandir confinement."""
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(imports_dir))

    # Traversal names -> 422 PATH_TRAVERSAL_DETECTED
    for bad_name in ("../../etc", "foo/bar", "foo\\bar", "bad.name", "", "a" * 129):
        with pytest.raises(ProblemException) as exc:
            _resolve_bundle_path(bad_name)
        assert exc.value.code == "PATH_TRAVERSAL_DETECTED"
        assert exc.value.status == 422

    # Missing bundle -> 404 BUNDLE_NOT_FOUND
    with pytest.raises(ProblemException) as exc_nf:
        _resolve_bundle_path("does-not-exist")
    assert exc_nf.value.code == "BUNDLE_NOT_FOUND"
    assert exc_nf.value.status == 404

    # Symlinked bundle entry -> 422 PATH_TRAVERSAL_DETECTED
    outside = tmp_path / "outside"
    outside.mkdir()
    (imports_dir / "sym-bundle").symlink_to(outside)
    with pytest.raises(ProblemException) as exc_sym:
        _resolve_bundle_path("sym-bundle")
    assert exc_sym.value.code == "PATH_TRAVERSAL_DETECTED"

    # Special file (FIFO) -> 422 BUNDLE_INVALID
    fifo_path = imports_dir / "fifo-bundle"
    os.mkfifo(fifo_path)
    with pytest.raises(ProblemException) as exc_fifo:
        _resolve_bundle_path("fifo-bundle")
    assert exc_fifo.value.code == "BUNDLE_INVALID"
    assert exc_fifo.value.status == 422

    # Symlinked imports root -> 422 PATH_TRAVERSAL_DETECTED
    sym_root = tmp_path / "sym_imports_root"
    sym_root.symlink_to(imports_dir)
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(sym_root))
    with pytest.raises(ProblemException) as exc_root_sym:
        _resolve_bundle_path("anything")
    assert exc_root_sym.value.code == "PATH_TRAVERSAL_DETECTED"

    # Missing imports root -> 404 BUNDLE_NOT_FOUND
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(tmp_path / "missing_imports_root"))
    with pytest.raises(ProblemException) as exc_missing_root:
        _resolve_bundle_path("anything")
    assert exc_missing_root.value.code == "BUNDLE_NOT_FOUND"


def test_imports_bounded_read_and_tree_confinement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify bounded read, plane tree validation, and generic dir symlink rejection."""
    imports_dir = tmp_path / "imports"
    imports_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.json"
    outside_file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(imports_dir))

    json_file = imports_dir / "valid_json"
    json_file.write_text('{"ok": true}', encoding="utf-8")
    resolved_file = _resolve_bundle_path("valid_json")
    assert resolved_file == json_file.resolve()
    assert stat.S_ISREG(os.lstat(resolved_file).st_mode)
    assert _load_generic_data("valid_json", None) == {"ok": True}

    with pytest.raises(ProblemException) as exc_neg:
        _read_bounded_import_file(json_file, base_dir=imports_dir, max_bytes=-1)
    assert exc_neg.value.code == "BUNDLE_INVALID"

    with pytest.raises(ProblemException) as exc_big:
        _read_bounded_import_file(json_file, base_dir=imports_dir, max_bytes=2)
    assert exc_big.value.code == "PAYLOAD_TOO_LARGE"
    assert exc_big.value.status == 413

    with pytest.raises(ProblemException) as exc_esc:
        _read_bounded_import_file(outside_file, base_dir=imports_dir)
    assert exc_esc.value.code == "PATH_TRAVERSAL_DETECTED"

    with pytest.raises(ProblemException) as exc_tree_esc:
        _validate_plane_bundle_tree(outside, base_dir=imports_dir)
    assert exc_tree_esc.value.code == "PATH_TRAVERSAL_DETECTED"

    with pytest.raises(ProblemException) as exc_dir_esc:
        _load_generic_dir(outside, bundle_name="outside", base_dir=imports_dir)
    assert exc_dir_esc.value.code == "PATH_TRAVERSAL_DETECTED"

    sym_dir = imports_dir / "dir_with_sym"
    sym_dir.mkdir()
    (sym_dir / "issues.json").symlink_to(outside_file)
    with pytest.raises(ProblemException) as exc_dir_sym:
        _load_generic_data("dir_with_sym", None)
    assert exc_dir_sym.value.code == "PATH_TRAVERSAL_DETECTED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("userinfo_ep", "expect_github_emails_call"),
    [
        ("https://api.github.com.evil.com/userinfo", False),
        ("https://notapi.github.com/userinfo", False),
        ("https://evil.com/api.github.com", False),
        ("https://api.github.com/user", True),
    ],
)
async def test_oidc_flow_github_userinfo_host_validation(
    userinfo_ep: str,
    expect_github_emails_call: bool,  # noqa: FBT001
) -> None:
    """OidcFlow only calls GitHub /user/emails when userinfo_endpoint matches https://api.github.com."""
    km = KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )
    card_id = uuid.uuid4()
    kek = StaticKekProvider(keys={km.master_kek_kid: km.master_kek}, current=km.master_kek_kid)
    sealed = seal_card_secret(card_id, "OAUTH2", b"oauth-secret", kek)
    card = SimpleNamespace(
        id=card_id,
        slug="github-test",
        provider_kind="OAUTH2",
        encrypted_secret_blob=sealed.encrypted_secret_blob,
        wrapped_dek=sealed.wrapped_dek,
        dek_kid=sealed.dek_kid,
        public_config={
            "kind": "OAUTH2",
            "client_id": "cid",
            "authorization_endpoint": "https://github.com/login/oauth/authorize",
            "token_endpoint": "https://github.com/login/oauth/access_token",
            "userinfo_endpoint": userinfo_ep,
            "client_auth": "client_secret_basic",
            "subject_claim": "id",
            "email_claim": "email",
            "email_verified_claim": "email_verified",
            "allowed_private_cidrs": ["127.0.0.0/8"],
        },
    )

    sub_key = derive_subkey(km.master_kek, "oidc/code-verifier")
    aes_nonce = b"n" * 12
    sealed_verifier = aes_nonce + AESGCM(sub_key).encrypt(aes_nonce, b"verifier-123", card_id.bytes)
    state_raw = b"s" * 16
    binding_raw = b"b" * 32
    state_str = base64.urlsafe_b64encode(state_raw).rstrip(b"=").decode("ascii")
    binding_str = base64.urlsafe_b64encode(binding_raw).rstrip(b"=").decode("ascii")

    mock_result = mock.MagicMock()
    mock_result.mappings.return_value.first.return_value = {
        "id": uuid.uuid4(),
        "card_id": card_id,
        "nonce": b"x" * 16,
        "code_verifier_sealed": sealed_verifier,
        "return_to": "/",
        "link_intent_id": None,
        "remember_me": True,
        "status": "OK",
    }
    fake_session = mock.MagicMock()
    fake_session.info = {}
    fake_session.execute = mock.AsyncMock(return_value=mock_result)
    fake_session.commit = mock.AsyncMock()

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": "tok-123"})
        if str(request.url) == "https://api.github.com/user/emails":
            return httpx.Response(
                200, json=[{"email": "dev@example.com", "verified": True, "primary": True}]
            )
        return httpx.Response(200, json={"id": 99, "login": "octocat"})

    class _MockClient(httpx.AsyncClient):
        pass

    async with _MockClient(transport=httpx.MockTransport(handler)) as client:
        flow = OidcFlow(
            key_material=km,
            identity_resolver=_RecordingResolver(),
            http_client=client,
        )
        with (
            mock.patch(
                "kanban.auth.oidc.flow.get_for_login",
                new_callable=mock.AsyncMock,
                return_value=card,
            ),
            mock.patch(
                "kanban.auth.oidc.flow.resolve_and_validate_oidc_url",
                new_callable=mock.AsyncMock,
                side_effect=lambda url, **_kw: (url, None),
            ),
        ):
            await flow.callback(
                fake_session,
                "github-test",
                code="auth-code-1",
                state=state_str,
                browser_binding_cookie=binding_str,
            )

    emails_called = "https://api.github.com/user/emails" in seen_urls
    assert emails_called is expect_github_emails_call
    assert hashlib.sha256(state_raw).digest() is not None


@pytest.mark.asyncio
async def test_oidc_flow_error_logs_omit_slug_and_redirect_uri(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OidcFlow warning logs omit raw slug and redirect_uri while sanitizing origin/errors."""
    km = KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )
    card_id = uuid.uuid4()
    kek = StaticKekProvider(keys={km.master_kek_kid: km.master_kek}, current=km.master_kek_kid)
    sealed = seal_card_secret(card_id, "OIDC", b"oidc-secret", kek)
    card = SimpleNamespace(
        id=card_id,
        slug="secret-provider-slug",
        provider_kind="OIDC",
        encrypted_secret_blob=sealed.encrypted_secret_blob,
        wrapped_dek=sealed.wrapped_dek,
        dek_kid=sealed.dek_kid,
        public_config={
            "kind": "OIDC",
            "issuer": "https://idp.example.com",
            "client_id": "cid",
            "client_auth": "client_secret_basic",
        },
    )
    sub_key = derive_subkey(km.master_kek, "oidc/code-verifier")
    aes_nonce = b"n" * 12
    sealed_verifier = aes_nonce + AESGCM(sub_key).encrypt(aes_nonce, b"verifier-123", card_id.bytes)
    state_str = base64.urlsafe_b64encode(b"s" * 16).rstrip(b"=").decode("ascii")
    binding_str = base64.urlsafe_b64encode(b"b" * 32).rstrip(b"=").decode("ascii")

    mock_result = mock.MagicMock()
    mock_result.mappings.return_value.first.return_value = {
        "id": uuid.uuid4(),
        "card_id": card_id,
        "nonce": b"x" * 16,
        "code_verifier_sealed": sealed_verifier,
        "return_to": "/",
        "link_intent_id": None,
        "remember_me": True,
        "status": "OK",
    }
    fake_session = mock.MagicMock()
    fake_session.info = {}
    fake_session.execute = mock.AsyncMock(return_value=mock_result)
    fake_session.commit = mock.AsyncMock()

    fake_discovery = SimpleNamespace(
        token_endpoint="https://idp.example.com/token",  # noqa: S106
        jwks_uri="https://idp.example.com/jwks",
        issuer="https://idp.example.com",
        userinfo_endpoint=None,
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "bad_req\r\ninjected"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        flow = OidcFlow(
            key_material=km,
            identity_resolver=_RecordingResolver(),
            http_client=client,
            public_origin="https://app.example.com/ignored?secret=1",
        )
        with (
            _capture_logger(caplog, "kanban.auth.oidc.flow", logging.WARNING),
            mock.patch(
                "kanban.auth.oidc.flow.get_for_login",
                new_callable=mock.AsyncMock,
                return_value=card,
            ),
            mock.patch(
                "kanban.auth.oidc.flow.fetch_discovery",
                new_callable=mock.AsyncMock,
                return_value=fake_discovery,
            ),
            mock.patch(
                "kanban.auth.oidc.flow.resolve_and_validate_oidc_url",
                new_callable=mock.AsyncMock,
                side_effect=lambda url, **_kw: (url, None),
            ),
            pytest.raises(ProblemException) as exc_info,
        ):
            await flow.callback(
                fake_session,
                "secret-provider-slug",
                code="code-1",
                state=state_str,
                browser_binding_cookie=binding_str,
            )

    assert exc_info.value.code == "OIDC_TOKEN_INVALID"
    assert str(card_id) in caplog.text
    assert "secret-provider-slug" not in caplog.text
    assert "redirect_uri=" not in caplog.text
    assert "secret=1" not in caplog.text
    assert "\r" not in caplog.text
    assert "injected" in caplog.text
    assert urllib.parse.urlsplit(flow.public_origin).scheme == "https"


@pytest.mark.asyncio
async def test_custom_fields_and_runner_hub_sanitize_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Custom fields executor and RunnerWssHub sanitize logged keys and exception types."""

    class Issue:
        id = uuid.uuid4()
        key = "KAN-1\r\nFORGED"
        summary = "Test"
        description_markdown = ""
        state_id = uuid.uuid4()
        priority_id = uuid.uuid4()
        labels: tuple[str, ...] = ()

    # Simulate AsyncSession class name so executor runs DB resolution block and hits AttributeError
    AsyncSession = type("AsyncSession", (), {})  # noqa: N806
    fake_session = AsyncSession()
    fake_session.get = mock.AsyncMock(side_effect=AttributeError("sensitive_secret=leak"))
    fake_session.execute = mock.AsyncMock(side_effect=AttributeError("another_secret=leak"))

    with _capture_logger(caplog, "kanban.custom_fields.executor", logging.DEBUG):
        ctx = await build_issue_context(fake_session, Issue(), "KAN-1\r\nFORGED")
    assert ctx["key"] == "KAN-1\r\nFORGED"
    assert "sensitive_secret" not in caplog.text
    assert "another_secret" not in caplog.text
    assert "AttributeError" in caplog.text
    for rec in caplog.records:
        assert "\r" not in rec.getMessage()
        assert "\n" not in rec.getMessage()

    caplog.clear()
    hub = RunnerWssHub()
    r1 = uuid.uuid4()
    r2 = uuid.uuid4()
    job_id = str(uuid.uuid4())
    ws = mock.MagicMock()
    runner_info = ConnectedRunner(
        runner_id=r1,
        workspace_id=uuid.uuid4(),
        pool_slug="default",
        hostname="runner-1",
        websocket=ws,
        max_concurrency=1,
        capabilities={},
        last_heartbeat_at=0.0,
        status="online",
        active_jobs={job_id},
    )
    hub._runners[r1] = runner_info  # noqa: SLF001
    hub._job_to_runner[job_id] = r2  # noqa: SLF001
    with _capture_logger(caplog, "kanban.runners.hub", logging.WARNING):
        assert hub.unregister_runner(r1) is True
    assert str(r1) in caplog.text
    assert job_id in caplog.text
    assert str(r2) in caplog.text
