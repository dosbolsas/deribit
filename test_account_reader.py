"""Offline private-account security/contract tests; no account keys or live reads."""
import hashlib
import hmac
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import account_reader as a
import private_server as p
import server

ROOT=Path(__file__).resolve().parent
SYNTHETIC_KEY=('test-id','synthetic-secret-not-a-real-key')
SUMMARY={'currency':'BTC','balance':2.1,'equity':2.,'available_funds':1.8,
    'margin_balance':2.,'initial_margin':.2,'maintenance_margin':.16,
    'margin_model':'segregated_pm','portfolio_margining_enabled':True,'cross_collateral_enabled':False,
    'email':'synthetic@example.invalid','id':123,'username':'do-not-return'}
POSITIONS=[
    {'instrument_name':'BTC-25DEC26-45000-P','kind':'option','direction':'sell','size':.5,
        'average_price':.04,'mark_price':.05,'floating_profit_loss':-.005,'delta':.1,'account_id':123},
    {'instrument_name':'BTC-PERPETUAL','kind':'future','direction':'buy','size':10000.,
        'average_price':49000.,'mark_price':50000.,'size_currency':.2},
    {'instrument_name':'BTC-25DEC26','kind':'future','direction':'sell','size':-2000.},
]


class ReaderTests(unittest.TestCase):
    def test_exact_rest_hmac(self):
        stamp=1576074319000
        nonce='testnonce'
        expected=hmac.new(SYNTHETIC_KEY[1].encode(),
            (str(stamp)+'\n'+nonce+'\nGET\n'+a.SUMMARY_URI+'\n\n').encode(),hashlib.sha256).hexdigest()
        header=a.signed_header(a.SUMMARY_URI,*SYNTHETIC_KEY,stamp,nonce)
        self.assertIn('sig='+expected,header)
        self.assertNotIn(SYNTHETIC_KEY[1],header)

    def test_allowlist_blocks_writes_and_redirects(self):
        for uri in ['/api/v2/private/buy','/api/v2/private/get_positions?currency=ETH',
                    '/api/v2/private/get_account_summary?currency=BTC&subaccount_id=1']:
            with httpx.Client(transport=httpx.MockTransport(lambda r:self.fail('Unexpected network request'))) as c:
                with self.assertRaises(a.AccountError):
                    a.private_get(c,uri,SYNTHETIC_KEY)
        def redirect(req):
            return httpx.Response(302,headers={'Location':'https://example.invalid/'})
        with httpx.Client(transport=httpx.MockTransport(redirect),follow_redirects=False) as c:
            with self.assertRaises(a.AccountError):
                a.private_get(c,a.SUMMARY_URI,SYNTHETIC_KEY)

    def test_private_request_and_sanitized_error(self):
        def handler(req):
            self.assertEqual(req.method,'GET')
            self.assertEqual(str(req.url),a.BASE+a.SUMMARY_URI)
            self.assertTrue(req.headers['Authorization'].startswith('deri-hmac-sha256 '))
            self.assertNotIn(SYNTHETIC_KEY[1],str(req.url))
            return httpx.Response(200,json={'result':SUMMARY})
        with httpx.Client(transport=httpx.MockTransport(handler)) as c:
            data,stamp=a.private_get(c,a.SUMMARY_URI,SYNTHETIC_KEY)
            self.assertEqual(data,SUMMARY)
            self.assertTrue(stamp)
        def error(req):
            return httpx.Response(200,json={'error':{'message':SYNTHETIC_KEY[1]}})
        with httpx.Client(transport=httpx.MockTransport(error)) as c:
            with self.assertRaises(a.AccountError) as ctx:
                a.private_get(c,a.SUMMARY_URI,SYNTHETIC_KEY)
            self.assertNotIn(SYNTHETIC_KEY[1],str(ctx.exception))

    def test_summary_is_minimized_and_actual(self):
        out=a.summary_from(SUMMARY,'test').model_dump()
        self.assertEqual(out['equity_btc'],2.)
        self.assertAlmostEqual(out['initial_margin_utilization_pct'],10.)
        self.assertAlmostEqual(out['maintenance_margin_utilization_pct'],8.)
        self.assertEqual(out['margin_model'],'segregated_pm')
        self.assertNotIn('email',out)
        self.assertNotIn('id',out)
        self.assertNotIn('username',out)
        bad=a.summary_from({**SUMMARY,'margin_balance':0},'test')
        self.assertIsNone(bad.maintenance_margin_utilization_pct)

    def test_positions_units_signs_and_unsupported(self):
        out=a.positions_from(POSITIONS,'test')
        option,perp,future=out.positions
        self.assertEqual(option.signed_amount,-.5)
        self.assertEqual(option.amount_unit,'BTC_option')
        self.assertEqual(perp.signed_amount,10000.)
        self.assertEqual(perp.amount_unit,'USD_notional')
        self.assertEqual(future.signed_amount,-2000.)
        self.assertFalse(future.supported_by_spm_simulator)
        self.assertEqual(out.unsupported_instruments,['BTC-25DEC26'])
        self.assertNotIn('account_id',option.model_dump())

    def test_no_silent_missing_values(self):
        bad=dict(SUMMARY)
        del bad['equity']
        with self.assertRaises(a.AccountError):
            a.summary_from(bad,'test')
        with self.assertRaises(a.AccountError):
            a.positions_from([dict(POSITIONS[0],direction='zero')],'test')

    def test_credential_read_fails_closed(self):
        with patch.object(a,'CREDENTIAL_FILE','/does-not-exist/credentials.json'):
            with self.assertRaises(a.AccountError):
                a.credentials()

    def test_private_entrypoint_rejects_http_mode(self):
        proc=subprocess.run([sys.executable,str(ROOT/'private_server.py'),'--transport','streamable-http'],
            capture_output=True,text=True,timeout=10)
        self.assertNotEqual(proc.returncode,0)


class PrivateMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_private_tools_in_public_server(self):
        public={t.name for t in await server.mcp.list_tools()}
        private={t.name for t in await p.mcp.list_tools()}
        self.assertEqual(private,{'get_account_summary','get_account_positions','get_account_snapshot'})
        self.assertFalse(public & private)
        self.assertEqual(len(public),13)
        for t in await p.mcp.list_tools():
            self.assertTrue(t.annotations.readOnlyHint)
            self.assertFalse(t.annotations.destructiveHint)
            Draft202012Validator.check_schema(t.inputSchema)
            Draft202012Validator.check_schema(t.outputSchema)
            self.assertFalse(t.inputSchema.get('properties'))

    async def test_mocked_account_snapshot_output(self):
        summary=a.summary_from(SUMMARY,'test')
        positions=a.positions_from(POSITIONS,'test')
        with patch.object(a,'read_account',return_value=(summary,positions)):
            result=await p.mcp.call_tool('get_account_snapshot',{})
        data=result[1]
        tool=next(t for t in await p.mcp.list_tools() if t.name=='get_account_snapshot')
        Draft202012Validator(tool.outputSchema).validate(data)
        self.assertEqual(data['summary']['equity_btc'],2.)
        self.assertEqual(data['positions']['positions'][0]['signed_amount'],-.5)

    async def test_private_stdio_discovery_without_credentials(self):
        params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'private_server.py')])
        async with stdio_client(params) as (read,write):
            async with ClientSession(read,write) as session:
                init=await session.initialize()
                self.assertIn('PRIVATE',init.instructions)
                self.assertEqual({t.name for t in (await session.list_tools()).tools},
                    {'get_account_summary','get_account_positions','get_account_snapshot'})
                # CI has no account credentials. Discovery must not read any.
                # Do not call live tools even if an operator has credentials locally.


if __name__=='__main__':
    unittest.main()
