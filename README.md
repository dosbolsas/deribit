# Deribit Live — private read-only MCP connector (v0.1.0)

Fetch on-demand BTC market snapshots directly from the production Deribit public REST API. Built to compare BTC-margined inverse and USDC-settled linear options for the same strike, expiry, option side and trade size. No browser scraping, account login, Deribit API credentials, wallet, order submission, withdrawal or private account data.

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
| `scan_options` | Screen inverse and linear options by expiry, put/call, OTM distance, gross size and estimated net premium per day / funded collateral |
| `get_option_quote` | Live individual order book, Greeks, IV, native and USD-equivalent bids/asks, visible depth, hypothetical VWAP and fee-adjusted credits/costs |
| `compare_option_quotes` | Match exact strike, side and UTC expiry across both chains, confirm available depth for requested size and compare net taker credits |

Example prompts after connection:
- "Use Deribit Live to show the current BTC index, perpetual bid/ask and 8-hour funding."
- "Scan both chains for puts expiring in 6–35 days, 5–20% out of the money, for 5 BTC notional. Rank by net opening premium per day. Recheck the top three order books and report timestamps, depth and estimated fills."
- "Compare the same $48k put expiring December 11, 2026 on inverse and USDC options for 5 BTC, using current bids and depth. If no longer listed, report that rather than guessing."
- "Compare covered calls and cash-secured puts at similar moneyness and expiry. Show estimated opening credits, fully funded capital, and losses at expiry if BTC moves against the position."
- "For non-Friday linear dailies, compare potential maker execution under the current Deribit fee promotion against inverse taker execution. Use the actual book and label the maker scenario hypothetical."

## Important interpretation and limitations

- Fresh REST snapshots **on demand**, not a continuously streaming WebSocket connection. Order-book `timestamp` is supplied by Deribit; client retrieval time is also returned. Books older than 30 seconds, future timestamps more than 5 seconds ahead, missing timestamp or non-open books do not receive fill estimates. A quote may change instantly. Summary scans are indicative only, even when just fetched. The scan does not estimate probability of profit or risk-adjusted returns. It uses spot-relative moneyness, not delta. The default 6-day minimum admits a next-Friday expiry during the day on Friday; adjust as needed.
- `quantity_btc` means underlying BTC notional, not BTC margin deposited. Both BTC option chains have 1 BTC contract multipliers, with fractional contracts subject to exchange minimums and increments. Fill simulation does not validate quantity increments or actual order eligibility; confirm in Deribit. Amount and price fields for other assets are not supported.
- Native inverse premium × contemporaneous book BTC index gives a dollar-equivalent premium. Linear premium is USDC per BTC; assumes USDC = USD for comparison. Inverse and linear settlements differ, particularly in a crash. This is not a forecast of the USD value of a BTC premium held until expiry.
- Default fee estimate: taker fee 3 bps of BTC index value, capped at 12.5% of premium. The `fee_bps` argument supports a separately verified rate; no fee tier or promotions are automatically inferred. Do not apply a maker discount to a marketable bid or ask. As documented on Dec 4, 2026, Deribit has a temporary 0 bps maker promotion for qualifying non-Friday linear daily expiries through Jan 31, 2027; verify eligibility and current rates before using it. Maker orders are not guaranteed fills. Delivery fees, combo discounts, collateral costs, slippage beyond returned book depth, taxes and conversion costs are excluded.
- `scan_options` ranks by opening premium, not profit. Funded capital reference is strike × BTC quantity for cash-secured puts or spot × BTC quantity for covered calls. Inverse BTC collateral is not equivalent to fully cash-secured USDC collateral; no liquidation or account margin calculator is implemented. No short-put or spread sizing is asserted to be safe. Separate legs cannot be assumed to fill atomically.
- Depth-adjusted estimates sweep the visible book. If the requested amount cannot be filled in the returned levels, no full-size premium is shown. Matched comparisons omit a winner if either book is unavailable, stale, not open, insufficient depth, or timestamps differ by more than ten seconds.
- Calls are serialised and paced conservatively. Fixed HTTPS upstream and allowlisted public methods only, no arbitrary URLs or private endpoints. If Deribit returns errors or the network fails, errors are returned rather than substituted prices. Public deployment needs additional operational rate limits, monitoring and security review. Do not add trading endpoints to this server casually.

## Files and verification

- `server.py`: MCP tools using the official Python SDK (v1.30.0).
- `market.py`: HTTP client, validation, pricing/fees, depth and scan calculations.
- `smoke.py`: real public API smoke test (requires internet).
- `test_market.py`: offline unit tests with synthetic/mock data.
- `requirements.txt`: runtime dependencies.

Development check: Python compilation and mocked unit tests ran in the build environment. The build environment could not resolve Deribit's hostname, and the MCP SDK was not installed there; the real API smoke test, full MCP handshake and ChatGPT plugin installation have **not** been verified. Run the live smoke test and Inspector on the actual host before relying on it.

## Primary references

- Deribit API: https://docs.deribit.com/
- Linear USDC option specifications: https://support.deribit.com/hc/en-us/articles/31424932728093-Linear-USDC-Options
- Fee schedule: https://support.deribit.com/hc/en-us/articles/25944746248989-Fees
- OpenAI MCP server guide: https://developers.openai.com/plugins/build/mcp-server
- OpenAI custom MCP: https://developers.openai.com/api/docs/guides/custom-mcp-server
