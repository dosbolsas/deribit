# Private Deribit Account MCP (optional, separate from Deribit Live)

This is a **private, single-user, read-only** extension. The existing public
Deribit Live HTTP server still has its original 13 market/research tools and
must never be given account credentials. The account extension has three
separate tools served **only over stdio** by private_server.py:

| Tool | Purpose |
| --- | --- |
| get_account_summary | Actual BTC balance, equity, available funds, IM/MM, margin balance, margin model and available account Greeks |
| get_account_positions | Actual open BTC-currency positions with signed sizes, price units, P&L, margins and available Greeks |
| get_account_snapshot | Both of the above in two sequential reads (not atomic) |

The two allowlisted upstream methods are private/get_account_summary
(currency=BTC, extended=false) and private/get_positions (currency=BTC,
all instrument kinds). The server signs each HTTPS GET with Deribit's
documented REST HMAC scheme. No access/refresh tokens are saved, no arbitrary
method/URL/subaccount selection is exposed, and no response identifiers,
emails, usernames, credentials or raw exchange error bodies are returned.
The application does not independently verify the key's configured scopes;
the operator must create a read-only key. BTC options use BTC option
notional, inverse futures/perps USD notional, and shorts are negative.
Dated futures and other unsupported positions are flagged rather than
silently omitted. Only the API key's own account and BTC currency are read.
Current position/summary timestamps are local retrieval times, not an
atomic exchange snapshot. Open-order inventory, other balances and actual
account liquidation predictions are not provided.

**Do not expose private_server.py through Nginx or an unauthenticated public
HTTP endpoint. Do not mount it into server.py.** A read-only key prevents
writes but does not prevent disclosure of balances/positions.

## 1. Confirm a private connection is available

Use the official OpenAI Secure MCP Tunnel guide:
https://developers.openai.com/api/docs/guides/secure-mcp-tunnels

Create a tunnel in Platform tunnel settings, associated only with your own
personal organization/workspace. Create a runtime API key with the required
tunnel-use permission. Do not share the tunnel or the private plugin with
other users/workspaces. A shared environment requires independent
user-level authorization; stop here if you cannot ensure single-user
access. The tunnel is a private transport, not a substitute for user
authorization in a multi-user deployment.

Install the supported Linux tunnel-client binary from the official release
link in that guide. Check its installed version and quickstart:
    
    tunnel-client help quickstart

Use a separate user and private stdio profile. No inbound firewall changes,
public DNS, or Nginx changes are needed. Do not proceed if the tunnel is not
available to your account.

## 2. Deribit key setup

Use a Deribit-generated symmetric Client ID / Client Secret pair, scoped to
the intended trading account/subaccount (not a broader main account if
unnecessary). Set account:read and trade:read only, all other scopes none,
and no write permissions. IP-whitelist the actual VPS outbound public IP,
not OpenAI's addresses. Verify the VPS egress IP with your hosting/network
configuration, including IPv6 if applicable. This extension requests only
BTC account data. Never copy keys into chat, GitHub, command-line arguments,
shell history, screenshots, or the existing public service's environment.

## 3. Install on the existing VPS

As root (use the actual install path if different):

    cd /opt/deribit-live
    git pull --ff-only
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m unittest -v

Create a dedicated private service user (not the existing public user):

    id deribit-account >/dev/null 2>&1 || useradd --system --user-group --home-dir /var/lib/deribit-account --shell /usr/sbin/nologin deribit-account
    install -d -o deribit-account -g deribit-account -m 0700 /var/lib/deribit-account
    install -d -o root -g deribit-account -m 0750 /etc/deribit-account

The repository/venv should be root-owned and executable/readable by this
service user, and must not be writable by the public service. The secret
file is outside the repo and must be root-owned, mode 0640, group
deribit-account. Do not add the public deribit-mcp user to this group.
The script below prompts privately and creates the file only if absent.
Run it from a local SSH terminal with a TTY, not by sharing credentials:

    python3 - <<'PY'
    import getpass, grp, json, os, re
    cid = getpass.getpass("Deribit Client ID: ").strip()
    secret = getpass.getpass("Deribit Client Secret: ")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", cid) or not secret:
        raise SystemExit("Invalid credential format")
    fd = os.open("/etc/deribit-account/credentials.json", os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"client_id": cid, "client_secret": secret}, f)
        f.flush()
        os.fchown(f.fileno(), 0, grp.getgrnam("deribit-account").gr_gid)
        os.fchmod(f.fileno(), 0o640)
    print("Private credential file created.")
    PY

Check file isolation and test both private reads without displaying values:

    sudo -u deribit-mcp test ! -r /etc/deribit-account/credentials.json
    sudo -u deribit-account -H /opt/deribit-live/.venv/bin/python /opt/deribit-live/private_server.py --check

If the first command fails, STOP: fix file/group permissions before any
deployment. The second must print only a generic success line. If it fails,
check key scope, IP allowlist, time synchronization, API credential format
and outbound connectivity; do not print the credential file.

## 4. Set up a private tunnel

Follow the current official guide and installed client's quickstart.
For the supported local-stdio profile, run under the dedicated private
user, with HOME set to that user's private state directory:

    sudo -u deribit-account -H bash

In that shell, enter the OpenAI tunnel runtime key with a hidden prompt
and use the tunnel ID created for your own personal workspace:

    read -rsp 'OpenAI tunnel runtime API key: ' CONTROL_PLANE_API_KEY; echo
    export CONTROL_PLANE_API_KEY
    read -rp 'Private tunnel ID: ' TUNNEL_ID
    tunnel-client init --sample sample_mcp_stdio_local --profile deribit-account --tunnel-id "$TUNNEL_ID" --mcp-command "/opt/deribit-live/.venv/bin/python /opt/deribit-live/private_server.py"
    tunnel-client doctor --profile deribit-account --explain
    tunnel-client run --profile deribit-account

The tunnel client must run and be healthy. Its admin interface should
remain loopback-only. Do not add a public proxy or open an inbound port.
In ChatGPT Plugins, add a new custom MCP server named Deribit Account,
select Connection: Tunnel, select that private tunnel and install it
personally. Only for a verified single-user, non-shared tunnel/workspace
may the local stdio server be used without additional OAuth. If the
workspace/tunnel is shared or the UI requires auth, do not proceed with
anonymous access; arrange user authentication instead.

Test by asking the private plugin for the BTC account summary and open
positions. Once this works, use the public market-data plugin separately
for market context. Actual positions or equity should not be forwarded
to the public plugin or experimental Position Builder without explicit
permission and an explanation of the data transmission. The account
reader itself never calls Position Builder.

For persistence, configure tunnel-client as a separate systemd service
using the current vendor runbook, User=deribit-account and
HOME=/var/lib/deribit-account, and a root-only EnvironmentFile containing
CONTROL_PLANE_API_KEY. Keep the profile/state dir private. Do not put
secrets in ExecStart, the unit text, command history or the public
deribit-live.service. Verify the tunnel remains private and connected after
reboot. The existing public service is unchanged.

## 5. Verification

CI exercises synthetic account responses, signatures, field filtering,
signed quantity units, private stdio tool discovery, and the absence of
private tools on the public server. CI never uses real account keys,
balances or positions. The actual live API-key permissions, authenticated
read and tunnel access must be checked on the VPS and in your ChatGPT
account before declaring the private integration operational.

References:
- https://docs.deribit.com/articles/authentication
- https://docs.deribit.com/api-reference/account-management/private-get_account_summary
- https://docs.deribit.com/api-reference/account-management/private-get_positions
- https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
