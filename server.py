"""Deribit Live MCP server. Only public, read-only tools."""
import argparse
import os
from typing import Literal
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
import market
import analytics
import position_builder
import stress
import request_limits as limits

hosts = ['127.0.0.1','127.0.0.1:*','localhost','localhost:*','[::1]','[::1]:*']
for host in os.environ.get('MCP_ALLOWED_HOSTS','').split(','):
    if host.strip():
        hosts.extend([host.strip(), host.strip()+':*'])

mcp = FastMCP('Deribit Live', instructions=(
    'Read-only Deribit BTC inverse production market data and experimental Position Builder simulations. Report native BTC premiums, timestamps and source URLs. '
    'Never represent summary bids or mark prices as guaranteed fills. Use get_option_quote for depth. '
    'Premium is not realized profit. Position Builder models hypothetical portfolios, not verified account margin or liquidation guarantees. No trading or account access. S:PM only; distinguish experimental synthetic stress margins from actual account margins. Perpetual sizes are USD notional, options sizes BTC. User-supplied hypothetical positions and equity may be sent to Deribit; never send account identifiers or credentials.'),
    host=os.environ.get('MCP_HOST','127.0.0.1'), port=int(os.environ.get('PORT','8787')),
    stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
        allowed_origins=['http://127.0.0.1:*','http://localhost:*','http://[::1]:*']))
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

@mcp.tool(annotations=READ)
def get_market() -> dict:
    """Fetch current BTC index and inverse perpetual quote, funding and timestamps."""
    return limits.run(market.market_snapshot)

@mcp.tool(annotations=READ)
def get_option_quote(instrument_name: str, quantity_btc: float=1.0, depth: int=20, fee_bps: float=3.0) -> dict:
    """Fetch one exact inverse BTC option book with Greeks, native premiums, USD-equivalent prices, bid/ask depth and hypothetical taker fills for the requested BTC size. fee_bps defaults to standard taker rate; do not assume maker promotion on bids."""
    if not instrument_name.startswith('BTC-'):
        raise ValueError('This connector currently exposes BTC inverse options only (BTC-...-C/P).')
    return limits.run(market.get_quote, instrument_name, quantity_btc, depth, fee_bps)

@mcp.tool(annotations=READ)
def scan_options(side: Literal['put','call','both']='both', min_days: float=6.0, max_days: float=60.0, min_otm_pct: float=0.0, max_otm_pct: float=50.0, quantity_btc: float=5.0, limit: int=20, fee_bps: float=3.0, sort_by: Literal['premium_per_day','collateral_yield_per_day','premium']='premium_per_day') -> dict:
    """Screen current inverse BTC option summaries for puts or calls by DTE and distance OTM; rank by indicative premium per day, collateral yield per day or absolute premium. Confirm depth and freshness of candidates with get_option_quote. Not a risk-adjusted return forecast."""
    return limits.run(market.scan_chain, 'inverse', side, min_days, max_days, min_otm_pct, max_otm_pct, quantity_btc, limit, fee_bps, sort_by)

@mcp.tool(annotations=READ)
def get_iv_rank() -> dict:
    """BTC DVOL daily IV rank and percentile over 30, 90 and 365 days; descriptive only."""
    return limits.run(analytics.get_iv_rank)

@mcp.tool(annotations=READ)
def get_realized_volatility() -> dict:
    """Backward-looking annualized BTC/USD index volatility over 7, 30 and 90 days."""
    return limits.run(analytics.get_realized_volatility)

@mcp.tool(annotations=READ)
def get_options_chain(expiry: str, offset: int=0, limit: int=100) -> dict:
    """Every listed inverse BTC call and put strike for UTC date YYYY-MM-DD, paginated by strike. Bulk indicative quotes and modeled delta, not executable depth."""
    return limits.run(analytics.get_options_chain, expiry, offset, limit)

@mcp.tool(annotations=READ)
def get_volatility_surface(min_days: float=1.0, max_days: float=180.0, include_strikes: bool=False, offset: int=0, limit: int=12) -> dict:
    """ATM mark IV term structure, estimated 10/25-delta put-minus-call skew and butterflies. Optional full mark IV strike grid; paginated by expiry."""
    return limits.run(analytics.get_volatility_surface, min_days, max_days, include_strikes, offset, limit)

