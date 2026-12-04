"""Agent-facing documentation, available via MCP without reading GitHub."""
from tool_contracts import GuideResult

VERSION = '0.4.0'
SERVER_INSTRUCTIONS = (
    "Deribit Live is read-only production market research for BTC inverse options and BTC-PERPETUAL; "
    "experimental risk tools support segregated portfolio margin (S:PM) only. No account access or orders. "
    "For an unfamiliar or multi-tool task use get_usage_guide; for simple prices use get_market directly. "
    "For income research: establish market/IV context; shortlist with scan_options or find_by_delta; "
    "verify requested-size bids/asks and freshness with get_option_quote; compare hypothetical trades and "
    "stress price AND IV with compare_portfolios, stress_portfolio or screen_income_candidates. "
    "These tools evaluate explicit candidates, not an exhaustive optimizer. Do not equate opening premium "
    "with profit, or annualized premium with expected return. Report native BTC amounts, USD-equivalent "
    "conversion basis, exchange timestamps, depth, fees, risk limits and source URLs. "
    "Option quantities are BTC notional; BTC-PERPETUAL quantities are signed USD notional. "
    "Do not infer a user's balance, open positions, fee tier or risk budget from examples/defaults. "
    "Ask for missing material inputs or clearly label a synthetic example. Equity includes marked P&L; "
    "existing perps require equity input. Include all relevant positions when modeling account risk. "
    "Only positive verified full-size book estimates may be described as hypothetical fills; no guaranteed "
    "execution. Unknown/stale data, insufficient depth, insolvency or rejected candidates never imply safety. "
    "Position Builder is experimental, not actual account margin or a liquidation guarantee. "
    "Portfolio amounts/equity are sent to Deribit for upstream margin simulations; disclose this before "
    "using actual sensitive portfolio data, and use local-only stress valuation if appropriate. "
    "Never send credentials or account identifiers. Split expensive requests into small sequential batches."
)


