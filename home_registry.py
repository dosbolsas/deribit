"""Approved Home capability registry and native Deribit tool registration.

Only root-installed Python modules are registered. No filesystem discovery,
arbitrary imports, shell, credential reads or unapproved execution.
"""
from typing import Annotated, Any
import re
from pydantic import Field
from mcp.types import ToolAnnotations
from jsonschema import validate as validate_schema, ValidationError
import agent_guide
import private_server as account
import server as market

VERSION = "0.1.0"
SERVER_INSTRUCTIONS = (
    "Home is the owner's authenticated personal tool gateway. Deribit provides live BTC market data, "
    "actual account positions and hypothetical S:PM risk. For 'my portfolio', balance or exposure use "
    "get_account_snapshot first. For unfamiliar tasks use search_capabilities, describe_capability "
    "and get_workflow. Prefer native tools; invoke_capability runs only registered operations. "
    "Never transmit actual private portfolio data to an external simulation API without explicit user permission. "
    "Retrieve current data instead of inventing holdings. Actual exchange margin is not simulated margin. "
    "Use marked equity once (balance_kind='equity'); signed BTC option notional and signed USD perpetual notional. "
    "Check unsupported instruments, collateral and missing liabilities before modeling. "
    "No trading, credential management, shell or filesystem access. "
    "For comprehensive Deribit workflows consult get_usage_guide. "
    + agent_guide.SERVER_INSTRUCTIONS.replace(
        "No account access or orders.", "The market/risk operations do not read accounts or place orders."
    )
)
DISCOVERY_READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                 idempotentHint=True, openWorldHint=False)
# Fixed executable allowlist. Names and aliases are trusted deployment metadata.
# No user-supplied import paths, function names or executable source.
GROUPS = {
    "account": (
        (account.get_account_summary, "balance equity funds margin greeks my actual account"),
        (account.get_account_positions, "holdings positions exposure contracts shorts longs"),
        (account.get_account_snapshot, "my portfolio account balance equity positions margin exposure"),
    ),
    "market": (
        (market.get_market, "bitcoin btc spot index price perpetual funding"),
        (market.get_option_quote, "option quote price bid ask depth execution premium"),
        (market.scan_options, "option scan search income premium puts calls yield"),
        (market.get_iv_rank, "iv dvol rank percentile implied volatility"),
        (market.get_realized_volatility, "realized historical volatility rv"),
        (market.get_options_chain, "options chain strikes expiry expiration"),
        (market.get_volatility_surface, "surface term structure skew butterflies volatility"),
        (market.find_by_delta, "delta find search option puts calls"),
    ),
    "risk": (
        (market.simulate_portfolio, "simulation position builder margin liquidation"),
        (market.compare_portfolios, "compare trades alternatives hedge margin"),
        (market.stress_portfolio, "stress scenario price crash upside iv risk"),
        (market.screen_income_candidates, "income screen premium constraints candidate stress"),
    ),
    "guide": ((market.get_usage_guide, "documentation deribit guide workflow instructions"),),
}
WORKFLOWS = {
    "account": {
        "description": "Retrieve the actual current BTC portfolio, not a hypothetical model.",
        "tools": ["get_account_snapshot"],
        "instructions": "Report timestamps, exchange-reported balances, IM/MM, margin model and signed positions. No open-order inventory. Do not infer safety from missing data.",
    },
    "market": {
        "description": "Establish market, funding and volatility context.",
        "tools": ["get_market", "get_iv_rank", "get_realized_volatility", "get_volatility_surface"],
        "instructions": "Retrieve only relevant observations. Market snapshots can change.",
    },
    "income": {
        "description": "Find and assess possible option income for the current portfolio.",
        "tools": ["get_account_snapshot", "get_market", "get_iv_rank", "get_volatility_surface", "scan_options", "find_by_delta", "get_option_quote", "screen_income_candidates"],
        "instructions": "Establish actual holdings and user risk constraints, shortlist, verify full-size books and fees, then compare explicit candidates. Premium is not profit. Obtain explicit permission before actual portfolio inputs are submitted to the experimental risk API.",
    },
    "risk": {
        "description": "Assess actual exposures and hypothetical joint spot/IV scenarios.",
        "tools": ["get_account_snapshot", "get_market", "stress_portfolio", "compare_portfolios"],
        "instructions": "Use marked equity as balance_btc, balance_kind='equity', supported signed_amount as amount. Check margin_model='segregated_pm', other collateral, unsupported positions and omitted orders/liabilities. Do not automatically model incomplete accounts. For local-only stress use include_margin=false; otherwise obtain explicit permission for external submission. Experimental risk is not actual exchange margin or guaranteed liquidation price.",
    },
}
Name = Annotated[str, Field(min_length=1, max_length=100)]
Query = Annotated[str, Field(min_length=1, max_length=300)]
Limit = Annotated[int, Field(ge=1, le=20)]


