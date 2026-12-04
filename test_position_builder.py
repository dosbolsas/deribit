"""Offline contract, accounting and failure-mode tests for Position Builder."""
import unittest
from unittest.mock import patch, Mock

import position_builder as pb

P = 'BTC-25DEC99-45000-P'
Q = 'BTC-25DEC99-35000-P'


def fake_snapshot():
    def quote(name, mark, bid, ask):
        return {'ticker':dict(instrument_name=name,index_price=50000.,mark_price=mark,
                              underlying_price=50100.,mark_iv=90.),
                'book':dict(bids=[[bid,20.]],asks=[[ask,20.]]),
                'timestamp_ms':1796411138703,'source_url':'https://www.deribit.com/example'}
    return dict(quotes={P:quote(P,.04,.039,.041), Q:quote(Q,.01,.009,.011)},
                index=50000.,timestamp_ms=1796411138703,source_urls=[])


def fake_rpc(endpoint, body):
    if endpoint=='calculate_elp':
        return [-50.25]
    shifts=body['indexShifts']
    line=body['chartLineType']
    equity=body['positions'][0]['amount']
    values={'im':equity*50000.*.04,'mm':equity*50000.*.03,'imRatio':.04,'mmRatio':.03,'marginBalance':equity*50000.}
    return {'indexShifts':shifts,'values':[values[line]]*len(shifts)}


