"""Store the read-only Deribit key securely on this VPS. Never prints secrets."""
import getpass
import grp
import json
import os
import re
from pathlib import Path

PATH=Path('/etc/deribit-account/credentials.json')


def main():
    if os.geteuid()!=0:
        raise SystemExit('Run as root.')
    if PATH.exists() or PATH.is_symlink():
        raise SystemExit('Credential file already exists; refusing to overwrite.')
    gid=grp.getgrnam('deribit-account').gr_gid
    cid=getpass.getpass('Deribit Client ID: ').strip()
    secret=getpass.getpass('Deribit Client Secret: ')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',cid) or not 1<=len(secret)<=4096:
        raise SystemExit('Invalid credentials.')
    fd=os.open(PATH,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as f:
        json.dump({'client_id':cid,'client_secret':secret},f)
        f.flush()
        os.fchown(f.fileno(),0,gid)
        os.fchmod(f.fileno(),0o640)
    print('Private credential file created. No values printed.')


if __name__=='__main__':
    main()
