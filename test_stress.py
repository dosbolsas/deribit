import unittest
from unittest.mock import patch
import math
import time
import market
import position_builder as pb
import stress
import request_limits as limits

P='BTC-25DEC26-45000-P'
C='BTC-25DEC26-60000-C'
PERP=pb.PERP
NOW=1796411138703


def fixture():
    quotes={}
    for name in (P,C):
        k,t,side=stress.option_terms(name,NOW)
        price=stress.inverse_mark(k,50100.,t,80.,side)
        quotes[name]=dict(ticker=dict(instrument_name=name,index_price=50000.,mark_price=price,
            underlying_price=50100.,mark_iv=80.),book=dict(bids=[[max(price-.0005,.0001),20.]],asks=[[price+.0005,20.]]),
            timestamp_ms=NOW,source_url='test')
    quotes[PERP]=dict(ticker=dict(instrument_name=PERP,index_price=50000.,mark_price=50100.),
        book=dict(bids=[[50090.,100000.]],asks=[[50110.,100000.]]),timestamp_ms=NOW,source_url='test')
    return dict(quotes=quotes,index=50000.,timestamp_ms=NOW,source_urls=[])


def good_chart(body,line,shifts):
    equity=body['positions'][0]['amount']
    spot=body['tickers']['BTC']['index_price']
    base=equity*spot
    return [{'marginBalance':base,'im':base*.20,'mm':base*.16}[line]]


