"""Home gateway integration tests; all account data are synthetic fixtures."""
import unittest
from unittest.mock import patch
from starlette.testclient import TestClient
import account_http as auth
import account_reader as account
import home_registry as registry
from test_account_http import KEY, HEADERS, INIT, LIST, token
from test_account_reader import SUMMARY, POSITIONS


class HomeGatewayTests(unittest.TestCase):
    def client(self):
        return TestClient(auth.build_app(auth.OwnerTokenVerifier(KEY.public_key()), unified=True),
                          base_url=auth.ISSUER)

    def test_native_catalog_and_oauth(self):
        names = {fn.__name__ for bindings in registry.GROUPS.values() for fn, _ in bindings}
        self.assertEqual(len(names), 16)
        with self.client() as c, patch.object(account, 'read_account') as reader:
            for message in (INIT, LIST, {'jsonrpc':'2.0','id':3,'method':'tools/call',
                    'params':{'name':'invoke_capability','arguments':{
                        'capability':'deribit.get_account_snapshot','arguments':{}}}}):
                self.assertEqual(c.post('/mcp', json=message, headers=HEADERS).status_code,401)
            h = {**HEADERS, 'Authorization':'Bearer '+token()}
            init = c.post('/mcp',json=INIT,headers=h)
            self.assertEqual(init.status_code,200)
            self.assertIn('get_account_snapshot',init.json()['result']['instructions'])
            self.assertIn('search_capabilities',init.json()['result']['instructions'])
            r = c.post('/mcp',json=LIST,headers=h)
            self.assertEqual(r.status_code,200)
            tools = r.json()['result']['tools']
            self.assertEqual({t['name'] for t in tools}, names | {
                'list_modules','search_capabilities','describe_capability','get_workflow','invoke_capability'})
            for tool in tools:
                self.assertTrue(tool['annotations']['readOnlyHint'])
                self.assertEqual(tool['_meta']['securitySchemes'][0]['type'],'oauth2')
            reader.assert_not_called()

    def test_discovery_and_registered_dispatch(self):
        with self.client() as c, patch.object(account,'read_account',return_value=(
                    account.summary_from(SUMMARY,'test'),account.positions_from(POSITIONS,'test'))) as reader:
            h = {**HEADERS, 'Authorization':'Bearer '+token()}
            self.assertEqual(c.post('/mcp',json=INIT,headers=h).status_code,200)
            def call(name, arguments):
                r = c.post('/mcp', headers=h, json={'jsonrpc':'2.0','id':3,'method':'tools/call',
                         'params':{'name':name,'arguments':arguments}})
                self.assertEqual(r.status_code,200)
                return r.json()['result']
            modules = call('list_modules',{})['structuredContent']
            self.assertEqual(modules['modules'][0]['capability_count'],16)
            found = call('search_capabilities',{'query':'my portfolio equity positions'})['structuredContent']
            self.assertIn('get_account_snapshot',[m['native_tool'] for m in found['matches']])
            described = call('describe_capability',{'capability':'deribit.get_account_snapshot'})['structuredContent']
            self.assertIn('input_schema',described)
            self.assertIn('output_schema',described)
            workflow = call('get_workflow',{'workflow':'income'})['structuredContent']
            self.assertIn('get_account_snapshot',workflow['tools'])
            reader.assert_not_called()
            for name,args in [('invoke_capability',{'capability':'os.system','arguments':{}}),
                              ('invoke_capability',{'capability':'invoke_capability','arguments':{}}),
                              ('invoke_capability',{'capability':'get_account_snapshot','arguments':{'extra':1}}),
                              ('invoke_capability',{'capability':'get_option_quote','arguments':{}})]:
                self.assertTrue(call(name,args)['isError'])
            reader.assert_not_called()
            actual = call('invoke_capability',{'capability':'deribit.get_account_snapshot','arguments':{}})
            self.assertFalse(actual.get('isError',False),actual)
            self.assertEqual(actual['structuredContent']['result']['summary']['equity_btc'],2.)
            reader.assert_called_once()
