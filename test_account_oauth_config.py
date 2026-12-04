"""Test the generated single-user OAuth configuration, with synthetic secrets."""
import unittest
import setup_account_oauth as setup
import account_http as auth


class ConfigTests(unittest.TestCase):
    def test_owner_only_code_flow_and_resource(self):
        c=setup.build_config('synthetic-pem','synthetic-hash',setup.STABLE_CALLBACK,lambda n:'a'*(n*2))
        self.assertEqual(c['server']['address'],'tcp://127.0.0.1:9191/')
        self.assertTrue(c['authentication_backend']['password_reset']['disable'])
        self.assertTrue(c['authentication_backend']['password_change']['disable'])
        oidc=c['identity_providers']['oidc']
        self.assertEqual(oidc['enforce_pkce'],'always')
        self.assertFalse(oidc['enable_pkce_plain_challenge'])
        self.assertEqual(oidc['authorization_policies']['owner_only']['default_policy'],'deny')
        self.assertEqual(oidc['authorization_policies']['owner_only']['rules'],
                         [{'policy':'one_factor','subject':'user:'+auth.OWNER}])
        self.assertEqual(len(oidc['clients']),1)
        client=oidc['clients'][0]
        self.assertEqual(client['client_id'],auth.CLIENT_ID)
        self.assertFalse(client['public'])
        self.assertEqual(client['audience'],[auth.RESOURCE])
        self.assertEqual(client['requested_audience_mode'],'explicit')
        self.assertEqual(client['redirect_uris'],[setup.STABLE_CALLBACK])
        self.assertEqual(client['grant_types'],['authorization_code','refresh_token'])
        self.assertEqual(client['response_types'],['code'])
        self.assertEqual(client['pkce_challenge_method'],'S256')
        self.assertTrue(client['require_pkce'])
        self.assertEqual(client['access_token_signed_response_alg'],'RS256')
        self.assertEqual(oidc['claims_policies']['owner_claims']['access_token'],['preferred_username'])
        self.assertLessEqual(set(auth.SCOPES),set(client['scopes']))

    def test_exact_callback_no_wildcard(self):
        self.assertTrue(setup.callback_ok('https://chatgpt.com/connector/oauth/synthetic-id'))
        for uri in ['http://chatgpt.com/connector_platform_oauth_redirect',
                    'https://chatgpt.com.evil.invalid/connector/oauth/id',
                    'https://chatgpt.com/connector/oauth/*',
                    'https://chatgpt.com/connector/oauth/id?extra=1']:
            self.assertFalse(setup.callback_ok(uri))
            with self.assertRaises(ValueError):
                setup.build_config('a','b',uri)
