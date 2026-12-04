"""Deribit Live MCP server. Only public, read-only tools."""
import argparse
import os
from typing import Literal
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
import market

hosts = ['127.0.0.1','127.0.0.1:*','localhost','localhost:*','[::1]','[::1]:*']
for host in os.environ.get('MCP_ALLOWED_HOSTS','').split(','):
    if host.strip():
        hosts.extend([host.strip(), host.strip()+':*'])

mcp = FastMCP('Deribit Live', instructions=(
    'Read-only Deribit production market data. Report timestamps, settlement currency and source URLs. '
    'Never represent summary bids or mark prices as guaranteed fills. Use get_option_quote for depth and compare_option_quotes for matched chains. '
    'Premium is not realized profit; collateral values are not account margin requirements. No trading or account access.'),
    host=os.environ.get('MCP_HOST','127.0.0.1'), port=int(os.environ.get('PORT','8787')),
    stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
        allowed_origins=['http://127.0.0.1:*','http://localhost:*','http://[::1]:*']))
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

@mcp.tool(annotations=READ)
def get_market() -> dict:
    """Fetch current BTC index and inverse perpetual quote, funding and timestamps."""
    return market.market_snapshot()

@mcp.tool(annotations=READ)
def get_option_quote(instrument_name: str, quantity_btc: float=1.0, depth: int=20, fee_bps: float=3.0) -> dict:
    """Fetch one exact BTC option book with Greeks, native premiums, USD-equivalent prices, bid/ask depth and hypothetical taker fills for the requested BTC size. fee_bps defaults to standard taker rate; do not assume maker promotion on bids."""
    return market.get_quote(instrument_name, quantity_btc, depth, fee_bps)

@mcp.tool(annotations=READ)
def compare_option_quotes(expiry: str, strike: float, side: Literal['put','call']='put', quantity_btc: float=5.0, fee_bps: float=3.0) -> dict:
    """Compare inverse and USDC BTC option books at identical expiry (YYYY-MM-DD UTC), strike, side and size. Returns depth-adjusted estimated net sell credits, timestamp skew, and missing matches."""
    return market.compare_quotes(expiry, strike, side, quantity_btc, fee_bps)

@mcp.tool(annotations=READ)
def scan_options(chain: Literal['inverse','linear','both']='both', side: Literal['put','call','both']='both', min_days: float=6.0, max_days: float=60.0, min_otm_pct: float=0.0, max_otm_pct: float=50.0, quantity_btc: float=5.0, limit: int=20, fee_bps: float=3.0, sort_by: Literal['premium_per_day','collateral_yield_per_day','premium']='premium_per_day') -> dict:
    """Screen current BTC option summaries for puts or calls by DTE and distance OTM; rank by indicative premium per day, collateral yield per day or absolute premium. Confirm depth and freshness of candidates with get_option_quote. Not a risk-adjusted return forecast."""
    return market.scan_chain(chain, side, min_days, max_days, min_otm_pct, max_otm_pct, quantity_btc, limit, fee_bps, sort_by)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stdio', action='store_true', help='Use stdio transport for private tunnel or local client')
    args = parser.parse_args()
    mcp.run(transport='stdio' if args.stdio else 'streamable-http')
