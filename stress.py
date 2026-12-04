"""Instantaneous joint spot/IV scenarios for BTC inverse options and perpetuals.

Local valuation is explicit; S:PM margin at a synthetic market snapshot is
requested from the experimental Position Builder API, not recreated locally.
No private data or credentials. No expiry/time/funding or liquidation path model.
"""
from datetime import datetime, timezone
import math
import market
import position_builder as pb
import request_limits as limits

DAY = 86400000
DEFAULT_SCENARIOS = [
    {'index_shift':-.10,'iv_shift_points':20.},
    {'index_shift':-.20,'iv_shift_points':40.},
    {'index_shift':-.30,'iv_shift_points':60.},
    {'index_shift':-.50,'iv_shift_points':100.},
    {'index_shift': .50,'iv_shift_points':60.},
]
SCREEN_SCENARIOS = [DEFAULT_SCENARIOS[2], DEFAULT_SCENARIOS[3], DEFAULT_SCENARIOS[4]]
FORMULA_DOC = 'https://support.deribit.com/hc/en-us/articles/31424939096093-Inverse-Options'
METHOD = ('Instantaneous shock at a fixed timestamp; all index/forward/perp mark prices scale '
          'proportionally (constant basis ratio), IV changes in absolute percentage points; '
          'inverse Black-Scholes/forward pricing in BTC. Zero shock retains exchange marks. '
          'Nonzero shock revalues from theoretical marks and reports any base-model discrepancy. '
          'S:PM margin is the experimental API evaluated at the synthetic shifted tickers, not '
          'actual future account margin. No time passage, funding, liquidation path or probability model.')


def parse_scenarios(scenarios=None, maximum=8):
    raw = DEFAULT_SCENARIOS if scenarios is None else scenarios
    if not isinstance(raw,list) or not 1 <= len(raw) <= maximum:
        raise ValueError(f'Provide 1–{maximum} scenario objects.')
    seen, out = {(0.,0.)}, [(0.,0.)]
    for s in raw:
        if not isinstance(s,dict) or set(s) != {'index_shift','iv_shift_points'}:
            raise ValueError('Scenario requires index_shift (decimal) and iv_shift_points (absolute points).')
        shift = pb.finite(s['index_shift'],'index shift',-.95,5.)
        vol = pb.finite(s['iv_shift_points'],'absolute IV point shift',-300.,300.)
        pair = (shift,vol)
        if pair == (0.,0.):
            continue
        if pair in seen:
            raise ValueError('Duplicate stress scenario.')
        seen.add(pair)
        out.append(pair)
    return out


def option_terms(name, stamp):
    pb.inverse_option(name)
    _, exp, strike, side = name.split('-')
    t = (datetime.strptime(exp,'%d%b%y').replace(hour=8,tzinfo=timezone.utc).timestamp()*1000-stamp)/(365*DAY)
    k = pb.finite(float(strike.replace('D','.')),'strike',1e-9)
    if t <= 0:
        raise ValueError('Expired option cannot be stressed.')
    return k, t, side


def inverse_mark(k, forward, years, iv_pct, side):
    """Deribit formula in BTC: N(d1) - (K/F) N(d2), or corresponding put."""
    if not all(math.isfinite(x) and x>0 for x in (k,forward,years,iv_pct)) or side not in ('C','P'):
        raise ValueError('Invalid inverse option pricing input.')
    v = iv_pct/100*math.sqrt(years)
    d1 = math.log(forward/k)/v+v/2
    d2 = d1-v
    cdf = lambda x: .5*math.erfc(-x/math.sqrt(2))
    if side == 'C':
        return max(0.,cdf(d1)-k/forward*cdf(d2))
    return max(0.,k/forward*cdf(-d2)-cdf(-d1))


def shocked_snapshot(positions, equity, snap, shift, vol):
    """Revalue a fixed portfolio; the BTC equity includes signed changes exactly once."""
    scale = 1+shift
    ref = snap['index']*scale
    quotes, details, pnl = {}, [], 0.
    zero = shift == 0 and vol == 0
    for name, amount in positions.items():
        old = snap['quotes'][name]['ticker']
        new = dict(old)
        new['index_price'] = old['index_price']*scale
        detail = {'instrument_name':name,'signed_amount':amount,'old_mark':old['mark_price']}
        if name == pb.PERP:
            new['mark_price'] = old['mark_price']*scale
            change = pb.perp_pnl(amount,old['mark_price'],new['mark_price'])
            detail.update(amount_unit='USD_notional',mark_unit='USD')
        else:
            k,t,side = option_terms(name,snap['timestamp_ms'])
            base_theoretical = inverse_mark(k,old['underlying_price'],t,old['mark_iv'],side)
            shocked_iv = max(1.,old['mark_iv']+vol)
            if zero:
                shocked_iv = old['mark_iv']
            new.update(underlying_price=old['underlying_price']*scale,mark_iv=shocked_iv)
            if not zero:
                new['mark_price'] = inverse_mark(k,new['underlying_price'],t,shocked_iv,side)
            change = amount*(new['mark_price']-old['mark_price'])
            detail.update(amount_unit='BTC_option',mark_unit='BTC_per_contract',old_iv_pct=old['mark_iv'],
                          shocked_iv_pct=shocked_iv,iv_floor_applied=(not zero and old['mark_iv']+vol<1.),
                          base_model_mark_btc=base_theoretical,base_model_minus_observed_btc=base_theoretical-old['mark_price'])
        detail.update(shocked_mark=new['mark_price'],mark_pnl_btc=change)
        pnl += change
        details.append(detail)
        quotes[name] = {**snap['quotes'][name],'ticker':new}
    shifted = {**snap,'index':ref,'quotes':quotes}
    return shifted,equity+pnl,pnl,details


