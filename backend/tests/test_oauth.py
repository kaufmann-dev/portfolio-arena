"""OAuth 2.1 authorization for MCP clients: discovery, registration, consent, tokens, revocation."""

import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest

from .conftest import ADMIN_SUBJECT, PUBLIC_URL

RESOURCE = f"{PUBLIC_URL}/mcp"
REDIRECT_URI = "http://127.0.0.1:33418/callback"
MCP_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


def _register(client, **overrides) -> dict:
    body = {
        "client_name": "Test CLI",
        "redirect_uris": [REDIRECT_URI],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        **overrides,
    }
    response = client.post("/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _authorize(client, client_id: str, challenge: str, scope: str | None, **extra) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "client-state",
        "resource": RESOURCE,
        **extra,
    }
    if scope:
        params["scope"] = scope
    response = client.get("/authorize", params=params, follow_redirects=False)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith(f"{PUBLIC_URL}/oauth/consent?request="), location
    return parse_qs(urlsplit(location).query)["request"][0]


def _decide(client, headers, request: str, accept: bool) -> dict:
    response = client.post(
        "/api/oauth/authorization", json={"request": request, "accept": accept}, headers=headers
    )
    assert response.status_code == 200, response.text
    return parse_qs(urlsplit(response.json()["redirect_url"]).query)


def _token(client, data: dict):
    return client.post("/token", data=data)


def _connect(client, admin_headers, scope="arena:read offline_access") -> tuple[dict, dict]:
    registered = _register(client)
    verifier, challenge = _pkce()
    request = _authorize(client, registered["client_id"], challenge, scope)
    code = _decide(client, admin_headers, request, accept=True)["code"][0]
    response = _token(
        client,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": registered["client_id"],
            "code_verifier": verifier,
            "resource": RESOURCE,
        },
    )
    assert response.status_code == 200, response.text
    return registered, response.json()


def _list_tools(client, access_token: str):
    return client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**MCP_HEADERS, "Authorization": f"Bearer {access_token}"},
    )


def test_discovery_metadata_agrees_with_the_canonical_resource(client):
    resource = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == RESOURCE
    assert resource["authorization_servers"] == [f"{PUBLIC_URL}/"]
    assert set(resource["scopes_supported"]) == {
        "arena:read",
        "decisions:write",
        "arena:configure",
        "evaluator:manage",
    }

    server = client.get("/.well-known/oauth-authorization-server").json()
    assert server["authorization_endpoint"] == f"{PUBLIC_URL}/authorize"
    assert server["token_endpoint"] == f"{PUBLIC_URL}/token"
    assert server["registration_endpoint"] == f"{PUBLIC_URL}/register"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert "offline_access" in server["scopes_supported"]


def test_cli_registration_with_loopback_redirect_is_accepted(client):
    registered = _register(client)
    assert registered["client_id"]
    assert registered["redirect_uris"] == [REDIRECT_URI]
    assert "client_secret" not in registered or registered["client_secret"] is None


def test_full_authorization_code_flow_issues_audience_bound_tokens(client, admin_headers):
    _, tokens = _connect(client, admin_headers)
    assert tokens["token_type"].lower() == "bearer"
    assert tokens["expires_in"] == 15 * 60
    assert tokens["refresh_token"]
    assert set(tokens["scope"].split()) == {"arena:read", "offline_access"}

    listed = _list_tools(client, tokens["access_token"])
    assert listed.status_code == 200, listed.text
    assert "list_versions" in {tool["name"] for tool in listed.json()["result"]["tools"]}

    from app.db import session_factory
    from app.models import OAuthAccessToken

    with session_factory()() as session:
        stored = session.query(OAuthAccessToken).one()
    assert stored.token_hash != tokens["access_token"]
    assert stored.resource == RESOURCE
    assert stored.subject == ADMIN_SUBJECT


def test_consent_requires_a_browser_session_and_shows_the_client(client, admin_headers):
    registered = _register(client)
    _, challenge = _pkce()
    request = _authorize(client, registered["client_id"], challenge, "arena:read evaluator:manage")

    assert client.get("/api/oauth/authorization", params={"request": request}).status_code == 401
    assert (
        client.post("/api/oauth/authorization", json={"request": request, "accept": True}).status_code == 401
    )

    details = client.get("/api/oauth/authorization", params={"request": request}, headers=admin_headers)
    assert details.status_code == 200
    body = details.json()
    assert body["client"]["name"] == "Test CLI"
    assert body["redirect_host"] == "127.0.0.1:33418"
    assert [item["scope"] for item in body["scopes"]] == ["arena:read", "evaluator:manage"]


def test_consent_rejects_cross_origin_decisions(client, admin_headers):
    registered = _register(client)
    _, challenge = _pkce()
    request = _authorize(client, registered["client_id"], challenge, "arena:read")
    response = client.post(
        "/api/oauth/authorization",
        json={"request": request, "accept": True},
        headers={"Cookie": admin_headers["Cookie"], "Origin": "https://attacker.test"},
    )
    assert response.status_code == 403