class PositionBuilderTests(unittest.TestCase):
    def test_cash_and_equity_distinct(self):
        snap=fake_snapshot()
        self.assertAlmostEqual(pb.starting_equity(5.,'cash',{P:-5.},snap),4.8)
        self.assertAlmostEqual(pb.starting_equity(5.,'equity',{P:-5.},snap),5.)
        self.assertAlmostEqual(pb.starting_equity(5.,'cash',{P:5.},snap),5.2)

    def test_premium_not_equity_profit(self):
        snap=fake_snapshot()
        positions,equity,trade=pb.hypothetical_trade({P:-5.},{Q:-2.},4.8,snap)
        self.assertEqual(positions,{P:-5.,Q:-2.})
        self.assertAlmostEqual(trade['net_premium_cash_flow_btc'],.0174)
        self.assertAlmostEqual(equity,4.7974)
        self.assertAlmostEqual(trade['equity_change_btc'],-.0026)

    def test_buy_closes_existing_short(self):
        positions,equity,trade=pb.hypothetical_trade({P:-5.},{P:5.},4.8,fake_snapshot())
        self.assertEqual(positions,{})
        self.assertAlmostEqual(trade['net_premium_cash_flow_btc'],-.2065)
        self.assertAlmostEqual(equity,4.7935)

    def test_insufficient_depth(self):
        with self.assertRaisesRegex(ValueError,'Insufficient'):
            pb.hypothetical_trade({}, {Q:-21.},5.,fake_snapshot())

    def test_unsupported_instruments_and_duplicate(self):
        for name in ['ETH-25DEC99-45000-P','BTC_USDC-25DEC99-45000-P','BTC-PERPETUAL']:
            with self.assertRaises(ValueError):
                pb.positions_map([dict(instrument_name=name,amount=-1.)])
        with self.assertRaises(ValueError):
            pb.positions_map([dict(instrument_name=P,amount=-1.)]*2)

    def test_shifts_include_zero_and_reject_bad(self):
        self.assertEqual(pb.normalized_shifts([.2,-.4]),[-.4,0.,.2])
        for bad in [[-1.],[float('nan')],[.2,.2],[]]:
            with self.assertRaises(ValueError):
                pb.normalized_shifts(bad)

    @patch('position_builder.rpc',side_effect=fake_rpc)
    @patch('position_builder.snapshot',return_value=fake_snapshot())
    def test_simulation_units_and_elp(self, snap, rpc):
        out=pb.simulate_portfolio(5.,[dict(instrument_name=P,amount=-5.)],index_shifts=[-.5,.2])
        self.assertEqual(out['margin_type'],'s:pm')
        self.assertAlmostEqual(out['modeled_equity_btc'],4.8)
        self.assertAlmostEqual(out['current']['maintenance_margin_pct'],3.)
        self.assertAlmostEqual(out['liquidation']['approx_btc_index_usd'][0],24875.)
        self.assertEqual(len(out['scenarios']),3)
        self.assertEqual(rpc.call_count,6)
        sent=rpc.call_args_list[0].args[1]
        self.assertEqual(sent['positions'][0],dict(instrument_name='BTC',amount=4.8))

    @patch('position_builder.rpc',side_effect=fake_rpc)
    @patch('position_builder.snapshot',return_value=fake_snapshot())
    def test_comparison_independent_and_same_snapshot(self, snap, rpc):
        out=pb.compare_portfolios(5.,[dict(instrument_name=P,amount=-5.)],
             [dict(name='sell',trades=[dict(instrument_name=Q,amount=-2.)]),
              dict(name='buy',trades=[dict(instrument_name=Q,amount=1.)])],index_shifts=[-.5,0.])
        snap.assert_called_once()
        self.assertAlmostEqual(out['baseline']['modeled_equity_btc'],4.8)
        self.assertAlmostEqual(out['candidates'][0]['modeled_equity_btc'],4.7974)
        self.assertAlmostEqual(out['candidates'][1]['modeled_equity_btc'],4.7987)
        self.assertEqual(out['candidates'][0]['current_mm_change_percentage_points'],0.)
        self.assertTrue(all(c.args[1]['calculationTimestamp']==1796411138703 for c in rpc.call_args_list))

    @patch('position_builder.rpc',return_value=[])
    def test_no_elp_is_not_safety_claim(self, rpc):
        out=pb.liquidation({},50000.)
        self.assertTrue(out['no_point_found'])
        self.assertEqual(out['approx_btc_index_usd'],[])

    @patch('position_builder.rpc',return_value=[0])
    def test_current_liquidation(self, rpc):
        self.assertTrue(pb.liquidation({},50000.)['current_liquidation_indicated'])

    @patch('position_builder.rpc',return_value={'indexShifts':[0.],'values':[None]})
    def test_missing_ratio_not_zero(self, rpc):
        self.assertEqual(pb.chart({},'mmRatio',[0.]),[None])

    @patch('position_builder.rpc',return_value={'indexShifts':[.5],'values':[.1]})
    def test_bad_chart_echo(self, rpc):
        with self.assertRaises(RuntimeError):
            pb.chart({},'mmRatio',[0.])

    @patch('position_builder.httpx.Client')
    def test_fixed_endpoint_and_no_redirects(self, client):
        response=Mock()
        response.json.return_value=[-50.]
        client.return_value.__enter__.return_value.post.return_value=response
        self.assertEqual(pb.rpc('calculate_elp',{}),[-50.])
        self.assertFalse(client.call_args.kwargs['follow_redirects'])
        self.assertEqual(client.return_value.__enter__.return_value.post.call_args.args[0],
                         pb.BASE+'calculate_elp')
        with self.assertRaises(ValueError):
            pb.rpc('private/buy',{})

    @patch('position_builder.market.now_ms',return_value=1796411138703)
    @patch('position_builder.market.rpc',return_value={'instrument_name':P,'state':'open','timestamp':1796411000000})
    def test_stale_book_fails(self, rpc, clock):
        with self.assertRaisesRegex(RuntimeError,'Stale'):
            pb.snapshot([P])


    def test_spm_only(self):
        for mode in ('s:sm','x:pm','x:sm'):
            with self.assertRaisesRegex(ValueError,'s:pm'):
                pb.simulate_portfolio(5.,[],margin_type=mode)

    def test_perp_usd_units_and_equity(self):
        p = pb.PERP
        snap = fake_snapshot()
        snap['quotes'][p] = {'ticker':{'mark_price':50000.}}
        self.assertEqual(pb.positions_map([dict(instrument_name=p,amount=10000.)]),{p:10000.})
        for qty in (1.,10005.,.5):
            with self.assertRaises(ValueError):
                pb.positions_map([dict(instrument_name=p,amount=qty)])
        with self.assertRaisesRegex(ValueError,'requires balance_kind=equity'):
            pb.starting_equity(5.,'cash',{p:10000.},snap)
        self.assertEqual(pb.starting_equity(5.,'equity',{p:10000.},snap),5.)
        self.assertEqual(pb.position_mark_btc({p:10000.},snap),0.)

    def test_perp_trade_uses_harmonic_average(self):
        entry,fee,pnl = pb.perp_trade({'asks':[[50000.,5000.],[51000.,5000.]]},10000.,50500.,3.5)
        expected = 10000/(5000/50000+5000/51000)
        self.assertAlmostEqual(entry,expected)
        self.assertAlmostEqual(fee,(5000/50000+5000/51000)*.00035)
        self.assertAlmostEqual(pnl,10000*(1/expected-1/50500))
        with self.assertRaisesRegex(ValueError,'Insufficient'):
            pb.perp_trade({'asks':[[50000.,10.]]},10000.,50000.,3.5)

    def test_perp_trade_has_no_option_premium(self):
        p=pb.PERP
        snap=fake_snapshot()
        snap['quotes'][p] = dict(ticker=dict(index_price=50000.,mark_price=51000.),
            book={'asks':[[50000.,20000.]]},timestamp_ms=snap['timestamp_ms'],source_url='test')
        positions,equity,trade=pb.hypothetical_trade({}, {p:10000.},1.,snap)
        self.assertEqual(positions,{p:10000.})
        self.assertAlmostEqual(trade['net_premium_cash_flow_btc'],-.00007)
        self.assertAlmostEqual(trade['perpetual_immediate_mark_pnl_btc'],10000*(1/50000-1/51000))
        self.assertAlmostEqual(equity,1.+trade['perpetual_immediate_mark_pnl_btc']-.00007)
        self.assertEqual(trade['estimated_fills'][0]['amount_unit'],'USD_notional')

    def test_insolvent_ratio_not_safe(self):
        self.assertEqual(pb.risk_status(-100.,-.5),('insolvent',True))
        self.assertEqual(pb.risk_status(0.,None),('insolvent',True))
        self.assertEqual(pb.risk_status(100.,-.1),('unknown',None))
        self.assertEqual(pb.risk_status(None,.1),('unknown',None))
        self.assertEqual(pb.risk_status(100.,1.),('maintenance_breach',True))

    @patch('position_builder.rpc')
    def test_abbreviated_scenario_checks_balance(self,rpc):
        def fake(endpoint,body):
            r=fake_rpc(endpoint,body)
            if endpoint=='calculate_chart':
                line=body['chartLineType']
                if line=='marginBalance':r['values'][0]=-50.
                if line in ('mmRatio','imRatio'):r['values'][0]=-.5
            return r
        rpc.side_effect=fake
        out=pb.evaluate({P:-1.},5.,fake_snapshot(),'s:pm',[-.5,0.],full=False,include_elp=False)
        self.assertEqual(out['scenarios'][0]['risk_status'],'insolvent')
        self.assertTrue(out['scenarios'][0]['maintenance_limit_reached'])
        self.assertIsNone(out['scenarios'][0]['maintenance_margin_pct'])

    @patch('position_builder.rpc')
    def test_abbreviated_current_balance_mismatch_fails(self,rpc):
        def fake(endpoint,body):
            r=fake_rpc(endpoint,body)
            if endpoint=='calculate_chart' and body['chartLineType']=='marginBalance':
                r['values']=[1.]*len(body['indexShifts'])
            return r
        rpc.side_effect=fake
        with self.assertRaisesRegex(RuntimeError,'zero-shift'):
            pb.evaluate({P:-1.},5.,fake_snapshot(),'s:pm',[0.],full=False,include_elp=False)

    @patch('position_builder.rpc')
    def test_current_breach_overrides_empty_elp(self,rpc):
        def fake(endpoint,body):
            if endpoint=='calculate_elp':return []
            r=fake_rpc(endpoint,body)
            if body['chartLineType']=='mmRatio':r['values']=[1.1]*len(body['indexShifts'])
            return r
        rpc.side_effect=fake
        out=pb.evaluate({P:-1.},5.,fake_snapshot(),'s:pm',[0.],full=False)
        self.assertTrue(out['current']['maintenance_limit_reached'])
        self.assertTrue(out['liquidation']['current_liquidation_indicated'])


if __name__=='__main__':
    unittest.main()
