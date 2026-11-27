"""The FastMCP instance, its OAuth bearer guard, and the mountable ASGI app.

Named ``mcp_server`` (not ``mcp``) so it never shadows the installed ``mcp`` package. Every
request must present an OAuth access token issued for the ``/mcp`` resource (or the in-memory
evaluator worker token); there is no anonymous access. Each token sees and calls only the
tools its scopes allow (``scopes.py``).
"""

import json
import secrets
from functools import partial, wraps
from typing import Any

import anyio
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware, get_access_token
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import Tool as MCPTool
from pydantic import AnyHttpUrl
from starlette.authentication import AuthCredentials
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from ..config import get_settings
from .oauth import (
    SUPPORTED_SCOPES,
    ArenaOAuthProvider,
    issuer_url,
    mcp_resource_url,
    resource_metadata_url,
)
from .scopes import INTERNAL_SCOPE, MCP_SCOPES, OFFLINE_ACCESS, missing_scopes, tool_allowed, tool_annotations

INSTRUCTIONS = """\
Portfolio Arena evaluates managed portfolios and independent rebuilt signals against a
direction-matched SPY reference. Prices, execution boundaries, and sizing rules are server-controlled.

For administration, start with `list_versions` and `list_portfolios`.
Use `get_settings` / `update_settings` for shared prompt blocks and sizing;
use `get_prompt` / `update_prompt` for strategy text.
Use `preview_execution_prompt` to review the assembled prompt without starting an evaluation.
For a manual evaluation, request its preview with automated=false.

For evaluation, follow the supplied execution prompt. Call `get_portfolio` for the applicable
strategy, direction, allocation policy, and permitted context. Managed portfolios include holdings,
notes, history, and performance; rebuilt portfolios exclude all prior portfolio state.
Use `validate_symbol` / `search_symbols` for ticker checks. Follow the execution prompt's submission
instructions: automated workers return structured results; manual evaluations submit through the
mode-specific write tool.

`get_arena_overview` and `get_rebuilt_analysis` provide version- and direction-scoped results.
Use `get_market_data_diagnostics` to identify lagging tickers and missing cached history
for a version, track and direction without triggering price downloads.

Tools appear according to the access granted when the app was connected: `arena:read` for
inspection, `decisions:write` for allocations and signals, `arena:configure` for versions,
portfolios, agents, models, prompts, and settings, and `evaluator:manage` for evaluator settings
and runs.
"""


class ScopedFastMCP(FastMCP):
    """Lists and dispatches only the tools the current access token's scopes allow."""

    async def list_tools(self) -> list[MCPTool]:
        token = get_access_token()
        scopes = token.scopes if token else []
        return [tool for tool in await super().list_tools() if tool_allowed(tool.name, scopes)]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        token = get_access_token()
        if not tool_allowed(name, token.scopes if token else []):
            raise ToolError(f"The access token does not permit {name}.")
        return await super().call_tool(name, arguments)