def margin_at_snapshot(positions, equity, snap):
    """Ask the API for margin at zero additional price shift, with consistency checks."""
    if equity <= 0:
        return {'risk_status':'insolvent','maintenance_limit_reached':True,
                'initial_margin_usd':None,'maintenance_margin_usd':None,
                'initial_margin_pct':None,'maintenance_margin_pct':None,
                'margin_balance_usd':equity*snap['index'],'maintenance_headroom_usd':None,
                'margin_source':'local_nonpositive_equity; no API call'}
    body = pb.request_body(positions,equity,snap,'s:pm')
    mb = pb.chart(body,'marginBalance',[0.])[0]
    im = pb.chart(body,'im',[0.])[0]
    mm = pb.chart(body,'mm',[0.])[0]
    expected = equity*snap['index']
    if mb is None or abs(mb-expected)>max(1.,expected*.02) or mb<=0:
        raise RuntimeError('Synthetic S:PM zero-shift margin balance does not match modeled equity.')
    if im is None or mm is None or min(im,mm)<0 or mm>im+max(1.,im*.02):
        raise RuntimeError('Invalid synthetic initial/maintenance margins from Position Builder.')
    status,breach = pb.risk_status(mb,mm/mb)
    return {'risk_status':status,'maintenance_limit_reached':breach,'initial_margin_usd':im,
            'maintenance_margin_usd':mm,'initial_margin_pct':im/mb*100,
            'maintenance_margin_pct':mm/mb*100,'margin_balance_usd':mb,
            'maintenance_headroom_usd':mb-mm,
            'margin_source':'experimental Position Builder; zero additional shift on supplied snapshot'}


def evaluate_scenarios(positions,equity,snap,scenarios,include_margin=True,include_legs=False):
    rows = []
    for shift, vol in scenarios:
        limits.remaining()
        shifted, new_equity, pnl, legs = shocked_snapshot(positions,equity,snap,shift,vol)
        usd = new_equity*shifted['index']
        row = dict(index_shift_pct=shift*100,iv_shift_points=vol,shocked_index_usd=shifted['index'],
                   derivative_mark_pnl_btc=pnl,modeled_equity_btc=new_equity,modeled_equity_usd=usd,
                   total_equity_change_usd=usd-equity*snap['index'])
        if include_margin:
            try:
                row.update(margin_at_snapshot(positions,new_equity,shifted))
            except RuntimeError as exc:
                row.update(risk_status='unknown',maintenance_limit_reached=None,margin_error=str(exc),
                           initial_margin_pct=None,maintenance_margin_pct=None)
        else:
            row.update(risk_status='insolvent' if new_equity<=0 else 'margin_not_evaluated',
                       maintenance_limit_reached=True if new_equity<=0 else None,
                       initial_margin_pct=None,maintenance_margin_pct=None)
        if include_legs:
            row['legs'] = legs
        rows.append(row)
    return rows


def stress_portfolio(balance_btc,existing_positions,scenarios=None,balance_kind='cash',include_margin=True,include_legs=True):
    positions = pb.positions_map(existing_positions)
    parsed = parse_scenarios(scenarios)
    snap = pb.snapshot(positions)
    equity = pb.starting_equity(balance_btc,balance_kind,positions,snap)
    return {**pb.metadata(snap,'s:pm'),'method':METHOD,'formula_source_url':FORMULA_DOC,
            'modeled_starting_equity_btc':equity,
            'scenarios':evaluate_scenarios(positions,equity,snap,parsed,include_margin,include_legs),
            'note':'Nonpositive equity is an insolvency flag. Failed/unavailable margin is unknown, never safe. Synthetic tickers and modeled equity are sent to Deribit only when include_margin=true.'}


