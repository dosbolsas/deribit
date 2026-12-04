"""Deribit Live MCP server. Only public, read-only tools."""
import argparse
import os
from typing import Literal
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
import market
import analytics

hosts = ['127.0.0.1','127.0.0.1:*','localhost','localhost:*','[::1]','[::1]:*']
for host in os.environ.get('MCP_ALLOWED_HOSTS','').split(','):
    if host.strip():
        hosts.extend([host.strip(), host.strip()+':*'])

mcp = FastMCP('Deribit Live', instructions=(
    'Read-only Deribit BTC inverse production market data only. Report native BTC premiums, timestamps and source URLs. '
    'Never represent summary bids or mark prices as guaranteed fills. Use get_option_quote for depth. '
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
    """Fetch one exact inverse BTC option book with Greeks, native premiums, USD-equivalent prices, bid/ask depth and hypothetical taker fills for the requested BTC size. fee_bps defaults to standard taker rate; do not assume maker promotion on bids."""
    if not instrument_name.startswith('BTC-'):
        raise ValueError('This connector currently exposes BTC inverse options only (BTC-...-C/P).')
    return market.get_quote(instrument_name, quantity_btc, depth, fee_bps)

@mcp.tool(annotations=READ)
def scan_options(side: Literal['put','call','both']='both', min_days: float=6.0, max_days: float=60.0, min_otm_pct: float=0.0, max_otm_pct: float=50.0, quantity_btc: float=5.0, limit: int=20, fee_bps: float=3.0, sort_by: Literal['premium_per_day','collateral_yield_per_day','premium']='premium_per_day') -> dict:
    """Screen current inverse BTC option summaries for puts or calls by DTE and distance OTM; rank by indicative premium per day, collateral yield per day or absolute premium. Confirm depth and freshness of candidates with get_option_quote. Not a risk-adjusted return forecast."""
    return market.scan_chain('inverse', side, min_days, max_days, min_otm_pct, max_otm_pct, quantity_btc, limit, fee_bps, sort_by)

@mcp.tool(annotations=READ)
def get_iv_rank() -> dict:
    """BTC DVOL daily IV rank and percentile over 30, 90 and 365 days; descriptive only."""
    return analytics.get_iv_rank()

@mcp.tool(annotations=READ)
def get_realized_volatility() -> dict:
    """Backward-looking annualized BTC/USD index volatility over 7, 30 and 90 days."""
    return analytics.get_realized_volatility()

@mcp.tool(annotations=READ)
def get_options_chain(expiry: str, offset: int=0, limit: int=100) -> dict:
    """Every listed inverse BTC call and put strike for UTC date YYYY-MM-DD, paginated by strike. Bulk indicative quotes and modeled delta, not executable depth."""
    return analytics.get_options_chain(expiry, offset, limit)

@mcp.tool(annotations=READ)
def get_volatility_surface(min_days: float=1.0, max_days: float=180.0, include_strikes: bool=False, offset: int=0, limit: int=12) -> dict:
    """ATM mark IV term structure, estimated 10/25-delta put-minus-call skew and butterflies. Optional full mark IV strike grid; paginated by expiry."""
    return analytics.get_volatility_surface(min_days, max_days, include_strikes, offset, limit)

@mcp.tool(annotations=READ)
def find_by_delta(target_delta: float, expiry: str|None=None, min_days: float=6.0, max_days: float=60.0, limit: int=5, verify_count: int=8, quantity_btc: float=1.0, fee_bps: float=3.0) -> dict:
    """Find inverse options near signed delta (negative puts, positive calls) across expirations; verify a bounded shortlist with actual exchange Greeks and book depth."""
    return analytics.find_by_delta(target_delta, expiry, min_days, max_days, limit, verify_count, quantity_btc, fee_bps)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stdio', action='store_true', help='Use stdio transport for private tunnel or local client')
    args = parser.parse_args()
    mcp.run(transport='stdio' if args.stdio else 'streamable-http')