@mcp.tool(annotations=READ)
def find_by_delta(target_delta: float, expiry: str|None=None, min_days: float=6.0, max_days: float=60.0, limit: int=5, verify_count: int=8, quantity_btc: float=1.0, fee_bps: float=3.0) -> dict:
    """Find inverse options near signed delta (negative puts, positive calls) across expirations; verify a bounded shortlist with actual exchange Greeks and book depth."""
    return limits.run(analytics.find_by_delta, target_delta, expiry, min_days, max_days, limit, verify_count, quantity_btc, fee_bps)

@mcp.tool(annotations=READ)
def simulate_portfolio(balance_btc: float, existing_positions: list[dict], balance_kind: Literal['cash','equity']='cash', margin_type: Literal['s:pm']='s:pm', index_shifts: list[float]|None=None, include_elp: bool=True) -> dict:
    """Deribit's experimental Position Builder API: hypothetical S:PM BTC collateral, inverse options (signed BTC amounts) and BTC-PERPETUAL (signed USD notional, $10 increments). Cash balance includes received option premiums; existing perpetuals require current equity including all marked P&L. Returns IM/MM USD, ratios, price-shock charts and estimated liquidation shifts. No account data read; supplied positions/equity are sent to Deribit. Sticky-strike IV, fixed basis; not a liquidation guarantee."""
    return limits.run(position_builder.simulate_portfolio, balance_btc, existing_positions, balance_kind, margin_type, index_shifts, include_elp)


@mcp.tool(annotations=READ)
def compare_portfolios(balance_btc: float, existing_positions: list[dict], candidates: list[dict], balance_kind: Literal['cash','equity']='cash', margin_type: Literal['s:pm']='s:pm', index_shifts: list[float]|None=None, fee_bps: float=3., include_elp: bool=True, depth: int=20, perp_fee_bps: float=3.5) -> dict:
    """Compare up to 4 independent hypothetical additions/closures against one baseline and shared live snapshot. Each candidate is {name, trades:[{instrument_name, amount}]} with signed trade amounts; negative sell, positive buy. Options in BTC, BTC-PERPETUAL in USD notional. Existing perps require equity input. Calculates fee-adjusted cash flow from displayed depth, equity after marks, actual Position Builder IM/MM utilization charts and ELP. No order placement; no guaranteed fills or margin safety."""
    return limits.run(position_builder.compare_portfolios, balance_btc, existing_positions, candidates, balance_kind, margin_type, index_shifts, fee_bps, include_elp, depth, perp_fee_bps)


@mcp.tool(annotations=READ)
def stress_portfolio(balance_btc: float, existing_positions: list[dict], scenarios: list[dict]|None=None, balance_kind: Literal['cash','equity']='cash', include_margin: bool=True, include_legs: bool=True) -> dict:
    """Instantaneous S:PM joint spot/IV scenarios for hypothetical inverse BTC positions. Each scenario is {index_shift: decimal, iv_shift_points: absolute points}. E.g. -0.3 and +60. Options revalued in BTC using inverse pricing; perps sized in USD notional. include_margin sends synthetic tickers/equity to experimental Position Builder for zero-shift margin. Set false for local valuation only. No time, funding or liquidation path simulation. Unknown margin is never safe."""
    return limits.run(stress.stress_portfolio, balance_btc, existing_positions, scenarios, balance_kind, include_margin, include_legs)


@mcp.tool(annotations=READ)
def screen_income_candidates(balance_btc: float, existing_positions: list[dict], candidates: list[dict], balance_kind: Literal['cash','equity']='cash', scenarios: list[dict]|None=None, max_initial_margin_pct: float=25., max_stress_maintenance_pct: float=50., max_stress_loss_btc: float|None=None, min_elp_distance_pct: float|None=None, fee_bps: float=3., perp_fee_bps: float=3.5, depth: int=20) -> dict:
    """Screen 1–3 explicit hypothetical candidate trade sets on shared books for positive net opening cash flow, current S:PM IM, joint price/IV stress maintenance ratios, optional BTC mark-loss and estimated liquidation-distance limits. Negative sells, positive buys; BTC option sizes vs USD perpetual notional. Rank passing sets by net cash flow, not expected return. No market-wide optimizer or trade execution. Empty pass list is valid."""
    return limits.run(stress.screen_income_candidates, balance_btc, existing_positions, candidates, balance_kind, scenarios, max_initial_margin_pct, max_stress_maintenance_pct, max_stress_loss_btc, min_elp_distance_pct, fee_bps, perp_fee_bps, depth)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stdio', action='store_true', help='Use stdio transport for private tunnel or local client')
    args = parser.parse_args()
    mcp.run(transport='stdio' if args.stdio else 'streamable-http')