def usage_guide():
    return GuideResult.model_validate({
        'version': VERSION,
        'scope': 'Read-only BTC inverse options and perpetual market data; hypothetical S:PM risk. No account reads, trades, withdrawals, credentials, or live trading permissions.',
        'workflow': [
            {'purpose':'Simple market price, funding or one option quote','tools':['get_market','get_option_quote'],
             'instructions':'Use only the relevant call. Discover currently listed option names with get_options_chain or scan_options if needed. Do not infer a future funding rate from a snapshot.'},
            {'purpose':'Historical and relative volatility context','tools':['get_iv_rank','get_realized_volatility','get_volatility_surface'],
             'instructions':'Compare DVOL and realized volatility descriptively; IV rank and percentile are different. Inspect expiration-specific skew and term structure; high IV does not establish a profitable short-volatility strategy.'},
            {'purpose':'Discover and compare candidate contracts','tools':['scan_options','get_options_chain','find_by_delta'],
             'instructions':'Use current expiries, explicit DTE bounds and spot OTM percentages. Delta search verifies a bounded shortlist of exchange Greeks; it is not exhaustive. A next-Friday expiry may be less than seven full days away. Paginate chains as needed.'},
            {'purpose':'Validate execution and entry costs','tools':['get_option_quote'],
             'instructions':'Use requested BTC option notional. Require fresh_and_open and full_size_available_in_returned_depth before quoting full-size net credit/cost. Recheck old or sequential snapshots. Never use mark as an executable bid or ask.'},
            {'purpose':'Compare candidate portfolios','tools':['simulate_portfolio','compare_portfolios'],
             'instructions':'Use the supplied hypothetical BTC balance, correct cash/equity basis and complete relevant existing positions; candidates are independent changes to the same baseline. Perps use signed USD notional. Use explicit fee assumptions. Treat ELP as experimental.'},
            {'purpose':'Joint downside and upside stress; rank candidates','tools':['stress_portfolio','screen_income_candidates'],
             'instructions':'Evaluate both price directions and higher IV, a BTC loss budget if supplied, current IM and stressed MM. Include baseline. The screen ranks only supplied alternatives by opening cash flow, not expected profit or guaranteed income. Do not loosen a risk limit to force a target.'},
        ],
        'units_and_inputs': [
            'Use exact active instrument names. An example ticker/date may be expired; discover real listings rather than inventing a contract.',
            'Option quantity is underlying BTC notional, not BTC margin. For signed option positions/trades, negative sells/shorts, positive buys/longs; 0.1 BTC increments. BTC-PERPETUAL signed amount is USD notional, $10 increments; +10000 means a $10,000 long, not 10,000 BTC.',
            'Balance is BTC. cash means cash balance including option premiums before signed option marks; equity means current marked equity. Existing perpetuals require equity including futures P&L. Supply [] for existing positions only for a genuinely empty or explicitly synthetic portfolio.',
            'DTE is fractional days. Expiry is YYYY-MM-DD UTC. OTM distance and margin caps use percent (10 means 10%). Target delta is signed long-option Greek, -0.20 for puts, +0.20 for calls.',
            'Index-shock inputs are decimal fractions (-0.30 = -30%); scenario outputs use percent (-30). IV shocks are absolute vol points (+60 changes 80% to 140%). Fee bps: 3 = 0.03%, not 3%.',
            'Maximum eight unique instruments across a shared snapshot. Up to four portfolio comparison candidates, three income candidates and 12 candidate/scenario valuations including baseline zero. Candidate names must be distinct; aggregate duplicate instruments within a trade set.',
            'Defaults are convenience values, not the user’s actual preferences or validated safe limits. For income screening default IM cap is 25%, stressed MM cap 50%; BTC loss and ELP distance limits are disabled unless explicitly supplied. Custom screen scenarios require downside AND upside price shocks with higher IV.',
        ],
        'interpreting_results': [
            'All BTC premiums use native units; USD equivalents are snapshot conversions, not the future dollar value of BTC received. For a full-size sell, native net credit = net_usd_equivalent / contemporaneous index_price. Sell and buy estimates represent credit and cost respectively, not realized P&L.',
            'A positive net_premium_cash_flow_btc is signed entry cash flow after estimated fees, not instant profit. Account equity also changes with signed option marks and immediate perpetual P&L. Perpetual notional is not premium.',
            'fully_funded_collateral_usd in scan_options is a strike-notional (puts) or spot-notional (calls) reference, not actual S:PM margin or BTC required. Summary rows are indicative, not depth-verified. Compare premium per day only as a screening metric.',
            'IV rank uses observed high/low; percentile counts prior closes strictly below latest. DVOL is broad 30-day implied volatility; a daily candle may be incomplete. Realized volatility uses completed index samples. Null/insufficient windows are unavailable.',
            'model_forward_delta is estimated; exchange_delta/greeks.delta are the actual exchange long-option Greeks. Neither equals probability of profit. Surface skew is put IV minus call IV in absolute points, not tradable bid/ask IV.',
            'initial_margin_ratio / maintenance_margin_ratio are decimal utilization ratios; *_pct fields are percentages. maintenance_headroom_usd is modeled remaining buffer. Below maintenance limit means a tested modeled observation only, not a guarantee of safe trading.',
            'Risk status unknown or margin_not_evaluated is not safe; insolvent or maintenance_breach is a failure. Null fields are unavailable, never zero. Empty ELP means no point found by the experimental search, not immunity to liquidation.',
            'Stress derivative_mark_pnl_btc is derivative mark-to-market change in BTC. total_equity_change_usd includes the changing USD value of BTC collateral. Loss budget in screen_income_candidates is in BTC and includes entry costs; it is not a guarantee against losses outside tested shocks.',
            'ranked_passing_names lists only supplied trade sets that passed all requested tests. An empty list is valid. Never claim these are globally optimal trades, guaranteed fills or assured realized returns.',
        ],
        'error_recovery': [
            'Missing or expired contract: get_options_chain or scan_options to discover current names; do not substitute another strike silently. Follow next_offset until null if full chain is requested.',
            'Stale or non-open quote / insufficient depth: request a fresh quote at the required size, optionally larger depth (max 50). If still unavailable, report it; never extrapolate a full-size fill from a small bid.',
            'Partial scan errors or empty rows: report unavailable coverage; adjust filters only if consistent with the request. If exact DTE excludes a next-Friday weekly, use a fractional-day lower bound and label it.',
            'Busy, work-budget exhaustion or asynchronous snapshot errors: retry sequentially with fewer instruments/candidates/scenarios. Do not run multiple expensive requests in parallel; the server has two active operation slots and a cooperative 45-second work budget.',
            'Upstream margin errors, unknown ratios, nonpositive equity, or rejected candidates: report the reason. Do not substitute a theoretical margin or relabel a failed trade safe. If appropriate offer local-only stress valuation with include_margin=false, clearly without margin/ELP results.',
            'If portfolio inputs are missing, do not claim account-level analysis. Ask for the needed hypothetical balance/positions and basis, or label an illustrative assumption. Do not invent personal holdings, fee tiers or acceptable risk.',
        ],
        'examples': [
            {'purpose':'Current market and funding','tool':'get_market','arguments':{},'note':'One call is sufficient.'},
            {'purpose':'Screen next-week to monthly OTM puts','tool':'scan_options','arguments':{'side':'put','min_days':6,'max_days':35,'min_otm_pct':5,'max_otm_pct':25,'quantity_btc':1,'limit':5},'note':'Illustrative 1 BTC notional, not collateral; verify shortlisted books.'},
            {'purpose':'Compare approximately 20-delta puts','tool':'find_by_delta','arguments':{'target_delta':-.2,'min_days':6,'max_days':35,'quantity_btc':1,'limit':3,'verify_count':5},'note':'Use actual exchange_delta for verified rows.'},
            {'purpose':'Model a synthetic perpetual position','tool':'simulate_portfolio','arguments':{'balance_btc':2,'balance_kind':'equity','existing_positions':[{'instrument_name':'BTC-PERPETUAL','amount':10000}],'margin_type':'s:pm','index_shifts':[-.3,0,.5]},'note':'Hypothetical 2 BTC equity and $10,000 USD notional; values sent upstream.'},
            {'purpose':'Local-only joint shock for hypothetical short put','tool':'stress_portfolio','arguments':{'balance_btc':2,'balance_kind':'equity','existing_positions':[{'instrument_name':'BTC-25DEC26-45000-P','amount':-.1}],'scenarios':[{'index_shift':-.3,'iv_shift_points':60},{'index_shift':.5,'iv_shift_points':60}],'include_margin':False},'note':'Example instrument may be expired; replace with live name. No upstream margin submission, no margin safety conclusion.'},
            {'purpose':'Screen two explicit hypothetical short-put sizes','tool':'screen_income_candidates','arguments':{'balance_btc':2,'balance_kind':'equity','existing_positions':[],'candidates':[{'name':'synthetic small','trades':[{'instrument_name':'BTC-25DEC26-45000-P','amount':-.1}]},{'name':'synthetic larger','trades':[{'instrument_name':'BTC-25DEC26-45000-P','amount':-.5}]}],'max_initial_margin_pct':25,'max_stress_maintenance_pct':50,'max_stress_loss_btc':.1},'note':'Illustrative thresholds, not a recommendation. Replace example with active contract. Upstream sends modeled amounts/equity.'},
        ],
        'limitations': [
            'Market data are on-demand REST snapshots, not streaming or guaranteed executable prices.',
            'Only inverse BTC options and BTC-PERPETUAL are supported for hypothetical portfolios. Only S:PM. No dated futures, linear options, other assets, account positions, orders or other liabilities modeled.',
            'Margin/ELP are experimental Position Builder outputs. Spot-only shifts use sticky-strike IV and fixed basis; joint stress uses local inverse option revaluation and synthetic shifted tickers. No future-time, funding, liquidation path or probability model.',
            'Estimated fees are not actual account fee tiers; delivery fees, taxes, conversion costs and future funding excluded. Multi-leg fills are not atomic.',
            'Only explicitly supplied candidates are risk-screened; no exhaustive optimizer. Do not infer expected returns from premium or stress scenarios.',
            'The public MCP service is not authenticated. No identifiers, credentials or sensitive actual positions should be supplied without understanding data handling. Margin calls transmit modeled positions/equity to Deribit; local-only stress still fetches public prices.',
        ],
    })
