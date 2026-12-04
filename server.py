"""Deribit Live MCP server. Public data and hypothetical research only."""
import argparse
import os
from typing import Annotated
from pydantic import Field
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
import market
import analytics
import position_builder
import stress
import request_limits as limits
import tool_contracts as tc
import agent_guide

hosts = ['127.0.0.1','127.0.0.1:*','localhost','localhost:*','[::1]','[::1]:*']
for host in os.environ.get('MCP_ALLOWED_HOSTS','').split(','):
    if host.strip():
        hosts.extend([host.strip(), host.strip()+':*'])

mcp = FastMCP('Deribit Live', instructions=agent_guide.SERVER_INSTRUCTIONS,
    host=os.environ.get('MCP_HOST','127.0.0.1'), port=int(os.environ.get('PORT','8787')),
    stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
        allowed_origins=['http://127.0.0.1:*','http://localhost:*','http://[::1]:*']))
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)

# The engine dictionaries retain their keys. Structured output models validate
# documented fields and preserve additive fields; optional values may be null.
def typed_call(model, fn, *args):
    return model.model_validate(limits.run(fn, *args))


@mcp.tool(annotations=READ)
def get_usage_guide() -> tc.GuideResult:
    """Read the local, versioned Deribit Live usage guide. Use for unfamiliar or multi-tool requests, especially portfolio/risk and income analysis. Includes workflow, parameter units, output interpretation, safe error recovery and synthetic example arguments. No network request or account data required. For a simple price question, call get_market directly."""
    return agent_guide.usage_guide()


@mcp.tool(annotations=READ)
def get_market() -> tc.MarketResult:
    """Get current BTC/USD index, inverse perpetual bid/ask/mark, funding, exchange timestamp and source URLs. Use for a simple market/funding question. Funding rates are decimals, not percentages or APR; the 8-hour figure is a snapshot, not promised future funding."""
    return typed_call(tc.MarketResult, market.market_snapshot)


@mcp.tool(annotations=READ)
def get_option_quote(
    instrument_name: tc.OptionName, quantity_btc: tc.QuantityBTC=1.0,
    depth: tc.Depth=20, fee_bps: tc.FeeBps=3.0,
) -> tc.QuoteResult:
    """Fetch one exact inverse BTC option's actual exchange Greeks, native BTC bid/ask/mark, IV and visible depth. Verify shortlisted trades at the requested BTC option notional (not margin). Use net_usd_equivalent from sell_estimate for net credit or buy_estimate for fee-inclusive cost ONLY if fresh_and_open and full_size_available_in_returned_depth are true. USD equivalent = BTC premium at contemporaneous index. No guaranteed fill; no mark-as-bid, no inferred fee discount. If stale/incomplete, retry or report unavailable."""
    return typed_call(tc.QuoteResult, market.get_quote, instrument_name, quantity_btc, depth, fee_bps)


@mcp.tool(annotations=READ)
def scan_options(
    side: tc.Side='both', min_days: tc.MinDays=6.0, max_days: tc.MaxDays=60.0,
    min_otm_pct: tc.OtmPercent=0.0, max_otm_pct: tc.OtmPercent=50.0,
    quantity_btc: tc.QuantityBTC=5.0, limit: tc.ScanLimit=20, fee_bps: tc.FeeBps=3.0,
    sort_by: tc.SortBy='premium_per_day',
) -> tc.ScanResult:
    """Shortlist current inverse BTC puts/calls by exact fractional DTE and percent OTM relative to spot. Example: min_days=6,max_days=35,min_otm_pct=5,max_otm_pct=25. The default quantity is a quote size, not actual holdings. Summary net credit/day and reference-collateral yield are indicative, not depth-verified, account margin, expected return or realized profit. Confirm candidates with get_option_quote. For risk-constrained income, construct explicit trade sets and use screen_income_candidates; do not rank safety by raw premium."""
    return typed_call(tc.ScanResult, market.scan_chain, 'inverse', side, min_days, max_days, min_otm_pct, max_otm_pct, quantity_btc, limit, fee_bps, sort_by)


@mcp.tool(annotations=READ)
def get_iv_rank() -> tc.IVResult:
    """Get BTC DVOL daily IV rank and empirical percentile for 30, 90 and 365 days. Rank = location in min/max range; percentile = share of prior closes strictly below latest. DVOL is broad 30-day annualized implied volatility, not strike IV. The latest candle may be incomplete; missing/flat windows are null. Compare with realized volatility descriptively, not as a trade signal."""
    return typed_call(tc.IVResult, analytics.get_iv_rank)