def register_home_tools(mcp, scopes):
    """Add native tools and stable registry operations to an authenticated server."""
    entries = {}
    meta = {"securitySchemes": [{"type": "oauth2", "scopes": list(scopes)}]}
    for group, bindings in GROUPS.items():
        for fn, keywords in bindings:
            name = fn.__name__
            if name in entries:
                raise RuntimeError("Duplicate approved capability")
            entries[name] = (group, keywords)
            mcp.add_tool(fn, annotations=account.READ if group == "account" else market.READ,
                         meta=meta)

    async def catalog():
        tools = await mcp.list_tools()
        return {t.name: t for t in tools if t.name in entries}

    def compact(t):
        group, _ = entries[t.name]
        return {"id": "deribit." + t.name, "native_tool": t.name,
                "module": "deribit", "category": group,
                "description": (t.description or "").split(". ")[0]}

    def resolve(capability):
        name = capability.removeprefix("deribit.")
        if name not in entries or capability not in (name, "deribit." + name):
            raise ValueError("Unknown approved capability; use search_capabilities.")
        return name

    async def list_modules() -> dict:
        """List installed approved modules and their capability counts. Use when exploring Home."""
        return {"gateway_version": VERSION, "modules": [
            {"id": "deribit", "version": agent_guide.VERSION, "capability_count": len(entries),
             "description": "Live BTC inverse options/perp, actual read-only account, hypothetical S:PM analytics",
             "categories": list(GROUPS)}
        ], "workflows": list(WORKFLOWS)}

    async def search_capabilities(query: Query, limit: Limit = 8) -> dict:
        """Search the current approved registry by task, e.g. 'my portfolio', 'option income', 'volatility stress'. Returns native tool names and capability IDs; use describe_capability for exact schemas."""
        words = set(re.findall(r"[a-z0-9]+", query.lower()))
        ranked = []
        for name, tool in (await catalog()).items():
            group, keywords = entries[name]
            primary = set(re.findall(r"[a-z0-9]+", f"{name} {keywords} {group} deribit"))
            secondary = set(re.findall(r"[a-z0-9]+", (tool.description or "").lower()))
            score = 3 * len(words & primary) + len(words & secondary)
            if score:
                ranked.append((score, name, compact(tool)))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        return {"query": query, "matches": [r[2] for r in ranked[:limit]],
                "total_matches": len(ranked)}

    async def describe_capability(capability: Name) -> dict:
        """Return the exact registered input/output schemas, full description and category of an approved capability; no data calls."""
        name = resolve(capability)
        tool = (await catalog())[name]
        return {**compact(tool), "description": tool.description,
                "input_schema": tool.inputSchema, "output_schema": tool.outputSchema}

    async def get_workflow(workflow: Name) -> dict:
        """Read a cross-tool workflow: account, market, income or risk. For full Deribit instructions use get_usage_guide."""
        if workflow not in WORKFLOWS:
            raise ValueError("Unknown workflow; use list_modules.")
        return {"id": workflow, **WORKFLOWS[workflow]}

    async def invoke_capability(capability: Name, arguments: dict[str, Any]) -> dict:
        """Invoke a registered Deribit read-only capability when its native tool is unavailable. Use describe_capability first and supply its exact arguments. No arbitrary commands, imports or module registration. External portfolio simulations require prior explicit user permission when using actual holdings."""
        name = resolve(capability)
        tool = (await catalog())[name]
        # The nested object is untrusted. Validate the same advertised schema and
        # reject unknown keys before the SDK validates the function arguments again.
        if set(arguments) - set(tool.inputSchema.get("properties", {})):
            raise ValueError("Unknown argument; use describe_capability.")
        try:
            validate_schema(arguments, tool.inputSchema)
        except ValidationError:
            raise ValueError("Arguments do not match the capability schema.") from None
        result = await mcp.call_tool(name, arguments)
        # FastMCP 1.x structured tools return (content, structuredContent).
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
            return {"capability": "deribit." + name, "result": result[1]}
        if isinstance(result, dict):
            return {"capability": "deribit." + name, "result": result}
        if isinstance(result, (list, tuple)):
            return {"capability": "deribit." + name,
                    "content": [item.model_dump(mode="json") for item in result]}
        raise RuntimeError("Unexpected registered capability result format.")

    for fn in (list_modules, search_capabilities, describe_capability, get_workflow):
        mcp.add_tool(fn, annotations=DISCOVERY_READ, meta=meta)
    mcp.add_tool(invoke_capability, annotations=market.READ, meta=meta)
