"""Read-only Deribit BTC market data. No credentials or private endpoints."""
from __future__ import annotations

import math
import re
import threading
import time
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlencode

import httpx
import request_limits as limits

BASE = 'https://www.deribit.com/api/v2/public/'
METHODS = {'get_index_price', 'ticker', 'get_instruments', 'get_instrument', 'get_book_summary_by_currency', 'get_order_book', 'get_volatility_index_data', 'get_index_chart_data'}
OPTION = re.compile(r'^BTC(?:_USDC)?-\d{1,2}[A-Z]{3}\d{2}-\d+(?:D\d+)?-[CP]$')
PERP = {'BTC-PERPETUAL', 'BTC_USDC-PERPETUAL'}
Chain = Literal['inverse', 'linear', 'both']
Side = Literal['put', 'call', 'both']
LOCK = threading.Lock()
LAST_REQUEST = 0.0


def now_ms():
    return int(time.time() * 1000)


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms is not None else None


def num(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def positive(value):
    n = num(value)
    return n if n is not None and n > 0 else None


def check_qty(q):
    if not math.isfinite(q) or not 0 < q <= 1000:
        raise ValueError('quantity_btc must be > 0 and <= 1000')


def check_name(name):
    if not isinstance(name, str) or (not OPTION.fullmatch(name) and name not in PERP):
        raise ValueError('Use an exact BTC or BTC_USDC option name, or BTC-PERPETUAL / BTC_USDC-PERPETUAL.')
    return name


def kind(name):
    return 'linear' if name.startswith('BTC_USDC-') else 'inverse'


def source(method, **params):
    return BASE + method + '?' + urlencode(params)


def rpc(method, **params):
    """Fixed upstream, bounded calls, no redirects and no private methods."""
    global LAST_REQUEST
    if method not in METHODS:
        raise ValueError('Endpoint not allowed')
    # Deliberately conservative global pacing for a single-user server.
    with limits.lock_slot(LOCK):
        limits.paced_sleep(max(0, 1.05 - (time.monotonic() - LAST_REQUEST)))
        LAST_REQUEST = time.monotonic()
        try:
            with httpx.Client(timeout=limits.timeout(12.0, connect=5.0), follow_redirects=False) as client:
                response = client.get(BASE + method, params=params, headers={'Accept': 'application/json', 'Cache-Control': 'no-cache'})
                response.raise_for_status()
                payload = response.json()
                limits.remaining()
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeError(f'Deribit public/{method} unavailable: {type(exc).__name__}. No cached or simulated quote substituted.') from exc
        if not isinstance(payload, dict) or payload.get('error') or 'result' not in payload:
            raise RuntimeError(f'Deribit public/{method} returned an API error: {str(payload.get("error") if isinstance(payload, dict) else "invalid response")[:250]}')
        return payload['result']


def index(chain='inverse'):
    index_name = 'btc_usdc' if chain == 'linear' else 'btc_usd'
    data = rpc('get_index_price', index_name=index_name)
    p = positive(data.get('index_price'))
    if p is None:
        raise RuntimeError(f'No valid {index_name} price returned')
    return {'index_name': index_name, 'price': p, 'retrieved_at_utc': iso(now_ms()), 'source_url': source('get_index_price', index_name=index_name)}


def standard_fee(usd_premium_per_btc, index_price, fee_bps=3.0, cap_fraction=0.125):
    """Opening fee approximation in USD/USDC equivalent, per BTC."""
    if not math.isfinite(fee_bps) or not 0 <= fee_bps <= 10:
        raise ValueError('fee_bps must be between 0 and 10')
    return min(index_price * fee_bps / 10000, usd_premium_per_btc * cap_fraction)


def book_fill(levels, qty, multiplier, index_price, fee_bps, selling=True):
    """Option order-book amounts are BTC units; multiplier converts premium only."""
    check_qty(qty)
    clean = []
    for level in levels or []:
        if isinstance(level, (list, tuple)) and len(level) >= 2:
            p, a = positive(level[0]), positive(level[1])
            if p is not None and a is not None:
                clean.append((p, a))
    clean.sort(reverse=selling)
    remaining, total, fees = qty, 0.0, 0.0
    for p, a in clean:
        filled = min(remaining, a)
        total += filled * p * multiplier
        fees += filled * standard_fee(p * multiplier, index_price, fee_bps)
        remaining -= filled
        if remaining <= 1e-9:
            break
    filled = qty - max(0.0, remaining)
    complete = remaining <= 1e-9
    return {'requested_btc': qty, 'displayed_fill_btc': filled, 'full_size_available_in_returned_depth': complete,
            'vwap_native_per_btc': total / filled / multiplier if filled > 0 else None,
            'gross_usd_equivalent': round(total, 8) if complete else None,
            'estimated_fee_usd_equivalent': round(fees, 8) if complete else None,
            'net_usd_equivalent': round(total - fees if selling else total + fees, 8) if complete else None,
            'partial_gross_usd_equivalent': total if not complete else None,
            'displayed_depth_btc': sum(a for _, a in clean)}


def market_snapshot():
    idx = index()
    name = 'BTC-PERPETUAL'
    t = rpc('ticker', instrument_name=name)
    return {'source': 'Deribit public production API', 'index': idx,
            'perpetual': {k: t.get(k) for k in ['instrument_name', 'state', 'best_bid_price', 'best_ask_price', 'mark_price', 'index_price', 'current_funding', 'funding_8h', 'open_interest', 'stats']},
            'exchange_timestamp_utc': iso(t.get('timestamp')), 'retrieved_at_utc': iso(now_ms()),
            'source_url': source('ticker', instrument_name=name),
            'note': 'Perpetual funding is variable, not a forecast or guaranteed income.'}


def get_quote(instrument_name, quantity_btc=1.0, depth=20, fee_bps=3.0):
    name = check_name(instrument_name)
    check_qty(quantity_btc)
    if not OPTION.fullmatch(name):
        raise ValueError('get_quote is for BTC options; use get_market for perpetuals')
    if not 1 <= depth <= 50:
        raise ValueError('depth must be 1–50')
    if not math.isfinite(fee_bps) or not 0 <= fee_bps <= 10:
        raise ValueError('fee_bps must be between 0 and 10')
    b = rpc('get_order_book', instrument_name=name, depth=depth)
    retrieved = now_ms()
    stamp = num(b.get('timestamp'))
    state = b.get('state')
    age = (retrieved - stamp) / 1000 if stamp is not None else None
    fresh = age is not None and -5 <= age <= 30
    p = positive(b.get('index_price'))
    if p is None:
        raise RuntimeError('No valid index in order book; cannot normalize quote')
    inverse = kind(name) == 'inverse'
    mult = p if inverse else 1.0
    bid, ask = positive(b.get('best_bid_price')), positive(b.get('best_ask_price'))
    can_estimate = state == 'open' and fresh
    result = {'source': 'Deribit public production API', 'instrument': name, 'chain': kind(name),
              'premium_currency': 'BTC' if inverse else 'USDC', 'index_price': p,
              'forward_price': b.get('underlying_price'), 'state': state,
              'exchange_timestamp_utc': iso(stamp), 'retrieved_at_utc': iso(retrieved), 'age_seconds': age,
              'fresh_and_open': can_estimate, 'depth_limit_levels': depth, 'bid_native_per_btc': bid, 'ask_native_per_btc': ask,
              'bid_usd_equivalent_per_btc': bid * mult if bid is not None else None,
              'ask_usd_equivalent_per_btc': ask * mult if ask is not None else None,
              'best_bid_amount_btc': b.get('best_bid_amount'), 'best_ask_amount_btc': b.get('best_ask_amount'),
              'mark_native_per_btc': b.get('mark_price'), 'mark_iv_pct': b.get('mark_iv'),
              'bid_iv_pct': b.get('bid_iv'), 'ask_iv_pct': b.get('ask_iv'), 'greeks': b.get('greeks'),
              'order_book': {'bids_native_price_and_btc_amount': b.get('bids', []), 'asks_native_price_and_btc_amount': b.get('asks', [])},
              'source_url': source('get_order_book', instrument_name=name, depth=depth),
              'fees': {'assumed_taker_bps': fee_bps, 'fee_cap_fraction_of_premium': 0.125},
              'note': 'USDC assumed at $1. Inverse USD premium converted at this book index. Estimates sweep visible levels, not guaranteed fills. Excludes delivery, conversion, collateral and tax costs. Maker fee promotions are not assumed for immediately executable bids.'}
    if can_estimate:
        result['sell_estimate'] = book_fill(b.get('bids'), quantity_btc, mult, p, fee_bps, selling=True)
        result['buy_estimate'] = book_fill(b.get('asks'), quantity_btc, mult, p, fee_bps, selling=False)
    else:
        result['sell_estimate'] = result['buy_estimate'] = None
        result['warning'] = 'Book is not open or timestamp is absent/stale; do not describe as executable.'
    return result


def compare_quotes(expiry, strike, side='put', quantity_btc=5.0, fee_bps=3.0):
    """Compare only exact date/strike/side pairs; resolve names from listings."""
    day = datetime.strptime(expiry, '%Y-%m-%d').date()
    check_qty(quantity_btc)
    if side not in ('put', 'call') or positive(strike) is None:
        raise ValueError('Specify put/call and positive strike')
    if not math.isfinite(fee_bps) or not 0 <= fee_bps <= 10:
        raise ValueError('fee_bps must be between 0 and 10')
    quotes, errors, contracts = {}, {}, {}
    for chain, currency in [('inverse', 'BTC'), ('linear', 'USDC')]:
        try:
            items = rpc('get_instruments', currency=currency, kind='option', expired='false')
            matches = [i for i in items if OPTION.fullmatch(i.get('instrument_name', '')) and kind(i['instrument_name']) == chain and i.get('strike') == strike and i.get('option_type') == side and i.get('expiration_timestamp') and datetime.fromtimestamp(i['expiration_timestamp']/1000, timezone.utc).date() == day]
            if len(matches) != 1:
                raise ValueError(f'Found {len(matches)} exact contracts; no unique match')
            contracts[chain] = matches[0]
        except (ValueError, RuntimeError) as exc:
            errors[chain] = str(exc)
    if len(contracts) == 2 and contracts['inverse']['expiration_timestamp'] != contracts['linear']['expiration_timestamp']:
        raise ValueError('Matching dates have different exact expiration timestamps; no comparison.')
    for chain, instrument in contracts.items():
        try:
            quotes[chain] = get_quote(instrument['instrument_name'], quantity_btc, 20, fee_bps)
        except (ValueError, RuntimeError) as exc:
            errors[chain] = str(exc)
    result = {'expiry_utc_date': expiry, 'strike': strike, 'side': side, 'quantity_btc': quantity_btc,
              'quotes': quotes, 'errors': errors, 'retrieved_at_utc': iso(now_ms()),
              'note': 'Sequential snapshots. Compare taker sell estimates only when both full sizes are available; no assumed maker fill. USDC assumed $1.'}
    values = {k: q['sell_estimate']['net_usd_equivalent'] for k, q in quotes.items() if q.get('sell_estimate') and q['sell_estimate']['full_size_available_in_returned_depth']}
    if len(values) == 2:
        stamps = [datetime.fromisoformat(q['exchange_timestamp_utc']).timestamp() for q in quotes.values()]
        result['snapshot_skew_seconds'] = max(stamps) - min(stamps)
        if result['snapshot_skew_seconds'] <= 10:
            result['higher_net_sell_credit'] = 'tie' if abs(values['inverse'] - values['linear']) < 0.01 else max(values, key=values.get)
            result['net_credit_difference_usd_equivalent'] = abs(values['inverse'] - values['linear'])
        else:
            result['warning'] = 'Snapshots more than 10 seconds apart; no winner declared.'
    return result


def scan_chain(chain='both', side='both', min_days=6.0, max_days=60.0, min_otm_pct=0.0, max_otm_pct=50.0,
               quantity_btc=5.0, limit=20, fee_bps=3.0, sort_by='premium_per_day'):
    check_qty(quantity_btc)
    if chain not in ('both','inverse','linear') or side not in ('both','put','call'):
        raise ValueError('Invalid chain or side')
    if not 0 <= min_days <= max_days <= 730 or not 0 <= min_otm_pct <= max_otm_pct <= 1000 or not 1 <= limit <= 60:
        raise ValueError('Invalid days, OTM or result limit')
    if sort_by not in ('premium_per_day','collateral_yield_per_day','premium'):
        raise ValueError('Invalid sort_by')
    if not math.isfinite(fee_bps) or not 0 <= fee_bps <= 10:
        raise ValueError('fee_bps must be between 0 and 10')
    rows, errors, sources, indexes = [], {}, [], {}
    for label, currency in [('inverse','BTC'),('linear','USDC')]:
        if chain not in ('both', label):
            continue
        try:
            idx = index(label)
            p = idx['price']
            indexes[label] = idx
            specs = rpc('get_instruments', currency=currency, kind='option', expired='false')
            summary = rpc('get_book_summary_by_currency', currency=currency, kind='option')
            ts = now_ms()
            by_name = {s['instrument_name']: s for s in summary if 'instrument_name' in s}
            sources += [idx['source_url'], source('get_instruments', currency=currency, kind='option', expired='false'), source('get_book_summary_by_currency', currency=currency, kind='option')]
            for i in specs:
                n = i.get('instrument_name','')
                if not OPTION.fullmatch(n) or kind(n) != label or i.get('is_active') is False or i.get('state','open') != 'open':
                    continue
                if i.get('option_type') not in ('put','call') or (side != 'both' and side != i.get('option_type')):
                    continue
                k, expiry = positive(i.get('strike')), positive(i.get('expiration_timestamp'))
                if k is None or expiry is None:
                    continue
                days = (expiry - ts)/86400000
                otm = (p-k)/p*100 if i['option_type']=='put' else (k-p)/p*100
                if days <= 0 or not min_days <= days <= max_days or not min_otm_pct <= otm <= max_otm_pct:
                    continue
                s = by_name.get(n, {})
                bid = positive(s.get('bid_price'))
                if bid is None:
                    continue
                mult = p if label == 'inverse' else 1
                usd = bid*mult
                fee = standard_fee(usd, p, fee_bps)
                net = usd-fee
                collateral = k if i['option_type']=='put' else p
                rows.append({'instrument':n, 'chain':label, 'side':i['option_type'], 'strike':k, 'expiry_utc':iso(expiry),
                             'days_to_expiry':round(days,4), 'otm_pct_spot':round(otm,3),
                             'bid_native_per_btc':bid, 'ask_native_per_btc':positive(s.get('ask_price')),
                             'indicative_net_credit_usd_for_requested_size':round(net*quantity_btc,2),
                             'net_credit_per_btc_per_day_usd':net/days, 'net_premium_pct_funded_collateral_per_day':net/collateral/days*100,
                             'fully_funded_collateral_usd':collateral*quantity_btc, 'mark_iv_pct':s.get('mark_iv'),
                             'minimum_order_btc':i.get('min_trade_amount'), 'open_interest':s.get('open_interest'),
                             'summary_creation_timestamp_utc':iso(s.get('creation_timestamp')), 'retrieved_at_utc':iso(ts)})
        except (ValueError, RuntimeError) as exc:
            errors[label] = str(exc)
    field = {'premium_per_day':'net_credit_per_btc_per_day_usd','collateral_yield_per_day':'net_premium_pct_funded_collateral_per_day','premium':'indicative_net_credit_usd_for_requested_size'}[sort_by]
    rows.sort(key=lambda x:x[field], reverse=True)
    return {'source':'Deribit public production API', 'indexes':indexes, 'quantity_btc':quantity_btc, 'assumed_taker_fee_bps':fee_bps,
            'ranking':sort_by, 'matched_count':len(rows), 'rows':rows[:limit], 'errors':errors, 'source_urls':sources,
            'retrieved_at_utc':iso(now_ms()),
            'warning':'Indicative summary bid screening only; not depth-verified or necessarily current/tradable. Confirm shortlisted contracts with get_option_quote. Ranking premium is not ranking expected return or safety. Fully funded put strike notional / covered call spot value are economic reference amounts, not exchange margin. Excludes settlement, collateral charges, and tax.'}