@mcp.tool(annotations=READ)
def get_realized_volatility() -> tc.RVResult:
    """Get historical annualized BTC/USD realized volatility over 7, 30 and 90 completed-day windows using index log returns. Check coverage and latest sample date; null means unavailable. Backward-looking approximation, not expected future volatility or trading profit."""
    return typed_call(tc.RVResult, analytics.get_realized_volatility)


@mcp.tool(annotations=READ)
def get_options_chain(expiry: tc.Expiry, offset: tc.Offset=0, limit: tc.ChainLimit=100) -> tc.ChainResult:
    """Read every listed inverse BTC call/put strike for a selected UTC expiry YYYY-MM-DD. Follow next_offset until null for complete chain; absent expiry may return available_expiries. Bulk bids and modeled forward deltas are indicative, not actual Greeks or depth. Use get_option_quote to verify exact contracts."""
    return typed_call(tc.ChainResult, analytics.get_options_chain, expiry, offset, limit)


@mcp.tool(annotations=READ)
def get_volatility_surface(
    min_days: tc.MinDays=1.0, max_days: tc.MaxDays=180.0,
    include_strikes: Annotated[bool, Field(description="Include the full strike mark-IV grid if needed; false returns compact term structure and skew.")]=False,
    offset: tc.Offset=0, limit: tc.SurfaceLimit=12,
) -> tc.SurfaceResult:
    """Compare expirations by estimated ATM mark IV and interpolated 10/25-delta put-minus-call skew/butterflies. Positive put-minus-call points mean puts have higher IV. Modeled deltas, no extrapolation or executable bid/ask IV; null is unavailable. Use pagination and optional strike grid. Verify actual exchange Greeks/quotes before execution analysis."""
    return typed_call(tc.SurfaceResult, analytics.get_volatility_surface, min_days, max_days, include_strikes, offset, limit)


@mcp.tool(annotations=READ)
def find_by_delta(
    target_delta: tc.TargetDelta, expiry: tc.Expiry|None=None, min_days: tc.MinDays=6.0,
    max_days: tc.MaxDays=60.0, limit: tc.DeltaLimit=5, verify_count: tc.VerifyCount=8,
    quantity_btc: tc.QuantityBTC=1.0, fee_bps: tc.FeeBps=3.0,
) -> tc.DeltaResult:
    """Find options near signed long-option delta, e.g. -0.20 put or +0.20 call. Uses a bounded model shortlist and verifies actual exchange_delta and requested-size order books; not an exhaustive exact-delta search. Delta is not probability of profit. Check errors, timestamps and full-size estimates, and recheck finalists before comparing portfolios."""
    return typed_call(tc.DeltaResult, analytics.find_by_delta, target_delta, expiry, min_days, max_days, limit, verify_count, quantity_btc, fee_bps)


@mcp.tool(annotations=READ)
def simulate_portfolio(
    balance_btc: tc.BalanceBTC, existing_positions: tc.Positions,
    balance_kind: tc.BalanceKind='cash', margin_type: tc.MarginType='s:pm',
    index_shifts: tc.IndexShifts|None=None,
    include_elp: Annotated[bool, Field(description="Request experimental estimated liquidation shifts; false skips ELP. Empty search is not safety.")]=True,
) -> tc.SimulationResult:
    """Model a supplied hypothetical S:PM BTC portfolio using the experimental Deribit risk API. Signed options in BTC notional, BTC-PERPETUAL in USD notional, negative short. Existing perpetuals require current marked equity. Include all relevant positions; do not assume account holdings. Returns IM/MM, margin balance, spot-only sticky-IV stress and optional ELP. Ratios decimal, *_pct percent; unknown/insolvent never safe. Supplied positions/equity are sent to Deribit; disclose before using actual sensitive inputs. No account access or liquidation guarantee. Use stress_portfolio for joint price/IV shocks."""
    return typed_call(tc.SimulationResult, position_builder.simulate_portfolio, balance_btc, tc.dump_rows(existing_positions), balance_kind, margin_type, index_shifts, include_elp)


