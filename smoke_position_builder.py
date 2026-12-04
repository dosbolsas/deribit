"""Opt-in live Position Builder smoke test with synthetic positions only."""
import json
from datetime import datetime, timezone
import market
import position_builder as pb

def main():
    spot=market.index()['price']
    now=market.now_ms()
    instruments=market.rpc('get_instruments',currency='BTC',kind='option',expired='false')
    puts=[i for i in instruments if i.get('option_type')=='put'
          and i.get('instrument_name','').startswith('BTC-')
          and now+7*86400000<i['expiration_timestamp']<now+60*86400000]
    near=min(puts,key=lambda i:abs(i['strike']/spot-.85)+abs((i['expiration_timestamp']-now)/86400000-21)/100)
    others=[i for i in puts if i['expiration_timestamp']==near['expiration_timestamp'] and i['strike']<near['strike']]
    wing=min(others,key=lambda i:abs(i['strike']/spot-.65))
    baseline=[dict(instrument_name=near['instrument_name'],amount=-1.)]
    result=pb.simulate_portfolio(1.,baseline,balance_kind='equity',index_shifts=[-.5,-.25,0.,.25,.5])
    assert result['current']['maintenance_margin_ratio'] is not None
    assert result['liquidation'] is not None
    compare=pb.compare_portfolios(1.,baseline,[dict(name='synthetic protective put',
         trades=[dict(instrument_name=wing['instrument_name'],amount=1.)])],
         balance_kind='equity',index_shifts=[-.5,-.25,0.,.25,.5])
    assert not compare['candidates'][0].get('error'), compare['candidates'][0].get('error')
    print(json.dumps({'synthetic_baseline':result,'synthetic_comparison':compare},indent=2,allow_nan=False))

if __name__=='__main__':
    main()