def screen_income_candidates(balance_btc,existing_positions,candidates,balance_kind='cash',scenarios=None,
                             max_initial_margin_pct=25.,max_stress_maintenance_pct=50.,
                             max_stress_loss_btc=None,min_elp_distance_pct=None,
                             fee_bps=3.,perp_fee_bps=3.5,depth=20):
    """Rank only explicit candidate trade sets that pass every requested risk screen."""
    im_cap = pb.finite(max_initial_margin_pct,'initial margin cap percent',0.,100.)
    mm_cap = pb.finite(max_stress_maintenance_pct,'stress maintenance cap percent',0.,100.)
    loss_cap = None if max_stress_loss_btc is None else pb.finite(max_stress_loss_btc,'BTC mark-loss cap',0.,1000.)
    elp_cap = None if min_elp_distance_pct is None else pb.finite(min_elp_distance_pct,'ELP distance floor',0.,100.)
    pb.finite(fee_bps,'option fee bps',0.,10.)
    pb.finite(perp_fee_bps,'perpetual fee bps',0.,10.)
    existing = pb.positions_map(existing_positions)
    if not isinstance(candidates,list) or not 1<=len(candidates)<=3:
        raise ValueError('Provide 1–3 explicit candidate trade sets.')
    parsed = parse_scenarios(SCREEN_SCENARIOS if scenarios is None else scenarios,maximum=4)
    if not any(s < 0 and v > 0 for s,v in parsed) or not any(s > 0 and v > 0 for s,v in parsed):
        raise ValueError('Income screen requires at least one downside and one upside price shock, both with higher IV.')
    if len(candidates)*len(parsed)>12:
        raise ValueError('At most 12 candidate/scenario valuations per request; split the comparison.')
    sets, names, labels = [],set(existing),set()
    for c in candidates:
        if not isinstance(c,dict) or set(c)!={'name','trades'} or not isinstance(c['name'],str) or not 1<=len(c['name'])<=100 or c['name'] in labels:
            raise ValueError('Candidates require distinct names (1–100 characters) and trades.')
        changes = pb.positions_map(c['trades'])
        if not changes:
            raise ValueError('Candidate trades cannot be empty.')
        sets.append((c['name'],changes))
        labels.add(c['name'])
        names.update(changes)
    snap = pb.snapshot(names,depth)
    equity = pb.starting_equity(balance_btc,balance_kind,existing,snap)
    results = []
    for label,changes in sets:
        limits.remaining()
        item = {'name':label,'passes_screen':False,'rejection_reasons':[]}
        reasons = item['rejection_reasons']
        try:
            positions,new_equity,cash = pb.hypothetical_trade(existing,changes,equity,snap,fee_bps,perp_fee_bps)
            item.update(cash,modeled_equity_btc=new_equity)
            rows = evaluate_scenarios(positions,new_equity,snap,parsed,True,False)
            item['scenarios'] = rows
            current = rows[0]
            if cash['net_premium_cash_flow_btc']<=0:
                reasons.append('No positive net opening cash flow.')
            if current['initial_margin_pct'] is None or current['initial_margin_pct']>im_cap:
                reasons.append('Current IM unknown or over cap.')
            if any(r['risk_status'] not in ('below_maintenance_limit',) or r['maintenance_margin_pct'] is None or r['maintenance_margin_pct']>mm_cap for r in rows):
                reasons.append('A scenario has unknown risk, insolvency, maintenance breach or utilisation over cap.')
            if loss_cap is not None and any(equity-r['modeled_equity_btc']>loss_cap for r in rows):
                reasons.append('A scenario exceeds mark-to-market BTC loss budget including entry costs.')
            if elp_cap is not None:
                elp = pb.liquidation(pb.request_body(positions,new_equity,snap,'s:pm'),snap['index'])
                item['liquidation'] = elp
                if elp['current_liquidation_indicated'] or elp['no_point_found'] or any(abs(v)<elp_cap for v in elp['shift_pct']):
                    reasons.append('ELP distance is unknown, current, or closer than requested in at least one direction.')
        except (ValueError,RuntimeError) as exc:
            reasons.append(str(exc))
        item['passes_screen'] = not reasons
        results.append(item)
    ranked = sorted((r for r in results if r['passes_screen']),key=lambda r:r['net_premium_cash_flow_btc'],reverse=True)
    return {**pb.metadata(snap,'s:pm'),'method':METHOD,'formula_source_url':FORMULA_DOC,'baseline_equity_btc':equity,
            'risk_limits':dict(max_initial_margin_pct=im_cap,max_stress_maintenance_pct=mm_cap,
                               max_stress_loss_btc=loss_cap,min_elp_distance_pct=elp_cap),
            'ranked_passing_names':[r['name'] for r in ranked],'candidates':results,
            'note':'Ranking is only net opening cash flow among explicitly supplied candidates; not a market-wide search, expected profit, safe-trade recommendation, or recurring income forecast. No passing candidates is valid.'}
