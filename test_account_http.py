"""Synthetic tests of private HTTP auth; never use real account keys."""
import time
import unittest
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

import account_http as auth
import account_reader as account
from test_account_reader import SUMMARY, POSITIONS

KEY = rsa.generate_private_key(public_exponent=65537,key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537,key_size=2048)
NOW = int(time.time())
BASE = {'iss':auth.ISSUER,'aud':[auth.RESOURCE],'sub':'synthetic-subject',
        'client_id':auth.CLIENT_ID,'preferred_username':auth.OWNER,
        'scope':'openid profile offline_access','iat':NOW-5,'exp':NOW+600,
        'jti':'synthetic-id'}
HEADERS={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
INIT={'jsonrpc':'2.0','id':1,'method':'initialize','params':{
    'protocolVersion':'2025-06-18','capabilities':{},
    'clientInfo':{'name':'synthetic','version':'1'}}}
LIST={'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}}
CALL={'jsonrpc':'2.0','id':3,'method':'tools/call',
      'params':{'name':'get_account_snapshot','arguments':{}}}


def token(changes=None,key=KEY,typ='at+jwt',drop=None):
    claims={**BASE,**(changes or {})}
    if drop:
        claims.pop(drop,None)
    return jwt.encode(claims,key,algorithm='RS256',headers={'typ':typ})


class TokenTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid(self):
        value=await auth.OwnerTokenVerifier(KEY.public_key()).verify_token(token())
        self.assertIsNotNone(value)
        self.assertEqual(value.resource,auth.RESOURCE)
        self.assertEqual(value.subject,BASE['sub'])

    async def test_reject_invalid_tokens(self):
        verifier=auth.OwnerTokenVerifier(KEY.public_key())
        bad=[
            '', 'not-a-token', token(key=OTHER), token(typ='JWT'),
            token({'iss':auth.ISSUER+'/'}),token({'aud':'https://example.invalid/mcp'}),
            token({'aud':auth.ISSUER}), token({'client_id':'wrong-client'}),
            token({'preferred_username':'another-user'}),
            token({'scope':'openid'}),token({'scope':['openid','profile']}),
            token({'iat':NOW-1000,'exp':NOW-1}),
            token({'nbf':NOW+600}),token({'iat':NOW+100}),
            token({'iat':NOW-1,'exp':NOW+7200}),
            token(drop='sub'),token(drop='preferred_username'),token(drop='jti'),
            token(drop='exp'),token(drop='scope'),
        ]
        for n,t in enumerate(bad):
            with self.subTest(case=n):
                self.assertIsNone(await verifier.verify_token(t))

    async def test_authelia_scp_array(self):
        verifier=auth.OwnerTokenVerifier(KEY.public_key())
        value=await verifier.verify_token(token(
            {'scp':['openid','profile','offline_access']},drop='scope'))
        self.assertIsNotNone(value)
        self.assertEqual(set(value.scopes),{'openid','profile','offline_access'})
        value=await verifier.verify_token(token(
            {'scp':['profile','openid','offline_access']}))
        self.assertIsNotNone(value)

    async def test_reject_bad_scp_claims(self):
        verifier=auth.OwnerTokenVerifier(KEY.public_key())
        bad=[
            token({'scp':['openid']},drop='scope'),
            token({'scp':'openid profile'},drop='scope'),
            token({'scp':['openid profile']},drop='scope'),
            token({'scp':['openid','profile',1]},drop='scope'),
            token({'scp':[]},drop='scope'),
            token({'scp':['openid','profile']}),
            token({'scope':'openid','scp':['openid','profile']}),
            token({'scp':['openid','profile']},drop='preferred_username'),
        ]
        for n,t in enumerate(bad):
            with self.subTest(case=n):
                self.assertIsNone(await verifier.verify_token(t))

    async def test_no_unsigned_or_symmetric_tokens(self):
        v=auth.OwnerTokenVerifier(KEY.public_key())
        self.assertIsNone(await v.verify_token(jwt.encode(BASE,'',algorithm='none',headers={'typ':'at+jwt'})))
        self.assertIsNone(await v.verify_token(jwt.encode(BASE,'synthetic-secret',algorithm='HS256',headers={'typ':'at+jwt'})))


class HTTPTests(unittest.TestCase):
    def client(self):
        return TestClient(auth.build_app(auth.OwnerTokenVerifier(KEY.public_key())),
                          base_url=auth.ISSUER)

    def test_metadata_and_challenge(self):
        with self.client() as c:
            for path in (auth.METADATA_PATH,auth.METADATA_PATH+'/mcp'):
                r=c.get(path)
                self.assertEqual(r.status_code,200)
                self.assertEqual(r.json()['resource'],auth.RESOURCE)
                self.assertEqual(r.json()['authorization_servers'],[auth.ISSUER])
            r=c.post('/mcp',json=INIT,headers=HEADERS)
            self.assertEqual(r.status_code,401)
            self.assertIn(auth.METADATA_PATH+'/mcp',r.headers['www-authenticate'])
            self.assertEqual(r.headers['cache-control'],'no-store')

    def test_no_auth_bypass(self):
        with self.client() as c,patch.object(account,'read_account') as reader:
            for message in (INIT,LIST,CALL):
                for authorization in ('','Basic abc','Bearer '+token(key=OTHER),
                                      'Bearer '+token({'preferred_username':'other'})):
                    h={**HEADERS}
                    if authorization:
                        h['Authorization']=authorization
                    r=c.post('/mcp',json=message,headers=h)
                    self.assertEqual(r.status_code,401)
            for verb in ('GET','DELETE'):
                r=c.request(verb,'/mcp',headers=HEADERS)
                self.assertEqual(r.status_code,401)
            reader.assert_not_called()

    def test_valid_token_can_use_only_read_tools(self):
        h={**HEADERS,'Authorization':'Bearer '+token()}
        with self.client() as c:
            r=c.post('/mcp',json=INIT,headers=h)
            self.assertEqual(r.status_code,200,r.text)
            r=c.post('/mcp',json=LIST,headers=h)
            self.assertEqual(r.status_code,200,r.text)
            tools=r.json()['result']['tools']
            self.assertEqual({t['name'] for t in tools},{
                'get_account_summary','get_account_positions','get_account_snapshot'})
            for t in tools:
                self.assertTrue(t['annotations']['readOnlyHint'])
                self.assertEqual(t['_meta']['securitySchemes'][0]['type'],'oauth2')
            with patch.object(account,'read_account',return_value=(
                    account.summary_from(SUMMARY,'test'),account.positions_from(POSITIONS,'test'))) as reader:
                r=c.post('/mcp',json=CALL,headers=h)
                self.assertEqual(r.status_code,200,r.text)
                data=r.json()['result']['structuredContent']
                self.assertEqual(data['summary']['equity_btc'],2.)
                self.assertEqual(r.headers['cache-control'],'no-store')
                reader.assert_called_once()

    def test_authelia_scp_can_list_tools(self):
        h={**HEADERS,'Authorization':'Bearer '+token(
            {'scp':['openid','profile']},drop='scope')}
        with self.client() as c,patch.object(account,'read_account') as reader:
            r=c.post('/mcp',json=INIT,headers=h)
            self.assertEqual(r.status_code,200,r.text)
            r=c.post('/mcp',json=LIST,headers=h)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual({t['name'] for t in r.json()['result']['tools']},{
                'get_account_summary','get_account_positions','get_account_snapshot'})
            reader.assert_not_called()

    def test_invalid_origin_rejected(self):
        with self.client() as c:
            r=c.post('/mcp',json=INIT,headers={**HEADERS,'Authorization':'Bearer '+token(),
                                             'Origin':'https://example.invalid'})
            self.assertEqual(r.status_code,403)
