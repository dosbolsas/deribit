"""Generate single-user Authelia configuration; no network calls or Deribit key.

Run as root, once, on the VPS after installing Authelia and creating the
dedicated users/directories in PRIVATE_ACCOUNT_OAUTH.md. Never overwrites keys.
"""
import argparse
import getpass
import grp
import json
import os
import re
import secrets
from pathlib import Path

from argon2 import PasswordHasher
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from account_http import CLIENT_ID, ISSUER, OWNER, RESOURCE

LOGIN_DIR=Path('/etc/deribit-login')
STATE_DIR=Path('/var/lib/deribit-login')
ACCOUNT_DIR=Path('/etc/deribit-account')
CLIENT_FILE=Path('/root/deribit-account-oauth-client.txt')
STABLE_CALLBACK='https://chatgpt.com/connector_platform_oauth_redirect'


def callback_ok(uri):
    return uri==STABLE_CALLBACK or re.fullmatch(r'https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]+',uri) is not None


def build_config(private_pem,client_hash,redirect_uri,random_secret=secrets.token_hex):
    if not callback_ok(redirect_uri):
        raise ValueError('Use the exact HTTPS ChatGPT OAuth callback shown in plugin settings.')
    return {
        'server': {'address':'tcp://127.0.0.1:9191/'},
        'log': {'level':'warn'},
        'authentication_backend': {'password_reset':{'disable':True},
            'password_change':{'disable':True},
            'file':{'path':str(LOGIN_DIR/'users.yml')}},
        'access_control':{'default_policy':'deny','rules':[{'domain':'account.ricadel.com','policy':'deny'}]},
        'session':{'secret':random_secret(32),'name':'deribit_account_session',
            'expiration':'1h','inactivity':'10m','remember_me':'0',
            'cookies':[{'domain':'account.ricadel.com','authelia_url':ISSUER}]},
        'storage':{'encryption_key':random_secret(32),'local':{'path':str(STATE_DIR/'db.sqlite3')}},
        'notifier':{'filesystem':{'filename':str(STATE_DIR/'notification.txt')}},
        'regulation':{'max_retries':5,'find_time':'2m','ban_time':'15m'},
        'identity_providers':{'oidc':{
            'hmac_secret':random_secret(32),
            'jwks':[{'algorithm':'RS256','use':'sig','key':private_pem}],
            'enforce_pkce':'always','enable_pkce_plain_challenge':False,
            'lifespans':{'access_token':'15m','authorize_code':'2m',
                         'id_token':'15m','refresh_token':'24h'},
            'authorization_policies':{'owner_only':{'default_policy':'deny',
                'rules':[{'policy':'one_factor','subject':'user:'+OWNER}]}},
            'claims_policies':{'owner_claims':{'access_token':['preferred_username']}},
            'clients':[{'client_id':CLIENT_ID,'client_name':'Deribit Account',
                'client_secret':client_hash,'public':False,'redirect_uris':[redirect_uri],
                'audience':[RESOURCE],'requested_audience_mode':'explicit',
                'scopes':['openid','profile','email','groups','offline_access'],
                'grant_types':['authorization_code','refresh_token'],
                'response_types':['code'],'response_modes':['query'],
                'authorization_policy':'owner_only','claims_policy':'owner_claims',
                'consent_mode':'explicit','require_pkce':True,'pkce_challenge_method':'S256',
                'access_token_signed_response_alg':'RS256',
                'token_endpoint_auth_method':'client_secret_basic'}],
        }},
    }


def write_new(path,data,gid,mode):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as f:
        f.write(data)
        f.flush()
        os.fchown(f.fileno(),0,gid)
        os.fchmod(f.fileno(),mode)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--redirect-uri',default=STABLE_CALLBACK,
                        help='Exact callback shown in ChatGPT; default stable callback.')
    args=parser.parse_args()
    if os.geteuid()!=0:
        parser.exit(1,'Run as root.\n')
    if not callback_ok(args.redirect_uri):
        parser.exit(1,'Invalid ChatGPT redirect URI.\n')
    login_gid=grp.getgrnam('deribit-login').gr_gid
    account_gid=grp.getgrnam('deribit-account').gr_gid
    files=(LOGIN_DIR/'configuration.yml',LOGIN_DIR/'users.yml',ACCOUNT_DIR/'oauth-public.pem',CLIENT_FILE)
    if any(p.exists() or p.is_symlink() for p in files):
        parser.exit(1,'Refusing to overwrite an existing configuration or key. Follow the runbook for updates.\n')
    if not all(p.is_dir() for p in (LOGIN_DIR,STATE_DIR,ACCOUNT_DIR)):
        parser.exit(1,'Create the dedicated directories first.\n')
    password=getpass.getpass('Choose login password (at least 16 characters): ')
    if len(password)<16 or password!=getpass.getpass('Confirm login password: '):
        parser.exit(1,'Password too short or mismatch.\n')
    ph=PasswordHasher(time_cost=3,memory_cost=65536,parallelism=2)
    client_secret=secrets.token_urlsafe(48)
    private_key=rsa.generate_private_key(public_exponent=65537,key_size=3072)
    private_pem=private_key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    public_pem=private_key.public_key().public_bytes(serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo)
    config=build_config(private_pem,ph.hash(client_secret),args.redirect_uri)
    users={'users':{OWNER:{'displayname':'Deribit Account Owner','password':ph.hash(password),
                          'email':'owner@account.ricadel.com','groups':['owner']}}}
    # JSON is a YAML subset. Store only digests in the provider configuration.
    write_new(files[0],(json.dumps(config,indent=2)+'\n').encode(),login_gid,0o640)
    write_new(files[1],(json.dumps(users,indent=2)+'\n').encode(),login_gid,0o640)
    write_new(files[2],public_pem,account_gid,0o640)
    write_new(files[3],(f'Client ID: {CLIENT_ID}\nClient secret: {client_secret}\n').encode(),0,0o600)
    print('Generated login configuration and trusted public key. OAuth client credentials are in '+str(CLIENT_FILE))
    print('No Deribit credentials created. Validate the provider before exposing or enabling account reads.')


if __name__=='__main__':
    main()
