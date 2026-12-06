"""Read-only Deribit module for Worker. The systemd unit serves this over a Unix socket."""

from inspect import getdoc

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

import agent_guide
import home_deribit as module
from tool_contracts import GuideExample, GuideResult, WorkflowStep

mcp = FastMCP(
    "Deribit",
    instructions="Use the account snapshot for actual BTC holdings and margin. "
                 "Use the usage guide for account and simulation workflows.",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=["localhost"]
    ),
)

for operation, _category, _aliases, data_policy in module.OPERATIONS:
    # Preserve the implementation, typed contracts, pricing logic and concurrency limits.
    # Both market requests and actual account reads call an external exchange.
    mcp.add_tool(operation, description=f"{getdoc(operation)} {data_policy}",
                 annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                             idempotentHint=True, openWorldHint=True))


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                      idempotentHint=True, openWorldHint=False))
def get_usage_guide() -> GuideResult:
    """Get Deribit workflows, units, examples, account scope and simulation data handling. Reads no account or market data."""
    guide = agent_guide.usage_guide()
    guide.version = module.MODULE["version"]
    guide.scope = (module.MODULE["description"] + " Worker exposes these tools with the deribit_ prefix "
                   "under its owner login.")
    workflows = [
        WorkflowStep(purpose=item["purpose"],
                     tools=[name for name, _ in item["steps"]],
                     instructions=" ".join(instruction for _, instruction in item["steps"]))
        for item in module.WORKFLOWS.values()
    ]
    guide.workflow = workflows + guide.workflow
    for step in guide.workflow:
        step.tools = ["deribit_" + name for name in step.tools]
    guide.examples.insert(0, GuideExample(purpose="My current BTC positions", tool="get_account_positions",
                                          arguments={}, note="Read holdings from the configured account."))
    for example in guide.examples:
        example.tool = "deribit_" + example.tool
    guide.units_and_inputs.extend(module.HANDOFF)
    guide.error_recovery.append("If a private read is unavailable, check the read-only key on the Pi. "
                                "Never request a secret through ChatGPT. Public quotes remain available.")
    guide.limitations = [
        "Account reads cover the configured BTC account. The two snapshot reads have separate timestamps.",
        "Simulations support BTC inverse options and BTC-PERPETUAL under segregated portfolio margin. "
        "Check open orders, unsupported instruments, collateral and other liabilities before modeling.",
        "Quotes are snapshots. Visible depth, fee estimates and hypothetical margin can change.",
        "Obtain explicit permission before sending actual positions or equity to Position Builder.",
    ]
    return guide


app = mcp.streamable_http_app()
