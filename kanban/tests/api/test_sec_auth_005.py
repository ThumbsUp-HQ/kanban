# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-689 (SEC-AUTH-005, CWE-269).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - OIDC/OAuth2 verified full email (email_verified=True) matching allowlists
   - Immutable (issuer, subject), 'sub:<subject>', and bare subject ID matching
   - LDAP normalized full DN (RFC 4514 escaped commas) and canonical group_dn_map matching
2. Exploit / Bypass Closure (SEC-AUTH-005 Negative Security Invariant):
   - Mutable display_name spoofing against admin_allowlist / user_allowlist rejected
   - Domain-stripped email local-part collisions (admin@attacker.tld) rejected
   - Unverified email (email_verified=False) rejected for allowlists
   - Crafted subject='admin@corp.com' blocked from bypassing email verification
   - Raw 'SERVER_ADMIN' in OIDC/OAuth2 assertion.groups never elevates privileges
   - Naive LDAP memberOf comma-split bypasses (intermediate CN= / escaped commas) rejected
3. Environment & Mode Compatibility Parity:
   - OIDC, OAuth2, LDAP, legacy dict cards, issuer trailing-slash normalization,
     and any_user vs group_restricted parity
4. Resource, Concurrency & Boundary Limits:
   - Concurrent mixed legitimate/attacker authentications isolated cleanly
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.requests import Request as StarletteRequest

from database.models.auth import AuthProviderCard
from kanban.api.problems import ProblemException
from kanban.auth.identity import ExternalIdentityAssertion, ResolvedLogin
from kanban.auth.identity_service import DatabaseIdentityResolver, _evaluate_card_access
from kanban.auth.ldap.client import SearchEntry
from kanban.auth.ldap.service import LdapAuthService
from kanban.security.envelope import KekProvider

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from typing import Self


def _make_request() -> StarletteRequest:
    return StarletteRequest(scope={"type": "http", "headers": [], "client": ("127.0.0.1", 12345)})


def _make_ldap_session() -> AsyncMock:
    session = AsyncMock()
    session.add = MagicMock()
    res = MagicMock()
    res.scalars.return_value.all.return_value = []
    session.execute.return_value = res
    return session


def _make_ldap_card(
    *,
    access_mode: str = "group_restricted",
    group_dn_map: dict[str, str] | None = None,
    admin_groups: list[str] | None = None,
    user_groups: list[str] | None = None,
) -> MagicMock:
    card = MagicMock(spec=AuthProviderCard)
    card.id = uuid.uuid4()
    card.slug = "corp-ldap"
    card.provider_kind = "LDAP"
    card.is_enabled = True
    card.workspace_id = uuid.uuid4()
    card.encrypted_secret_blob = b"sealed"
    card.wrapped_dek = b"dek"
    card.dek_kid = "kek-1"
    card.public_config = {
        "url": "ldaps://ldap.corp.example:636",
        "transport_mode": "ldaps",
        "service_bind_dn": "cn=svc-kanban,dc=corp,dc=example",
        "base_dn": "dc=corp,dc=example",
        "user_search_filter": "(&(objectClass=person)(uid={username}))",
        "group_dn_map": group_dn_map or {},
        "access_mode": access_mode,
        "admin_groups": admin_groups or [],
        "user_groups": user_groups or [],
    }
    return card


class _NestedTxStub:
    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        del args


class _DbSessionStub:
    """Lightweight AsyncSession stub without SQLAlchemy sync_session event hooks."""

    def __init__(
        self,
        *,
        card_row: dict[str, Any],
        identity_row: dict[str, Any] | None = None,
    ) -> None:
        self._card_row = card_row
        self._identity_row = identity_row
        self._ws_id = card_row["workspace_id"]
        self.info: dict[str, Any] = {}

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    def begin_nested(self) -> _NestedTxStub:
        return _NestedTxStub()

    async def execute(self, stmt: object, params: dict[str, Any] | None = None) -> MagicMock:
        del params
        sql = str(stmt)
        res = MagicMock()
        if "kb_auth.identity_lookup" in sql:
            res.mappings.return_value.first.return_value = self._identity_row
        elif "kb_auth.card_get_by_id" in sql:
            res.mappings.return_value.first.return_value = self._card_row
        elif "role_bindings" in sql and "SELECT 1" in sql:
            res.scalar.return_value = None
        elif "kb_auth.identity_provision_new_user" in sql:
            res.mappings.return_value.first.return_value = {
                "principal_id": uuid.uuid4(),
                "identity_id": uuid.uuid4(),
            }
        else:
            res.scalar.return_value = self._ws_id
        return res


