"""OAuth 2.1 authorization server for MCP clients, built on the MCP SDK's provider protocol.

The SDK serves discovery, ``/authorize`` (client, redirect URI, scope, and PKCE validation),
``/token`` (code and PKCE verification, refresh), ``/register`` (Dynamic Client Registration),
and ``/revoke``. This module stores clients and grants: the human signs in through the app's
OIDC browser session and approves the client on the consent page, which turns the signed,
time-limited authorization request into a single-use code.

Access tokens are opaque, bound to the ``/mcp`` resource, valid for 15 minutes, and stored only
as SHA-256 hashes, so revoking an app takes effect on the next request. Refresh tokens rotate.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import anyio
from itsdangerous import BadSignature, URLSafeTimedSerializer
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import session_factory
from ..models import (
    OAuthAccessToken,
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthConsent,
    OAuthRefreshToken,
)
from .scopes import MCP_SCOPES, OFFLINE_ACCESS

ACCESS_TOKEN_SECONDS = 15 * 60
REFRESH_TOKEN_SECONDS = 30 * 24 * 60 * 60
AUTHORIZATION_CODE_SECONDS = 5 * 60
AUTHORIZATION_REQUEST_SECONDS = 10 * 60
CONSENT_PATH = "/oauth/consent"
SUPPORTED_SCOPES = [*MCP_SCOPES, OFFLINE_ACCESS]


def issuer_url() -> str:
    return get_settings().public_url


def mcp_resource_url() -> str:
    """The MCP endpoint's canonical resource identifier (RFC 8707 / RFC 9728)."""
    return f"{get_settings().public_url}/mcp"


def resource_metadata_url() -> str:
    return f"{get_settings().public_url}/.well-known/oauth-protected-resource/mcp"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        get_settings().oidc_state_secret.get_secret_value(), salt="mcp-oauth-authorization-request"
    )


class AuthorizationRequestError(Exception):
    """The pending authorization request is invalid, expired, or no longer matches its client."""


@dataclass(frozen=True)
class AuthorizationRequest:
    client: OAuthClientInformationFull
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    scopes: list[str]
    code_challenge: str
    state: str | None


def _load_client(session: Session, client_id: str) -> OAuthClientInformationFull | None:
    row = session.get(OAuthClient, client_id)
    return OAuthClientInformationFull.model_validate(row.client_info) if row else None


def load_authorization_request(session: Session, signed: str) -> AuthorizationRequest:
    """Verify the signed request the SDK's ``/authorize`` handler produced and re-check it against
    the stored client, so a browser cannot substitute a client or redirect URI."""
    try:
        data = _serializer().loads(signed, max_age=AUTHORIZATION_REQUEST_SECONDS)
    except BadSignature:
        raise AuthorizationRequestError(
            "This authorization request is invalid or has expired. Start again from the app."
        ) from None
    client = _load_client(session, data["client_id"])
    if client is None:
        raise AuthorizationRequestError("This app is no longer registered. Start again from the app.")
    try:
        client.validate_redirect_uri(AnyUrl(data["redirect_uri"]))
        client.validate_scope(" ".join(data["scopes"]))
    except Exception:
        raise AuthorizationRequestError("This authorization request no longer matches the app.") from None
    return AuthorizationRequest(
        client=client,
        redirect_uri=data["redirect_uri"],
        redirect_uri_provided_explicitly=data["redirect_uri_provided_explicitly"],
        scopes=data["scopes"],
        code_challenge=data["code_challenge"],
        state=data["state"],
    )


def deny_authorization(request: AuthorizationRequest) -> str:
    return construct_redirect_uri(request.redirect_uri, error="access_denied", state=request.state)