mcp = ScopedFastMCP(
    "portfolio-arena",
    instructions=INSTRUCTIONS,
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
    # The server runs behind a reverse proxy on an arbitrary domain and every request is already
    # token-gated, so the SDK's DNS-rebinding Host/Origin check is redundant and would otherwise
    # reject the proxied Host header.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
provider = ArenaOAuthProvider()


def threaded_tool(fn):
    """Register a synchronous tool without blocking the ASGI event loop."""

    @wraps(fn)
    async def invoke(*args, **kwargs):
        return await anyio.to_thread.run_sync(partial(fn, *args, **kwargs))

    mcp.add_tool(invoke, annotations=tool_annotations(fn.__name__))
    return fn


def _bearer_token(headers: list[tuple[bytes, bytes]]) -> str | None:
    for key, value in headers:
        if key.lower() == b"authorization":
            scheme, _, token = value.decode("latin-1").partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return token.strip()
    return None


def _internal_access_token(raw: str) -> AccessToken | None:
    internal_key = get_settings().internal_mcp_api_key
    if internal_key is None or not secrets.compare_digest(raw, internal_key.get_secret_value()):
        return None
    return AccessToken(
        token=raw, client_id="internal-evaluator", scopes=[INTERNAL_SCOPE], resource=mcp_resource_url()
    )


async def _buffer_request(receive: Receive) -> tuple[bytes, Receive]:
    messages = []
    body = bytearray()
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            break
        body.extend(message.get("body", b""))
        if not message.get("more_body", False):
            break

    index = 0

    async def replay() -> dict:
        nonlocal index
        if index < len(messages):
            message = messages[index]
            index += 1
            return message
        return await receive()

    return bytes(body), replay


def _challenge(error: str | None = None, description: str | None = None, scope: str | None = None) -> str:
    parts = []
    if error:
        parts.append(f'error="{error}"')
    if description:
        parts.append(f'error_description="{description}"')
    parts.append(f'resource_metadata="{resource_metadata_url()}"')
    parts.append(f'scope="{scope or " ".join([*MCP_SCOPES, OFFLINE_ACCESS])}"')
    return "Bearer " + ", ".join(parts)


class OAuthGuard:
    """ASGI middleware verifying the bearer token before any tool runs.

    Missing or invalid tokens get a 401 pointing at the protected resource metadata (RFC 9728);
    tokens lacking a called tool's scope get a 403 ``insufficient_scope`` challenge, checked for
    every call in a JSON-RPC batch. The endpoint is stateless and POST-only.
    """

    def __init__(self, app: ASGIApp):
        self.app = AuthContextMiddleware(app)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # Mounting at "/mcp" strips the prefix, so a request to "/mcp" (no trailing slash)
        # reaches the inner app as an empty path and misses its "/" route.
        if scope["path"] == "":
            scope = {**scope, "path": "/"}
        if scope["method"] != "POST":
            await Response(status_code=405, headers={"Allow": "POST"})(scope, receive, send)
            return

        raw = _bearer_token(scope.get("headers", []))
        token = None
        if raw:
            token = _internal_access_token(raw) or await provider.load_access_token(raw)
        if token is None or token.resource != mcp_resource_url():
            error = (
                ("invalid_token", "The access token is missing, invalid, or expired.")
                if raw
                else (None, None)
            )
            response = JSONResponse(
                {"error": error[0] or "invalid_request", "error_description": "Authentication required"},
                status_code=401,
                headers={"WWW-Authenticate": _challenge(*error)},
            )
            await response(scope, receive, send)
            return

        body, receive = await _buffer_request(receive)
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = None  # The SDK answers malformed JSON-RPC itself.
        missing = missing_scopes(payload, token.scopes)
        if missing:
            description = f"The access token is missing required scope: {' '.join(missing)}"
            response = JSONResponse(
                {"error": "insufficient_scope", "error_description": description},
                status_code=403,
                headers={
                    "WWW-Authenticate": _challenge("insufficient_scope", description, " ".join(missing))
                },
            )
            await response(scope, receive, send)
            return

        scope = {**scope, "user": AuthenticatedUser(token), "auth": AuthCredentials(token.scopes)}
        await self.app(scope, receive, send)


def build_mcp_asgi_app() -> ASGIApp:
    from . import tools  # noqa: F401 — importing registers the threaded tools

    return OAuthGuard(mcp.streamable_http_app())


def build_oauth_routes() -> list[Route]:
    """Authorization server (RFC 8414 discovery, authorize, token, register, revoke) and
    protected resource metadata (RFC 9728), served from the origin root."""
    issuer = AnyHttpUrl(issuer_url())
    return [
        *create_auth_routes(
            provider,
            issuer,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=SUPPORTED_SCOPES, default_scopes=SUPPORTED_SCOPES
            ),
            revocation_options=RevocationOptions(enabled=True),
        ),
        *create_protected_resource_routes(
            AnyHttpUrl(mcp_resource_url()),
            [issuer],
            scopes_supported=list(MCP_SCOPES),
            resource_name="Portfolio Arena",
        ),
    ]
