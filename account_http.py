"""OAuth-protected, loopback-only HTTP transport for the private account tools.

Authelia issues tokens; PyJWT verifies RFC 9068 access tokens. This service is
NOT an authorization server and cannot accept a password or Deribit key over HTTP.
"""
import logging
import os
import re
from urllib.parse import urlsplit
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Route
import uvicorn

import private_server as private

ISSUER = os.environ.get('DERIBIT_OAUTH_ISSUER', 'https://account.ricadel.com')
# Trusted operator configuration only: one exact HTTPS DNS origin, no URL paths,
# credentials, ports, wildcard hosts, fragments or request-derived issuer.
if not re.fullmatch(r'https://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}', ISSUER):
    raise ValueError('DERIBIT_OAUTH_ISSUER must be an exact HTTPS DNS origin.')
HOSTNAME = urlsplit(ISSUER).hostname
RESOURCE = ISSUER + '/mcp'
CLIENT_ID = 'deribit-account-chatgpt'
OWNER = 'owner'
SCOPES = ('openid', 'profile')
PUBLIC_KEY = Path('/etc/deribit-account/oauth-public.pem')
METADATA_PATH = '/.well-known/oauth-protected-resource'
MAX_TOKEN_LENGTH = 8192
AUTH_LOG = logging.getLogger('uvicorn.error')
REQUIRED_CLAIMS = ('iss','aud','exp','iat','sub','client_id','jti','preferred_username')


def reject(reason):
    # Only fixed diagnostic codes, never a token, claim value or exception text.
    AUTH_LOG.warning('Deribit OAuth rejected: %s', reason)
    return None


def granted_scopes(claims):
    """Normalize signed scope (RFC 9068) or Authelia's scp array.

    Never infer a permission from the registered client's allowed scopes.
    If both claims are present they must agree; malformed/absent claims fail.
    """
    parsed = []
    if 'scope' in claims:
        value = claims['scope']
        if not isinstance(value, str) or not value.strip():
            return None
        parsed.append(value.split())
    if 'scp' in claims:
        value = claims['scp']
        if (not isinstance(value, list) or not value
                or any(not isinstance(s, str) or not s
                       or any(ch.isspace() for ch in s) for s in value)):
            return None
        parsed.append(value)
    if not parsed or any(set(p) != set(parsed[0]) for p in parsed[1:]):
        return None
    return parsed[0]


