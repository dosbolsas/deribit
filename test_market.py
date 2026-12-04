import unittest
from unittest.mock import patch
import market

class MarketTests(unittest.TestCase):
    def test_fee_cap(self):
        self.assertAlmostEqual(market.standard_fee(1000, 50000), 15)
        self.assertAlmostEqual(market.standard_fee(20, 50000), 2.5)
        self.assertEqual(market.standard_fee(1000, 50000, 0), 0)
    def test_inverse_book_sweep(self):
        r = market.book_fill([[.02,2],[.019,3]],5,50000,50000,3)
        self.assertTrue(r['full_size_available_in_returned_depth'])
        self.assertAlmostEqual(r['gross_usd_equivalent'],4850)
        self.assertAlmostEqual(r['net_usd_equivalent'],4775)
    def test_linear_buy_sweep(self):
        r = market.book_fill([[1000,2],[1020,3]],5,1,50000,3,False)
        self.assertAlmostEqual(r['net_usd_equivalent'],5135)
    def test_insufficient_depth(self):
        r = market.book_fill([[1000,2]],5,1,50000,3)
        self.assertFalse(r['full_size_available_in_returned_depth'])
        self.assertIsNone(r['net_usd_equivalent'])
        self.assertEqual(r['displayed_fill_btc'],2)
    def test_no_private_methods(self):
        with self.assertRaises(ValueError):
            market.rpc('private/buy')
        with self.assertRaises(ValueError):
            market.check_name('https://example.com')
    def test_quote_stale(self):
        with patch.object(market,'rpc',return_value={'timestamp':market.now_ms()-60000,'index_price':50000,'state':'open'}):
            r=market.get_quote('BTC-11DEC26-48000-P')
        self.assertFalse(r['fresh_and_open'])
        self.assertIsNone(r['sell_estimate'])
    def test_quote_open(self):
        book={'timestamp':market.now_ms(),'index_price':50000,'state':'open','best_bid_price':.02,'best_ask_price':.021,'bids':[[.02,5]],'asks':[[.021,5]]}
        with patch.object(market,'rpc',return_value=book):
            r=market.get_quote('BTC-11DEC26-48000-P',5)
        self.assertEqual(r['sell_estimate']['net_usd_equivalent'],4925)
        self.assertEqual(r['buy_estimate']['net_usd_equivalent'],5325)
    def test_halted(self):
        with patch.object(market,'rpc',return_value={'timestamp':market.now_ms(),'index_price':50000,'state':'halted'}):
            self.assertIsNone(market.get_quote('BTC-11DEC26-48000-P')['sell_estimate'])
    def test_chain_scan_filters(self):
        expiry=market.now_ms()+8*86400000
        spec={'instrument_name':'BTC-11DEC26-48000-P','is_active':True,'state':'open','strike':48000,'expiration_timestamp':expiry,'option_type':'put'}
        linear={**spec,'instrument_name':'BTC_USDC-11DEC26-48000-P'}
        s={'instrument_name':spec['instrument_name'],'bid_price':.02,'ask_price':.021}
        l={'instrument_name':linear['instrument_name'],'bid_price':1000,'ask_price':1050}
        def fake(method,**params):
            if method=='get_index_price':return {'index_price':50000}
            if method=='get_instruments':return [spec] if params['currency']=='BTC' else [linear]
            if method=='get_book_summary_by_currency':return [s] if params['currency']=='BTC' else [l]
        with patch.object(market,'rpc',side_effect=fake):
            r=market.scan_chain(side='put')
        self.assertEqual(r['matched_count'],2)
        self.assertEqual(r['rows'][0]['indicative_net_credit_usd_for_requested_size'],4925)
        self.assertEqual(r['rows'][1]['indicative_net_credit_usd_for_requested_size'],4925)
    def test_compare_matching_books(self):
        expiry=market.now_ms()+8*86400000
        day=market.iso(expiry)[:10]
        spec={'instrument_name':'BTC-11DEC26-48000-P','is_active':True,'state':'open','strike':48000,'expiration_timestamp':expiry,'option_type':'put'}
        linear={**spec,'instrument_name':'BTC_USDC-11DEC26-48000-P'}
        def fake(method,**params):
            if method=='get_instruments':return [spec] if params['currency']=='BTC' else [linear]
            p=1020 if params['instrument_name'].startswith('BTC_USDC-') else .02
            return {'timestamp':market.now_ms(),'index_price':50000,'state':'open','best_bid_price':p,'bids':[[p,5]]}
        with patch.object(market,'rpc',side_effect=fake):
            r=market.compare_quotes(day,48000,quantity_btc=5)
        self.assertEqual(r['higher_net_sell_credit'],'linear')
        self.assertEqual(r['net_credit_difference_usd_equivalent'],100)
    def test_compare_missing_chain(self):
        with patch.object(market,'rpc',return_value=[]):
            r=market.compare_quotes('2026-12-11',48000)
        self.assertEqual(set(r['errors']),{'inverse','linear'})
        self.assertNotIn('higher_net_sell_credit',r)
    def test_invalid_quantity(self):
        for qty in [0,-1,float('nan'),1001]:
            with self.assertRaises(ValueError):market.check_qty(qty)

if __name__=='__main__':unittest.main()
