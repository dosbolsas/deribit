# Deribit Live — private read-only MCP connector (v0.4.0)

Fetch on-demand BTC market snapshots directly from the production Deribit public REST API. The connector exposes only BTC-margined inverse options and the BTC inverse perpetual. Premiums and settlement are in BTC, with contemporaneous USD equivalents for analysis. Linear comparison logic remains in the internal library for future use but is not exposed as an MCP tool. No browser scraping, account login, Deribit API credentials, wallet, order submission, withdrawal or private account data. Anonymous Position Builder simulations accept user-supplied hypothetical BTC option and perpetual positions and balances.

## Start a fresh ChatGPT conversation

Select or mention the installed Deribit Live plugin in the new chat. The MCP server now exposes `get_usage_guide` plus the twelve existing financial tools. Tool descriptions, typed input schemas, structured output schemas and initialization instructions are delivered by MCP, so a client does not need the repository README or an earlier conversation. A client can call the local usage guide to retrieve a versioned workflow, units, output interpretation, recovery guidance and examples without fetching prices.

For a simple quote, use the relevant market-data tool directly. For income research, discover live contracts, verify actual size/depth and timestamps, evaluate complete hypothetical portfolios and stress test them before ranking explicit candidates. The connector does not know your real holdings, preferences, margin account or fee tier. Supply relevant inputs explicitly; examples are synthetic and not defaults for your account.

### Agent-facing contracts

- `tool_contracts.py`: Pydantic input/output models, descriptions, constraints and units. Nested positions, trade sets and scenarios have explicit schemas; options use signed BTC option notional, perpetuals signed USD notional. Existing engine keys are preserved; optional/unavailable output fields may appear as null. The underlying financial calculations are unchanged.
- `agent_guide.py`: server-wide instructions and a local callable guide covering discovery, workflow, interpretation, limitations and error recovery.
- `agent_eval_cases.json`: 12 realistic fresh-chat prompts with example tool arguments and expected interpretation criteria. Example dates/instruments are placeholders; a live test must discover listed contracts. These are evaluation cases, **not measured LLM performance**.
- `test_tool_contracts.py`: validates schema descriptions, input/output contracts, examples, and fresh stdio MCP discovery with no conversation context.
- `smoke_mcp.py`: calls all 13 tools through an actual MCP client and validates structured results against their discovered output schemas; uses public data and synthetic portfolios only.

For manual fresh-chat evaluation, run prompts from the evaluation cases in separate conversations with the plugin selected. Check tool choice, argument units, missing-input handling, error recovery and reported risk. Automated schema and protocol tests cannot guarantee that an AI always chooses or interprets a tool correctly. Never share credentials or account identifiers. The endpoint remains unauthenticated; upstream risk calls transmit modeled positions/equity to Deribit.

## Start locally

Requires Python 3.11+ and internet access to PyPI and `www.deribit.com`. Use a machine with legitimate access to Deribit; observe its terms and regional restrictions.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
python smoke.py
python server.py
```

Windows PowerShell: use `py -3 -m venv .venv`, then `.\.venv\Scripts\Activate.ps1`, and the same `python` commands. If script activation is restricted, use `.\.venv\Scripts\python.exe` directly for each command.

The server listens locally at `http://127.0.0.1:8787/mcp` (Streamable HTTP). `python server.py --stdio` is available for stdio clients/tunnels. For HTTP, default bind is loopback only. No account data or Deribit keys should be supplied. The `smoke.py` check uses production prices but cannot trade.

## Test MCP before connecting

With the server running, in another terminal (requires Node.js):

```sh
npx @modelcontextprotocol/inspector@latest
```

Select **Streamable HTTP**, connect to `http://127.0.0.1:8787/mcp`, list tools, then call `get_market`. Test `scan_options` and quote a listed contract. Verify the exchange timestamp, units and status. An empty book or stale quote must not be interpreted as a tradable bid.

## Connect to ChatGPT

### Option A — secure private tunnel (preferred, if available)

