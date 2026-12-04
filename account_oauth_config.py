"""Generate a small isolated Authelia configuration for one private MCP.

Only this exact host and resource are supported by this deployment helper.
No custom OAuth implementation; Authelia handles login, consent, PKCE,
authorization codes, refresh tokens and revocation.
"""
import base64
import hashlib
import json
import re
import secrets
from pathlib import Path

HOST = 'account.ricadel.com'
ISSUER = 'https://' + HOST
RESOURCE = ISSUER + '/mcp'
CLIENT_ID = 'deribit-account-chatgpt'
OWNER = 'owner'
STABLE_CALLBACK = 'https://chatgpt.com/connector_platform_oauth_redirect'
AUTHELIA_VERSION = '4.39.28'
AUTHELIA_SHA256_AMD64 = 'e8ad9ff965cbf3b93138945e13cb4b7874c999c254772b2bb77952863177699c'
CONFIG = Path('/etc/deribit-authelia')
STATE = Path('/var/lib/deribit-authelia')
ACCOUNT = Path('/etc/deribit-account')


def check_callback(url):
    if url != STABLE_CALLBACK and not re.fullmatch(r'https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]{1,200}',url):
        raise ValueError('Enter the exact ChatGPT redirect URI shown in plugin settings; no wildcard or other host.')
    return url


def password_digest(password):
    # Standard Authelia PBKDF2-SHA512 modular crypt format.
    # A generated long random client secret does not need password-strength
    # tuning; using the same standard format keeps setup dependency-free.
    salt = secrets.token_bytes(16)
    enc = lambda b:base64.b64encode(b).decode().rstrip('=').replace('+','.')
    digest=hashlib.pbkdf2_hmac('sha512',password.encode(),salt,310000,dklen=64)
    return '$pbkdf2-sha512$310000$'+enc(salt)+'$'+enc(digest)


def make_configuration(client_secret,password,private_key,callback=STABLE_CALLBACK,config_dir=CONFIG,state_dir=STATE):
    callback=check_callback(callback)
    return {
        'server': {'address':'tcp://127.0.0.1:9091/'},
        'log': {'level':'warn'},
        'authentication_backend':{
            'password_reset':{'disable':True},
            'password_change':{'disable':True},
            'file':{'path':str(config_dir/'users.yml')},
        },
        'access_control':{'default_policy':'deny','rules':[{'domain':HOST,'policy':'one_factor','subject':['user:'+OWNER]}]},
        'session':{'secret':secrets.token_urlsafe(48),'inactivity':'10m','expiration':'1h','remember_me':'0',
            'cookies':[{'domain':HOST,'authelia_url':ISSUER}]},
        'regulation':{'max_retries':5,'find_time':'10m','ban_time':'30m'},
        'storage':{'encryption_key':secrets.token_urlsafe(48),'local':{'path':str(state_dir/'db.sqlite3')}},
        'notifier':{'filesystem':{'filename':str(state_dir/'notification.txt')}},
        'identity_providers':{'oidc':{
            'hmac_secret':secrets.token_urlsafe(48),
            'jwks':[{'key_id':'deribit-local-rs256','algorithm':'RS256','use':'sig','key':private_key}],
            'enforce_pkce':'always',
            'enable_pkce_plain_challenge':False,
            'authorization_policies':{'owner_only':{'default_policy':'deny',
                'rules':[{'policy':'one_factor','subject':['user:'+OWNER]}]}},
            'lifespans':{'access_token':'30m','authorize_code':'1m','id_token':'30m','refresh_token':'24h'},
            'clients':[{
                'client_id':CLIENT_ID,'client_name':'Deribit Account in ChatGPT',
                'client_secret':password_digest(client_secret),'public':False,
                'authorization_policy':'owner_only','require_pkce':True,'pkce_challenge_method':'S256',
                'redirect_uris':[callback],
                'audience':[RESOURCE],'requested_audience_mode':'explicit',
                'scopes':['openid','profile','email','offline_access','groups'],
                'grant_types':['authorization_code','refresh_token'],
                'response_types':['code'],'response_modes':['query'],
                'consent_mode':'explicit','access_token_signed_response_alg':'none',
                'userinfo_signed_response_alg':'none',
                'token_endpoint_auth_method':'client_secret_post',
                'introspection_endpoint_auth_method':'client_secret_basic',
            }],
        }},
    }, {'users':{OWNER:{'displayname':'Owner','password':password_digest(password),
                       'email':'owner@example.invalid','groups':['owners']}}}


HTTP_CONF = """server {
    listen 80;
    server_name account.ricadel.com;
    location /.well-known/acme-challenge/ {
        root /var/www/deribit-account-acme;
        try_files $uri =404;
    }
    location / { return 301 https://account.ricadel.com$request_uri; }
}
"""
HTTPS_CONF = """
limit_req_zone $binary_remote_addr zone=deribit_account_mcp:10m rate=2r/s;

server {
    listen 443 ssl;
    server_name account.ricadel.com;
    ssl_certificate /etc/letsencrypt/live/account.ricadel.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/account.ricadel.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    # Avoid logging authorization codes, tokens, or account response bodies.
    access_log off;
    error_log /var/log/nginx/deribit-account-error.log warn;
    add_header Cache-Control "no-store" always;
    client_max_body_size 64k;

    location = /mcp {
        limit_req zone=deribit_account_mcp burst=10 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8788;
        proxy_set_header Host account.ricadel.com;
        proxy_set_header Authorization $http_authorization;
        proxy_set_header Connection "";
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 60s;
    }
    location ^~ /.well-known/oauth-protected-resource {
        proxy_pass http://127.0.0.1:8788;
        proxy_set_header Host account.ricadel.com;
    }
    # Introspection is required by the local MCP verifier only.
    location = /api/oidc/introspection { return 404; }
    location / {
        proxy_pass http://127.0.0.1:9091;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host account.ricadel.com;
        proxy_set_header X-Forwarded-Host account.ricadel.com;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Original-URL https://account.ricadel.com$request_uri;
        proxy_set_header X-Forwarded-Uri $request_uri;
        proxy_set_header X-Forwarded-Method $request_method;
        proxy_cache off;
    }
}
"""

AUTHELIA_SERVICE = """[Unit]
Description=Deribit private single-user login (Authelia)
After=network.target

[Service]
User=deribit-authelia
Group=deribit-authelia
WorkingDirectory=/var/lib/deribit-authelia
ExecStart=/usr/local/bin/deribit-authelia --config /etc/deribit-authelia/configuration.yml
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/deribit-authelia
UMask=0077

[Install]
WantedBy=multi-user.target
"""

ACCOUNT_SERVICE = """[Unit]
Description=OAuth protected Deribit private account MCP
After=network-online.target deribit-authelia.service
Wants=network-online.target
Requires=deribit-authelia.service

[Service]
User=deribit-account
Group=deribit-account
WorkingDirectory=/opt/deribit-live
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/opt/deribit-live/.venv/bin/python /opt/deribit-live/private_http.py
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
CapabilityBoundingSet=
UMask=0077

[Install]
WantedBy=multi-user.target
"""