class StressTests(unittest.TestCase):
    def test_inverse_put_call_parity(self):
        c=stress.inverse_mark(45000.,50100.,.1,80.,'C')
        p=stress.inverse_mark(45000.,50100.,.1,80.,'P')
        self.assertAlmostEqual(c-p,1-45000/50100)

    def test_zero_shock_preserves_observed_marks(self):
        s=fixture()
        s['quotes'][P]['ticker']['mark_price']+=.001
        shifted,equity,pnl,legs=stress.shocked_snapshot({P:-5.,PERP:10000.},5.,s,0.,0.)
        self.assertEqual(pnl,0.)
        self.assertEqual(equity,5.)
        self.assertEqual(shifted['quotes'][P]['ticker']['mark_price'],s['quotes'][P]['ticker']['mark_price'])
        self.assertAlmostEqual(legs[0]['base_model_minus_observed_btc'],-.001)

    def test_joint_shock_loses_on_short_put(self):
        s=fixture()
        shifted,eq,pnl,legs=stress.shocked_snapshot({P:-5.},5.,s,-.3,60.)
        self.assertEqual(shifted['index'],35000.)
        self.assertEqual(legs[0]['shocked_iv_pct'],140.)
        self.assertLess(pnl,0.)
        self.assertAlmostEqual(eq,5.+pnl)
        self.assertAlmostEqual(pnl,-5*(legs[0]['shocked_mark']-legs[0]['old_mark']))

    def test_volatility_increase_at_fixed_price(self):
        s=fixture()
        _,_,pnl,_=stress.shocked_snapshot({P:-5.},5.,s,0.,50.)
        self.assertLess(pnl,0.)

    def test_perpetual_inverse_pnl_and_btc_collateral(self):
        s=fixture()
        _,eq,pnl,legs=stress.shocked_snapshot({PERP:50000.},5.,s,-.5,100.)
        self.assertAlmostEqual(pnl,50000*(1/50100.-1/25050.))
        self.assertAlmostEqual(eq,5.+pnl)
        self.assertEqual(legs[0]['amount_unit'],'USD_notional')

    def test_iv_floor_and_no_mutation(self):
        s=fixture()
        _,_,_,legs=stress.shocked_snapshot({P:1.},5.,s,0.,-100.)
        self.assertTrue(legs[0]['iv_floor_applied'])
        self.assertEqual(legs[0]['shocked_iv_pct'],1.)
        self.assertEqual(s['quotes'][P]['ticker']['mark_iv'],80.)

    def test_synthetic_margin_uses_shifted_equity_and_tickers(self):
        s=fixture()
        shifted,eq,_,_=stress.shocked_snapshot({P:-5.},5.,s,-.3,60.)
        with patch.object(pb,'chart',side_effect=good_chart) as chart:
            r=stress.margin_at_snapshot({P:-5.},eq,shifted)
        self.assertAlmostEqual(r['maintenance_margin_pct'],16.)
        body=chart.call_args_list[0].args[0]
        self.assertAlmostEqual(body['positions'][0]['amount'],eq)
        self.assertEqual(body['tickers']['BTC']['index_price'],35000.)
        self.assertEqual(body['tickers'][P]['mark_iv'],140.)
        self.assertEqual(chart.call_count,3)

    def test_insolvency_skips_margin_api(self):
        with patch.object(pb,'chart') as chart:
            r=stress.margin_at_snapshot({},-1.,fixture())
        self.assertEqual(r['risk_status'],'insolvent')
        self.assertTrue(r['maintenance_limit_reached'])
        chart.assert_not_called()

    def test_margin_contract_mismatch_fails(self):
        with patch.object(pb,'chart',return_value=[1.]):
            with self.assertRaisesRegex(RuntimeError,'does not match'):
                stress.margin_at_snapshot({},5.,fixture())

    def test_failed_margin_unknown_and_local_mode(self):
        with patch.object(pb,'chart',side_effect=RuntimeError('test failure')):
            r=stress.evaluate_scenarios({P:-1.},5.,fixture(),[(0.,0.)])
        self.assertEqual(r[0]['risk_status'],'unknown')
        self.assertIsNone(r[0]['maintenance_limit_reached'])
        with patch.object(pb,'chart') as chart:
            r=stress.evaluate_scenarios({P:-1.},5.,fixture(),[(0.,0.)],False)
        self.assertEqual(r[0]['risk_status'],'margin_not_evaluated')
        chart.assert_not_called()

    def test_scenario_validation(self):
        self.assertEqual(stress.parse_scenarios([dict(index_shift=-.3,iv_shift_points=60.)]),[(0.,0.),(-.3,60.)])
        for bad in ([dict(index_shift=-1.,iv_shift_points=60.)],[dict(index_shift=0.,iv_shift_points=float('nan'))],[dict(index_shift=-.3,iv_shift_points=60.)]*2):
            with self.assertRaises(ValueError):
                stress.parse_scenarios(bad)

    def test_screen_ranks_passing_and_rejects_unknown(self):
        def risk(positions,equity,snap,scenarios,include_margin,include_legs):
            passing=positions.get(P,0.)>=-2.
            return [dict(initial_margin_pct=20.,maintenance_margin_pct=16. if passing else None,
                         risk_status='below_maintenance_limit' if passing else 'unknown',modeled_equity_btc=equity)
                    for _ in scenarios]
        candidates=[dict(name='one',trades=[dict(instrument_name=P,amount=-1.)]),
                    dict(name='three',trades=[dict(instrument_name=P,amount=-3.)]),
                    dict(name='two',trades=[dict(instrument_name=P,amount=-2.)])]
        with patch.object(pb,'snapshot',return_value=fixture()),patch.object(stress,'evaluate_scenarios',side_effect=risk):
            r=stress.screen_income_candidates(5.,[],candidates)
        self.assertEqual(r['ranked_passing_names'],['two','one'])
        self.assertFalse(r['candidates'][1]['passes_screen'])

    def test_screen_requires_bidirectional_stress(self):
        with self.assertRaisesRegex(ValueError,'downside and one upside'):
            stress.screen_income_candidates(5.,[],[{}],scenarios=[dict(index_shift=-.3,iv_shift_points=60.)])

    def test_no_elp_point_rejects_when_distance_required(self):
        with patch.object(pb,'snapshot',return_value=fixture()),patch.object(pb,'chart',side_effect=good_chart),patch.object(pb,'liquidation',return_value=dict(current_liquidation_indicated=False,no_point_found=True,shift_pct=[])):
            r=stress.screen_income_candidates(5.,[],[dict(name='short',trades=[dict(instrument_name=P,amount=-1.)])],min_elp_distance_pct=30.)
        self.assertEqual(r['ranked_passing_names'],[])
        self.assertTrue(any('ELP' in x for x in r['candidates'][0]['rejection_reasons']))


class LimitTests(unittest.TestCase):
    def test_busy_rejects_without_queue(self):
        self.assertTrue(limits.SLOTS.acquire(False))
        self.assertTrue(limits.SLOTS.acquire(False))
        try:
            with self.assertRaisesRegex(RuntimeError,'Server busy'):
                limits.run(lambda:None)
        finally:
            limits.SLOTS.release()
            limits.SLOTS.release()

    def test_expired_budget_rejects(self):
        token=limits.DEADLINE.set(time.monotonic()-1)
        try:
            with self.assertRaisesRegex(RuntimeError,'budget exhausted'):
                limits.remaining()
        finally:
            limits.DEADLINE.reset(token)

    def test_failure_releases_slot_and_context(self):
        def fail():
            raise ValueError('test')
        with self.assertRaises(ValueError):
            limits.run(fail)
        self.assertIsNone(limits.DEADLINE.get())
        self.assertTrue(limits.run(lambda:True))


if __name__=='__main__':
    unittest.main()