def test_deny_returns_access_denied_without_a_code(client, admin_headers):
    registered = _register(client)
    _, challenge = _pkce()
    request = _authorize(client, registered["client_id"], challenge, "arena:read")
    result = _decide(client, admin_headers, request, accept=False)
    assert result["error"] == ["access_denied"]
    assert result["state"] == ["client-state"]
    assert "code" not in result
    assert client.get("/api/oauth/apps", headers=admin_headers).json()["apps"] == []


def test_tampered_or_mismatched_requests_are_rejected(client, admin_headers):
    registered = _register(client)
    _, challenge = _pkce()
    request = _authorize(client, registered["client_id"], challenge, "arena:read")
    tampered = request[:-2] + ("AA" if not request.endswith("AA") else "BB")
    response = client.get("/api/oauth/authorization", params={"request": tampered}, headers=admin_headers)
    assert response.status_code == 400

    other = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": registered["client_id"],
            "redirect_uri": REDIRECT_URI,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://other.test/mcp",
        },
        follow_redirects=False,
    )
    assert "error=invalid_request" in other.headers["location"]

    unregistered = client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": registered["client_id"],
            "redirect_uri": "http://127.0.0.1:1/elsewhere",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )
    assert unregistered.status_code == 400


def test_code_requires_matching_pkce_verifier_and_is_single_use(client, admin_headers):
    registered = _register(client)
    verifier, challenge = _pkce()
    request = _authorize(client, registered["client_id"], challenge, "arena:read")
    code = _decide(client, admin_headers, request, accept=True)["code"][0]
    exchange = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": registered["client_id"],
    }
    assert _token(client, {**exchange, "code_verifier": "wrong" * 10}).status_code == 400
    assert _token(client, {**exchange, "code_verifier": verifier}).status_code == 200
    assert _token(client, {**exchange, "code_verifier": verifier}).status_code == 400


def test_refresh_tokens_rotate(client, admin_headers):
    registered, tokens = _connect(client, admin_headers)
    refresh = {"grant_type": "refresh_token", "client_id": registered["client_id"]}
    rotated = _token(client, {**refresh, "refresh_token": tokens["refresh_token"]})
    assert rotated.status_code == 200, rotated.text
    new_tokens = rotated.json()
    assert new_tokens["refresh_token"] != tokens["refresh_token"]
    assert _list_tools(client, new_tokens["access_token"]).status_code == 200
    assert _token(client, {**refresh, "refresh_token": tokens["refresh_token"]}).status_code == 400


def test_connected_apps_list_and_revoke_ends_access_immediately(client, admin_headers):
    registered, tokens = _connect(client, admin_headers, scope="arena:read decisions:write offline_access")

    listing = client.get("/api/oauth/apps", headers=admin_headers).json()
    assert listing["mcp_url"] == RESOURCE
    [app] = listing["apps"]
    assert app["client_id"] == registered["client_id"]
    assert app["name"] == "Test CLI"
    assert [item["scope"] for item in app["scopes"]] == ["arena:read", "decisions:write"]
    assert app["authorized_at"]

    assert (
        client.delete(f"/api/oauth/apps/{registered['client_id']}", headers=admin_headers).status_code == 200
    )
    assert client.get("/api/oauth/apps", headers=admin_headers).json()["apps"] == []
    assert _list_tools(client, tokens["access_token"]).status_code == 401
    refresh = {
        "grant_type": "refresh_token",
        "client_id": registered["client_id"],
        "refresh_token": tokens["refresh_token"],
    }
    assert _token(client, refresh).status_code == 400
    assert (
        client.delete(f"/api/oauth/apps/{registered['client_id']}", headers=admin_headers).status_code == 404
    )


def test_revoking_is_scoped_to_the_current_user(client, admin_headers):
    from app.db import session_factory
    from app.security import create_auth_session

    registered, tokens = _connect(client, admin_headers)
    with session_factory()() as session:
        other_cookie = create_auth_session(session, subject="other-subject", display_name="o", id_token="t")
    other_headers = {"Cookie": f"portfolio_arena_session={other_cookie}", "Origin": PUBLIC_URL}

    assert client.get("/api/oauth/apps", headers=other_headers).json()["apps"] == []
    assert (
        client.delete(f"/api/oauth/apps/{registered['client_id']}", headers=other_headers).status_code == 404
    )
    assert _list_tools(client, tokens["access_token"]).status_code == 200


@pytest.mark.parametrize("token_kind", ["access_token", "refresh_token"])
def test_revocation_endpoint_ends_the_grant(client, admin_headers, token_kind):
    registered, tokens = _connect(client, admin_headers)
    # The SDK's revocation model declares client_secret without a default, so public clients send it empty.
    revocation = {"token": tokens[token_kind], "client_id": registered["client_id"], "client_secret": ""}
    response = client.post("/revoke", data=revocation)
    assert response.status_code == 200
    refresh = {
        "grant_type": "refresh_token",
        "client_id": registered["client_id"],
        "refresh_token": tokens["refresh_token"],
    }
    assert _token(client, refresh).status_code == 400