Follow [OpenAI Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels). You need the relevant Platform/workspace permissions, a tunnel ID and a restricted OpenAI runtime API key for the tunnel client (NOT a Deribit key). Keep the key local; do not paste it in chat. Point the official `tunnel-client` to the local HTTP endpoint or a stdio command using the venv Python and `server.py --stdio`; use `tunnel-client help quickstart`, follow the current instructions and run the health check. Keep the tunnel client and, for HTTP, the server running. In ChatGPT Plugins choose Add custom MCP server → Tunnel and select the tunnel. Configure no app authentication for these public-data-only tools, subject to your workspace policy. Install the created plugin.

### Option B — public HTTPS development tunnel

Only use this for public market data. Anyone who discovers an unauthenticated public endpoint can call it; stop it when done and do not attach private tools. Add rate limits/access controls before persistent public deployment.

Start `python server.py`, and in a separate terminal run (requires ngrok installed and configured):

```sh
ngrok http 8787 --host-header=rewrite
```

Use the displayed HTTPS forwarding URL with `/mcp` appended. If your tunnel preserves the public Host header instead, set the exact public hostname before starting the server, e.g. `MCP_ALLOWED_HOSTS=your-host.example python server.py`. Do not disable host validation.

In ChatGPT on the web:
1. Open **Plugins** → **+** → **Add custom MCP server** (availability depends on your account/workspace).
2. Name: **Deribit Live**. Description: Read-only public BTC options and perpetual market data.
3. Connection: the actual HTTPS URL ending `/mcp` (or Tunnel from option A).
4. Authentication: **No authentication** for this public-data-only server. Review the risk warning and create the plugin.
5. Install it, select `@Deribit Live` in a new chat, and ask for the current BTC index.