@mcp.tool(annotations=READ)
def compare_portfolios(
    balance_btc: tc.BalanceBTC, existing_positions: tc.Positions, candidates: tc.CompareCandidates,
    balance_kind: tc.BalanceKind='cash', margin_type: tc.MarginType='s:pm',
    index_shifts: tc.IndexShifts|None=None, fee_bps: tc.FeeBps=3.,
    include_elp: Annotated[bool, Field(description="Include estimated liquidation shift searches for baseline and alternatives. Disable for a cheaper preliminary comparison.")]=True,
    depth: tc.Depth=20, perp_fee_bps: tc.PerpFeeBps=3.5,
) -> tc.ComparisonResult:
    """Compare 1–4 named independent trade sets against one hypothetical starting portfolio and shared market snapshot; alternatives are not cumulative. Each trade is {instrument_name,amount}, negative sell, positive buy, BTC for options and USD notional for BTC-PERPETUAL. Estimates net entry cash flow and equity after marks/fees (premium is not profit), spot-only margin utilization and optional ELP. Failed candidates contain error; don't rank them. At most eight unique instruments. Use equity with existing perps. Experimental upstream receives modeled positions/equity; no actual account margin, orders or atomic fill guarantee. For combined IV/price screening use screen_income_candidates."""
    return typed_call(tc.ComparisonResult, position_builder.compare_portfolios, balance_btc, tc.dump_rows(existing_positions), tc.dump_rows(candidates), balance_kind, margin_type, index_shifts, fee_bps, include_elp, depth, perp_fee_bps)


@mcp.tool(annotations=READ)
def stress_portfolio(
    balance_btc: tc.BalanceBTC, existing_positions: tc.Positions,
    scenarios: tc.StressScenarios|None=None, balance_kind: tc.BalanceKind='cash',
    include_margin: Annotated[bool, Field(description="True submits synthetic shifted prices/IV/equity to Deribit Position Builder for experimental S:PM margin. False performs local valuation only, with public price retrieval; no portfolio sent to risk API.")]=True,
    include_legs: Annotated[bool, Field(description="Include per-leg modeled marks, IV shifts and BTC mark P&L. False reduces output size.")]=True,
) -> tc.StressResult:
    """Instantaneous joint spot/IV scenarios for supplied hypothetical inverse BTC positions. Each scenario is {index_shift: decimal, iv_shift_points: absolute points}; -0.3,+60 means BTC falls 30% and IV rises 60 points. Zero baseline added. Default scenarios include both downside and upside. Derivative BTC P&L is distinct from total USD equity change (includes BTC collateral). Local inverse pricing; optional experimental margin at synthetic snapshot; no time/funding/liquidation path. Unknown risk is never safe. Use include_margin=false for local-only valuation, not a margin estimate. No account access."""
    return typed_call(tc.StressResult, stress.stress_portfolio, balance_btc, tc.dump_rows(existing_positions), tc.dump_rows(scenarios), balance_kind, include_margin, include_legs)


@mcp.tool(annotations=READ)
def screen_income_candidates(
    balance_btc: tc.BalanceBTC, existing_positions: tc.Positions, candidates: tc.ScreenCandidates,
    balance_kind: tc.BalanceKind='cash', scenarios: tc.ScreenScenarios|None=None,
    max_initial_margin_pct: Annotated[tc.RiskPercent, Field(description="Maximum current initial margin utilization in percent. Default 25 is illustrative, not a validated safe threshold.")]=25.,
    max_stress_maintenance_pct: Annotated[tc.RiskPercent, Field(description="Maximum maintenance utilization across all tested scenarios, in percent. Default 50 is illustrative.")]=50.,
    max_stress_loss_btc: tc.LossBTC|None=None,
    min_elp_distance_pct: Annotated[tc.RiskPercent, Field(description="Optional minimum absolute distance to a returned estimated liquidation shift, in percent. Null disables; empty/no-point search fails if required. Not a liquidation guarantee.")]|None=None,
    fee_bps: tc.FeeBps=3., perp_fee_bps: tc.PerpFeeBps=3.5, depth: tc.Depth=20,
) -> tc.ScreenResult:
    """Evaluate 1–3 explicit independent hypothetical trade sets on shared books. Reject nonpositive net opening cash flow, unknown/insolvent/breached risk, current IM or stressed MM above limits, optional tested BTC loss or ELP-distance violations. Default shocks include -30%/+60 IV, -50%/+100 IV, +50%/+60 IV, zero. Custom scenarios need both directions with rising IV. Rank only passing names by net opening BTC cash flow, not expected return or recurring income. No exhaustive optimizer, no guaranteed safety. If none pass, report rejection reasons instead of relaxing limits. Supply actual requested risk constraints; do not infer them from defaults. No account access; modeled inputs sent upstream."""
    return typed_call(tc.ScreenResult, stress.screen_income_candidates, balance_btc, tc.dump_rows(existing_positions), tc.dump_rows(candidates), balance_kind, tc.dump_rows(scenarios), max_initial_margin_pct, max_stress_maintenance_pct, max_stress_loss_btc, min_elp_distance_pct, fee_bps, perp_fee_bps, depth)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stdio', action='store_true', help='Use stdio transport for private tunnel or local client')
    args = parser.parse_args()
    mcp.run(transport='stdio' if args.stdio else 'streamable-http')