def _make_db_resolver_session(
    *,
    card_row: dict[str, Any],
    identity_row: dict[str, Any] | None = None,
) -> _DbSessionStub:
    return _DbSessionStub(card_row=card_row, identity_row=identity_row)


class _SessionFactoryStub:
    """Minimal RLSSessionFactory stub yielding _DbSessionStub."""

    def __init__(self, sess: _DbSessionStub) -> None:
        self._sess = sess

    @asynccontextmanager
    async def session(self, ctx: object) -> AsyncIterator[_DbSessionStub]:
        del ctx
        yield self._sess


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression() -> None:
    """Verified full email, (issuer, subject), and canonical LDAP DN/group_dn_map succeed."""
    card_id = uuid.uuid4()
    oidc_card = {
        "provider_kind": "OIDC",
        "public_config": {
            "issuer": "https://accounts.google.com",
            "admin_allowlist": [
                "Lead@Corp.com",
                "https://accounts.google.com|sub-iss-admin",
                ("https://accounts.google.com", "sub-tuple-admin"),
            ],
            "user_allowlist": [
                "engineer@corp.com",
                "sub:alice@external.example",
                "immutable-dev-sub",
            ],
        },
    }

    # 1a. Verified full email grants SERVER_ADMIN
    assert _evaluate_card_access(
        oidc_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="sub-999",
            email="lead@corp.com",
            email_verified=True,
            display_name="Normal Name",
            groups=(),
        ),
    ) == (True, True)

    # 1b. (issuer, subject) pipe composite and tuple pair grant SERVER_ADMIN
    assert _evaluate_card_access(
        oidc_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="sub-iss-admin",
            email="other@corp.com",
            email_verified=True,
            display_name=None,
            groups=(),
        ),
    ) == (True, True)
    assert _evaluate_card_access(
        oidc_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="sub-tuple-admin",
            email=None,
            email_verified=False,
            display_name=None,
            groups=(),
        ),
    ) == (True, True)

    # 1c. Verified member email, explicit sub: entry, and bare subject ID grant WORKSPACE_MEMBER
    for sub, email in [
        ("sub-eng", "engineer@corp.com"),
        ("alice@external.example", "unrelated@corp.com"),
        ("immutable-dev-sub", None),
    ]:
        assert _evaluate_card_access(
            oidc_card,
            ExternalIdentityAssertion(
                card_id=card_id,
                subject=sub,
                email=email,
                email_verified=bool(email),
                display_name="Member",
                groups=(),
            ),
        ) == (True, False)

    # 1d. LDAP normalized full DN (with escaped comma) + group_dn_map canonical name succeed
    kek_provider = MagicMock(spec=KekProvider)
    ldap_svc = LdapAuthService(kek_provider=kek_provider)
    ldap_card = _make_ldap_card(
        group_dn_map={
            "CN=Platform Admins, OU=Groups, DC=corp, DC=example": "Platform Admins",
        },
        admin_groups=[
            "Platform Admins",
            r"CN=Ops\, Root,OU=Groups,DC=corp,DC=example",
        ],
    )
    mock_client = AsyncMock()
    secret_json = json.dumps({"bind_dn_password": "secret"}).encode("utf-8")
    mock_client.search.side_effect = [
        [
            SearchEntry(
                dn="uid=alice,ou=users,dc=corp,dc=example",
                attributes={
                    "entryuuid": [b"alice-ldap-uuid"],
                    "mail": [b"alice@corp.example"],
                    "cn": [b"Alice Admin"],
                    "memberof": [b"cn=platform admins,ou=groups,dc=corp,dc=example"],
                },
            )
        ],
        [],
    ]
    with (
        patch("kanban.auth.ldap.service.LdapTlsHardClient", return_value=mock_client),
        patch("kanban.auth.ldap.service.open_card_secret", return_value=bytearray(secret_json)),
    ):
        assertion, _ = await ldap_svc.authenticate(
            _make_ldap_session(), ldap_card, "alice", "pw123456"
        )
    assert "Platform Admins" in assertion.groups
    assert "SERVER_ADMIN" in assertion.groups

    # Direct normalized full DN with RFC 4514 escaped comma also matches admin_groups
    mock_client.search.side_effect = [
        [
            SearchEntry(
                dn="uid=ops,ou=users,dc=corp,dc=example",
                attributes={
                    "entryuuid": [b"ops-ldap-uuid"],
                    "mail": [b"ops@corp.example"],
                    "cn": [b"Ops Root"],
                    "memberof": [rb"cn=ops\, root, ou=groups, dc=corp, dc=example"],
                },
            )
        ],
        [],
    ]
    with (
        patch("kanban.auth.ldap.service.LdapTlsHardClient", return_value=mock_client),
        patch("kanban.auth.ldap.service.open_card_secret", return_value=bytearray(secret_json)),
    ):
        assertion_dn, _ = await ldap_svc.authenticate(
            _make_ldap_session(), ldap_card, "ops", "pw123456"
        )
    assert "SERVER_ADMIN" in assertion_dn.groups


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-AUTH-005, CWE-269)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2_exploit_bypass_closure_sec_auth_005() -> None:
    """Reject spoofed display_name, local-part, unverified email, raw OIDC admin, and CN split."""
    card_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    oidc_card = {
        "provider_kind": "OIDC",
        "public_config": {
            "issuer": "https://accounts.google.com",
            "admin_allowlist": ["alice@corp.com", "alice", "https://accounts.google.com|adm-sub"],
            "user_allowlist": ["bob@corp.com"],
        },
    }

    # 2a. Mutable display_name matching admin_allowlist entry rejected
    assert _evaluate_card_access(
        oidc_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="attacker-sub-1",
            email="attacker@evil.tld",
            email_verified=True,
            display_name="alice@corp.com",
            groups=(),
        ),
    ) == (False, False)

    # 2b. Domain-stripped email local-part collision (alice@evil.tld -> 'alice') rejected
    assert _evaluate_card_access(
        oidc_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="attacker-sub-2",
            email="alice@evil.tld",
            email_verified=True,
            display_name="alice",
            groups=(),
        ),
    ) == (False, False)

    # 2c. Unverified email matching admin_allowlist or user_allowlist rejected
    for target_email in ("alice@corp.com", "bob@corp.com"):
        assert _evaluate_card_access(
            oidc_card,
            ExternalIdentityAssertion(
                card_id=card_id,
                subject="attacker-sub-3",
                email=target_email,
                email_verified=False,
                display_name="Normal",
                groups=(),
            ),
        ) == (False, False)

    # 2d. Crafted subject equal to allowlisted email cannot bypass email_verified=False
    assert _evaluate_card_access(
        oidc_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="alice@corp.com",
            email="evil@attacker.tld",
            email_verified=True,
            display_name="Attacker",
            groups=(),
        ),
    ) == (False, False)

    # 2e. Mismatched issuer for composite (issuer, subject) rejected
    wrong_issuer_card = {
        "provider_kind": "OIDC",
        "public_config": {
            "issuer": "https://evil-idp.example",
            "admin_allowlist": ["https://accounts.google.com|adm-sub"],
        },
    }
    assert _evaluate_card_access(
        wrong_issuer_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="adm-sub",
            email="evil@attacker.tld",
            email_verified=True,
            display_name="Attacker",
            groups=(),
        ),
    ) == (False, False)

    # 2f. Raw 'SERVER_ADMIN' in OIDC assertion.groups with empty allowlists NEVER elevates
    open_oidc_card = {
        "provider_kind": "OIDC",
        "public_config": {"issuer": "https://accounts.google.com"},
    }
    assert _evaluate_card_access(
        open_oidc_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="attacker-sub-roles",
            email="user@attacker.tld",
            email_verified=True,
            display_name="Attacker",
            groups=("SERVER_ADMIN",),
        ),
    ) == (True, False)

    # 2g. DatabaseIdentityResolver.resolve rejects spoofed login on both unbound and bound paths
    card_db_row = {
        "id": card_id,
        "workspace_id": ws_id,
        "is_enabled": True,
        "auto_provision_users": True,
        "allowed_email_domains": [],
        "provider_kind": "OIDC",
        "public_config": {"admin_allowlist": ["alice@corp.com", "alice"]},
    }
    spoof_assertion = ExternalIdentityAssertion(
        card_id=card_id,
        subject="attacker-unbound",
        email="alice@evil.tld",
        email_verified=True,
        display_name="alice@corp.com",
        groups=("SERVER_ADMIN",),
    )
    bound_identity = {
        "id": uuid.uuid4(),
        "workspace_id": ws_id,
        "principal_id": uuid.uuid4(),
        "status": "ACTIVE",
    }
    req = _make_request()
    with patch("kanban.auth.identity_service._ensure_server_admin_role") as mock_grant:
        unbound_sess = _make_db_resolver_session(card_row=card_db_row, identity_row=None)
        resolver_unbound = DatabaseIdentityResolver(
            session_factory=_SessionFactoryStub(unbound_sess),  # type: ignore[arg-type]
            session_service=MagicMock(),
        )
        with pytest.raises(ProblemException) as exc_unbound:
            await resolver_unbound.resolve(spoof_assertion, req, None)
        assert exc_unbound.value.code == "IDENTITY_NOT_PROVISIONED"
        assert exc_unbound.value.status == 403

        bound_sess = _make_db_resolver_session(card_row=card_db_row, identity_row=bound_identity)
        resolver_bound = DatabaseIdentityResolver(
            session_factory=_SessionFactoryStub(bound_sess),  # type: ignore[arg-type]
            session_service=MagicMock(),
        )
        with pytest.raises(ProblemException) as exc_bound:
            await resolver_bound.resolve(spoof_assertion, req, None)
        assert exc_bound.value.code == "IDENTITY_NOT_PROVISIONED"
        assert exc_bound.value.status == 403
        mock_grant.assert_not_called()

    # 2h. LDAP naive comma-split bypasses fail closed (intermediate CN=, escaped comma, rogue OU)
    kek_provider = MagicMock(spec=KekProvider)
    ldap_svc = LdapAuthService(kek_provider=kek_provider)
    ldap_card = _make_ldap_card(
        access_mode="group_restricted",
        group_dn_map={"cn=developers,ou=groups,dc=corp,dc=example": "Developers"},
        admin_groups=["Domain Admins"],
        user_groups=["Developers"],
    )
    secret_json = json.dumps({"bind_dn_password": "secret"}).encode("utf-8")

    for poison_memberof in (
        b"CN=Interns,CN=Domain Admins,OU=Groups,DC=corp,DC=example",
        rb"CN=Dev\, CN=Domain Admins,OU=Groups,DC=corp,DC=example",
        b"CN=Domain Admins,OU=UntrustedRogueOU,DC=corp,DC=example",
    ):
        mock_client = AsyncMock()
        mock_client.search.side_effect = [
            [
                SearchEntry(
                    dn="uid=evil,ou=users,dc=corp,dc=example",
                    attributes={
                        "entryuuid": [b"evil-uuid"],
                        "mail": [b"evil@corp.example"],
                        "cn": [b"Evil User"],
                        "memberof": [poison_memberof],
                    },
                )
            ],
            [],
        ]
        with (
            patch("kanban.auth.ldap.service.LdapTlsHardClient", return_value=mock_client),
            patch("kanban.auth.ldap.service.open_card_secret", return_value=bytearray(secret_json)),
            pytest.raises(ProblemException) as exc_ldap,
        ):
            await ldap_svc.authenticate(_make_ldap_session(), ldap_card, "evil", "pw123456")
        assert exc_ldap.value.code == "IDENTITY_NOT_PROVISIONED"
        assert exc_ldap.value.status == 403

    # Developer user with poisoned intermediate CN= and mapped SERVER_ADMIN name does NOT escalate
    ldap_card_member = _make_ldap_card(
        access_mode="group_restricted",
        group_dn_map={
            "cn=developers,ou=groups,dc=corp,dc=example": "Developers",
            "cn=tricky,ou=groups,dc=corp,dc=example": "SERVER_ADMIN",
        },
        admin_groups=["Domain Admins"],
        user_groups=["Developers"],
    )
    mock_client_open = AsyncMock()
    mock_client_open.search.side_effect = [
        [
            SearchEntry(
                dn="uid=bob,ou=users,dc=corp,dc=example",
                attributes={
                    "entryuuid": [b"bob-uuid"],
                    "mail": [b"bob@corp.example"],
                    "cn": [b"Bob"],
                    "memberof": [
                        b"CN=Developers,OU=Groups,DC=corp,DC=example",
                        b"CN=Interns,CN=Domain Admins,OU=Groups,DC=corp,DC=example",
                        b"CN=Tricky,OU=Groups,DC=corp,DC=example",
                    ],
                },
            )
        ],
        [],
    ]
    with (
        patch("kanban.auth.ldap.service.LdapTlsHardClient", return_value=mock_client_open),
        patch("kanban.auth.ldap.service.open_card_secret", return_value=bytearray(secret_json)),
    ):
        assertion_open, _ = await ldap_svc.authenticate(
            _make_ldap_session(), ldap_card_member, "bob", "pw123456"
        )
    assert "Developers" in assertion_open.groups
    assert "SERVER_ADMIN" not in assertion_open.groups


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_case_3_environment_and_mode_compatibility_parity() -> None:
    """Parity across OAuth2/OIDC/LDAP/dict modes, issuer normalization, and malformed entries."""
    card_id = uuid.uuid4()

    # OAuth2 preserves issuer trailing-slash & '#' composite parity while blocking raw SERVER_ADMIN
    oauth2_card = {
        "provider_kind": "OAUTH2",
        "public_config": {
            "issuer": "https://idp.local.dev/",
            "admin_allowlist": ["https://idp.local.dev#gh-999", "", 123, ("only-one",)],
            "user_allowlist": ["dev@local.dev"],
        },
    }
    assert _evaluate_card_access(
        oauth2_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="gh-999",
            email="nobody@local.dev",
            email_verified=True,
            display_name="OAuth2 User",
            groups=(),
        ),
    ) == (True, True)
    assert _evaluate_card_access(
        oauth2_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="other-sub",
            email="dev@local.dev",
            email_verified=True,
            display_name=None,
            groups=("SERVER_ADMIN",),
        ),
    ) == (True, False)

    # Empty subject returns False cleanly against allowlist
    empty_sub_card = {
        "provider_kind": "OIDC",
        "public_config": {"admin_allowlist": ["adm@corp.com"]},
    }
    fake_assertion = MagicMock(spec=ExternalIdentityAssertion)
    fake_assertion.email = None
    fake_assertion.email_verified = False
    fake_assertion.subject = ""
    fake_assertion.groups = ()
    assert _evaluate_card_access(empty_sub_card, fake_assertion) == (False, False)

    # LDAP card with admin_groups + SERVER_ADMIN assertion (no group_dn_map) under group_restricted
    ldap_dn_card = {
        "provider_kind": "LDAP",
        "public_config": {
            "access_mode": "group_restricted",
            "admin_groups": ["cn=directory_admins,ou=groups,dc=example,dc=com"],
        },
    }
    assert _evaluate_card_access(
        ldap_dn_card,
        ExternalIdentityAssertion(
            card_id=card_id,
            subject="uid-1",
            email="adm@example.com",
            email_verified=True,
            display_name="Adm",
            groups=("SERVER_ADMIN",),
        ),
    ) == (True, True)


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_resource_concurrency_and_boundary_limits() -> None:
    """Concurrent legitimate vs spoofed login resolutions remain strictly isolated."""
    ws_id = uuid.uuid4()
    card_id = uuid.uuid4()
    card_row = {
        "id": card_id,
        "workspace_id": ws_id,
        "is_enabled": True,
        "auto_provision_users": True,
        "allowed_email_domains": [],
        "provider_kind": "OIDC",
        "public_config": {
            "issuer": "https://idp.corp.example",
            "admin_allowlist": ["admin@corp.example", "https://idp.corp.example|max-sub"],
            "user_allowlist": ["user@corp.example"],
        },
    }
    granted_principals: list[uuid.UUID] = []

    async def _fake_grant(_db: object, _ws: uuid.UUID, principal_id: uuid.UUID) -> None:
        granted_principals.append(principal_id)

    req = _make_request()

    async def _run_legit(idx: int) -> ResolvedLogin:
        sess = _make_db_resolver_session(card_row=card_row, identity_row=None)
        resolver = DatabaseIdentityResolver(
            session_factory=_SessionFactoryStub(sess),  # type: ignore[arg-type]
            session_service=MagicMock(),
        )
        assertion = ExternalIdentityAssertion(
            card_id=card_id,
            subject="max-sub" if idx % 2 == 0 else f"user-sub-{idx}",
            email="admin@corp.example" if idx % 2 == 0 else "user@corp.example",
            email_verified=True,
            display_name="Legit",
            groups=(),
        )
        return await resolver.resolve(assertion, req, None)

    async def _run_attack(idx: int) -> int:
        sess = _make_db_resolver_session(card_row=card_row, identity_row=None)
        resolver = DatabaseIdentityResolver(
            session_factory=_SessionFactoryStub(sess),  # type: ignore[arg-type]
            session_service=MagicMock(),
        )
        assertion = ExternalIdentityAssertion(
            card_id=card_id,
            subject="admin@corp.example" if idx % 2 == 0 else f"atk-{idx}",
            email="admin@evil.example" if idx % 2 == 0 else "admin@corp.example",
            email_verified=idx % 2 == 0,
            display_name="admin@corp.example",
            groups=("SERVER_ADMIN",),
        )
        try:
            await resolver.resolve(assertion, req, None)
        except ProblemException as exc:
            return exc.status
        return 200

    with patch("kanban.auth.identity_service._ensure_server_admin_role", side_effect=_fake_grant):
        legit_results, attack_statuses = await asyncio.gather(
            asyncio.gather(*[_run_legit(i) for i in range(6)]),
            asyncio.gather(*[_run_attack(i) for i in range(6)]),
        )

    assert all(r.mfa_pending is (i % 2 == 0) for i, r in enumerate(legit_results))
    assert len(granted_principals) == 3
    assert attack_statuses == [403, 403, 403, 403, 403, 403]

    # LDAP config with empty-string groups never matches
    kek_provider = MagicMock(spec=KekProvider)
    ldap_svc = LdapAuthService(kek_provider=kek_provider)
    boundary_card = _make_ldap_card(
        access_mode="group_restricted",
        admin_groups=["", "   "],
        user_groups=["", "   "],
    )
    mock_client = AsyncMock()
    mock_client.search.return_value = [
        SearchEntry(
            dn="uid=u,ou=users,dc=corp,dc=example",
            attributes={
                "entryuuid": [b"u-1"],
                "mail": [b"u@corp.example"],
                "cn": [b"U"],
                "memberof": [b"cn=anything,dc=corp,dc=example"],
            },
        )
    ]
    secret_json = json.dumps({"bind_dn_password": "secret"}).encode("utf-8")
    with (
        patch("kanban.auth.ldap.service.LdapTlsHardClient", return_value=mock_client),
        patch("kanban.auth.ldap.service.open_card_secret", return_value=bytearray(secret_json)),
        pytest.raises(ProblemException) as exc_empty_grp,
    ):
        await ldap_svc.authenticate(_make_ldap_session(), boundary_card, "u", "pw123456")
    assert exc_empty_grp.value.status == 403
