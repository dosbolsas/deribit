"""Separate private stdio MCP. Never mount this server behind public Nginx."""
import argparse
import logging
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

import account_reader as account
import request_limits as limits

mcp=FastMCP('Deribit Account', instructions=(
    'PRIVATE read-only account data for the configured Deribit API-key account, BTC currency only. '
    'Use get_account_snapshot for actual current balance/equity/margin/positions together; '
    'get_account_summary or get_account_positions for a narrower query. '
    'Actual exchange-reported data is not experimental Position Builder output. '
    'Read position amount_unit: options in BTC notional, inverse futures/perp in USD notional, negative short. '
    'Equity already includes marked P&L. Report retrieval timestamps and scope. '
    'Never claim actual account liquidation from hypothetical margin/ELP. '
    'No account IDs, other subaccount selection, orders, transfers, withdrawals or key-management methods. '
    'No open-order inventory. Unsupported positions, cross collateral or omitted liabilities may invalidate hypothetical simulation. '
    'Do not forward actual private positions or equity to the public Deribit Live plugin or external risk calculator '
    'without explicit user permission and explaining the data transmission. '
    'Never request API credentials in chat. This server only reads root-provisioned local credentials. '
    'Do not infer safety from missing or null data.'))
READ=ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)


@mcp.tool(annotations=READ)
def get_account_summary() -> account.AccountSummary:
    """Read actual BTC balance, marked equity, available funds, exchange margin balance, IM/MM, utilization, reported margin model and account Greeks for the locally configured key's own account. No account IDs or credentials. Use the actual exchange values, not Position Builder estimates. Ratios null if nonpositive margin balance."""
    return limits.run(account.read_account,True,False)[0]


@mcp.tool(annotations=READ)
def get_account_positions() -> account.AccountPositions:
    """Read the actual BTC-currency open positions of the locally configured account. Returns signed quantities, native price units, average/mark price, margin, P&L and available Greeks. Options use BTC notional; BTC-PERPETUAL/futures use USD notional. Dated futures and unsupported instruments remain visible but are flagged. No other subaccounts/currencies, open-order inventory or trading."""
    return limits.run(account.read_account,False,True)[1]


@mcp.tool(annotations=READ)
def get_account_snapshot() -> account.AccountSnapshot:
    """Fetch actual BTC account summary and open positions together in two sequential private reads. Use for 'my balance and positions', current portfolio exposure or actual exchange margin. Not atomic, not an experimental risk simulation. Do not send actual holdings to public tools/upstream simulations without explicit permission. No credentials, account IDs, writes, or withdrawals."""
    summary,positions=limits.run(account.read_account,True,True)
    return account.AccountSnapshot(summary=summary,positions=positions)


def main():
    parser=argparse.ArgumentParser(description='Private stdio-only Deribit account MCP; no HTTP listener.')
    parser.add_argument('--check',action='store_true',help='Test private read locally; print success only, not account values or credentials.')
    args=parser.parse_args()
    if args.check:
        try:
            limits.run(account.read_account,True,True)
        except Exception:
            parser.exit(1,'Private read failed. Verify key scopes, credential file permissions, VPS IP whitelist, network and system clock.\n')
        print('Private BTC summary and positions reads succeeded.')
        return
    mcp.run(transport='stdio')


if __name__=='__main__':
    main()
