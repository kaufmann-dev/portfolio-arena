"""OAuth scopes guarding the MCP tools: the single tool-to-scope mapping.

Tokens only see (``tools/list``) and call (``tools/call``) the tools their scopes allow. The
in-memory evaluator worker token carries ``INTERNAL_SCOPE``, which allows only the read tools
an execution prompt needs.
"""

from collections.abc import Iterable

from mcp.types import ToolAnnotations

MCP_SCOPES: dict[str, str] = {
    "arena:read": "View portfolios, results, prompts, agents, models, settings, and evaluation history",
    "decisions:write": "Submit, edit, and delete managed allocations and rebuilt signals",
    "arena:configure": (
        "Create, edit, reset, and delete versions, portfolios, agents, models, prompts, and settings"
    ),
    "evaluator:manage": (
        "Configure the integrated evaluator and start, cancel, retry, or delete evaluation runs"
    ),
}
OFFLINE_ACCESS = "offline_access"
INTERNAL_SCOPE = "evaluator:internal"

TOOL_SCOPES: dict[str, str] = {
    **dict.fromkeys(
        (
            "list_portfolios",
            "get_portfolio",
            "get_arena_overview",
            "get_rebuilt_analysis",
            "get_market_data_diagnostics",
            "list_agents",
            "list_harnesses",
            "list_models",
            "list_prompts",
            "get_prompt",
            "search_symbols",
            "validate_symbol",
            "get_effective_date",
            "get_evaluator_dashboard",
            "list_evaluation_runs",
            "get_settings",
            "preview_execution_prompt",
            "list_versions",
        ),
        "arena:read",
    ),
    **dict.fromkeys(
        (
            "create_allocation",
            "update_allocation",
            "delete_allocation",
            "create_signal",
            "update_signal",
            "delete_signal",
        ),
        "decisions:write",
    ),
    **dict.fromkeys(
        (
            "create_model",
            "update_model",
            "delete_model",
            "create_agent",
            "update_agent",
            "delete_agent",
            "create_prompt",
            "update_prompt",
            "delete_prompt",
            "create_portfolio",
            "update_portfolio",
            "delete_portfolio",
            "reset_portfolio",
            "update_settings",
            "create_version",
            "update_version",
            "delete_version",
        ),
        "arena:configure",
    ),
    **dict.fromkeys(
        (
            "update_evaluator_settings",
            "configure_portfolio_evaluator",
            "run_evaluations",
            "cancel_evaluation_run",
            "delete_evaluation_run",
            "retry_evaluation_run",
        ),
        "evaluator:manage",
    ),
}

# The integrated evaluator workers read their portfolio and validate symbols; they never write.
INTERNAL_TOOLS = frozenset({"get_portfolio", "get_effective_date", "validate_symbol", "search_symbols"})

# Tools that consult Massive rather than only the arena database.
_OPEN_WORLD_TOOLS = frozenset({"search_symbols", "validate_symbol"})


def tool_allowed(tool: str, scopes: Iterable[str]) -> bool:
    granted = set(scopes)
    if INTERNAL_SCOPE in granted:
        return tool in INTERNAL_TOOLS
    return TOOL_SCOPES.get(tool) in granted


def missing_scopes(body: object, scopes: Iterable[str]) -> list[str] | None:
    """Scopes missing for the tool calls in a JSON-RPC message or batch, or ``None`` if every
    call is permitted. Unknown tools need no scope here; the server reports them as errors."""
    granted = set(scopes)
    messages = body if isinstance(body, list) else [body]
    missing: set[str] = set()
    for message in messages:
        if not isinstance(message, dict) or message.get("method") != "tools/call":
            continue
        params = message.get("params")
        name = params.get("name") if isinstance(params, dict) else None
        if not isinstance(name, str) or name not in TOOL_SCOPES or tool_allowed(name, granted):
            continue
        missing.add(TOOL_SCOPES[name])
    return sorted(missing) if missing else None


def tool_annotations(tool: str) -> ToolAnnotations:
    scope = TOOL_SCOPES[tool]
    read_only = scope == "arena:read"
    destructive = tool.startswith(("delete_", "reset_", "cancel_"))
    return ToolAnnotations(
        readOnlyHint=read_only,
        destructiveHint=None if read_only else destructive,
        idempotentHint=read_only or tool.startswith(("update_", "delete_", "configure_")),
        openWorldHint=tool in _OPEN_WORLD_TOOLS,
    )
