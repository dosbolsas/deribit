# Deribit Live — private read-only MCP connector (v0.2.0)

Fetch on-demand BTC market snapshots directly from the production Deribit public REST API. The connector exposes only BTC-margined inverse options and the BTC inverse perpetual. Premiums and settlement are in BTC, with contemporaneous USD equivalents for analysis. Linear comparison logic remains in the internal library for future use but is not exposed as an MCP tool. No browser scraping, account login, Deribit API credentials, wallet, order submission, withdrawal or private account data. Anonymous Position Builder simulations accept user-supplied hypothetical positions and balances.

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

## Position Builder (experimental)

The connector now uses the documented anonymous [Deribit Risk Calculation API](https://pb.deribit.com/docs) at https://panorama-server.drb-projects.com. It does not need a Deribit key. No order submission or private account reads. **User-supplied position amounts and modeled equity are sent to Deribit**; never send identifiers or credentials. Prefer a private MCP connection for sensitive portfolio inputs.

- `simulate_portfolio`: full initial/maintenance margin and margin balance in USD, both utilization ratios, price-shock chart and optional ELP.
- `compare_portfolios`: compare up to four explicit alternative trade sets using one fresh snapshot, full visible-book opening/closing fee estimates, equity accounting, utilization changes and optional ELP. At most eight unique option instruments per snapshot. Candidates are independent, not cumulative. No optimizer or leverage recommendation is implemented.

Inputs: `balance_btc`, `balance_kind` ("cash" or "equity", default cash), `existing_positions` (list of exact inverse BTC option names and signed amounts, short negative), `margin_type` (default "s:pm"), optional `index_shifts` as decimal shifts (e.g. -0.5), optional `include_elp`. Comparisons add `candidates` as a list of objects with name and trades, with the same signed amount convention. Positive trade amount buys; negative sells. An example with synthetic collateral and positions:

```json
{
  "balance_btc": 1.0,
  "balance_kind": "equity",
  "existing_positions": [{"instrument_name": "BTC-25DEC26-42000-P", "amount": -1.0}],
  "margin_type": "s:pm",
  "index_shifts": [-0.5, -0.25, 0, 0.25, 0.5]
}
```

Replace the example instrument with a currently listed unexpired contract. For cash balance (wallet balance including opening premiums), the connector adds the signed current value of all open options to derive equity. If you supply current equity, no additional adjustment is made. For candidate trades, the change in cash (premium net of estimated fee) and in signed marked option value are both included. Premium is not instant profit. A live synthetic test confirmed the API's zero-shift margin balance corresponds to the supplied BTC equity; the full simulation checks this invariant.

Only BTC collateral and BTC inverse options are supported in this initial integration. No linear options, futures, other assets, account positions, open orders or unmodeled liabilities. Margin mode defaults to segregated portfolio margin; cross modes model only the supplied BTC portfolio. Include every relevant open option. Book snapshots are sequential and bounded by timestamp/price coherence checks. Candidate premiums are hypothetical taker estimates, not atomic fills. No fee-tier inference, settlement fees or later P&L.

The official API uses sticky-strike IV and fixed basis. ELP returns percentage shifts, converted here to approximate BTC index levels using the shared reference spot. Empty ELP means no point found in the discrete -100% to +500% search, not immunity from liquidation. Undefined ratios are null, never zero. The server refuses stale or incoherent snapshots and malformed responses; it never substitutes a theoretical margin estimate. The chart and ELP are experimental, not the actual account risk engine or a guarantee. A separate volatility-shock or future-time projection is not implemented.

Run `python -m unittest -v` for offline regression tests and `python smoke_position_builder.py` for a synthetic live integration test. The smoke test uses no account information and submits no orders. Then restart the existing MCP server and refresh the ChatGPT plugin's tool list. No new plugin connection is needed if the existing endpoint is unchanged.

## Files and verification

- `server.py`: MCP tools using the official Python SDK (v1.30.0).
- `market.py`: HTTP client, validation, pricing/fees, depth and scan calculations.
- `analytics.py`: BTC inverse chain, DVOL, realized volatility, surface/skew and delta search.
- `position_builder.py`: anonymous risk API, portfolio cash/equity accounting and comparisons.
- `test_position_builder.py`: offline regression tests.
- `smoke_position_builder.py`: synthetic live integration check.
- `test_analytics.py`: mocked analytics and data-quality regression tests.
- `smoke.py`: real public API smoke test (requires internet).
- `test_market.py`: offline unit tests with synthetic/mock data.
- `requirements.txt`: runtime dependencies.

Development verification: see GitHub Actions for current offline tests, MCP tool registration and synthetic live Position Builder smoke test results. Deployment on your actual MCP host and the refreshed ChatGPT connection still require verification. Run the smoke test and Inspector on the actual host before relying on it.

## Primary references

- Deribit API: https://docs.deribit.com/
- DVOL history: https://docs.deribit.com/api-reference/market-data/public-get_volatility_index_data
- Index chart history: https://docs.deribit.com/api-reference/market-data/public-get_index_chart_data
- Option summary: https://docs.deribit.com/api-reference/market-data/public-get_book_summary_by_currency
- Exchange Greeks: https://docs.deribit.com/api-reference/market-data/public-ticker
- Inspiration for analytics workflow (independent Python implementation): https://github.com/schoeffeljp/deribit-mcp
- Fee schedule: https://support.deribit.com/hc/en-us/articles/25944746248989-Fees
- OpenAI MCP server guide: https://developers.openai.com/plugins/build/mcp-server
- OpenAI custom MCP: https://developers.openai.com/api/docs/guides/custom-mcp-server
