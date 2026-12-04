"""Synthetic tests: private OAuth is mandatory even for MCP discovery."""
import asyncio
import time
import unittest
from unittest.mock import patch

import httpx
from starlette.testclient import TestClient

import account_oauth_config as cfg
import private_http as h
import test_account_reader as fixtures

TOKEN='synthetic-access'
SECRET='synthetic-client-secret-not-real'
NOW=2000000000


def claims(**changes):
    return {'active':True,'iss':h.ISSUER,'aud':[h.RESOURCE],'client_id':h.CLIENT_ID,
        'sub':'synthetic-subject','exp':int(time.time())+600,'scope':'openid profile',**changes}


def user(**changes):
    return {'sub':'synthetic-subject','preferred_username':h.OWNER,**changes}


class ConfigTests(unittest.TestCase):
    def test_owner_only_and_exact_resource(self):
        conf,users=cfg.make_configuration('synthetic-secret','synthetic-password','fake key')
        self.assertEqual(list(users['users']),['owner'])
        self.assertNotIn('synthetic-password',str(users))
        oidc=conf['identity_providers']['oidc']
        c=oidc['clients'][0]
        self.assertTrue(c['require_pkce'])
        self.assertEqual(c['pkce_challenge_method'],'S256')
        self.assertEqual(c['audience'],[h.RESOURCE])
        self.assertEqual(c['redirect_uris'],[cfg.STABLE_CALLBACK])
        self.assertEqual(oidc['authorization_policies']['owner_only']['default_policy'],'deny')
        self.assertNotIn('client_credentials',c['grant_types'])
        self.assertNotIn('synthetic-secret',str(conf))
        self.assertIn('127.0.0.1:8788',cfg.HTTPS_CONF)
        self.assertIn('127.0.0.1:9091',cfg.HTTPS_CONF)

    def test_only_exact_chatgpt_callback(self):
        self.assertEqual(cfg.check_callback(cfg.STABLE_CALLBACK),cfg.STABLE_CALLBACK)
        self.assertEqual(cfg.check_callback('https://chatgpt.com/connector/oauth/abc-123'),
                         'https://chatgpt.com/connector/oauth/abc-123')
        for bad in ['https://chatgpt.com.evil.test/connector/oauth/abc','http://chatgpt.com/connector/oauth/abc',
                    'https://chatgpt.com/connector/oauth/*','https://chatgpt.com/connector/oauth/abc?x=y']:
            with self.assertRaises(ValueError):
                cfg.check_callback(bad)


class VerifierTests(unittest.IsolatedAsyncioTestCase):
    async def verify(self,raw=None,who=None,user_status=200):
        if raw is None: raw=claims()
        if who is None: who=user()
        def handler(req):
            self.assertEqual(req.url.host,'127.0.0.1')
            self.assertEqual(req.url.port,9091)
            self.assertEqual(req.headers['X-Forwarded-Proto'],'https')
            if req.url.path.endswith('/introspection'):
                self.assertEqual(req.method,'POST')
                self.assertTrue(req.headers['Authorization'].startswith('Basic '))
                return httpx.Response(200,json=raw)
            self.assertEqual(req.url.path,'/api/oidc/userinfo')
            self.assertEqual(req.headers['Authorization'],'Bearer '+TOKEN)
            return httpx.Response(user_status,json=who)
        return await h.AutheliaVerifier(SECRET,httpx.MockTransport(handler)).verify_token(TOKEN)

    async def test_valid(self):
        token=await self.verify()
        self.assertIsNotNone(token)
        self.assertEqual(token.resource,h.RESOURCE)
        self.assertEqual(token.subject,'synthetic-subject')

    async def test_all_invalid_claims_rejected(self):
        for raw in [claims(active=False),claims(aud=['https://other.invalid']),
                    claims(aud=[h.RESOURCE,'https://other.invalid']),claims(iss='https://other.invalid'),
                    claims(client_id='other'),claims(exp=1),claims(nbf=int(time.time())+600),
                    claims(scope='openid'),claims(sub='wrong'),claims(exp=True)]:
            with self.subTest(raw=raw):
                self.assertIsNone(await self.verify(raw))
        self.assertIsNone(await self.verify(who=user(preferred_username='other')))
        self.assertIsNone(await self.verify(user_status=401)) # refresh token / invalid access token

    async def test_network_failure_fails_closed(self):
        def handler(req): raise httpx.ConnectError('synthetic failure',request=req)
        verifier=h.AutheliaVerifier(SECRET,httpx.MockTransport(handler))
        self.assertIsNone(await verifier.verify_token(TOKEN))


class HTTPTests(unittest.TestCase):
    def test_mcp_http_gates_every_method(self):
        def handler(req):
            if req.url.path.endswith('/introspection'):
                # Only the one synthetic valid bearer token.
                if b'token=synthetic-access' not in req.content:
                    return httpx.Response(200,json={'active':False})
                return httpx.Response(200,json=claims())
            return httpx.Response(200,json=user())
        verifier=h.AutheliaVerifier(SECRET,httpx.MockTransport(handler))
        app=h.build_app(h.build_mcp(verifier))
        headers={'Accept':'application/json, text/event-stream','Content-Type':'application/json'}
        init={'jsonrpc':'2.0','id':1,'method':'initialize','params':{
            'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'synthetic','version':'1'}}}
        methods=[init,{'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}},
            {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'get_account_snapshot','arguments':{}}}]
        summary=h.account.summary_from(fixtures.SUMMARY,'test')
        positions=h.account.positions_from(fixtures.POSITIONS,'test')
        with patch.object(h.account,'read_account',return_value=(summary,positions)) as read:
            with TestClient(app,base_url=h.ISSUER) as client:
                for method in methods:
                    for auth in ({},{'Authorization':'Basic abc'},{'Authorization':'Bearer invalid'}):
                        response=client.post('/mcp',json=method,headers={**headers,**auth})
                        self.assertEqual(response.status_code,401,response.text)
                        self.assertIn('resource_metadata',response.headers['www-authenticate'])
                read.assert_not_called()
                meta=client.get('/.well-known/oauth-protected-resource/mcp')
                self.assertEqual(meta.json()['authorization_servers'],[h.ISSUER])
                self.assertEqual(meta.json()['resource'],h.RESOURCE)
                valid={**headers,'Authorization':'Bearer '+TOKEN}
                for method in methods:
                    response=client.post('/mcp',json=method,headers=valid)
                    self.assertEqual(response.status_code,200,response.text)
                    self.assertIn('result',response.json(),response.text)
                self.assertEqual(response.json()['result']['structuredContent']['summary']['equity_btc'],2.)
                read.assert_called_once()


if __name__=='__main__':
    unittest.main()