def approve_authorization(session: Session, subject: str, request: AuthorizationRequest) -> str:
    """Record the user's consent and issue a single-use authorization code for the client."""
    now = _now()
    client_id = request.client.client_id
    assert client_id is not None
    consent = session.get(OAuthConsent, (subject, client_id))
    if consent is None:
        session.add(
            OAuthConsent(
                subject=subject, client_id=client_id, scopes=request.scopes, created_at=now, updated_at=now
            )
        )
    else:
        consent.scopes = sorted(set(consent.scopes) | set(request.scopes))
        consent.updated_at = now
    code = secrets.token_urlsafe(32)
    session.execute(delete(OAuthAuthorizationCode).where(OAuthAuthorizationCode.expires_at <= now))
    session.add(
        OAuthAuthorizationCode(
            code_hash=_hash(code),
            client_id=client_id,
            subject=subject,
            scopes=request.scopes,
            code_challenge=request.code_challenge,
            redirect_uri=request.redirect_uri,
            redirect_uri_provided_explicitly=request.redirect_uri_provided_explicitly,
            resource=mcp_resource_url(),
            expires_at=now + timedelta(seconds=AUTHORIZATION_CODE_SECONDS),
        )
    )
    session.commit()
    return construct_redirect_uri(request.redirect_uri, code=code, state=request.state)


@dataclass(frozen=True)
class ConnectedApp:
    client_id: str
    name: str
    uri: str | None
    scopes: list[str]
    authorized_at: datetime


def list_connected_apps(session: Session, subject: str) -> list[ConnectedApp]:
    rows = session.execute(
        select(OAuthConsent, OAuthClient)
        .join(OAuthClient, OAuthClient.client_id == OAuthConsent.client_id)
        .where(OAuthConsent.subject == subject)
    ).all()
    apps = [
        ConnectedApp(
            client_id=consent.client_id,
            name=client.client_info.get("client_name") or consent.client_id,
            uri=client.client_info.get("client_uri"),
            scopes=consent.scopes,
            authorized_at=consent.updated_at,
        )
        for consent, client in rows
    ]
    return sorted(apps, key=lambda app: (app.name.lower(), app.client_id))


def revoke_connected_app(session: Session, subject: str, client_id: str) -> bool:
    """Remove the user's consent and every code and token issued to that client for the user.
    The shared client registration and other users' grants stay intact."""
    removed = session.execute(
        delete(OAuthConsent).where(OAuthConsent.subject == subject, OAuthConsent.client_id == client_id)
    ).rowcount
    for model in (OAuthAccessToken, OAuthRefreshToken, OAuthAuthorizationCode):
        session.execute(delete(model).where(model.subject == subject, model.client_id == client_id))
    session.commit()
    return bool(removed)


class StoredAuthorizationCode(AuthorizationCode):
    code_hash: str


class StoredRefreshToken(RefreshToken):
    token_hash: str


def issue_tokens(session: Session, client_id: str, subject: str, scopes: list[str]) -> OAuthToken:
    now = _now()
    session.execute(delete(OAuthAccessToken).where(OAuthAccessToken.expires_at <= now))
    session.execute(delete(OAuthRefreshToken).where(OAuthRefreshToken.expires_at <= now))
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    resource = mcp_resource_url()
    session.add(
        OAuthRefreshToken(
            token_hash=_hash(refresh),
            client_id=client_id,
            subject=subject,
            scopes=scopes,
            resource=resource,
            expires_at=now + timedelta(seconds=REFRESH_TOKEN_SECONDS),
        )
    )
    session.flush()
    session.add(
        OAuthAccessToken(
            token_hash=_hash(access),
            client_id=client_id,
            subject=subject,
            scopes=scopes,
            resource=resource,
            refresh_token_hash=_hash(refresh),
            expires_at=now + timedelta(seconds=ACCESS_TOKEN_SECONDS),
        )
    )
    session.commit()
    return OAuthToken(
        access_token=access,
        token_type="Bearer",
        expires_in=ACCESS_TOKEN_SECONDS,
        refresh_token=refresh,
        scope=" ".join(scopes),
    )


def _run(fn, *args):
    def call():
        with session_factory()() as session:
            return fn(session, *args)

    return anyio.to_thread.run_sync(call)


