# Deribit inside Worker

Worker remains the ChatGPT plugin and owns the GitHub OAuth connection. The Deribit module exposes 16 individually named, typed, read-only tools. For example, use `deribit_get_market` for BTC prices, `deribit_get_account_positions` for holdings, and `deribit_get_account_snapshot` for holdings and actual margin together. `deribit_get_usage_guide` explains when to use a private read or a hypothetical model. Explicit permission is required before sending actual holdings to the experimental risk service.

The module uses the functions and workflows in `home_deribit.py`. The backend runs the repository's MCP SDK 1.30.0 in a separate process. Worker runs FastMCP 4.2.7 and uses the older MCP handshake on this internal connection. Only the authenticated Worker endpoint is published. The backend listens on a Unix socket in a directory accessible to its service and the Worker service group. Worker can request read-only operations without having permission to read the Deribit key.

## 1. Stage the source on the Pi

The following commands target the existing Debian Pi installation with `pi-home.service`, `/opt/pi-home/venv`, `server.py` and the owner-authenticated `home_auth.py`.

```bash
sudo apt-get install -y git
sudo git clone --single-branch --branch worker-deribit-module https://github.com/dosbolsas/deribit.git /opt/worker-deribit
```

## 2. Start the private backend and check discovery

Run this block as the SSH user. The directory for the exchange key can be empty during discovery and market-data testing.

```bash
(
set -eu
cd /opt/worker-deribit
sudo python3 -m venv .venv
sudo .venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest -q

getent group worker-deribit >/dev/null || sudo groupadd --system worker-deribit
if ! id deribit-account >/dev/null 2>&1; then
    sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin deribit-account
fi
sudo install -d -m 0750 -o root -g deribit-account /etc/deribit-account
sudo install -m 0644 deploy/worker-deribit.service /etc/systemd/system/worker-deribit.service
sudo systemctl daemon-reload
sudo systemctl start worker-deribit.service
for attempt in $(seq 1 30); do
    if sudo test -S /run/worker-deribit/mcp.sock; then break; fi
    sleep 1
done
sudo runuser -u nobody -g worker-deribit -- /opt/pi-home/venv/bin/python deploy/check_worker_deribit.py
)
```

Expect 16 read-only tools and a successful combined guide call. This exercises the internal socket, both SDKs and the names exposed through Worker. If the check fails, inspect `sudo journalctl -u worker-deribit.service -n 25 --no-pager` before proceeding.

## 3. Mount on the existing authenticated gateway

The wrapper imports Worker's existing local tools and runs its original `home_auth.py` entry point. The drop-in adds only the socket-access group and selects the wrapper. It sorts after the existing `login.conf`. The `Wants` dependency starts the backend when Worker starts.

```bash
(
set -eu
cd /opt/worker-deribit
sudo install -m 0644 deploy/worker_deribit.py /opt/pi-home/worker_deribit.py
sudo install -m 0644 deploy/worker-deribit.conf /etc/systemd/system/pi-home.service.d/worker-deribit.conf
sudo systemctl daemon-reload
sudo systemctl restart pi-home.service
)
```

Check the published endpoint after startup. Supply the actual Deribit tool name to verify that anonymous calls get an OAuth challenge. A single restart can take several seconds on the Pi.

```bash
curl -sS -D - -o /dev/null -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' --data '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"deribit_get_usage_guide","arguments":{}}}' https://home.ricadel.com/mcp
```

Expect HTTP 401 and the Worker's Bearer challenge. In ChatGPT, refresh the tools on the existing **Worker** connection. Start a fresh chat with Worker selected. Ask it to call `home_status`, then `deribit_get_usage_guide`, then ask for the current BTC index. The index request should select `deribit_get_market` and report its source and timestamp. Account tools become usable once the read-only key is provisioned.

To revert this mount, disable its drop-in and restart Worker. The existing login drop-in and original Python entry points remain available.

```bash
sudo mv /etc/systemd/system/pi-home.service.d/worker-deribit.conf /etc/systemd/system/pi-home.service.d/worker-deribit.conf.disabled
sudo systemctl daemon-reload
sudo systemctl restart pi-home.service
sudo systemctl stop worker-deribit.service
```

## 4. Enable and verify private reads

Use a Deribit key for the intended BTC account with `account:read` and `trade:read` and no write or withdrawal permissions. If the key uses an IP allowlist, it must permit the Pi's outbound connection to Deribit. A Cloudflare Tunnel only carries incoming Worker traffic.

On the Pi, use the existing provisioning script. Its hidden prompts store the key in `/etc/deribit-account/credentials.json` as root with group `deribit-account` and mode 0640. The script refuses to replace an existing key. The check performs a private read and prints only success or failure.

```bash
cd /opt/worker-deribit
sudo .venv/bin/python provision_account_key.py
sudo runuser -u deribit-account -- .venv/bin/python private_server.py --check
```

When you want a private account read through ChatGPT, ask Worker for your current BTC positions and inspect the `deribit_get_account_positions` tool call. This request does not need a risk simulation.
