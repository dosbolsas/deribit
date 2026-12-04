"""Read-only experimental Deribit Position Builder API for inverse BTC options and perpetuals.

No credentials, account lookup, order submission, arbitrary URLs or local
margin-model fallback. Hypothetical position amounts are sent to the official
risk server documented at https://pb.deribit.com/docs.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import datetime, timezone
from typing import Literal

import httpx
import market
import request_limits as limits

BASE = 'https://panorama-server.drb-projects.com/api/'
DOCS = 'https://pb.deribit.com/docs'
ENDPOINTS = {'calculate_elp', 'calculate_chart'}
MARGIN_TYPES = {'s:pm'}
PERP = 'BTC-PERPETUAL'
MAX_PERP_USD = 10_000_000.0
LINES = ('im', 'mm', 'imRatio', 'mmRatio', 'marginBalance')
DEFAULT_SHIFTS = (-.6, -.5, -.4, -.3, -.2, -.1, 0., .1, .2, .3, .5)
LOCK = threading.Lock()
LAST_REQUEST = 0.
MAX_LEGS = 8
MAX_BOOK_SKEW_MS = 15000
MAX_BOOK_AGE_MS = 30000
MAX_INDEX_SPREAD = .0075
WARNINGS = [
    'Experimental Position Builder output, not the live account risk engine or a liquidation guarantee.',
    'Only BTC collateral, inverse BTC options and BTC-PERPETUAL are modeled; include all relevant positions/liabilities. S:PM only.',
    'No account access; supplied cash/equity must match this BTC margin portfolio. Existing perps require current equity including their P&L. Open orders, future funding, delivery fees and collateral transfers are not modeled.',
    'Index scenarios use sticky-strike IV and fixed basis. No spot/IV relationship or time evolution is modeled.',
    'ELP searches discrete shifts between -100% and +500%; empty results mean no point found, not no liquidation risk.',
    'All prices and book depth are snapshots, not guaranteed fills. Legs do not fill atomically.',
    'Hypothetical positions, equity and market data are sent to Deribit Position Builder; no credentials or account identifiers are sent.',
]


def finite(value, label, lo=None, hi=None):
    v = market.num(value)
    if v is None or (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ValueError(f'Invalid {label}')
    return v


def inverse_option(name):
    if (not isinstance(name, str) or not name.startswith('BTC-')
            or not market.OPTION.fullmatch(name)):
        raise ValueError('Only exact BTC inverse option instruments are supported (not futures or linear options).')
    return name


def instrument(name):
    if name == PERP:
        return PERP
    return inverse_option(name)


def signed_amount(name, amount):
    if name == PERP:
        qty = finite(amount, 'signed inverse perpetual USD notional', -MAX_PERP_USD, MAX_PERP_USD)
        if abs(qty/10 - round(qty/10)) > 1e-8:
            raise ValueError('BTC-PERPETUAL amount is USD notional in multiples of $10, not BTC.')
        return qty
    qty = finite(amount, 'signed BTC option amount', -1000, 1000)
    if abs(qty*10 - round(qty*10)) > 1e-8:
        raise ValueError('BTC option amounts must be multiples of 0.1 BTC.')
    return qty


def positions_map(positions):
    if not isinstance(positions, list) or len(positions) > MAX_LEGS:
        raise ValueError(f'Provide at most {MAX_LEGS} signed inverse option/perpetual positions.')
    result = {}
    for leg in positions:
        if not isinstance(leg, dict) or set(leg) != {'instrument_name', 'amount'}:
            raise ValueError('Each leg needs instrument_name and signed amount only.')
        name = instrument(leg['instrument_name'])
        qty = signed_amount(name, leg['amount'])
        if name in result:
            raise ValueError('Duplicate instrument; aggregate its signed amount before submitting.')
        if qty == 0:
            raise ValueError('Zero-amount legs must be omitted.')
        result[name] = qty
    return result


def normalized_shifts(index_shifts):
    shifts = list(DEFAULT_SHIFTS) if index_shifts is None else index_shifts
    if not isinstance(shifts, list) or not 1 <= len(shifts) <= 31:
        raise ValueError('Provide 1–31 index shifts as decimals.')
    shifts = [finite(x, 'index shift', -.99, 5.) for x in shifts]
    if len(set(shifts)) != len(shifts):
        raise ValueError('Duplicate index shifts.')
    return sorted(set(shifts) | {0.})


def rpc(endpoint, body):
    """Call only the two anonymous, read-only documented endpoints."""
    global LAST_REQUEST
    if endpoint not in ENDPOINTS:
        raise ValueError('Position Builder endpoint not allowed.')
    with limits.lock_slot(LOCK):
        limits.paced_sleep(max(0., .30 - (time.monotonic() - LAST_REQUEST)))
        LAST_REQUEST = time.monotonic()
        try:
            with httpx.Client(timeout=limits.timeout(20., connect=5.), follow_redirects=False) as client:
                response = client.post(BASE + endpoint, json=body,
                                       headers={'Accept': 'application/json', 'Cache-Control': 'no-cache'})
                response.raise_for_status()
                result = response.json()
                limits.remaining()
        except (httpx.HTTPError, ValueError) as exc:
            # Do not log request/response bodies containing portfolio sizes.
            raise RuntimeError(f'Position Builder {endpoint} unavailable: {type(exc).__name__}. No model substituted.') from exc
    if isinstance(result, dict) and 'error' in result:
        raise RuntimeError(f'Position Builder {endpoint} returned an API error. No model substituted.')
    return result


def snapshot(names, depth=20):
    """Collect and validate a bounded, shared market snapshot for all candidates."""
    names = sorted(set(names))
    if len(names) > MAX_LEGS:
        raise ValueError(f'At most {MAX_LEGS} unique instruments per shared snapshot.')
    if not isinstance(depth, int) or isinstance(depth, bool) or not 1 <= depth <= 50:
        raise ValueError('depth must be 1–50.')
    quotes, times, indices = {}, [], []
    for name in names:
        instrument(name)
        book = market.rpc('get_order_book', instrument_name=name, depth=depth)
        if not isinstance(book, dict) or book.get('instrument_name') != name or book.get('state') != 'open':
            raise RuntimeError(f'Invalid or closed option book: {name}')
        stamp = finite(book.get('timestamp'), f'{name} timestamp', 1e12, 1e13-1)
        if not -5000 <= market.now_ms()-stamp <= MAX_BOOK_AGE_MS:
            raise RuntimeError(f'Stale or future-dated book: {name}')
        ticker = dict(instrument_name=name,
                      index_price=finite(book.get('index_price'), 'index price', 1e-9),
                      mark_price=finite(book.get('mark_price'), 'native mark price', 0.))
        if name == PERP:
            finite(ticker['mark_price'], 'perpetual mark USD', 1e-9)
        else:
            ticker.update(underlying_price=finite(book.get('underlying_price'), 'forward price', 1e-9),
                          mark_iv=finite(book.get('mark_iv'), 'mark IV percent', 1e-9))
            try:
                expiry = datetime.strptime(name.split('-')[1], '%d%b%y').replace(hour=8, tzinfo=timezone.utc)
            except ValueError as exc:
                raise ValueError('Invalid instrument expiry.') from exc
            if expiry.timestamp()*1000 <= market.now_ms():
                raise ValueError(f'Expired instrument: {name}')
        quotes[name] = {'ticker': ticker, 'book': book, 'timestamp_ms': stamp,
                        'source_url': market.source('get_order_book', instrument_name=name, depth=depth)}
        times.append(stamp)
        indices.append(ticker['index_price'])
    idx = market.index('inverse')
    reference = finite(idx['price'], 'BTC index', 1e-9)
    ts = market.now_ms()
    if times and (max(times)-min(times) > MAX_BOOK_SKEW_MS
                  or ts-min(times) > MAX_BOOK_AGE_MS
                  or (max(indices+[reference])-min(indices+[reference]))/reference > MAX_INDEX_SPREAD):
        raise RuntimeError('Option snapshot too asynchronous or index moved too far; retry with fewer instruments.')
    return {'quotes': quotes, 'index': reference, 'timestamp_ms': ts,
            'source_urls': [idx['source_url']]+[q['source_url'] for q in quotes.values()]}


def position_mark_btc(positions, snap):
    return sum(amount * snap['quotes'][name]['ticker']['mark_price'] for name, amount in positions.items() if name != PERP)


def starting_equity(balance_btc, balance_kind, existing, snap):
    balance = finite(balance_btc, 'BTC cash balance or equity', -1000, 1000)
    if balance_kind == 'cash':
        if PERP in existing:
            raise ValueError('Existing BTC-PERPETUAL requires balance_kind=equity including current futures P&L; cash alone is insufficient.')
        equity = balance + position_mark_btc(existing, snap)
    elif balance_kind == 'equity':
        equity = balance
    else:
        raise ValueError('balance_kind must be cash or equity.')
    if equity <= 0:
        raise ValueError('Modeled starting equity is non-positive; cannot compute meaningful margin ratios.')
    return equity


def perp_pnl(amount_usd, entry, exit):
    """Native BTC P&L of a signed USD inverse perpetual position."""
    return amount_usd * (1/entry - 1/exit)


def perp_trade(book, signed_usd, mark, fee_bps):
    """Walk USD-notional depth. Inverse average entry uses reciprocal prices."""
    finite(fee_bps, 'perpetual taker fee bps', 0., 10.)
    selling = signed_usd < 0
    levels = []
    for level in book.get('bids' if selling else 'asks') or []:
        if isinstance(level, (list, tuple)) and len(level) >= 2:
            p, a = market.positive(level[0]), market.positive(level[1])
            if p is not None and a is not None:
                levels.append((p,a))
    levels.sort(reverse=selling)
    qty, remaining, value_btc = abs(signed_usd), abs(signed_usd), 0.
    for p,a in levels:
        filled = min(a,remaining)
        value_btc += filled/p
        remaining -= filled
        if remaining <= 1e-8:
            break
    if remaining > 1e-8:
        raise ValueError('Insufficient displayed USD-notional depth for full perpetual trade.')
    entry = qty/value_btc
    fee = value_btc*fee_bps/10000
    return entry, fee, perp_pnl(signed_usd,entry,mark)


def hypothetical_trade(existing, changes, equity, snap, fee_bps=3.0, perp_fee_bps=3.5):
    """Apply signed trades to options plus equity at current marks.

    Equity change = signed cash flow net of fees + change in signed option
    mark value. Do not count new premium as instant equity/profit.
    """
    finite(fee_bps, 'fee_bps', 0., 10.)
    result = dict(existing)
    finite(perp_fee_bps, 'perpetual taker fee bps', 0., 10.)
    cash_flow, perp_mark_change, fills = 0., 0., []
    for name, amount in changes.items():
        q = snap['quotes'][name]
        t, b = q['ticker'], q['book']
        selling = amount < 0
        if name == PERP:
            vwap, fee, pnl = perp_trade(b, amount, t['mark_price'], perp_fee_bps)
            net = -fee
            perp_mark_change += pnl
            details = {'amount_unit':'USD_notional','vwap_usd':vwap,'perpetual_immediate_mark_pnl_btc':pnl}
        else:
            fill = market.book_fill(b.get('bids' if selling else 'asks'), abs(amount),
                                    t['index_price'], t['index_price'], fee_bps, selling=selling)
            if not fill['full_size_available_in_returned_depth']:
                raise ValueError(f'Insufficient displayed depth for full hypothetical trade: {name}')
            gross = fill['gross_usd_equivalent']/t['index_price']
            fee = fill['estimated_fee_usd_equivalent']/t['index_price']
            net = (gross if selling else -gross)-fee
            details = {'amount_unit':'BTC_option','vwap_native_btc_per_contract':fill['vwap_native_per_btc']}
        cash_flow += net
        new_amount = result.get(name, 0.)+amount
        signed_amount(name,new_amount)
        if abs(new_amount) < 1e-10:
            result.pop(name, None)
        else:
            result[name] = new_amount
        fills.append({'instrument_name': name, 'signed_amount': amount, **details,
                      'net_cash_flow_btc': net, 'estimated_fee_btc': fee,
                      'exchange_timestamp_utc': market.iso(q['timestamp_ms']),
                      'source_url': q['source_url']})
    mark_change = position_mark_btc(result, snap)-position_mark_btc(existing, snap)
    new_equity = equity+cash_flow+mark_change+perp_mark_change
    if new_equity <= 0:
        raise ValueError('Hypothetical trade leaves non-positive modeled equity.')
    return result, new_equity, {'net_premium_cash_flow_btc': cash_flow,
                                'net_premium_usd_equivalent': cash_flow*snap['index'],
                                'option_mark_change_btc': mark_change,
                                'perpetual_immediate_mark_pnl_btc': perp_mark_change,
                                 'equity_change_btc': cash_flow+mark_change+perp_mark_change,
                                'estimated_fills': fills}


def request_body(positions, equity, snap, margin_type):
    if margin_type not in MARGIN_TYPES:
        raise ValueError('Only segregated BTC portfolio margin (s:pm) is validated and supported.')
    tickers = {'BTC': dict(instrument_name='BTC', index_price=snap['index'],
                          mark_price=snap['index'], underlying_price=snap['index'])}
    tickers.update({name: snap['quotes'][name]['ticker'] for name in positions})
    return dict(positions=[{'instrument_name': 'BTC', 'amount': equity}]+[
                    {'instrument_name': name, 'amount': amount} for name, amount in sorted(positions.items())],
                tickers=tickers, calculationTimestamp=snap['timestamp_ms'], simulatedMarginType=margin_type)


def chart(body, line, shifts):
    if line not in LINES:
        raise ValueError('Unknown chart line.')
    raw = rpc('calculate_chart', {**body, 'chartLineType': line, 'indexShifts': shifts})
    if not isinstance(raw, dict):
        raise RuntimeError('Invalid Position Builder chart response.')
    xs, ys = raw.get('indexShifts'), raw.get('values')
    if not isinstance(xs, list) or not isinstance(ys, list) or len(xs) != len(shifts) or len(ys) != len(shifts):
        raise RuntimeError('Position Builder chart response length mismatch.')
    if any(market.num(x) is None or abs(x-y) > 1e-9 for x,y in zip(xs, shifts)):
        raise RuntimeError('Position Builder chart shifts do not match request.')
    # Non-finite/undefined ratios can occur if equity is exhausted. Never
    # substitute zero or interpret a missing ratio as safe.
    return [market.num(v) for v in ys]


def liquidation(body, reference):
    raw = rpc('calculate_elp', body)
    if (not isinstance(raw, list) or len(raw)>2
            or any(market.num(v) is None or not -100 <= v <= 500 for v in raw)):
        raise RuntimeError('Invalid Position Builder liquidation response.')
    if len(raw)==2 and not (min(raw)<0<max(raw)):
        raise RuntimeError('Unexpected liquidation shift directions.')
    return {'shift_pct': raw,
            'approx_btc_index_usd': [reference*(1+v/100) for v in raw],
            'current_liquidation_indicated': any(v==0 for v in raw),
            'no_point_found': not raw,
            'source_url': BASE+'calculate_elp'}


def risk_status(balance, ratio):
    """Never classify non-positive collateral or malformed ratios as safe."""
    if balance is not None and balance <= 0:
        return 'insolvent', True
    if balance is None or ratio is None or ratio < 0:
        return 'unknown', None
    if ratio >= 1:
        return 'maintenance_breach', True
    return 'below_maintenance_limit', False


def evaluate(positions, equity, snap, margin_type, shifts, full=True, include_elp=True):
    body = request_body(positions, equity, snap, margin_type)
    # Even abbreviated comparisons require margin balance for insolvency checks.
    lines = LINES if full else ('imRatio', 'mmRatio', 'marginBalance')
    values = {line: chart(body, line, shifts) for line in lines}
    rows = []
    for i, shift in enumerate(shifts):
        row = {'index_shift_pct': shift*100, 'approx_index_usd': snap['index']*(1+shift)}
        for line, vals in values.items():
            val = vals[i]
            key = {'im':'initial_margin_usd','mm':'maintenance_margin_usd',
                   'imRatio':'initial_margin_ratio','mmRatio':'maintenance_margin_ratio',
                   'marginBalance':'margin_balance_usd'}[line]
            row[key] = val
            if line.endswith('Ratio'):
                row[key.replace('_ratio','_pct')] = None if val is None or val < 0 else val*100
        balance = row['margin_balance_usd']
        status, breach = risk_status(balance,row['maintenance_margin_ratio'])
        row.update(risk_status=status, maintenance_limit_reached=breach)
        if balance is not None and balance > 0 and row['maintenance_margin_ratio'] is not None and row['maintenance_margin_ratio'] >= 0:
            row['maintenance_headroom_usd'] = balance*(1-row['maintenance_margin_ratio'])
        else:
            row['maintenance_headroom_usd'] = None
        if full and balance is not None and balance > 0:
            for prefix in ('initial','maintenance'):
                m,ratio = row[prefix+'_margin_usd'],row[prefix+'_margin_ratio']
                if m is None or m < 0 or ratio is None or ratio < 0 or abs(m/balance-ratio)>max(.005,.02*abs(ratio)):
                    row.update(risk_status='unknown',maintenance_limit_reached=None,maintenance_headroom_usd=None)
                    # Preserve a known breach even if another field is inconsistent.
                    if breach is True:
                        row.update(risk_status=status,maintenance_limit_reached=True)
        rows.append(row)
    current = rows[shifts.index(0.)]
    mb = current['margin_balance_usd']
    if mb is None or abs(mb-equity*snap['index']) > max(1.,equity*snap['index']*.02):
        raise RuntimeError('Position Builder zero-shift S:PM balance differs from supplied modeled equity; refusing misleading result.')
    if current['risk_status']=='unknown' or current['initial_margin_pct'] is None:
        raise RuntimeError('Position Builder returned invalid current margin or ratio.')
    elp = liquidation(body, snap['index']) if include_elp else None
    if elp is not None and current['maintenance_limit_reached']:
        elp['current_liquidation_indicated'] = True
    return {'positions': body['positions'], 'modeled_equity_btc': equity,
            'current': current, 'scenarios': rows, 'liquidation': elp}


def metadata(snap, margin_type):
    return {'source': 'Deribit experimental Position Builder risk calculation API',
            'documentation_url': DOCS, 'margin_type': margin_type,
            'chart_source_url': BASE+'calculate_chart',
            'reference_index_usd': snap['index'],
            'calculation_timestamp_utc': market.iso(snap['timestamp_ms']),
            'market_source_urls': snap['source_urls'],
            'warnings': WARNINGS, 'position_amount_units': {'BTC':'BTC equity', 'BTC options':'BTC option notional', PERP:'signed USD notional'}}


def simulate_portfolio(balance_btc, existing_positions, balance_kind='cash',
                       margin_type='s:pm', index_shifts=None, include_elp=True):
    existing = positions_map(existing_positions)
    shifts = normalized_shifts(index_shifts)
    if margin_type not in MARGIN_TYPES:
        raise ValueError('Only segregated BTC portfolio margin (s:pm) is validated and supported.')
    snap = snapshot(existing)
    equity = starting_equity(balance_btc, balance_kind, existing, snap)
    return {**metadata(snap, margin_type), 'input_balance_kind': balance_kind,
            **evaluate(existing, equity, snap, margin_type, shifts, include_elp=include_elp)}


def pct_change(before, after, key):
    a,b = before.get(key),after.get(key)
    if a is None or b is None or before['risk_status'] in ('unknown','insolvent') or after['risk_status'] in ('unknown','insolvent'):
        return None
    return b-a


def compare_portfolios(balance_btc, existing_positions, candidates, balance_kind='cash',
                       margin_type='s:pm', index_shifts=None, fee_bps=3., include_elp=True, depth=20, perp_fee_bps=3.5):
    """Compare explicit trade sets, never automatically recommend maximum leverage."""
    existing = positions_map(existing_positions)
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 4:
        raise ValueError('Provide 1–4 named candidate trade sets per call.')
    parsed, seen, names = [], set(), set(existing)
    for candidate in candidates:
        if not isinstance(candidate, dict) or set(candidate) != {'name','trades'}:
            raise ValueError('Each candidate requires name and trades.')
        label = candidate['name']
        if not isinstance(label, str) or not 1 <= len(label) <= 100 or label in seen:
            raise ValueError('Candidate names must be distinct and 1–100 characters.')
        seen.add(label)
        changes = positions_map(candidate['trades'])
        if not changes:
            raise ValueError('Candidate trades cannot be empty.')
        parsed.append((label, changes))
        names.update(changes)
    shifts = normalized_shifts(index_shifts)
    finite(fee_bps, 'fee_bps', 0., 10.)
    finite(perp_fee_bps, 'perpetual taker fee bps', 0., 10.)
    if margin_type not in MARGIN_TYPES:
        raise ValueError('Only segregated BTC portfolio margin (s:pm) is validated and supported.')
    snap = snapshot(names, depth)
    equity = starting_equity(balance_btc, balance_kind, existing, snap)
    baseline = evaluate(existing, equity, snap, margin_type, shifts, full=False, include_elp=include_elp)
    results = []
    for label, changes in parsed:
        try:
            new_positions, new_equity, cash = hypothetical_trade(existing, changes, equity, snap, fee_bps, perp_fee_bps)
        except ValueError as exc:
            results.append({'name':label, 'error':str(exc)})
            continue
        try:
            model = evaluate(new_positions, new_equity, snap, margin_type, shifts, full=False, include_elp=include_elp)
        except RuntimeError as exc:
            results.append({'name':label, 'error':str(exc)})
            continue
        delta_rows = []
        for before, after in zip(baseline['scenarios'], model['scenarios']):
            a,b = before['maintenance_margin_pct'], after['maintenance_margin_pct']
            delta_rows.append({'index_shift_pct':after['index_shift_pct'],
                               'maintenance_margin_change_percentage_points':None if a is None or b is None or before['risk_status'] in ('unknown','insolvent') or after['risk_status'] in ('unknown','insolvent') else b-a})
        results.append({'name':label, **cash, **model,
                        'current_im_change_percentage_points':model['current']['initial_margin_pct']-baseline['current']['initial_margin_pct'],
                        'current_mm_change_percentage_points':model['current']['maintenance_margin_pct']-baseline['current']['maintenance_margin_pct'],
                        'scenario_mm_changes':delta_rows})
    return {**metadata(snap, margin_type), 'input_balance_kind':balance_kind,
            'baseline':baseline, 'candidates':results,
            'note':'Each candidate is compared separately with the same original portfolio, snapshot and scenarios. No ranking or safety guarantee.'}
