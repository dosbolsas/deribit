#!/usr/bin/env bash
# One-time bootstrap for the existing root-owned Debian/Ubuntu VPS deployment.
# No Deribit API credentials are provisioned by this script.
set -Eeuo pipefail
cd /opt/deribit-live
if [[ $EUID -ne 0 ]]; then echo "Run as root."; exit 1; fi
if [[ ! -x .venv/bin/python ]]; then echo "Existing Python venv not found."; exit 1; fi
for cmd in nginx certbot systemctl runuser curl; do command -v "$cmd" >/dev/null; done
nginx -t
site=/etc/nginx/sites-available/deribit-account
enabled=/etc/nginx/sites-enabled/zz-deribit-account
for path in "$site" "$enabled" /etc/systemd/system/account-http.service /etc/systemd/system/deribit-login.service /etc/deribit-login/configuration.yml /etc/deribit-login/users.yml /etc/deribit-account/oauth-public.pem /etc/deribit-account/credentials.json /root/deribit-account-oauth-client.txt; do
    if [[ -e "$path" || -L "$path" ]]; then echo "Existing file: $path. Refusing to overwrite. See PRIVATE_ACCOUNT_OAUTH.md."; exit 1; fi
done
nginx_config=$(nginx -T 2>/dev/null)
if grep -Eq 'server_name[^;]*account\.ricadel\.com' <<< "$nginx_config"; then
    echo "An account.ricadel.com virtual host already exists; inspect it first."; exit 1
fi
if ! getent ahostsv4 account.ricadel.com >/dev/null; then echo "Create the account DNS A record first."; exit 1; fi
# Install the official provider only when not already installed. No public login
# listener from the distribution's default service; our own unit binds loopback.
if ! command -v authelia >/dev/null; then
    apt-get update
    apt-get install -y ca-certificates curl gnupg
    key=$(mktemp)
    trap 'rm -f "$key"' EXIT
    curl -fsSL https://www.authelia.com/keys/authelia-security.gpg -o "$key"
    fingerprint=$(gpg --batch --show-keys --with-colons "$key" | awk -F: '$1=="pub"{primary=1; next} $1=="fpr" && primary {print $10; primary=0}')
    if [[ "$fingerprint" != "192085915BD608A458AC58DCE461FA1531286EEA" ]]; then
        echo "Unexpected Authelia signing key. Stop and verify official documentation."; exit 1
    fi
    install -m 0644 "$key" /usr/share/keyrings/authelia-security.gpg
    rm -f "$key"
    trap - EXIT
    if [[ ! -e /etc/apt/sources.list.d/authelia.list ]]; then
        printf 'deb [arch=%s signed-by=/usr/share/keyrings/authelia-security.gpg] https://apt.authelia.com stable main\n' "$(dpkg --print-architecture)" > /etc/apt/sources.list.d/authelia.list
    fi
    systemctl mask authelia.service
    apt-get update
    apt-get install -y authelia
fi
if [[ ! -x /usr/bin/authelia ]]; then echo "Expected /usr/bin/authelia; adjust unit before continuing."; exit 1; fi
for user in deribit-account deribit-login; do
    id "$user" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$user"
done
install -d -o root -g deribit-account -m 0750 /etc/deribit-account
install -d -o root -g deribit-login -m 0750 /etc/deribit-login
install -d -o deribit-login -g deribit-login -m 0700 /var/lib/deribit-login
install -d -o root -g root -m 0755 /var/www/deribit-account-acme
# Never let the public service read account credentials or the login provider.
if runuser -u deribit-mcp -- test -x /etc/deribit-account || runuser -u deribit-mcp -- test -x /etc/deribit-login; then
    echo "Public service can access private directories; fix groups/permissions first."; exit 1
fi
if runuser -u deribit-login -- test -x /etc/deribit-account; then
    echo "Login provider can access account credentials; fix groups first."; exit 1
fi
# All shared application files must remain root-managed (not writable by
# either service account). Reject a writable application directory or venv.
for user in deribit-mcp deribit-account deribit-login; do
    if [[ -n "$(runuser -u "$user" -- find /opt/deribit-live -writable -print -quit 2>/dev/null)" ]]; then
        echo "Application files writable by $user. Fix ownership first."; exit 1
    fi
done
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest -v
.venv/bin/python setup_account_oauth.py "$@"
runuser -u deribit-login -- /usr/bin/authelia config validate --config /etc/deribit-login/configuration.yml
# Only a 404 and ACME challenge are exposed until certificate issuance.
install -m 0644 deploy/account-acme.conf "$site"
ln -s "$site" "$enabled"
nginx -t
systemctl reload nginx
certbot certonly --webroot -w /var/www/deribit-account-acme --cert-name account.ricadel.com -d account.ricadel.com --non-interactive
install -m 0644 deploy/deribit-login.service /etc/systemd/system/deribit-login.service
install -m 0644 deploy/account-http.service /etc/systemd/system/account-http.service
systemctl daemon-reload
systemctl enable --now deribit-login.service account-http.service
# No Deribit credentials have been added. Gate the public proxy on a local
# anonymous request being rejected.
sleep 2
status=$(curl --max-time 10 -sS -o /dev/null -w '%{http_code}' \
    -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_account_snapshot","arguments":{}}}' \
    http://127.0.0.1:8788/mcp)
if [[ "$status" != 401 ]]; then echo "Expected HTTP 401, got $status. Do not provision Deribit credentials."; exit 1; fi
install -m 0644 deploy/account-nginx.conf "$site"
if ! nginx -t; then
    install -m 0644 deploy/account-acme.conf "$site"
    echo "Nginx rejected account config. Restored HTTP-only bootstrap."; exit 1
fi
systemctl reload nginx
# Cert renewal hook is independent of the existing site and certificate.
install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
hook=/etc/letsencrypt/renewal-hooks/deploy/deribit-account-nginx
if [[ ! -e "$hook" ]]; then
    cat > "$hook" <<'HOOK'
#!/bin/sh
set -eu
if [ "$RENEWED_LINEAGE" = /etc/letsencrypt/live/account.ricadel.com ]; then
    /usr/sbin/nginx -t
    /usr/bin/systemctl reload nginx
fi
HOOK
    chmod 0755 "$hook"
fi
systemctl enable --now certbot.timer
echo "Check public protected-resource and issuer discovery (no credentials):"
curl -fsS https://account.ricadel.com/.well-known/oauth-protected-resource/mcp
echo
curl -fsS https://account.ricadel.com/.well-known/oauth-authorization-server | .venv/bin/python -c 'import json,sys; d=json.load(sys.stdin); assert d["issuer"]=="https://account.ricadel.com",d["issuer"]; assert "S256" in d["code_challenge_methods_supported"]; print("Issuer:",d["issuer"]); print("RFC 9207 issuer response support:",d.get("authorization_response_iss_parameter_supported",False)); print("PKCE S256: supported")'
status=$(curl --max-time 15 -sS -o /dev/null -w '%{http_code}' \
    -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_account_snapshot","arguments":{}}}' \
    https://account.ricadel.com/mcp)
if [[ "$status" != 401 ]]; then echo "Expected public HTTP 401, got $status. STOP."; exit 1; fi
echo "Public endpoint rejected unauthenticated account read (401)."
echo "Read /root/deribit-account-oauth-client.txt locally; never paste it into chat."
echo "Connect as OAuth in ChatGPT and verify login/tool discovery BEFORE provisioning Deribit credentials."
