"""MCP contracts for Deribit Live. Validation and documentation, not pricing."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

import position_builder as pb

# Input constraints mirror the existing engine. Keep top-level argument names stable.
OPTION_PATTERN = r'^BTC-\d{1,2}[A-Z]{3}\d{2}-\d+(?:D\d+)?-[CP]$'
POSITION_PATTERN = r'^(?:BTC-PERPETUAL|BTC-\d{1,2}[A-Z]{3}\d{2}-\d+(?:D\d+)?-[CP])$'
OptionName = Annotated[str, Field(pattern=OPTION_PATTERN, description="Exact currently listed inverse BTC option name, e.g. BTC-25DEC26-45000-P. Example only; discover live listings before quoting. Not BTC_USDC or BTC-PERPETUAL.")]
PositionName = Annotated[str, Field(pattern=POSITION_PATTERN, description="Exact inverse BTC option name or BTC-PERPETUAL. Discover active option names first.")]
QuantityBTC = Annotated[float, Field(strict=True, gt=0, le=1000, allow_inf_nan=False, description="Positive underlying BTC option notional to quote, not BTC margin/equity. Check instrument order increments; quote estimates do not submit orders.")]
FeeBps = Annotated[float, Field(strict=True, ge=0, le=10, allow_inf_nan=False, description="Assumed option fee in basis points of underlying notional (3 = 0.03%). Premium fee cap applied by engine; no VIP or maker discount inferred.")]
PerpFeeBps = Annotated[float, Field(strict=True, ge=0, le=10, allow_inf_nan=False, description="Assumed inverse perpetual execution fee in bps (3.5 = 0.035%). Verify actual fee tier.")]
Depth = Annotated[int, Field(strict=True, ge=1, le=50, description="Number of visible bid/ask price levels requested per order book (not BTC amount).")]
MinDays = Annotated[float, Field(strict=True, ge=0, le=730, allow_inf_nan=False, description="Minimum exact fractional days to expiry, inclusive. For next-Friday weeklies use about 6 days if already Friday after 08:00 UTC.")]
MaxDays = Annotated[float, Field(strict=True, ge=0, le=730, allow_inf_nan=False, description="Maximum exact fractional days to expiry, inclusive; must be >= min_days.")]
OtmPercent = Annotated[float, Field(strict=True, ge=0, le=1000, allow_inf_nan=False, description="Distance out of the money in percent of spot (10 = 10%, not 0.10). Not delta.")]
Offset = Annotated[int, Field(strict=True, ge=0, description="Pagination offset; start at 0, then use returned next_offset. Separate calls refresh market snapshots.")]
ScanLimit = Annotated[int, Field(strict=True, ge=1, le=60, description="Maximum number of indicative option rows to return, not number of contracts.")]
ChainLimit = Annotated[int, Field(strict=True, ge=1, le=100, description="Maximum number of paired strikes per page. Follow next_offset to retrieve the rest.")]
SurfaceLimit = Annotated[int, Field(strict=True, ge=1, le=20, description="Maximum number of expirations per page. Follow next_offset for additional expiries.")]
DeltaLimit = Annotated[int, Field(strict=True, ge=1, le=10, description="Maximum verified results to return; must be <= verify_count.")]
VerifyCount = Annotated[int, Field(strict=True, ge=1, le=10, description="Number of model-shortlisted instruments to check against actual exchange Greeks/depth, maximum 10. Not exhaustive.")]
TargetDelta = Annotated[float, Field(strict=True, ge=-.99, le=.99, allow_inf_nan=False, description="Signed long-option delta: -0.20 for a 20-delta put, +0.20 for a call. Absolute value must be 0.01–0.99; not a probability."), AfterValidator(lambda x: _delta(x))]
BalanceBTC = Annotated[float, Field(strict=True, ge=-1000, le=1000, allow_inf_nan=False, description="Hypothetical BTC cash balance or current marked equity according to balance_kind; not the entire user's holdings unless explicitly specified. Must imply positive starting equity.")]
BalanceKind = Annotated[Literal['cash','equity'], Field(description="cash: wallet cash including received premiums, before signed option marks; equity: already marked equity, do not add marks again. Existing BTC-PERPETUAL requires equity including all futures P&L.")]
MarginType = Annotated[Literal['s:pm'], Field(description="Segregated BTC portfolio margin only. Other margin models intentionally unsupported.")]
IndexShift = Annotated[float, Field(strict=True, ge=-.99, le=5., allow_inf_nan=False, description="Decimal index-price change: -0.30 = -30%, +0.50 = +50%; zero included automatically.")]
IndexShifts = Annotated[list[IndexShift], Field(min_length=1, max_length=31, description="Distinct instantaneous price shifts; sticky-strike IV, fixed basis. Omit for engine defaults; zero added automatically.")]
RiskPercent = Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False, description="Percentage, not decimal ratio (25 = 25%).")]
LossBTC = Annotated[float, Field(strict=True, ge=0, le=1000, allow_inf_nan=False, description="Maximum tested loss in BTC equity including entry costs relative to the starting portfolio; not USD loss, and not a bound on all possible outcomes.")]
Side = Annotated[Literal['put','call','both'], Field(description="Option type to screen; both includes calls and puts.")]
SortBy = Annotated[Literal['premium_per_day','collateral_yield_per_day','premium'], Field(description="Rank indicative opening credit per BTC/day, percentage of fully funded reference capital/day, or absolute opening credit. None ranks expected return or safety.")]


def _delta(value):
    if abs(value) < .01:
        raise ValueError('Absolute target_delta must be at least 0.01.')
    return value


def _expiry(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError('Use expiry YYYY-MM-DD in UTC.')
    return value


Expiry = Annotated[str, Field(pattern=r'^\d{4}-\d{2}-\d{2}$', description="Expiry UTC date YYYY-MM-DD, not instrument date code. BTC options normally expire at 08:00 UTC. Use a currently listed date."), AfterValidator(_expiry)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Position(InputModel):
    """Signed position/trade. Negative = short or sell; positive = long or buy."""
    instrument_name: PositionName
    amount: Annotated[float, Field(strict=True, allow_inf_nan=False, description="Signed nonzero quantity. BTC options: BTC option notional, 0.1 BTC increments, abs <= 1000. BTC-PERPETUAL: USD notional, $10 increments, abs <= 10,000,000. Negative short/sell; positive long/buy.")]

    @model_validator(mode='after')
    def check_units(self):
        pb.positions_map([self.model_dump()])
        return self

    model_config = ConfigDict(json_schema_extra={'examples': [
        {'instrument_name':'BTC-25DEC26-45000-P','amount':-1.0},
        {'instrument_name':'BTC-PERPETUAL','amount':10000.0},
    ]})


Positions = Annotated[list[Position], Field(max_length=8, description="All relevant existing BTC positions; [] only when genuinely empty or explicitly modeling an empty portfolio. Aggregate duplicate instruments; omit zero positions.")]
Trades = Annotated[list[Position], Field(min_length=1, max_length=8, description="Signed changes to the same original portfolio, not resulting positions. Aggregate duplicate instruments.")]


class Candidate(InputModel):
    """One independent hypothetical trade set; alternatives are not cumulative."""
    name: Annotated[str, Field(min_length=1, max_length=100, description="Distinct short synthetic scenario label; no account identifiers.")]
    trades: Trades


CompareCandidates = Annotated[list[Candidate], Field(min_length=1, max_length=4, description="1–4 named independent trade sets. At most eight unique instruments across existing positions and candidates.")]
ScreenCandidates = Annotated[list[Candidate], Field(min_length=1, max_length=3, description="1–3 explicit candidate trade sets to screen. At most eight unique instruments and 12 candidate/scenario valuations including zero shocks.")]


class Shock(InputModel):
    """Instantaneous joint price and absolute volatility shock."""
    index_shift: Annotated[float, Field(strict=True, ge=-.95, le=5, allow_inf_nan=False, description="Decimal spot move, e.g. -0.3 for a 30% crash, +0.5 for a 50% rally.")]
    iv_shift_points: Annotated[float, Field(strict=True, ge=-300, le=300, allow_inf_nan=False, description="Absolute IV percentage points, e.g. +60 turns 80% IV into 140%; not 60% relative. 1% shocked IV floor.")]


StressScenarios = Annotated[list[Shock], Field(min_length=1, max_length=8, description="Distinct joint spot/IV scenarios. Baseline zero/zero is automatically included. Omit to use default crash and rally scenarios.")]
ScreenScenarios = Annotated[list[Shock], Field(min_length=1, max_length=4, description="Distinct scenarios including at least one downside and one upside price move, both with positive IV shocks. Zero is added. At most 12 candidate/scenario valuations total.")]


def dump_rows(rows):
    return [row.model_dump(mode='python') for row in rows] if rows is not None else None


# Output models retain all engine keys (including future additive fields).
# Required keys protect against accidentally reporting an incomplete success.
# Optional/null means unavailable, not zero or safe. Units are in field names
# and descriptions; no financial computations occur here.
class Output(BaseModel):
    model_config = ConfigDict(extra='allow', allow_inf_nan=False)


class Index(Output):
    index_name: str
    price: float = Field(description="BTC/USD index price in USD per BTC.")
    retrieved_at_utc: str
    source_url: str


class Perpetual(Output):
    instrument_name: str | None
    state: str | None
    best_bid_price: float | None = Field(description="USD/BTC bid; null if unavailable.")
    best_ask_price: float | None
    mark_price: float | None
    index_price: float | None
    current_funding: float | None = Field(description="Current funding rate as decimal; -0.0003 = -0.03%. Negative generally means shorts pay longs; variable.")
    funding_8h: float | None = Field(description="Reported eight-hour funding rate as decimal, not APR or guaranteed future funding.")
    open_interest: float | None = Field(description="Inverse perpetual open interest in USD notional, not BTC option contracts.")
    stats: dict | None


class MarketResult(Output):
    source: str
    index: Index
    perpetual: Perpetual
    exchange_timestamp_utc: str | None
    retrieved_at_utc: str
    source_url: str
    note: str


class FillEstimate(Output):
    """Visible-book hypothetical fill, not a live order or guaranteed execution."""
    requested_btc: float
    displayed_fill_btc: float
    full_size_available_in_returned_depth: bool = Field(description="Only true permits a full-size credit/cost estimate. Depth may change.")
    vwap_native_per_btc: float | None = Field(description="Average BTC premium per 1 BTC option notional; may describe a partial fill.")
    gross_usd_equivalent: float | None = Field(description="Full-size gross USD equivalent at contemporaneous index; null if insufficient depth.")
    estimated_fee_usd_equivalent: float | None
    net_usd_equivalent: float | None = Field(description="Sell: credit minus fees. Buy: cost plus fees, a positive cost. Null for incomplete depth; not P&L.")
    partial_gross_usd_equivalent: float | None
    displayed_depth_btc: float


class Greeks(Output):
    delta: float | None = Field(default=None, description="Exchange-reported long-option delta, not signed position delta or probability of profit.")
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    rho: float | None = None


class Book(Output):
    bids_native_price_and_btc_amount: list[tuple[float,float]] = Field(description="Levels [BTC premium per 1 BTC contract, available BTC option notional].")
    asks_native_price_and_btc_amount: list[tuple[float,float]]


class FeeAssumptions(Output):
    assumed_taker_bps: float
    fee_cap_fraction_of_premium: float


class QuoteResult(Output):
    source: str
    instrument: str
    chain: Literal['inverse']
    premium_currency: Literal['BTC']
    index_price: float = Field(description="Contemporaneous USD/BTC conversion rate.")
    forward_price: float | None
    state: str | None
    exchange_timestamp_utc: str | None
    retrieved_at_utc: str
    age_seconds: float | None
    fresh_and_open: bool = Field(description="False means do not describe the quote as executable; fill estimates are null.")
    depth_limit_levels: int
    bid_native_per_btc: float | None
    ask_native_per_btc: float | None
    bid_usd_equivalent_per_btc: float | None
    ask_usd_equivalent_per_btc: float | None
    best_bid_amount_btc: float | None
    best_ask_amount_btc: float | None
    mark_native_per_btc: float | None
    mark_iv_pct: float | None
    bid_iv_pct: float | None
    ask_iv_pct: float | None
    greeks: Greeks | None
    order_book: Book
    fees: FeeAssumptions
    sell_estimate: FillEstimate | None
    buy_estimate: FillEstimate | None
    source_url: str
    note: str
    warning: str | None = None


class ScanRow(Output):
    instrument: str
    chain: Literal['inverse']
    side: Literal['put','call']
    strike: float
    expiry_utc: str
    days_to_expiry: float
    otm_pct_spot: float
    bid_native_per_btc: float
    ask_native_per_btc: float | None
    indicative_net_credit_usd_for_requested_size: float = Field(description="Best summary bid times requested size minus estimated opening fee. Depth not verified.")
    net_credit_per_btc_per_day_usd: float
    net_premium_pct_funded_collateral_per_day: float = Field(description="Opening credit divided by economic funded reference and days; not expected yield.")
    fully_funded_collateral_usd: float = Field(description="Strike x quantity for puts, spot x quantity for calls; NOT S:PM margin or BTC needed.")
    mark_iv_pct: float | None
    minimum_order_btc: float | None
    open_interest: float | None
    summary_creation_timestamp_utc: str | None
    retrieved_at_utc: str


class ScanResult(Output):
    source: str
    indexes: dict[str,Index]
    quantity_btc: float
    assumed_taker_fee_bps: float
    ranking: str
    matched_count: int
    rows: list[ScanRow]
    errors: dict[str,str]
    source_urls: list[str]
    retrieved_at_utc: str
    warning: str


class IVWindow(Output):
    observations: int
    expected_observations: int
    coverage_pct: float
    low_iv: float | None = None
    high_iv: float | None = None
    mean_iv: float | None = None
    iv_rank_pct: float | None = Field(description="Position within observed min/max including latest; null for flat or insufficient data.")
    iv_percentile_pct: float | None = Field(description="Share of prior daily closes strictly below latest; not the same as IV rank.")
    warning: str | None = None


class IVResult(Output):
    latest_dvol_index_points: float = Field(description="Broad 30-day annualized implied volatility in percent points; not strike IV.")
    latest_candle_timestamp_utc: str
    latest_candle_may_be_incomplete: bool
    windows_days: dict[str,IVWindow]
    retrieved_at_utc: str
    source_urls: list[str]
    method: str


class RVWindow(Output):
    price_samples: int
    required_samples: int
    annualized_rv_pct: float | None = Field(description="Backward-looking annualized log-return volatility in percent; null for incomplete/stale windows.")
    start_utc: str | None = None
    end_utc: str | None = None
    warning: str | None = None


class RVResult(Output):
    windows_days: dict[str,RVWindow]
    latest_sample_utc: str
    retrieved_at_utc: str
    source_url: str
    sample_utc_offset_seconds: float
    method: str


class ChainMeta(Output):
    index: Index
    retrieved_at_utc: str
    source_urls: list[str]
    note: str


class ChainLeg(Output):
    instrument: str
    expiry_utc: str
    days_to_expiry: float
    strike: float
    side: Literal['put','call']
    forward_price: float | None
    mark_iv_pct: float | None
    model_forward_delta: float | None = Field(description="Estimated forward delta using mark IV, NOT exchange delta.")
    bid_btc_per_contract: float | None
    ask_btc_per_contract: float | None
    mark_btc_per_contract: float | None
    bid_usd_equivalent: float | None
    ask_usd_equivalent: float | None
    open_interest: float | None
    volume: float | None
    summary_timestamp_utc: str | None
    summary_age_seconds: float | None
    summary_fresh: bool


class ChainStrike(Output):
    expiry_utc: str
    strike: float
    put: ChainLeg | None
    call: ChainLeg | None


class ChainResult(ChainMeta):
    expiry_date: str
    total_strikes: int
    offset: int | None = None
    next_offset: int | None = Field(description="Use for next page; null means finished.")
    rows: list[ChainStrike]
    available_expiries: list[str] | None = Field(default=None, description="Returned when no matching listed expiry; choose a current date.")


class SurfaceMark(Output):
    strike: float
    side: Literal['put','call']
    mark_iv_pct: float | None
    model_forward_delta: float | None
    summary_fresh: bool


class SurfaceExpiry(Output):
    expiry_utc: str
    days_to_expiry: float
    atm_iv_pct: float | None
    eligible_otm_marks: int
    listed_options: int
    put_10d_iv_pct: float | None
    call_10d_iv_pct: float | None
    put_minus_call_10d_iv_points: float | None = Field(description="Positive means 10-delta put mark IV exceeds call IV, in vol points.")
    butterfly_10d_iv_points: float | None
    put_25d_iv_pct: float | None
    call_25d_iv_pct: float | None
    put_minus_call_25d_iv_points: float | None = Field(description="Positive means 25-delta put mark IV exceeds call IV, in vol points.")
    butterfly_25d_iv_points: float | None
    marks: list[SurfaceMark] | None = None


class SurfaceResult(ChainMeta):
    total_expiries: int
    next_offset: int | None
    expiries: list[SurfaceExpiry]
    method: str


class DeltaRow(Output):
    instrument: str
    strike: float
    expiry_utc: str
    model_forward_delta: float
    exchange_delta: float = Field(description="Actual exchange long-option Greek, verified for this shortlist.")
    delta_distance: float
    mark_iv_pct: float | None
    greeks: Greeks
    bid_btc_per_contract: float | None
    ask_btc_per_contract: float | None
    index_price: float
    sell_estimate: FillEstimate | None
    buy_estimate: FillEstimate | None
    exchange_timestamp_utc: str
    source_url: str


class DeltaResult(ChainMeta):
    target_delta: float
    eligible_model_candidates: int
    shortlisted: int
    verified_count: int
    rows: list[DeltaRow]
    errors: dict[str,str]
    completed_at_utc: str
    method: str


RiskStatus = Literal['below_maintenance_limit','maintenance_breach','insolvent','unknown','margin_not_evaluated']


class RiskFields(Output):
    """An experimental scenario classification, never a guarantee of safety."""
    risk_status: RiskStatus = Field(description="below_maintenance_limit is only a modeled observation. Unknown, margin_not_evaluated and insolvent must never be treated as passing.")
    maintenance_limit_reached: bool | None = Field(description="True = maintenance breach or insolvency; null = unknown/not evaluated.")
    initial_margin_pct: float | None = Field(description="IM utilization percent (25 = 25%), null if undefined/unavailable.")
    maintenance_margin_pct: float | None = Field(description="MM utilization percent (100 = threshold), null if undefined/unavailable.")
    initial_margin_usd: float | None = None
    maintenance_margin_usd: float | None = None
    margin_balance_usd: float | None = None
    maintenance_headroom_usd: float | None = None


class PriceRiskRow(RiskFields):
    index_shift_pct: float = Field(description="Percent move, e.g. -30 = -30%; input shifts were decimals.")
    approx_index_usd: float
    initial_margin_ratio: float | None = Field(description="Decimal utilization ratio; 0.25 = 25%.")
    maintenance_margin_ratio: float | None


class Liquidation(Output):
    shift_pct: list[float] = Field(description="Estimated nearest percentage shifts, not decimal fractions; empty does not prove safety.")
    approx_btc_index_usd: list[float]
    current_liquidation_indicated: bool
    no_point_found: bool = Field(description="No point found in the API search; not immunity to liquidation.")
    source_url: str


class ModeledPosition(Output):
    instrument_name: str
    amount: float = Field(description="BTC for collateral/equity or option notional; signed USD notional for BTC-PERPETUAL.")


class RiskMeta(Output):
    source: str
    documentation_url: str
    margin_type: Literal['s:pm']
    chart_source_url: str
    reference_index_usd: float
    calculation_timestamp_utc: str
    market_source_urls: list[str]
    warnings: list[str]
    position_amount_units: dict[str,str]


class PortfolioModel(Output):
    positions: list[ModeledPosition]
    modeled_equity_btc: float
    current: PriceRiskRow
    scenarios: list[PriceRiskRow]
    liquidation: Liquidation | None = Field(description="Experimental ELP, or null if not requested.")


class SimulationResult(RiskMeta,PortfolioModel):
    input_balance_kind: Literal['cash','equity']


class TradeFill(Output):
    instrument_name: str
    signed_amount: float
    amount_unit: Literal['USD_notional','BTC_option']
    vwap_usd: float | None = None
    vwap_native_btc_per_contract: float | None = None
    perpetual_immediate_mark_pnl_btc: float | None = None
    net_cash_flow_btc: float
    estimated_fee_btc: float
    exchange_timestamp_utc: str
    source_url: str


class TradeAccounting(Output):
    net_premium_cash_flow_btc: float = Field(description="Signed net entry cash flow after fees, NOT realized profit; perpetual trades have fees but no option premium.")
    net_premium_usd_equivalent: float
    option_mark_change_btc: float
    perpetual_immediate_mark_pnl_btc: float
    equity_change_btc: float = Field(description="Entry cash flow plus marked option change plus immediate perp P&L.")
    estimated_fills: list[TradeFill]


class MMChange(Output):
    index_shift_pct: float
    maintenance_margin_change_percentage_points: float | None


class CompareCandidate(PortfolioModel,TradeAccounting):
    name: str
    current_im_change_percentage_points: float | None
    current_mm_change_percentage_points: float | None
    scenario_mm_changes: list[MMChange]


class CandidateError(Output):
    name: str
    error: str = Field(description="This candidate has no valid comparison; do not rank it as safe or profitable.")


class ComparisonResult(RiskMeta):
    input_balance_kind: Literal['cash','equity']
    baseline: PortfolioModel
    candidates: list[CompareCandidate | CandidateError]
    note: str


class StressLeg(Output):
    instrument_name: str
    signed_amount: float
    amount_unit: Literal['USD_notional','BTC_option']
    mark_unit: Literal['USD','BTC_per_contract']
    old_mark: float
    shocked_mark: float
    mark_pnl_btc: float
    old_iv_pct: float | None = None
    shocked_iv_pct: float | None = None
    iv_floor_applied: bool | None = None
    base_model_mark_btc: float | None = None
    base_model_minus_observed_btc: float | None = None


class StressRow(RiskFields):
    index_shift_pct: float
    iv_shift_points: float
    shocked_index_usd: float
    derivative_mark_pnl_btc: float = Field(description="Derivative mark-to-market change in BTC, not total USD portfolio change.")
    modeled_equity_btc: float
    modeled_equity_usd: float
    total_equity_change_usd: float = Field(description="Includes depreciation/appreciation of BTC collateral as well as derivatives.")
    margin_source: str | None = None
    margin_error: str | None = None
    legs: list[StressLeg] | None = None


class StressResult(RiskMeta):
    method: str
    formula_source_url: str
    modeled_starting_equity_btc: float
    scenarios: list[StressRow]
    note: str


class RiskLimits(Output):
    max_initial_margin_pct: float
    max_stress_maintenance_pct: float
    max_stress_loss_btc: float | None
    min_elp_distance_pct: float | None


class ScreenCandidate(Output):
    name: str
    passes_screen: bool = Field(description="Passes ONLY the requested finite scenarios and thresholds, not a declaration of safety.")
    rejection_reasons: list[str]
    net_premium_cash_flow_btc: float | None = None
    net_premium_usd_equivalent: float | None = None
    option_mark_change_btc: float | None = None
    perpetual_immediate_mark_pnl_btc: float | None = None
    equity_change_btc: float | None = None
    estimated_fills: list[TradeFill] | None = None
    modeled_equity_btc: float | None = None
    scenarios: list[StressRow] | None = None
    liquidation: Liquidation | None = None

    @model_validator(mode='after')
    def check_passing_candidate(self):
        if self.passes_screen and (self.rejection_reasons or self.net_premium_cash_flow_btc is None or
            self.net_premium_cash_flow_btc <= 0 or not self.scenarios or any(
                s.risk_status != 'below_maintenance_limit' or s.maintenance_margin_pct is None for s in self.scenarios)):
            raise ValueError('Passing candidate lacks valid stress/credit evidence.')
        return self


class ScreenResult(RiskMeta):
    method: str
    formula_source_url: str
    baseline_equity_btc: float
    risk_limits: RiskLimits
    ranked_passing_names: list[str] = Field(description="Only names of explicit candidates passing all supplied tests, sorted by net opening BTC cash flow. Empty is a valid result.")
    candidates: list[ScreenCandidate]
    note: str


class WorkflowStep(Output):
    purpose: str
    tools: list[str]
    instructions: str


class GuideExample(Output):
    purpose: str
    tool: str
    arguments: dict
    note: str


class GuideResult(Output):
    version: str
    scope: str
    workflow: list[WorkflowStep]
    units_and_inputs: list[str]
    interpreting_results: list[str]
    error_recovery: list[str]
    examples: list[GuideExample]
    limitations: list[str]
