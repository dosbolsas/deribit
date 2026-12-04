"""Private OAuth MCP resource server. Authelia issues and introspects tokens.

No custom authorization-code implementation. Never import into public server.py.
This entrypoint binds only loopback, refuses anonymous requests, and checks
issuer/client/audience/expiry/scope and the single configured owner's UserInfo
on every request. No token caches; no raw credential or account logs.
"""
import json
import logging
import os
import re
import stat
import time
from pathlib import Path

import httpx
import uvicorn
from starlette.responses import JSONResponse
from starlette.routing import Route
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

import private_server as private
import account_reader as account

ISSUER = 'https://account.ricadel.com'
RESOURCE = ISSUER + '/mcp'
CLIENT_ID = 'deribit-account-chatgpt'
OWNER = 'owner'
SCOPES = ['openid', 'profile']
OAUTH_FILE = Path('/etc/deribit-account/oauth-client.json')
# Only contact the local authorization server, using the same fixed public
# issuer headers set by Nginx. Not configurable via tool arguments.
LOCAL = 'http://127.0.0.1:9091'
FORWARD = {'Host':'account.ricadel.com', 'X-Forwarded-Host':'account.ricadel.com',
           'X-Forwarded-Proto':'https', 'X-Forwarded-Port':'443',
           'X-Forwarded-For':'127.0.0.1', 'Accept':'application/json'}


def load_secret():
    try:
        fd=os.open(OAUTH_FILE,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
        with os.fdopen(fd,'r',encoding='utf-8') as f:
            s=os.fstat(f.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode & (stat.S_IWGRP|stat.S_IRWXO) or s.st_size>8192:
                raise ValueError
            cfg=json.load(f)
        secret=cfg['client_secret']
        if not isinstance(secret,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43,128}',secret):
            raise ValueError
        return secret
    except (OSError,ValueError,TypeError,KeyError):
        raise RuntimeError('Missing or insecure private OAuth client file; run the local setup.') from None


def verified_claims(raw, user, now):
    """Treat all claims as untrusted until active introspection and UserInfo agree."""
    if not isinstance(raw,dict) or not isinstance(user,dict) or raw.get('active') is not True:
        return None
    if raw.get('client_id')!=CLIENT_ID or raw.get('iss')!=ISSUER:
        return None
    aud=raw.get('aud')
    # Authelia 4.39 uses granted audience/resource. Accept only the account MCP
    # identifier (additional unrelated audiences are unnecessary and rejected).
    if aud!=RESOURCE and aud!=[RESOURCE]:
        return None
    exp=raw.get('exp')
    if type(exp) is not int or exp<=now:
        return None
    nbf=raw.get('nbf')
    if nbf is not None and (type(nbf) is not int or nbf>now):
        return None
    subject=raw.get('sub')
    if not isinstance(subject,str) or not subject or user.get('sub')!=subject:
        return None
    # The IdP itself additionally has exactly one local user and an owner-only
    # authorization policy. UserInfo rejects refresh tokens and ID tokens.
    if user.get('preferred_username')!=OWNER:
        return None
    scope=raw.get('scope')
    if not isinstance(scope,str) or not set(SCOPES).issubset(scope.split()):
        return None
    return subject,exp,scope.split()


class AutheliaVerifier:
    def __init__(self, secret, transport=None):
        self._secret=secret
        self._transport=transport

    async def verify_token(self,token):
        if not isinstance(token,str) or not 1<=len(token)<=8192 or not re.fullmatch(r'[!-~]+',token):
            return None
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.,connect=2.),trust_env=False,
                    follow_redirects=False,transport=self._transport,headers=FORWARD) as c:
                r=await c.post(LOCAL+'/api/oidc/introspection',
                    data={'token':token,'token_type_hint':'access_token'},
                    auth=(CLIENT_ID,self._secret))
                if r.status_code!=200:
                    return None
                raw=r.json()
                if not isinstance(raw,dict) or raw.get('active') is not True:
                    return None
                # Introspection alone can return an active refresh token.
                # UserInfo proves it is an access token and checks the owner.
                r=await c.get(LOCAL+'/api/oidc/userinfo',headers={'Authorization':'Bearer '+token})
                if r.status_code!=200:
                    return None
                user=r.json()
                result=verified_claims(raw,user,int(time.time()))
                if result is None:
                    return None
                subject,exp,scopes=result
                return AccessToken(token=token,client_id=CLIENT_ID,subject=subject,
                    scopes=scopes,expires_at=exp,resource=RESOURCE,claims={'iss':ISSUER})
        except (httpx.HTTPError,ValueError,TypeError):
            return None


def build_mcp(verifier):
    mcp=FastMCP('Deribit Account',instructions=private.mcp.instructions,
        host='127.0.0.1',port=8788,stateless_http=True,json_response=True,
        token_verifier=verifier,auth=AuthSettings(issuer_url=ISSUER,
            resource_server_url=RESOURCE,required_scopes=SCOPES,validate_token_resource=True),
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=['account.ricadel.com','127.0.0.1:8788'],
            allowed_origins=[ISSUER]))
    # Reuse the exact three typed read-only functions from the stdio server.
    for fn in (private.get_account_summary,private.get_account_positions,private.get_account_snapshot):
        mcp.tool(annotations=private.READ)(fn)
    return mcp


def build_app(mcp):
    # Pydantic URL parsing in SDK metadata can append a trailing slash to a
    # root issuer; RFC 9207 requires an exact match to the IdP's issuer.
    # Replace only the public discovery route; the SDK owns all MCP auth.
    app=mcp.streamable_http_app()
    async def metadata(request):
        return JSONResponse({'resource':RESOURCE,'authorization_servers':[ISSUER],
            'scopes_supported':SCOPES,'bearer_methods_supported':['header'],
            'resource_name':'Deribit Account'},headers={'Cache-Control':'no-store'})
    app.router.routes.insert(0,Route('/.well-known/oauth-protected-resource/mcp',metadata,methods=['GET']))
    app.router.routes.insert(0,Route('/.well-known/oauth-protected-resource',metadata,methods=['GET']))
    return app


def main():
    # Missing credentials fail closed before serving. No account data read here.
    account.credentials()
    mcp=build_mcp(AutheliaVerifier(load_secret()))
    for name in ('httpx','httpcore'):
        logging.getLogger(name).setLevel(logging.WARNING)
    uvicorn.run(build_app(mcp),host='127.0.0.1',port=8788,
        access_log=False,log_level='warning',proxy_headers=False)


if __name__=='__main__':
    main()