class OwnerTokenVerifier:
    """Reject missing, expired, wrong-resource, wrong-client or other-user tokens."""

    def __init__(self, public_key):
        if not isinstance(public_key, RSAPublicKey) or public_key.key_size < 2048:
            raise ValueError('A trusted RSA public key of at least 2048 bits is required.')
        self.key = public_key

    async def verify_token(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or not 1 <= len(token) <= MAX_TOKEN_LENGTH:
            return reject('invalid_token_length')
        try:
            header = jwt.get_unverified_header(token)
            # Do not accept OIDC ID tokens or algorithm/key selection by a caller.
            if header.get('alg') != 'RS256':
                return reject('unexpected_signing_algorithm')
            if str(header.get('typ','')).lower() not in ('at+jwt','application/at+jwt'):
                return reject('not_jwt_access_token_type')
            if any(k in header for k in ('jku','jwk','x5u','crit')):
                return reject('untrusted_token_header')
            claims = jwt.decode(token, self.key, algorithms=['RS256'], issuer=ISSUER,
                audience=RESOURCE, options={'require':list(REQUIRED_CLAIMS)})
            if claims['client_id'] != CLIENT_ID:
                return reject('wrong_oauth_client')
            if claims['preferred_username'] != OWNER:
                return reject('wrong_owner')
            if (not isinstance(claims['sub'],str) or not claims['sub']
                    or not isinstance(claims['jti'],str) or not claims['jti']):
                return reject('invalid_subject_or_jti')
            # Access token lifetime is intentionally short. Reject malformed or
            # unexpectedly long-lived credentials even if cryptographically signed.
            iat, exp = claims['iat'], claims['exp']
            if type(iat) is not int or type(exp) is not int or not 0 < exp-iat <= 3600:
                return reject('invalid_token_lifetime')
            scopes = granted_scopes(claims)
            if scopes is None:
                return reject('missing_invalid_or_conflicting_scope_claims')
            if not set(SCOPES).issubset(scopes):
                return reject('missing_required_scopes')
            return AccessToken(token=token,client_id=CLIENT_ID,subject=claims['sub'],
                scopes=scopes,expires_at=exp,resource=RESOURCE,claims={'iss':ISSUER})
        except jwt.MissingRequiredClaimError as exc:
            claim = exc.claim if exc.claim in REQUIRED_CLAIMS else 'other'
            return reject('missing_claim:' + claim)
        except jwt.PyJWTError as exc:
            return reject(type(exc).__name__)
        except (ValueError, TypeError, KeyError, OverflowError):
            return reject('malformed_token')


async def metadata(request):
    # Publish exact issuer spelling: Pydantic URL normalization can insert a
    # trailing slash not present in the issuer's discovery document or JWT.
    return JSONResponse({'resource':RESOURCE,'authorization_servers':[ISSUER],
                         'scopes_supported':[ *SCOPES, 'offline_access'],
                         'bearer_methods_supported':['header'],
                         'resource_name':'Deribit Account'},
                        headers={'Cache-Control':'no-store'})


class NoStore:
    def __init__(self, app):
        self.app=app
    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http' and scope.get('path') == '/mcp':
            headers = dict(scope.get('headers', []))
            if not headers.get(b'authorization', b'').lower().startswith(b'bearer '):
                AUTH_LOG.warning('Deribit OAuth rejected: missing_bearer_header')
        async def send_private(message):
            if message['type']=='http.response.start':
                headers=[(k,v) for k,v in message.get('headers',[]) if k.lower() not in (b'cache-control',b'pragma')]
                headers.extend([(b'cache-control',b'no-store'),(b'pragma',b'no-cache')])
                message={**message,'headers':headers}
            await send(message)
        await self.app(scope,receive,send_private)


def build_server(verifier, *, unified=False):
    if unified:
        import home_registry
    mcp=FastMCP('Home' if unified else 'Deribit Account',
        instructions=home_registry.SERVER_INSTRUCTIONS if unified else private.mcp.instructions,
        host='127.0.0.1',port=8788,stateless_http=True,json_response=True,
        log_level='WARNING',max_request_body_size=65536,
        auth=AuthSettings(issuer_url=ISSUER,resource_server_url=RESOURCE,
                          required_scopes=list(SCOPES),validate_token_resource=True),
        token_verifier=verifier,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=[HOSTNAME, HOSTNAME+':443','127.0.0.1:8788'],
            allowed_origins=[ISSUER,'https://chatgpt.com']))
    if unified:
        home_registry.register_home_tools(mcp, SCOPES)
    else:
        for fn in (private.get_account_summary,private.get_account_positions,private.get_account_snapshot):
            mcp.add_tool(fn,annotations=private.READ,
                meta={'securitySchemes':[{'type':'oauth2','scopes':list(SCOPES)}]})
    return mcp


def build_app(verifier, *, unified=False):
    app=build_server(verifier, unified=unified).streamable_http_app()
    # Canonical resource metadata at both the RFC 9728 path and root fallback.
    for path in (METADATA_PATH,METADATA_PATH+'/mcp'):
        app.router.routes.insert(0,Route(path,metadata,methods=['GET']))
    app.add_middleware(NoStore)
    return app


def main():
    # Missing/malformed trusted public key prevents the service from starting.
    key=serialization.load_pem_public_key(PUBLIC_KEY.read_bytes())
    app=build_app(OwnerTokenVerifier(key), unified=os.environ.get('DERIBIT_HOME_GATEWAY') == '1')
    logging.getLogger('mcp').setLevel(logging.WARNING)
    uvicorn.run(app,host='127.0.0.1',port=8788,access_log=False,log_level='warning',
                proxy_headers=False,server_header=False)


if __name__=='__main__':
    main()
