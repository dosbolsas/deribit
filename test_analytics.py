import math
import statistics
import unittest
from unittest.mock import patch
import analytics as a
import market

DAY = a.DAY
NOW = 20800*DAY+DAY//2


class AnalyticsTests(unittest.TestCase):
    def test_rank_and_percentile_differ(self):
        r = a._window_metrics([20,20,20,100],50,4)
        self.assertAlmostEqual(r['iv_rank_pct'],37.5)
        self.assertAlmostEqual(r['iv_percentile_pct'],75)

    def test_rank_ties_and_flat(self):
        r = a._window_metrics([40]*30,40,30)
        self.assertIsNone(r['iv_rank_pct'])
        self.assertEqual(r['iv_percentile_pct'],0)

    def test_rank_coverage(self):
        self.assertIsNone(a._window_metrics([40]*26,50,30)['iv_rank_pct'])

    def test_dvol_pagination_and_order(self):
        today = NOW//DAY*DAY
        data = [[today-i*DAY,40+i%20,50,20,40+i%20] for i in range(366)]
        data[0][-1] = 90
        first, second = data[:100],data[99:]
        with patch.object(market,'now_ms',return_value=NOW),patch.object(market,'rpc',side_effect=[{'data':first,'continuation':first[-1][0]},{'data':second[::-1],'continuation':None}]) as rpc:
            r = a.get_iv_rank()
        self.assertEqual(rpc.call_count,2)
        self.assertEqual(r['latest_dvol_index_points'],90)
        self.assertTrue(r['latest_candle_may_be_incomplete'])
        self.assertEqual(r['windows_days']['365']['observations'],365)
        self.assertEqual(r['windows_days']['365']['iv_percentile_pct'],100)

    def test_stale_dvol_rejected(self):
        with patch.object(market,'now_ms',return_value=NOW),patch.object(market,'rpc',return_value={'data':[[NOW-5*DAY,40,40,40,40]],'continuation':None}):
            with self.assertRaises(RuntimeError):a.get_iv_rank()

    def test_realized_volatility_annualization(self):
        end = NOW//DAY*DAY-DAY
        prices = [100.0]
        for i in range(90):prices.append(prices[-1]*math.exp(.01 if i%2 else -.01))
        series = [[end-(90-i)*DAY,p] for i,p in enumerate(prices)]
        with patch.object(market,'now_ms',return_value=NOW),patch.object(market,'rpc',return_value=series+[[NOW,1.0]]):
            r = a.get_realized_volatility()
        self.assertAlmostEqual(r['windows_days']['90']['annualized_rv_pct'],statistics.stdev([-.01,.01]*45)*math.sqrt(365)*100)
        self.assertEqual(r['windows_days']['30']['price_samples'],31)

    def test_realized_missing_day(self):
        end = NOW//DAY*DAY-DAY
        series = [[end-i*DAY,100+i] for i in range(31) if i!=3]
        with patch.object(market,'now_ms',return_value=NOW),patch.object(market,'rpc',return_value=series):
            self.assertIsNone(a.get_realized_volatility()['windows_days']['7']['annualized_rv_pct'])

    def test_delta_model_and_units(self):
        c = a.model_delta(50000,50000,365,20,'call')
        self.assertAlmostEqual(c,.5398278373)
        self.assertAlmostEqual(a.model_delta(50000,50000,365,20,'put'),c-1)
        self.assertIsNone(a.model_delta(50000,None,365,20,'put'))

    def test_no_interpolation_outside_range(self):
        self.assertEqual(a._interpolate([(0,50),(1,60)],.5),55)
        self.assertIsNone(a._interpolate([(0,50),(1,60)],2))

    def fixture(self):
        expiry = NOW+7*DAY
        names = ['BTC-18DEC26-48000-P','BTC-18DEC26-48000-C','BTC-18DEC26-52000-P','BTC_USDC-18DEC26-48000-P']
        specs = [dict(instrument_name=n,expiration_timestamp=expiry,strike=48000 if '48000' in n else 52000,option_type='put' if n.endswith('P') else 'call',is_active=True) for n in names]
        summaries = [dict(instrument_name=n,creation_timestamp=NOW,underlying_price=50000,mark_iv=60,bid_price=.02,ask_price=.021,mark_price=.0205) for n in names[:2]]
        def fake(method,**params):
            if method=='get_index_price':return {'index_price':50000}
            if method=='get_instruments':return specs
            if method=='get_book_summary_by_currency':return summaries
            raise AssertionError(method)
        return expiry,fake

    def test_chain_keeps_missing_marks_and_pairs(self):
        expiry,fake=self.fixture()
        with patch.object(market,'now_ms',return_value=NOW),patch.object(market,'rpc',side_effect=fake):
            r=a.get_options_chain(market.iso(expiry)[:10],limit=1)
            last=a.get_options_chain(market.iso(expiry)[:10],offset=1,limit=1)
        self.assertEqual(r['total_strikes'],2)
        self.assertEqual(r['next_offset'],1)
        self.assertEqual(r['rows'][0]['put']['bid_usd_equivalent'],1000)
        self.assertIsNone(last['rows'][0]['put']['model_forward_delta'])
        self.assertIsNone(last['rows'][0]['call'])
        self.assertIsNone(last['next_offset'])

    def test_surface_skew_and_missing_wings(self):
        def row(k,s,d,iv,fresh=True):return dict(strike=k,side=s,model_forward_delta=d,mark_iv_pct=iv,forward_price=50000,summary_fresh=fresh)
        rows=[row(40000,'put',-.1,90),row(45000,'put',-.25,70),row(49000,'put',-.4,60),row(51000,'call',.4,55),row(55000,'call',.25,50),row(60000,'call',.1,45),row(65000,'call',.05,999,False)]
        r=a.surface_slice(rows)
        self.assertEqual(r['put_minus_call_25d_iv_points'],20)
        self.assertEqual(r['put_minus_call_10d_iv_points'],45)
        self.assertEqual(r['eligible_otm_marks'],6)
        self.assertIsNone(a.surface_slice(rows[:3])['put_minus_call_25d_iv_points'])

    def test_delta_search_verifies_book(self):
        expiry,fake=self.fixture()
        q=dict(fresh_and_open=True,greeks={'delta':-.21},mark_iv_pct=60,bid_native_per_btc=.02,ask_native_per_btc=.021,index_price=50000,sell_estimate={'net_usd_equivalent':4925},buy_estimate=None,exchange_timestamp_utc=market.iso(NOW),source_url='test')
        with patch.object(market,'now_ms',return_value=NOW),patch.object(market,'rpc',side_effect=fake),patch.object(market,'get_quote',return_value=q) as verify:
            r=a.find_by_delta(-.25,expiry=market.iso(expiry)[:10],quantity_btc=5)
        self.assertEqual(r['eligible_model_candidates'],1)
        self.assertEqual(r['rows'][0]['exchange_delta'],-.21)
        self.assertEqual(r['rows'][0]['sell_estimate']['net_usd_equivalent'],4925)
        self.assertEqual(verify.call_args.args[1],5)

    def test_delta_search_rejects_stale_book(self):
        expiry,fake=self.fixture()
        with patch.object(market,'now_ms',return_value=NOW),patch.object(market,'rpc',side_effect=fake),patch.object(market,'get_quote',return_value={'fresh_and_open':False}):
            r=a.find_by_delta(-.25,expiry=market.iso(expiry)[:10])
        self.assertEqual(r['verified_count'],0)
        self.assertEqual(len(r['errors']),1)

    def test_invalid_args_and_allowlist(self):
        for target in (0,float('nan'),1.5):
            with self.assertRaises(ValueError):a.find_by_delta(target)
        self.assertIn('get_volatility_index_data',market.METHODS)
        self.assertIn('get_index_chart_data',market.METHODS)
        self.assertFalse(any('private' in method for method in market.METHODS))

if __name__=='__main__':unittest.main()
