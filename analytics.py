"""BTC inverse analytics from fixed public Deribit endpoints; no account access."""
from collections import defaultdict
from datetime import date
import math
import statistics
import market

DAY = 86400000


def _rows(data, width, end):
    """Deduplicate and sort positive numeric observations by exchange timestamp."""
    if not isinstance(data, list):
        raise RuntimeError('Expected a time series from Deribit')
    points = {}
    for row in data:
        if isinstance(row, (list, tuple)) and len(row) >= width:
            t, v = market.num(row[0]), market.positive(row[width-1])
            if t is not None and 0 < t <= end and v is not None:
                points[int(t)] = v
    return sorted(points.items())


def _window_metrics(history, current, expected):
    """Rank includes current in range; percentile strictly below current in history."""
    result = {'observations': len(history), 'expected_observations': expected,
              'coverage_pct': round(100*len(history)/expected, 2),
              'iv_rank_pct': None, 'iv_percentile_pct': None}
    if len(history) < math.ceil(.9*expected):
        result['warning'] = 'Insufficient daily coverage (requires at least 90%).'
        return result
    lo, hi = min(history+[current]), max(history+[current])
    result.update(low_iv=lo, high_iv=hi, mean_iv=statistics.mean(history),
                  iv_rank_pct=100*(current-lo)/(hi-lo) if hi > lo else None,
                  iv_percentile_pct=100*sum(v < current for v in history)/len(history))
    if hi == lo:
        result['warning'] = 'IV rank undefined for a flat range.'
    return result


