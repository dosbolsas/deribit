"""Synthetic real Authelia authorization-code/PKCE flow; no real user data.

Run only on CI with a temporary local provider using the generated config.
All apparent HTTPS issuer requests are transported to localhost, never the
public account domain; no requests are made to the ChatGPT callback.
"""
import asyncio
import base64
import hashlib
import secrets
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs,urljoin,urlparse

import httpx
import account_oauth_config as cfg
import private_http as h

CLIENT_SECRET='synthetic-secret-not-a-real-key'
PASSWORD='synthetic-password-not-real'


def flow(binary,config):
    proc=subprocess.Popen([str(binary),'--config',str(config)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        with httpx.Client(timeout=5,trust_env=False,follow_redirects=False) as local:
            def forward(req):
                if str(req.url).split('/')[2]!=cfg.HOST or req.url.scheme!='https':
                    raise RuntimeError('Unexpected URL in synthetic browser')
                headers=dict(req.headers)
                headers.update(h.FORWARD)
                headers['X-Original-URL']=str(req.url)
                headers['X-Forwarded-Uri']=req.url.raw_path.decode()
                headers['X-Forwarded-Method']=req.method
                r=local.request(req.method,h.LOCAL+req.url.raw_path.decode(),headers=headers,content=req.content)
                # Response data have already been decompressed by httpx.
                return httpx.Response(r.status_code,headers=[(k,v) for k,v in r.headers.multi_items()
                    if k.lower() not in ('content-encoding','content-length','transfer-encoding')],content=r.content)
            with httpx.Client(base_url=cfg.ISSUER,transport=httpx.MockTransport(forward),
                    follow_redirects=False,headers={'Accept':'application/json'}) as browser:
                for _ in range(40):
                    try:
                        discovery=browser.get('/.well-known/oauth-authorization-server')
                        if discovery.status_code==200:
                            break
                    except httpx.HTTPError:
                        pass
                    if proc.poll() is not None:
                        raise RuntimeError('Authelia did not start.')
                    time.sleep(.25)
                else:
                    raise RuntimeError('No local issuer metadata.')
                meta=discovery.json()
                assert meta['issuer']==cfg.ISSUER
                assert 'S256' in meta['code_challenge_methods_supported']
                verifier=secrets.token_urlsafe(48)
                challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
                state=secrets.token_urlsafe(24)
                params={'client_id':cfg.CLIENT_ID,'response_type':'code','redirect_uri':cfg.STABLE_CALLBACK,
                    'scope':'openid profile offline_access','state':state,'nonce':secrets.token_urlsafe(24),
                    'code_challenge':challenge,'code_challenge_method':'S256','resource':cfg.RESOURCE}
                auth=browser.get('/api/oidc/authorization',params=params)
                assert auth.is_redirect,('authorization',auth.status_code)
                portal=urljoin(cfg.ISSUER,auth.headers['location'])
                assert urlparse(portal).netloc==cfg.HOST,('authorization rejected',urlparse(portal).netloc,parse_qs(urlparse(portal).query).get('error'))
                flow_params=parse_qs(urlparse(portal).query)
                flow_id=flow_params.get('flow_id',flow_params.get('flowID',[None]))[0]
                assert flow_id,('no flow id',list(flow_params))
                assert browser.get(portal).status_code==200
                def csrf():
                    tokens=[c.value for c in browser.cookies.jar if c.name.endswith('_csrf')]
                    assert len(tokens)==1,'missing CSRF cookie'
                    return {'X-CSRF-Token':tokens[0],'Origin':cfg.ISSUER,'Referer':cfg.ISSUER+'/'}
                login=browser.post('/api/firstfactor',headers=csrf(),json={
                    'username':cfg.OWNER,'password':PASSWORD,'keepMeLoggedIn':False,
                    'flow':'oidc','flowID':flow_id})
                assert login.status_code==200 and login.json()['status']=='OK',('login',login.status_code)
                consent=browser.get('/api/oidc/consent',params={'flow_id':flow_id})
                assert consent.status_code==200 and consent.json()['status']=='OK',('consent lookup',consent.status_code)
                d=consent.json()['data']
                accept=browser.post('/api/oidc/consent',headers=csrf(),json={
                    'flow_id':flow_id,'client_id':cfg.CLIENT_ID,'consent':True,
                    'pre_configure':False,'claims':d.get('claims') or []})
                assert accept.status_code==200 and accept.json()['status']=='OK',('consent',accept.status_code)
                resume=accept.json()['data']['redirect_uri']
                assert urlparse(resume).netloc==cfg.HOST
                cb=browser.get(resume)
                assert cb.is_redirect,('callback',cb.status_code)
                redirect=cb.headers['location']
                parsed=urlparse(redirect)
                assert parsed.netloc=='chatgpt.com' and parsed.path==urlparse(cfg.STABLE_CALLBACK).path
                qs=parse_qs(parsed.query)
                assert qs.get('state')==[state] and 'code' in qs,('callback rejected',qs.get('error'))
                token_req={'grant_type':'authorization_code','code':qs['code'][0],
                    'redirect_uri':cfg.STABLE_CALLBACK,'client_id':cfg.CLIENT_ID,
                    'client_secret':CLIENT_SECRET,'code_verifier':verifier,'resource':cfg.RESOURCE}
                r=browser.post('/api/oidc/token',data=token_req)
                assert r.status_code==200,('token exchange',r.status_code,r.json().get('error'))
                issued=r.json()
                token=issued['access_token']
                info=local.post(h.LOCAL+'/api/oidc/introspection',headers=h.FORWARD,
                    data={'token':token,'token_type_hint':'access_token'},auth=(cfg.CLIENT_ID,CLIENT_SECRET))
                who=local.get(h.LOCAL+'/api/oidc/userinfo',headers={**h.FORWARD,'Authorization':'Bearer '+token})
                assert info.status_code==who.status_code==200,('introspection/userinfo',info.status_code,who.status_code)
                raw,identity=info.json(),who.json()
                # Diagnostic values are synthetic, never include tokens or user identity.
                print('Introspection fields:',sorted(raw),'issuer:',raw.get('iss'),'audience:',raw.get('aud'),'scope:',raw.get('scope'))
                print('UserInfo fields:',sorted(identity))
                result=asyncio.run(h.AutheliaVerifier(CLIENT_SECRET).verify_token(token))
                assert result is not None,'actual issued access token did not satisfy private verifier'
                if issued.get('refresh_token'):
                    assert asyncio.run(h.AutheliaVerifier(CLIENT_SECRET).verify_token(issued['refresh_token'])) is None
                # A code is single-use, even with correct PKCE.
                assert browser.post('/api/oidc/token',data=token_req).status_code>=400
                print('Real local Authelia login, consent, S256 code exchange, owner/audience verification and code replay rejection passed.')
    finally:
        proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


if __name__=='__main__':
    import sys
    flow(Path(sys.argv[1]),Path(sys.argv[2]))
