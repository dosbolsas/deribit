"""Live synthetic-only contract test for the new risk tools. No user/account data."""
import json
import math
import market
import position_builder as pb
import stress
import request_limits as limits


def main():
    # Check that the experimental upstream interprets inverse perp amounts as USD,
    # and marks the existing position from the supplied current perp mark.
    snap=pb.snapshot([pb.PERP])
    pos={pb.PERP:10000.}
    m=snap['quotes'][pb.PERP]['ticker']['mark_price']
    base=1.
    chart=limits.run(pb.evaluate,pos,base,snap,'s:pm',[-.2,0.,.2],True,False)
    for row in chart['scenarios']:
        scale=1+row['index_shift_pct']/100
        expected=(base+pb.perp_pnl(10000.,m,m*scale))*snap['index']*scale
        assert math.isclose(row['margin_balance_usd'],expected,rel_tol=.02,abs_tol=1.), (row,expected)
        assert row['risk_status']=='below_maintenance_limit',row
    assert chart['current']['maintenance_margin_usd']>0,chart
    # Mixed BTC options and USD perp notional, with an explicit combined price/IV shock.
    now=market.now_ms()
    spot=market.index()['price']
    ins=market.rpc('get_instruments',currency='BTC',kind='option',expired='false')
    puts=[i for i in ins if i.get('option_type')=='put' and i.get('instrument_name','').startswith('BTC-')
          and now+7*86400000<i['expiration_timestamp']<now+60*86400000]
    near=min(puts,key=lambda i:abs(i['strike']/spot-.85)+abs((i['expiration_timestamp']-now)/86400000-21)/100)
    name=near['instrument_name']
    legs=[dict(instrument_name=name,amount=-1.),dict(instrument_name=pb.PERP,amount=10000.)]
    out=limits.run(stress.stress_portfolio,2.,legs,[dict(index_shift=-.2,iv_shift_points=40.)],'equity',True,True)
    baseline,shock=out['scenarios']
    assert baseline['modeled_equity_btc']==2. and baseline['derivative_mark_pnl_btc']==0.
    assert shock['derivative_mark_pnl_btc']<0
    assert all(r['risk_status'] in ('below_maintenance_limit','maintenance_breach') for r in out['scenarios']),out
    assert shock['maintenance_margin_usd']>0
    assert math.isclose(shock['margin_balance_usd'],shock['modeled_equity_usd'],rel_tol=.02,abs_tol=1.)
    # Exercise the actual candidate screener; it can legitimately find no passing trades.
    candidates=[dict(name='synthetic income put',trades=[dict(instrument_name=name,amount=-1.)])]
    screen=limits.run(stress.screen_income_candidates,2.,[],candidates,
        scenarios=[dict(index_shift=-.3,iv_shift_points=60.),dict(index_shift=.5,iv_shift_points=60.)])
    candidate=screen['candidates'][0]
    assert 'scenarios' in candidate and len(candidate['scenarios'])==3,candidate
    assert all(r['risk_status'] in ('below_maintenance_limit','maintenance_breach','insolvent') for r in candidate['scenarios']),candidate
    print(json.dumps({'synthetic_perpetual_check':chart,'synthetic_joint_stress':out,'synthetic_income_screen':screen},indent=2,allow_nan=False))


if __name__=='__main__':
    main()