def get_iv_rank():
    """Daily BTC DVOL history, 30/90/365-day rank and percentile with pagination."""
    now = market.now_ms()
    today = now//DAY*DAY
    start, end = today-366*DAY, now
    observations, sources = {}, []
    for _ in range(12):
        params = dict(currency='BTC', start_timestamp=start, end_timestamp=end, resolution='1D')
        response = market.rpc('get_volatility_index_data', **params)
        sources.append(market.source('get_volatility_index_data', **params))
        if not isinstance(response, dict) or 'data' not in response:
            raise RuntimeError('Invalid DVOL response')
        for t, v in _rows(response['data'], 5, now):
            if start <= t <= end:
                observations[t] = v
        cursor = response.get('continuation')
        if cursor is None:
            break
        if not isinstance(cursor, (int, float)) or not start <= cursor < end:
            raise RuntimeError('DVOL pagination did not advance')
        end = int(cursor)
    else:
        raise RuntimeError('DVOL pagination limit reached; refusing partial ranking')
    if not observations:
        raise RuntimeError('No valid DVOL observations')
    # Use one close per UTC day; today's candle may still be forming.
    daily = {t//DAY: (t,v) for t,v in sorted(observations.items())}
    latest_day = max(daily)
    t, current = daily[latest_day]
    if latest_day < today//DAY-1:
        raise RuntimeError('Latest DVOL candle is stale')
    windows = {str(n): _window_metrics([v for d, (_,v) in sorted(daily.items()) if latest_day-n <= d < latest_day], current, n) for n in (30,90,365)}
    return {'latest_dvol_index_points': current, 'latest_candle_timestamp_utc': market.iso(t),
            'latest_candle_may_be_incomplete': latest_day == today//DAY,
            'windows_days': windows, 'retrieved_at_utc': market.iso(market.now_ms()), 'source_urls': sources,
            'method': 'Daily DVOL closes; rank uses range including latest; percentile is fraction of prior daily closes strictly below latest. DVOL is broad 30-day implied volatility, not strike-specific IV or a trading signal.'}


def get_realized_volatility():
    """Compute annualized volatility from daily BTC/USD index samples (7/30/90d)."""
    now = market.now_ms()
    params = dict(index_name='btc_usd', range='1y')
    series = _rows(market.rpc('get_index_chart_data', **params), 2, now)
    if not series:
        raise RuntimeError('No valid BTC index history')
    # Ignore the current UTC day (a chart average may still be forming).
    # Choose the fixed UTC sampling time with best daily coverage, earliest on ties.
    by_offset = defaultdict(dict)
    for t,p in series:
        if t//DAY < now//DAY:
            by_offset[t%DAY][t//DAY] = (t,p)
    if not by_offset:
        raise RuntimeError('No completed UTC-day index observations')
    offset, daily = max(by_offset.items(), key=lambda item:(len(item[1]),-item[0]))
    last_day = max(daily)
    last, _ = daily[last_day]
    output = {}
    for n in (7,30,90):
        prices = [daily.get(d) for d in range(last_day-n,last_day+1)]
        count = sum(x is not None for x in prices)
        item = {'price_samples': count, 'required_samples': n+1, 'annualized_rv_pct': None}
        if count == n+1 and now-last <= 2*DAY:
            returns = [math.log(b[1]/a[1]) for a,b in zip(prices,prices[1:])]
            item.update(annualized_rv_pct=statistics.stdev(returns)*math.sqrt(365)*100,
                        start_utc=market.iso(prices[0][0]), end_utc=market.iso(last))
        else:
            item['warning'] = 'Missing daily samples or stale index history; no estimate.'
        output[str(n)] = item
    return {'windows_days':output,'latest_sample_utc':market.iso(last), 'retrieved_at_utc':market.iso(market.now_ms()),
            'source_url':market.source('get_index_chart_data', **params),
            'sample_utc_offset_seconds':offset/1000, 'method':'Sample standard deviation of daily log returns times sqrt(365), using Deribit BTC/USD index chart price averages sampled at a fixed UTC time on completed days. Backward-looking approximation, not a forecast.'}


def model_delta(strike, forward, days, iv_pct, side):
    """Undiscounted Black forward delta, not the exchange's actual Greek."""
    if not all(market.positive(v) is not None for v in (strike,forward,days,iv_pct)) or side not in ('put','call'):
        return None
    sigma_t = iv_pct/100*math.sqrt(days/365)
    d1 = math.log(forward/strike)/sigma_t + sigma_t/2
    call = .5*(1+math.erf(d1/math.sqrt(2)))
    return call if side == 'call' else call-1


def _snapshot():
    params = dict(currency='BTC',kind='option')
    index = market.index('inverse')
    listings = market.rpc('get_instruments', **params, expired='false')
    summaries = market.rpc('get_book_summary_by_currency', **params)
    if not isinstance(listings,list) or not isinstance(summaries,list):
        raise RuntimeError('Invalid option chain response')
    now = market.now_ms()
    by_name = {s.get('instrument_name'):s for s in summaries if isinstance(s,dict)}
    rows = []
    for i in listings:
        name = i.get('instrument_name','')
        if not name.startswith('BTC-') or not market.OPTION.fullmatch(name) or i.get('is_active') is False or i.get('state','open') != 'open':
            continue
        expiry, strike, side = market.positive(i.get('expiration_timestamp')),market.positive(i.get('strike')),i.get('option_type')
        if expiry is None or expiry <= now or strike is None or side not in ('put','call'):
            continue
        s = by_name.get(name,{})
        days = (expiry-now)/DAY
        forward, iv = market.positive(s.get('underlying_price')),market.positive(s.get('mark_iv'))
        stamp = market.num(s.get('creation_timestamp'))
        age = (now-stamp)/1000 if stamp is not None else None
        fresh = age is not None and -5 <= age <= 60
        bid, ask = market.positive(s.get('bid_price')),market.positive(s.get('ask_price'))
        delta = model_delta(strike,forward,days,iv,side) if fresh else None
        rows.append(dict(instrument=name,expiry_utc=market.iso(expiry),days_to_expiry=days,strike=strike,side=side,
                         forward_price=forward,mark_iv_pct=iv,model_forward_delta=delta,
                         bid_btc_per_contract=bid,ask_btc_per_contract=ask,mark_btc_per_contract=market.positive(s.get('mark_price')),
                         bid_usd_equivalent=bid*index['price'] if bid is not None else None,
                         ask_usd_equivalent=ask*index['price'] if ask is not None else None,
                         open_interest=s.get('open_interest'),volume=s.get('volume'),summary_timestamp_utc=market.iso(stamp),
                         summary_age_seconds=age,summary_fresh=fresh))
    return rows, {'index':index,'retrieved_at_utc':market.iso(now),'source_urls':[index['source_url'],market.source('get_instruments',**params,expired='false'),market.source('get_book_summary_by_currency',**params)],
                  'note':'BTC inverse only. Bulk summary bids are indicative; no depth or guaranteed fills. Model deltas are undiscounted Black forward delta estimates from mark IV, not actual exchange Greeks. Missing/stale summaries are excluded from model analytics.'}


def _dates(rows, expiry):
    if expiry is None:
        return rows
    day = date.fromisoformat(expiry).isoformat()
    return [r for r in rows if r['expiry_utc'][:10] == day]


def get_options_chain(expiry, offset=0, limit=100):
    """All listed strikes for a date, paired puts and calls, paginated by strike."""
    if not 0 <= offset or not 1 <= limit <= 100:
        raise ValueError('offset >= 0; limit 1–100')
    date.fromisoformat(expiry)
    rows, meta = _snapshot()
    selected = _dates(rows,expiry)
    if not selected:
        return {**meta,'expiry_date':expiry,'rows':[],'total_strikes':0,'next_offset':None,'available_expiries':sorted({r['expiry_utc'] for r in rows})}
    grouped = defaultdict(dict)
    for r in selected:
        grouped[(r['expiry_utc'],r['strike'])][r['side']] = r
    ordered = [dict(expiry_utc=e,strike=k,put=legs.get('put'),call=legs.get('call')) for (e,k),legs in sorted(grouped.items())]
    return {**meta,'expiry_date':expiry,'total_strikes':len(ordered),'offset':offset,'next_offset':offset+limit if offset+limit<len(ordered) else None,'rows':ordered[offset:offset+limit]}


def _interpolate(points, target):
    """Interpolate only between observed points; average duplicate x values."""
    buckets = defaultdict(list)
    for x,y in points:
        buckets[x].append(y)
    pairs = sorted((x,statistics.mean(ys)) for x,ys in buckets.items())
    for x,y in pairs:
        if abs(x-target)<1e-10:
            return y
    for (x,a),(z,b) in zip(pairs,pairs[1:]):
        if x < target < z:
            return a+(b-a)*(target-x)/(z-x)
    return None


def surface_slice(rows):
    good = [r for r in rows if r['summary_fresh'] and r['model_forward_delta'] is not None]
    otm = [r for r in good if (r['strike'] <= r['forward_price'] if r['side']=='put' else r['strike'] >= r['forward_price'])]
    atm = _interpolate([(math.log(r['strike']/r['forward_price']),r['mark_iv_pct']) for r in otm],0)
    metrics = {'atm_iv_pct':atm,'eligible_otm_marks':len(otm),'listed_options':len(rows)}
    for d in (.10,.25):
        values = {s:_interpolate([(abs(r['model_forward_delta']),r['mark_iv_pct']) for r in otm if r['side']==s],d) for s in ('put','call')}
        suffix = str(int(d*100))
        p,c = values['put'],values['call']
        metrics.update({f'put_{suffix}d_iv_pct':p,f'call_{suffix}d_iv_pct':c,
                        f'put_minus_call_{suffix}d_iv_points':p-c if p is not None and c is not None else None,
                        f'butterfly_{suffix}d_iv_points':(p+c)/2-atm if p is not None and c is not None and atm is not None else None})
    return metrics


def get_volatility_surface(min_days=1.0,max_days=180.0,include_strikes=False,offset=0,limit=12):
    """Term structure and 10/25 delta put skew; optional strike grid, paginated by expiry."""
    if not 0 <= min_days <= max_days <= 730 or not 0 <= offset or not 1 <= limit <= 20:
        raise ValueError('Invalid DTE range or expiry pagination')
    rows,meta = _snapshot()
    groups = defaultdict(list)
    for r in rows:
        if min_days <= r['days_to_expiry'] <= max_days:
            groups[r['expiry_utc']].append(r)
    expiries = sorted(groups)
    result = []
    for e in expiries[offset:offset+limit]:
        rs = groups[e]
        item = dict(expiry_utc=e,days_to_expiry=rs[0]['days_to_expiry'],**surface_slice(rs))
        if include_strikes:
            item['marks'] = [{k:r[k] for k in ('strike','side','mark_iv_pct','model_forward_delta','summary_fresh')} for r in sorted(rs,key=lambda r:(r['strike'],r['side']))]
        result.append(item)
    return {**meta,'total_expiries':len(expiries),'next_offset':offset+limit if offset+limit<len(expiries) else None,'expiries':result,
            'method':'ATM interpolates OTM mark IV in log(strike/forward); skew interpolates mark IV by modeled absolute forward delta within each OTM wing. Positive put-minus-call means downside IV higher. No extrapolation; missing values are null. Not executable bid/ask IV.'}


def find_by_delta(target_delta,expiry=None,min_days=6.0,max_days=60.0,limit=5,verify_count=8,quantity_btc=1.0,fee_bps=3.0):
    """Bulk model shortlist, then verify/rerank using fresh actual exchange deltas."""
    if not .01 <= abs(target_delta) <= .99 or not 0 <= min_days <= max_days <= 730 or not 1 <= limit <= verify_count <= 10:
        raise ValueError('Use signed delta +/-0.01–0.99, valid DTE range, 1 <= limit <= verify_count <= 10')
    market.check_qty(quantity_btc)
    if not 0 <= fee_bps <= 10:
        raise ValueError('fee_bps must be 0–10')
    if expiry is not None:
        date.fromisoformat(expiry)
    rows,meta = _snapshot()
    eligible = [r for r in _dates(rows,expiry) if r['side']==('put' if target_delta<0 else 'call') and min_days<=r['days_to_expiry']<=max_days and r['model_forward_delta'] is not None]
    shortlist = sorted(eligible,key=lambda r:abs(r['model_forward_delta']-target_delta))[:verify_count]
    verified, errors = [], {}
    for r in shortlist:
        try:
            q = market.get_quote(r['instrument'],quantity_btc,20,fee_bps)
            delta = market.num((q.get('greeks') or {}).get('delta'))
            if not q['fresh_and_open'] or delta is None:
                raise RuntimeError('Missing actual delta or stale/non-open book')
            verified.append(dict(instrument=r['instrument'],strike=r['strike'],expiry_utc=r['expiry_utc'],model_forward_delta=r['model_forward_delta'],exchange_delta=delta,
                                 delta_distance=abs(delta-target_delta),mark_iv_pct=q['mark_iv_pct'],greeks=q['greeks'],bid_btc_per_contract=q['bid_native_per_btc'],ask_btc_per_contract=q['ask_native_per_btc'],
                                 index_price=q['index_price'],sell_estimate=q['sell_estimate'],buy_estimate=q['buy_estimate'],exchange_timestamp_utc=q['exchange_timestamp_utc'],source_url=q['source_url']))
        except (ValueError,RuntimeError,KeyError) as exc:
            errors[r['instrument']] = str(exc)
    verified.sort(key=lambda r:r['delta_distance'])
    return {**meta,'target_delta':target_delta,'eligible_model_candidates':len(eligible),'shortlisted':len(shortlist),'verified_count':len(verified),'rows':verified[:limit],'errors':errors,
            'completed_at_utc':market.iso(market.now_ms()),'method':'Ranks the model shortlist by actual exchange Black-Scholes delta, not an exhaustive exact-delta search. Sequential quote timestamps differ; recheck depth before use. Delta is not probability of profit.'}
