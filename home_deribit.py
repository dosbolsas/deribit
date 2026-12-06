"""Reviewed Deribit module for the authenticated Home MCP gateway.

Importing the module does not read accounts or start either original server.
Only these explicit read-only operations may be registered.
"""
import server as live
import private_server as private

MODULE = {
    'id': 'deribit',
    'version': '0.5.0',
    'description': 'BTC inverse market data, actual private account reads, and experimental segregated portfolio margin analytics.',
    'keywords': ['bitcoin', 'btc', 'deribit', 'options', 'portfolio', 'margin', 'income', 'hedging', 'volatility'],
    'permissions': 'Read-only; no orders, transfers, withdrawals, credentials, or account changes.',
}

# function, category, search aliases, data policy
OPERATIONS = (
    (private.get_account_snapshot, 'account', 'my portfolio my balance holdings current exposure equity margin positions', 'Private BTC account reads; never send returned data upstream without explicit permission.'),
    (private.get_account_summary, 'account', 'my balance equity available funds collateral initial maintenance margin utilisation greeks', 'Private BTC account reads.'),
    (private.get_account_positions, 'account', 'my positions open holdings contracts signed size exposure greeks', 'Private BTC account reads.'),
    (live.get_market, 'market', 'btc price spot index perpetual funding market now', 'Public market data only.'),
    (live.get_option_quote, 'market', 'quote order book bid ask executable liquidity depth fee premium option greeks', 'Public market data only; fills are estimates.'),
    (live.scan_options, 'market', 'find options shortlist put call premium income dte otm', 'Public indicative market data; verify depth.'),
    (live.get_options_chain, 'market', 'expiry expiration strikes calls puts chain', 'Public market data; paginated.'),
    (live.find_by_delta, 'market', 'find delta option probability shortlist put call', 'Public market data; delta is not probability of profit.'),
    (live.get_iv_rank, 'volatility', 'iv rank percentile dvol implied volatility expensive cheap', 'Public historical market data.'),
    (live.get_realized_volatility, 'volatility', 'realised realized historical volatility rv', 'Public historical market data.'),
    (live.get_volatility_surface, 'volatility', 'iv skew term structure butterfly surface expiration', 'Public modeled market data.'),
    (live.simulate_portfolio, 'risk', 'simulate hypothetical margin liquidation portfolio equity', 'Experimental upstream risk API receives supplied equity and positions; explicit permission before using real holdings.'),
    (live.compare_portfolios, 'risk', 'compare hedge trade adjustment candidate add close risk net premium', 'Experimental upstream risk API receives supplied equity and positions; explicit permission before using real holdings.'),
    (live.stress_portfolio, 'risk', 'stress shock crash rally price iv downside upside scenarios', 'Set include_margin=false for local valuation. True sends supplied portfolio to the experimental upstream risk API; explicit permission before real holdings.'),
    (live.screen_income_candidates, 'risk', 'income screen cash flow candidate trades downside upside risk budget premium', 'Experimental upstream risk API receives supplied equity and positions; explicit permission before using real holdings.'),
)

WORKFLOWS = {
    'market_overview': {
        'purpose': 'Understand live BTC market and relative volatility.',
        'steps': [
            ('get_market', 'Get the current index, perpetual and funding snapshot.'),
            ('get_iv_rank', 'Use IV rank and percentile for descriptive context if relevant.'),
            ('get_realized_volatility', 'Compare completed historical windows.'),
            ('get_volatility_surface', 'Inspect term structure/skew for the relevant expiries.'),
        ],
    },
    'portfolio_review': {
        'purpose': 'Answer questions about my portfolio, holdings, balance, margin or current exposure.',
        'steps': [
            ('get_account_snapshot', 'Fetch actual account data first; do not ask the user to copy balances or positions. Use narrower account tools when only one is required.'),
            ('get_market', 'Add live price/funding context when relevant.'),
            ('get_option_quote', 'Refresh relevant contract marks, depth and Greeks if needed; avoid treating marks as executable prices.'),
            ('stress_portfolio', 'For requested stress tests, use the validated mapping in get_usage_guide, include_margin=false by default, and distinguish modeled losses from actual exchange margin. Do not send real holdings upstream without explicit permission.'),
        ],
    },
    'income_research': {
        'purpose': 'Find and assess possible option income or hedges for an existing portfolio.',
        'steps': [
            ('get_account_snapshot', 'For a personal account question, read actual equity and all positions. Check scope, margin model and unsupported instruments.'),
            ('get_volatility_surface', 'Assess expiration-specific IV/skew. Get market, IV rank and realized volatility as needed.'),
            ('scan_options', 'Shortlist active contracts; use find_by_delta for delta targets. Never treat default size as actual holdings.'),
            ('get_option_quote', 'Check requested-size depth, fees, freshness and native net premium on each finalist.'),
            ('screen_income_candidates', 'Only after explicit permission to send actual portfolio inputs upstream, validate complete S:PM inputs and compare explicit trade sets under both price directions and rising IV. Otherwise describe candidate prices and local-only valuation.'),
        ],
    },
    'hypothetical_risk': {
        'purpose': 'Compare hypothetical trades or price/IV stress without assuming the user holds the example portfolio.',
        'steps': [
            ('simulate_portfolio', 'Use explicit synthetic or supplied starting equity/positions; model spot-only scenarios.'),
            ('compare_portfolios', 'Compare independent additions or closures; verify fee and fill assumptions.'),
            ('stress_portfolio', 'Use joint spot/IV scenarios; include_margin=false for local valuation only.'),
        ],
    },
}

HANDOFF = [
    'Use actual snapshot summary.equity_btc as balance_btc with balance_kind=equity. Equity already includes signed option marks and futures P&L; never add them again.',
    'Map every nonzero position instrument_name to instrument_name and signed_amount to amount. Confirm BTC_option for inverse options and USD_notional for BTC-PERPETUAL. Negative is short, positive long.',
    'Verify segregated_pm / S:PM, no cross collateral, and no unsupported instruments before using the hypothetical S:PM engines. Never silently omit dated futures or other positions. The account snapshot excludes open-order inventory and may omit liabilities; flag these limitations.',
    'Actual account IM/MM and utilization are exchange-reported current metrics. Position Builder estimates are hypothetical; they are not actual account margin or a liquidation guarantee.',
    'Do not forward actual private equity/position quantities to the public plugin or experimental Deribit risk API without explicit user permission and explaining what is transmitted. Prefer local-only stress when upstream margin is unnecessary. The authenticated gateway does not need the public plugin to perform its operations.',
]
