"""Browser-session endpoints for MCP client consent and connected-app management.

The consent page loads the pending authorization request and submits the user's decision here;
the SDK's ``/authorize`` and ``/token`` endpoints handle everything protocol-level. Neither
endpoint is exposed as an MCP tool, so an MCP token can never grant or revoke access.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_session
from ..mcp_server.oauth import (
    AuthorizationRequestError,
    approve_authorization,
    deny_authorization,
    list_connected_apps,
    load_authorization_request,
    mcp_resource_url,
    redirect_host,
    revoke_connected_app,
)
from ..mcp_server.scopes import MCP_SCOPES, OFFLINE_ACCESS
from ..schemas import CurrentUser, OAuthDecision
from ..security import require_admin

router = APIRouter(prefix="/api/oauth")

SCOPE_DESCRIPTIONS = {
    **MCP_SCOPES,
    OFFLINE_ACCESS: "Stay connected without asking you to sign in again",
}


def _scope_out(scopes: list[str]) -> list[dict]:
    return [{"scope": scope, "description": SCOPE_DESCRIPTIONS.get(scope, scope)} for scope in scopes]


def _load_request(session: Session, signed: str):
    try:
        return load_authorization_request(session, signed)
    except AuthorizationRequestError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/authorization")
def get_authorization(
    request: str,
    session: Session = Depends(get_session),
    _: CurrentUser = Depends(require_admin),
):
    pending = _load_request(session, request)
    return {
        "client": {
            "client_id": pending.client.client_id,
            "name": pending.client.client_name or pending.client.client_id,
            "uri": str(pending.client.client_uri) if pending.client.client_uri else None,
        },
        "redirect_host": redirect_host(pending.redirect_uri),
        "scopes": _scope_out(pending.scopes),
    }


@router.post("/authorization")
def decide_authorization(
    body: OAuthDecision,
    session: Session = Depends(get_session),
    current_user: CurrentUser = Depends(require_admin),
):
    pending = _load_request(session, body.request)
    if not body.accept:
        return {"redirect_url": deny_authorization(pending)}
    return {"redirect_url": approve_authorization(session, current_user.subject, pending)}


@router.get("/apps")
def get_connected_apps(
    session: Session = Depends(get_session),
    current_user: CurrentUser = Depends(require_admin),
):
    return {
        "mcp_url": mcp_resource_url(),
        "apps": [
            {
                "client_id": app.client_id,
                "name": app.name,
                "uri": app.uri,
                "scopes": _scope_out([scope for scope in app.scopes if scope in MCP_SCOPES]),
                "authorized_at": app.authorized_at.isoformat(),
            }
            for app in list_connected_apps(session, current_user.subject)
        ],
    }


@router.delete("/apps/{client_id}")
def revoke_app(
    client_id: str,
    session: Session = Depends(get_session),
    current_user: CurrentUser = Depends(require_admin),
):
    if not revoke_connected_app(session, current_user.subject, client_id):
        raise HTTPException(404, "That app is no longer connected.")
    return {"ok": True}
