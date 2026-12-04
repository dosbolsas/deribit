# Private Deribit Account — one-host OAuth, no tunnel

An alternative to PRIVATE_ACCOUNT.md (the tunnel version). The public
Deribit Live plugin is unchanged. Authelia provides a single local user,
one OAuth client, SQLite, and no separate database service. The private
MCP uses the SDK bearer middleware and verifies RS256 access tokens against
a trusted local RSA public key, with issuer, audience, owner, client, scope,
type and expiry checks. JWTs expire after 15 minutes; logout/revocation is
not immediate for an already issued token. Stop account-http if compromised.

## One-time setup

Assumes the existing Debian/Ubuntu VPS, root-managed /opt/deribit-live
and .venv, user deribit-mcp, Nginx sites-enabled, Certbot installed and
registered, and no existing account.ricadel.com configuration or credentials.

1. Add DNS-only A record account.ricadel.com pointing to your VPS (previously
   192.248.189.130). Confirm DNS resolution.
2. As root:

       cd /opt/deribit-live
       git pull --ff-only
       bash deploy/bootstrap-account.sh

   The script installs Authelia from its signed official APT repo if absent,
   creates two dedicated local service users, installs Python dependencies,
   runs unit tests, prompts for a strong local login password, generates
   random OAuth credentials and RSA keys, validates the installed Authelia
   configuration, requests a separate TLS certificate, enables the two
   loopback services, checks metadata and requires HTTP 401 on anonymous
   account requests. It does NOT provision Deribit credentials. It masks
   the default Authelia service only on fresh installation; our dedicated
   deribit-login unit binds loopback. No inbound port changes are required.

   The installer is intentionally one-time, refuses overwriting existing
   keys/configuration, and is not transactional. If a command fails, do not
   rerun blindly or remove existing keys. Check service status and the failed
   command. To disable the new deployment, stop account-http and
   deribit-login, remove only /etc/nginx/sites-enabled/zz-deribit-account
   if it is the newly created symlink, then nginx -t && systemctl reload nginx.
   Do not modify the existing public plugin or certificates.

3. Read the generated OAuth client credentials in a private SSH terminal:

       cat /root/deribit-account-oauth-client.txt

   Do not share that output or paste it into chat. In ChatGPT Plugins,
   add a personal custom MCP server:
   Name: Deribit Account
   URL: https://account.ricadel.com/mcp
   Authentication: OAuth (not mixed/anonymous)
   Static client ID: deribit-account-chatgpt
   Client secret: from the private local file

   Sign in as owner with the password you chose. The registered callback
   defaults to https://chatgpt.com/connector_platform_oauth_redirect
   for providers supporting RFC 9207 issuer identification. Verify the
   actual callback displayed by ChatGPT. If a callback-ID-specific URL
   is displayed, edit just redirect_uris in /etc/deribit-login/configuration.yml
   to that exact URL; validate and restart deribit-login. No wildcard
   callbacks. Default confidential token exchange is client_secret_basic.
   Never weaken audience, scope or owner validation to fix login.

   Confirm discovery of exactly three account-read tools. An authenticated
   data call without Deribit credentials should report a missing credential
   file; this is intentional. Do not share tokens or login passwords.

4. Only after the OAuth connection works, provision the Deribit read-only
   key (account:read, trade:read, all other scopes none; restrict to the VPS
   outbound IP). On the VPS:

       cd /opt/deribit-live
       .venv/bin/python provision_account_key.py
       runuser -u deribit-mcp -- test ! -r /etc/deribit-account/credentials.json
       runuser -u deribit-login -- test ! -r /etc/deribit-account/credentials.json
       runuser -u deribit-account -- /opt/deribit-live/.venv/bin/python /opt/deribit-live/private_server.py --check

   Hidden prompts request the Deribit Client ID and Secret. Stop if either
   isolation check fails. The final check prints generic success, not
   balances. The account server reads the credentials file on each request;
   no service restart needed. Ask Deribit Account for balance and positions.

## Service management

    systemctl status deribit-login account-http --no-pager
    systemctl is-enabled deribit-login account-http
    systemctl stop account-http

The login provider and MCP bind 127.0.0.1:9191 and 127.0.0.1:8788.
Do not expose those ports or share the private plugin. Keep the provider
and Python packages updated; signing/storage keys must stay private,
outside GitHub. The account TLS certificate has a separate renewal hook.
Actual portfolio data must not be sent to the public plugin or Position
Builder without explicit permission and disclosure. No trading methods.

CI exercises synthetic signed JWTs, denies unauthorized reads, and tests
public tool regressions. Real provider configuration, ChatGPT OAuth exchange,
VPS installation and account credentials still require live verification.
Never disable auth to troubleshoot.

References:
- https://developers.openai.com/plugins/build/auth
- https://www.authelia.com/integration/deployment/bare-metal/
- https://www.authelia.com/configuration/identity-providers/openid-connect/clients/
