#!/usr/bin/env python3
"""One-time root-only installation for account.ricadel.com (Debian/Ubuntu).

No changes to the existing public Deribit Live service. No secrets in command
arguments or the repo. Requires DNS already pointing to the VPS.
"""
import argparse
import getpass
import grp
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.request

import account_oauth_config as cfg

ROOT=Path('/opt/deribit-live')
BIN=Path('/usr/local/bin/deribit-authelia')
SITE=Path('/etc/nginx/sites-available/deribit-account')
LINK=Path('/etc/nginx/sites-enabled/zz-deribit-account')
CONFIG=cfg.CONFIG/'configuration.yml'
OAUTH=cfg.ACCOUNT/'oauth-client.json'
DERIBIT=cfg.ACCOUNT/'credentials.json'


def run(*cmd,**kwargs):
    return subprocess.run(cmd,check=True,**kwargs)


def user(name,home):
    if subprocess.run(['id',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
        run('useradd','--system','--user-group','--home-dir',str(home),'--shell','/usr/sbin/nologin',name)


def directory(path,owner,group,mode):
    run('install','-d','-o',owner,'-g',group,'-m',mode,str(path))
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError('Unsafe directory: '+str(path))


def write_new(path,content,group='root',mode=0o600):
    # Exclusive creation; never clobber any existing secret or configuration.
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as f:
        f.write(content)
        f.flush()
        os.fchown(f.fileno(),0,grp.getgrnam(group).gr_gid)
        os.fchmod(f.fileno(),mode)


def download_authelia():
    if platform.machine() not in ('x86_64','amd64'):
        raise RuntimeError('Installer currently supports x86_64 Linux only. Install the matching official Authelia binary manually.')
    url=f'https://github.com/authelia/authelia/releases/download/v{cfg.AUTHELIA_VERSION}/authelia-v{cfg.AUTHELIA_VERSION}-linux-amd64.tar.gz'
    with tempfile.TemporaryDirectory() as d:
        archive=Path(d)/'authelia.tar.gz'
        with urllib.request.urlopen(url,timeout=60) as response, archive.open('wb') as f:
            shutil.copyfileobj(response,f)
        if hashlib.sha256(archive.read_bytes()).hexdigest()!=cfg.AUTHELIA_SHA256_AMD64:
            raise RuntimeError('Authelia release checksum mismatch; refusing installation.')
        with tarfile.open(archive,'r:gz') as t:
            members=[m for m in t.getmembers() if Path(m.name).name=='authelia' and m.isfile()]
            if len(members)!=1:
                raise RuntimeError('Unexpected Authelia archive layout.')
            binary=Path(d)/'authelia'
            with t.extractfile(members[0]) as src,binary.open('wb') as dst:
                shutil.copyfileobj(src,dst)
        run('install','-o','root','-g','root','-m','0755',str(binary),str(BIN))


def ensure_private_permissions(path):
    s=path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_gid!=grp.getgrnam('deribit-account').gr_gid or stat.S_IMODE(s.st_mode)!=0o640:
        raise RuntimeError('Credential file must be root:deribit-account mode 0640: '+str(path))
    if subprocess.run(['runuser','-u','deribit-mcp','--','test','-r',str(path)]).returncode==0:
        raise RuntimeError('Public Deribit service can read private secrets; refusing deployment.')


def validate_nginx():
    run('nginx','-t')
    run('systemctl','reload','nginx')


def install():
    if Path.cwd().resolve()!=ROOT:
        raise RuntimeError('Run from /opt/deribit-live.')
    for cmd in ('nginx','certbot','openssl','runuser','systemctl','useradd'):
        if not shutil.which(cmd):
            raise RuntimeError('Required command missing: '+cmd)
    if not (ROOT/'.venv/bin/python').exists():
        raise RuntimeError('Existing Deribit virtual environment is missing.')
    if subprocess.run(['id','deribit-mcp'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
        raise RuntimeError('Public service user deribit-mcp not found; check your existing installation.')
    new_paths=[BIN,SITE,LINK,CONFIG,cfg.CONFIG/'users.yml',OAUTH,
        Path('/etc/systemd/system/deribit-authelia.service'),
        Path('/etc/systemd/system/deribit-account.service')]
    if any(p.exists() or p.is_symlink() for p in new_paths):
        raise RuntimeError('An account OAuth installation or partial configuration already exists. Do not overwrite it. See recovery instructions.')
    current=subprocess.check_output(['nginx','-T'],stderr=subprocess.DEVNULL,text=True)
    if re.search(r'\bserver_name\s+[^;]*\baccount\.ricadel\.com\b',current):
        raise RuntimeError('The account hostname is already configured in Nginx; refusing to overwrite it.')
    if '/etc/nginx/sites-enabled/' not in current:
        raise RuntimeError('Nginx does not appear to include sites-enabled.')
    for port in (8788,9091):
        # Do not stop or replace any existing listener.
        import socket
        with socket.socket() as sock:
            try: sock.bind(('127.0.0.1',port))
            except OSError: raise RuntimeError(f'Local port {port} is already in use.') from None

    print('This installs only the separate private account login and MCP service.')
    pw=getpass.getpass('Choose a strong owner login password (at least 16 characters): ')
    if len(pw)<16 or pw!=getpass.getpass('Repeat owner password: '):
        raise RuntimeError('Password too short or confirmation mismatch.')
    existing=DERIBIT.exists()
    if not existing:
        cid=getpass.getpass('Deribit read-only Client ID: ').strip()
        secret=getpass.getpass('Deribit read-only Client Secret: ')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',cid) or not 1<=len(secret)<=4096:
            raise RuntimeError('Invalid Deribit credential format.')
    # Download a fixed verified official release before any private services run.
    download_authelia()
    user('deribit-account',Path('/var/lib/deribit-account'))
    user('deribit-authelia',cfg.STATE)
    directory(cfg.ACCOUNT,'root','deribit-account','0750')
    directory(cfg.CONFIG,'root','deribit-authelia','0750')
    directory(cfg.STATE,'deribit-authelia','deribit-authelia','0700')
    if not existing:
        write_new(DERIBIT,json.dumps({'client_id':cid,'client_secret':secret})+'\n','deribit-account',0o640)
    ensure_private_permissions(DERIBIT)
    run('runuser','-u','deribit-account','--',str(ROOT/'.venv/bin/python'),str(ROOT/'private_server.py'),'--check')
    client_secret=secrets.token_urlsafe(48)
    private_key=subprocess.check_output(['openssl','genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:2048'],
        stderr=subprocess.DEVNULL,text=True)
    config,users=cfg.make_configuration(client_secret,pw,private_key)
    write_new(OAUTH,json.dumps({'client_secret':client_secret})+'\n','deribit-account',0o640)
    ensure_private_permissions(OAUTH)
    write_new(CONFIG,json.dumps(config,indent=2)+'\n','deribit-authelia',0o640)
    write_new(cfg.CONFIG/'users.yml',json.dumps(users,indent=2)+'\n','deribit-authelia',0o640)
    run('runuser','-u','deribit-authelia','--',str(BIN),'config','validate','--config',str(CONFIG))

    # Obtain a separate certificate without modifying any other vhost.
    directory(Path('/var/www/deribit-account-acme'),'root','root','0755')
    write_new(SITE,cfg.HTTP_CONF,mode=0o644)
    LINK.symlink_to(SITE)
    try:
        validate_nginx()
        run('certbot','certonly','--webroot','-w','/var/www/deribit-account-acme',
            '--cert-name',cfg.HOST,'-d',cfg.HOST)
    except Exception:
        LINK.unlink()
        validate_nginx()
        raise
    write_new(Path('/etc/systemd/system/deribit-authelia.service'),cfg.AUTHELIA_SERVICE,mode=0o644)
    write_new(Path('/etc/systemd/system/deribit-account.service'),cfg.ACCOUNT_SERVICE,mode=0o644)
    run('systemctl','daemon-reload')
    run('systemctl','enable','--now','deribit-authelia.service','deribit-account.service')
    # Only now enable public routing to the already-authenticated local MCP.
    SITE.write_text(cfg.HTTP_CONF+cfg.HTTPS_CONF)
    try:
        validate_nginx()
        run('systemctl','is-active','--quiet','deribit-account.service')
        run('systemctl','is-active','--quiet','deribit-authelia.service')
        # A real unauthenticated initialize MUST return 401, not any tool output.
        import httpx
        with httpx.Client(timeout=10.,follow_redirects=False,trust_env=False) as c:
            r=c.post(cfg.RESOURCE,headers={'Accept':'application/json, text/event-stream'},
                json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{
                    'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'check','version':'1'}}})
            if r.status_code!=401 or 'resource_metadata' not in r.headers.get('www-authenticate',''):
                raise RuntimeError('Private MCP did not return the required OAuth challenge.')
            r=c.get(cfg.ISSUER+'/.well-known/oauth-authorization-server')
            r.raise_for_status()
            metadata=r.json()
            if metadata.get('issuer')!=cfg.ISSUER or 'S256' not in metadata.get('code_challenge_methods_supported',[]):
                raise RuntimeError('OAuth issuer/PKCE discovery did not match.')
    except Exception:
        # Never leave a failed public endpoint enabled.
        SITE.write_text(cfg.HTTP_CONF)
        validate_nginx()
        run('systemctl','stop','deribit-account.service','deribit-authelia.service')
        raise
    hook=Path('/etc/letsencrypt/renewal-hooks/deploy/deribit-account-nginx')
    hook.parent.mkdir(parents=True,exist_ok=True)
    if not hook.exists():
        write_new(hook,'#!/bin/sh\nset -eu\nif [ "${RENEWED_LINEAGE:-}" = "/etc/letsencrypt/live/account.ricadel.com" ]; then\n  /usr/sbin/nginx -t && /usr/bin/systemctl reload nginx\nfi\n',mode=0o755)
    print('Private services are running. Anonymous MCP access rejected; OAuth discovery verified.')
    print('Username: owner')
    print('MCP URL: '+cfg.RESOURCE)
    print('OAuth Client ID: '+cfg.CLIENT_ID)
    print('OAuth Client Secret: '+client_secret)
    print('Enter the OAuth client secret only into ChatGPT plugin settings, never into a conversation.')
    print('If the plugin settings show a different callback URI, use --redirect with that exact URI.')


def update_redirect(callback):
    callback=cfg.check_callback(callback)
    data=json.loads(CONFIG.read_text())
    data['identity_providers']['oidc']['clients'][0]['redirect_uris']=[callback]
    # Atomic replacement, validated before the running IdP is restarted.
    tmp=CONFIG.with_name('configuration.next.yml')
    write_new(tmp,json.dumps(data,indent=2)+'\n','deribit-authelia',0o640)
    try:
        run('runuser','-u','deribit-authelia','--',str(BIN),'config','validate','--config',str(tmp))
        os.replace(tmp,CONFIG)
        run('systemctl','restart','deribit-authelia.service')
    finally:
        if tmp.exists(): tmp.unlink()
    print('Exact redirect URI updated.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--redirect',help='Replace exact ChatGPT callback allowlist.')
    group.add_argument('--show-client',action='store_true',help='Print OAuth client ID and secret locally in your own SSH terminal.')
    args=parser.parse_args()
    if os.geteuid()!=0 or not os.isatty(0):
        parser.error('Run as root from a private interactive SSH terminal.')
    os.umask(0o077)
    if args.redirect:
        update_redirect(args.redirect)
    elif args.show_client:
        ensure_private_permissions(OAUTH)
        print('OAuth Client ID: '+cfg.CLIENT_ID)
        print('OAuth Client Secret: '+json.loads(OAUTH.read_text())['client_secret'])
    else:
        install()


if __name__=='__main__':
    main()