class ArenaOAuthProvider:
    """``OAuthAuthorizationServerProvider`` backed by PostgreSQL. Database work runs in worker
    threads because psycopg2 is blocking."""

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await _run(_load_client, client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        def store(session: Session) -> None:
            session.add(
                OAuthClient(client_id=client_info.client_id, client_info=client_info.model_dump(mode="json"))
            )
            session.commit()

        await _run(store)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        resource = mcp_resource_url()
        if params.resource is not None and params.resource.rstrip("/") != resource:
            raise AuthorizeError("invalid_request", "Unknown resource; request the /mcp resource.")
        scopes = params.scopes or (client.scope.split() if client.scope else SUPPORTED_SCOPES)
        signed = _serializer().dumps(
            {
                "client_id": client.client_id,
                "redirect_uri": str(params.redirect_uri),
                "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
                "scopes": scopes,
                "code_challenge": params.code_challenge,
                "state": params.state,
            }
        )
        return construct_redirect_uri(f"{get_settings().public_url}{CONSENT_PATH}", request=signed)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> StoredAuthorizationCode | None:
        def load(session: Session) -> StoredAuthorizationCode | None:
            row = session.get(OAuthAuthorizationCode, _hash(authorization_code))
            if row is None or row.client_id != client.client_id:
                return None
            return StoredAuthorizationCode(
                code=authorization_code,
                code_hash=row.code_hash,
                scopes=row.scopes,
                expires_at=row.expires_at.timestamp(),
                client_id=row.client_id,
                code_challenge=row.code_challenge,
                redirect_uri=AnyUrl(row.redirect_uri),
                redirect_uri_provided_explicitly=row.redirect_uri_provided_explicitly,
                resource=row.resource,
                subject=row.subject,
            )

        return await _run(load)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: StoredAuthorizationCode
    ) -> OAuthToken:
        def exchange(session: Session) -> OAuthToken:
            # Deleting first makes the code single-use even under concurrent exchanges.
            consumed = session.execute(
                delete(OAuthAuthorizationCode).where(
                    OAuthAuthorizationCode.code_hash == authorization_code.code_hash
                )
            ).rowcount
            if not consumed or authorization_code.subject is None:
                session.rollback()
                raise TokenError("invalid_grant", "authorization code has already been used")
            return issue_tokens(
                session, authorization_code.client_id, authorization_code.subject, authorization_code.scopes
            )

        return await _run(exchange)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> StoredRefreshToken | None:
        def load(session: Session) -> StoredRefreshToken | None:
            row = session.get(OAuthRefreshToken, _hash(refresh_token))
            if row is None or row.client_id != client.client_id or row.expires_at <= _now():
                return None
            return StoredRefreshToken(
                token=refresh_token,
                token_hash=row.token_hash,
                client_id=row.client_id,
                scopes=row.scopes,
                expires_at=int(row.expires_at.timestamp()),
                resource=row.resource,
                subject=row.subject,
            )

        return await _run(load)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: StoredRefreshToken, scopes: list[str]
    ) -> OAuthToken:
        def rotate(session: Session) -> OAuthToken:
            # Rotation: the presented refresh token (and access tokens issued with it) is consumed.
            consumed = session.execute(
                delete(OAuthRefreshToken).where(OAuthRefreshToken.token_hash == refresh_token.token_hash)
            ).rowcount
            if not consumed or refresh_token.subject is None:
                session.rollback()
                raise TokenError("invalid_grant", "refresh token is invalid or has already been used")
            return issue_tokens(
                session, refresh_token.client_id, refresh_token.subject, scopes or refresh_token.scopes
            )

        return await _run(rotate)

    async def load_access_token(self, token: str) -> AccessToken | None:
        def load(session: Session) -> AccessToken | None:
            row = session.get(OAuthAccessToken, _hash(token))
            if row is None or row.expires_at <= _now():
                return None
            return AccessToken(
                token=token,
                client_id=row.client_id,
                scopes=row.scopes,
                expires_at=int(row.expires_at.timestamp()),
                resource=row.resource,
                subject=row.subject,
            )

        return await _run(load)

    async def revoke_token(self, token: AccessToken | StoredRefreshToken) -> None:
        def revoke(session: Session) -> None:
            if isinstance(token, StoredRefreshToken):
                session.execute(
                    delete(OAuthRefreshToken).where(OAuthRefreshToken.token_hash == token.token_hash)
                )
            else:
                row = session.get(OAuthAccessToken, _hash(token.token))
                if row is not None and row.refresh_token_hash:
                    session.execute(
                        delete(OAuthRefreshToken).where(
                            OAuthRefreshToken.token_hash == row.refresh_token_hash
                        )
                    )
                session.execute(
                    delete(OAuthAccessToken).where(OAuthAccessToken.token_hash == _hash(token.token))
                )
            session.commit()

        await _run(revoke)


def redirect_host(uri: str) -> str:
    return urlsplit(uri).netloc