Do not paste an example hostname as your actual endpoint. Keep the server/tunnel running. If the endpoint changes, update the plugin connection. See [official connection instructions](https://developers.openai.com/api/docs/guides/custom-mcp-server). I cannot activate custom plugins on your behalf.

## Tools

| Tool | Purpose |
| --- | --- |
| `get_usage_guide` | Local versioned tool workflow, units, output interpretation and recovery guidance |
| `get_market` | BTC index, inverse perpetual quote and funding |
| `scan_options` | Screen inverse BTC options by expiry, put/call, OTM distance, gross size and estimated net premium per day / funded collateral |
| `get_option_quote` | Live individual order book, Greeks, IV, native and USD-equivalent bids/asks, visible depth, hypothetical VWAP and fee-adjusted credits/costs |

| `get_iv_rank` | BTC DVOL history with 30/90/365-day IV rank and empirical percentile, pagination, coverage and timestamps |
| `get_realized_volatility` | 7/30/90-day annualized BTC/USD historical volatility from daily index observations |
| `get_options_chain` | Complete listed put/call pairs by expiry, BTC bid/ask/mark, indicative USD equivalents, IV and modeled forward delta; paginated by strike |
| `get_volatility_surface` | ATM term structure and estimated 10/25-delta put-minus-call skew and butterflies; optional strike grid, paginated by expiry |
| `find_by_delta` | Model-based shortlist across expirations, then verify actual exchange Greeks and requested-size bid/ask depth |

Example prompts after connection:
- "Use Deribit Live to show the current BTC index, perpetual bid/ask and 8-hour funding."
- "Scan inverse BTC puts expiring in 6–35 days, 5–20% out of the money, for 5 BTC notional. Rank by net opening premium per day. Recheck the top three order books and report timestamps, depth and estimated fills."
- "Compare covered calls and cash-secured puts at similar moneyness and expiry. Show estimated opening credits, fully funded capital, and losses at expiry if BTC moves against the position."

- "Show current DVOL, IV rank and percentile for 30, 90 and 365 days. Compare with 30-day realized volatility."
- "Compare the 10- and 25-delta put skew across weekly and monthly inverse expirations."
- "Find puts near -0.15 delta expiring in 7–35 days, verify depth for 5 BTC notional, and report net taker credits. Recheck quotes before use."
- "Show the complete inverse BTC option chain for an available expiry, using pagination if necessary."

## Analytics methodology

- DVOL measures broad 30-day implied volatility; it is not the IV of an individual strike. IV rank uses the low/high range including the latest observation. Percentile is the share of prior daily closes strictly below the latest observation. Historical requests follow Deribit's continuation cursor; rank is withheld if daily coverage is below 90% or the range is flat. The latest daily candle may be incomplete.
- Realized volatility uses the sample standard deviation of daily log changes in Deribit's BTC/USD index chart price averages, annualized using 365 days. The calculation uses completed UTC days at a fixed sampling time; incomplete or stale windows return null. Comparing DVOL with historical realized volatility is descriptive, not a forecast of the volatility risk premium.
- Bulk option summaries use only the BTC inverse listings. Summary age, missing data and modeled forward delta are explicit. The surface interpolates OTM mark IV across log-moneyness for ATM, and across estimated absolute forward deltas for the wings. No extrapolation. Put-minus-call skew is in volatility points (positive means puts have higher IV). These marks are not tradable bid/ask IVs.
- Delta search ranks a bounded shortlist using fresh order-book Black-Scholes delta, not account Net Transaction Delta. It is not an exhaustive exact-delta search or a probability-of-profit model. The fee-adjusted fill estimates use the requested BTC notional; sequential observations are not synchronized. Recheck quotes before trading. The bulk chain includes missing quotes as null rather than silently dropping the contract.

## Important interpretation and limitations

- Fresh REST snapshots **on demand**, not a continuously streaming WebSocket connection. Order-book `timestamp` is supplied by Deribit; client retrieval time is also returned. Books older than 30 seconds, future timestamps more than 5 seconds ahead, missing timestamp or non-open books do not receive fill estimates. A quote may change instantly. Summary scans are indicative only, even when just fetched. The scan does not estimate probability of profit or risk-adjusted returns. It uses spot-relative moneyness, not delta. The default 6-day minimum admits a next-Friday expiry during the day on Friday; adjust as needed.
- `quantity_btc` means underlying BTC notional, not BTC margin deposited. Both BTC option chains have 1 BTC contract multipliers, with fractional contracts subject to exchange minimums and increments. Fill simulation does not validate quantity increments or actual order eligibility; confirm in Deribit. Amount and price fields for other assets are not supported.
- Native inverse premium × contemporaneous book BTC index gives a dollar-equivalent premium. Linear premium is USDC per BTC; assumes USDC = USD for comparison. Inverse and linear settlements differ, particularly in a crash. This is not a forecast of the USD value of a BTC premium held until expiry.
- Default fee estimate: taker fee 3 bps of BTC index value, capped at 12.5% of premium. The `fee_bps` argument supports a separately verified rate; no fee tier or promotions are automatically inferred. Do not apply a maker discount to a marketable bid or ask. Maker orders are not guaranteed fills. Delivery fees, combo discounts, collateral costs, slippage beyond returned book depth, taxes and conversion costs are excluded.
- `scan_options` ranks by opening premium, not profit. Funded capital reference is strike × BTC quantity for cash-secured puts or spot × BTC quantity for covered calls. Inverse BTC collateral is not equivalent to fully cash-secured USDC collateral; Position Builder simulations are available for hypothetical BTC option portfolios, not verified account margin. No short-put or spread sizing is asserted to be safe. Separate legs cannot be assumed to fill atomically.
- Depth-adjusted estimates sweep the visible book. If the requested amount cannot be filled in the returned levels, no full-size premium is shown. Matched comparisons omit a winner if either book is unavailable, stale, not open, insufficient depth, or timestamps differ by more than ten seconds.
- Calls are serialised and paced conservatively. Fixed HTTPS upstreams and allowlisted public data/simulation methods only, no arbitrary URLs or private endpoints. If Deribit returns errors or the network fails, errors are returned rather than substituted prices. Public deployment needs additional operational rate limits, monitoring and security review. Do not add trading endpoints to this server casually.

## Position Builder and S:PM stress tests (experimental)

The connector uses the documented anonymous [Deribit Risk Calculation API](https://pb.deribit.com/docs) at https://panorama-server.drb-projects.com. It does not need a Deribit key. No order submission or private account reads. **User-supplied hypothetical positions and modeled equity are sent to Deribit for margin calculations**; never send identifiers or credentials. Prefer a private MCP connection for sensitive inputs.

| Tool | Purpose |
| --- | --- |
| `simulate_portfolio` | S:PM initial/maintenance margin, balance, utilisation, spot-only shocks and optional estimated liquidation price (ELP) |
| `compare_portfolios` | Compare up to four independent explicit trade sets on shared books, net entry cash flow and margin utilisation |
| `stress_portfolio` | Joint instantaneous index and IV shocks, BTC and USD equity changes, and optional synthetic-market S:PM calculations |
| `screen_income_candidates` | Rank up to three explicit trade sets by net opening cash flow after rejecting any that fail supplied margin/risk limits |

### Position units and balances

Only BTC collateral, BTC inverse options and `BTC-PERPETUAL` are supported. Only S:PM (`s:pm`) is supported for risk calculations. Standard and cross modes are rejected until separately validated, rather than silently switching models. No linear options, dated futures, other assets, account positions, open orders or unmodeled liabilities.

`existing_positions` and candidate `trades` are lists of objects with `instrument_name` and signed `amount`. Positive = long/buy; negative = short/sell. For options, amount is **BTC option notional**, in multiples of 0.1 BTC. For BTC-PERPETUAL, amount is **USD notional**, in multiples of $10 (e.g. +50000 means a $50,000 long, not 50,000 BTC). For existing perps, `balance_kind="equity"` is mandatory: the supplied current equity must include all marked position P&L. For options-only portfolios, cash mode adds signed marked option value to cash; equity mode makes no additional adjustment. Include every relevant position and liability.

For candidate trades, the connector walks displayed depth and estimates fees separately for options (default 3 bps capped at 12.5% of premium) and perps (default 3.5 bps on BTC value of fill). Perp entry uses a harmonic average of fill prices; inverse P&L is signed USD notional times (1 / entry - 1 / exit). Perp notional is not premium. Option premiums are not immediate profit: equity includes the change in signed option marks and any immediate perp mark P&L. There is no automatic fee-tier inference, no funding forecast, no delivery fees, and no guarantee of atomic execution.

### Risk and scenario interpretation

The spot-only chart/ELP uses upstream sticky-strike IV and fixed basis. ELP returns percentage shifts, converted into approximate BTC index levels; an empty result is not proof of safety. Nonpositive margin balance is marked insolvent even if a returned ratio is negative or null. Unknown or invalid ratios cannot pass risk screening. Both full and abbreviated comparisons verify that the zero-shift S:PM margin balance agrees with modeled equity.

Joint scenarios specify `index_shift` as a decimal (e.g. -0.3 = -30%) and `iv_shift_points` as **absolute** volatility percentage points (+60 means 80% IV becomes 140%). No time shift. Index, forward and perp mark scale proportionally; IV has an explicit 1% floor. Options use Deribit's published inverse Black-Scholes formula (equivalent to Black-76 divided by the forward); zero shock preserves observed marks. Nonzero shocks use the theoretical shifted mark versus the original observed mark, and per-leg output shows the difference between the original mark and base model. The reported BTC derivative P&L is separate from total USD equity change due to collateral depreciation/appreciation.

For positive shocked equity, the connector sends the synthetic market tickers and new equity to Position Builder, requests IM, MM and margin balance with zero additional index shift, and validates the balance. This is **experimental**, not the actual account risk engine and not a prediction of the liquidation path. Nonpositive equity is flagged without an API call. Unavailable or inconsistent margin is unknown, not safe. Set `include_margin=false` for local pricing only (no modeled positions/equity sent to Position Builder; public order books still fetched). No time decay, future funding, liquidity-at-shock, path-dependent liquidation or volatility probability model.

Example (synthetic only; substitute a currently listed contract):

```json
{
  "balance_btc": 2.0,
  "balance_kind": "equity",
  "existing_positions": [
    {"instrument_name": "BTC-25DEC26-42000-P", "amount": -1.0},
    {"instrument_name": "BTC-PERPETUAL", "amount": 10000.0}
  ],
  "scenarios": [
    {"index_shift": -0.3, "iv_shift_points": 60},
    {"index_shift": -0.5, "iv_shift_points": 100},
    {"index_shift": 0.5, "iv_shift_points": 60}
  ]
}
```

The income screener uses explicit independent candidate trade sets, a shared snapshot, positive net opening cash flow, default current IM cap 25%, default scenario MM cap 50%, optional maximum BTC mark-to-market loss (including entry costs) and optional minimum ELP distance in either direction. Default stress cases are -30%/+60 IV, -50%/+100 IV, +50%/+60 IV, and zero. Custom cases must include both downside and upside price shocks with higher IV. Unknown margin, insolvency or a breach fails the screen; when an ELP distance is requested, unknown/no-point results fail too. It is not a market-wide optimizer, expected-profit model or trade recommendation. It is valid to return no passing candidates. The defaults are illustrative limits, not validated safe thresholds.

### Production protections

Maximum eight distinct instruments per shared snapshot; four ordinary comparison candidates, three income candidates and at most 12 candidate/scenario valuations per screen. Two active MCP operations per process; extra requests are rejected as busy. Each operation has a 45-second cooperative work budget checked between upstream calls; network phase timeouts and lock waits are capped by the remaining budget (not a hard wall-clock kill). Keep the existing Nginx rate limit. Public endpoints still lack authentication: use a private tunnel or authenticated endpoint before submitting sensitive portfolios.

### Update an existing VPS installation

```bash
cd /opt/deribit-live
git pull --ff-only
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest -v
.venv/bin/python smoke_position_builder.py
.venv/bin/python smoke_stress.py
.venv/bin/python smoke_mcp.py
systemctl restart deribit-live
systemctl status deribit-live --no-pager
```

The smoke tests submit only synthetic positions to Deribit, not actual holdings, and place no trades. Run each step successfully before restarting; leave the old running process alone if tests fail. Refresh the connected ChatGPT plugin tools (13 expected); the HTTPS URL and Nginx/systemd configuration are unchanged.

## Files and verification

- `server.py`: MCP tools using the official Python SDK (v1.30.0).
- `market.py`: HTTP client, validation, pricing/fees, depth and scan calculations.
- `analytics.py`: BTC inverse chain, DVOL, realized volatility, surface/skew and delta search.
- `position_builder.py`: anonymous S:PM risk API, option/perpetual accounting and comparisons.
- `stress.py`: joint spot/IV scenarios and explicit risk-constrained candidate screening.
- `request_limits.py`: shared MCP concurrency and upstream work budgets.
- `test_stress.py`: offline stress/ranking/concurrency tests.
- `smoke_stress.py`: synthetic live joint stress and perpetual unit check.
- `test_position_builder.py`: offline regression tests.
- `smoke_position_builder.py`: synthetic live integration check.
- `test_analytics.py`: mocked analytics and data-quality regression tests.
- `smoke.py`: real public API smoke test (requires internet).
- `test_market.py`: offline unit tests with synthetic/mock data.
- `requirements.txt`: runtime dependencies.

Development verification: see GitHub Actions for current offline tests, MCP tool registration and synthetic live Position Builder smoke test results. Deployment on your actual MCP host and the refreshed ChatGPT connection still require verification. Run the smoke test and Inspector on the actual host before relying on it.

## Primary references

- Deribit API: https://docs.deribit.com/
- Position Builder API: https://pb.deribit.com/docs
- Inverse option valuation: https://support.deribit.com/hc/en-us/articles/31424939096093-Inverse-Options
- Inverse perpetual: https://support.deribit.com/hc/en-us/articles/31424954847133-Inverse-Perpetual
- Margin model definitions: https://support.deribit.com/hc/en-us/articles/25944811317149-Margin-types-and-usage
- DVOL history: https://docs.deribit.com/api-reference/market-data/public-get_volatility_index_data
- Index chart history: https://docs.deribit.com/api-reference/market-data/public-get_index_chart_data
- Option summary: https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency
- Exchange Greeks: https://docs.deribit.com/api-reference/market-data/public-ticker
- Inspiration for analytics workflow (independent Python implementation): https://github.com/schoeffeljp/deribit-mcp
- Fee schedule: https://support.deribit.com/hc/en-us/articles/25944746248989-Fees
- OpenAI MCP server guide: https://developers.openai.com/plugins/build/mcp-server
- OpenAI custom MCP: https://developers.openai.com/api/docs/guides/custom-mcp-server
