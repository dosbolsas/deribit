"""Start the existing owner-authenticated Worker with its local Deribit module mounted."""

import runpy

import httpx2
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server import create_proxy

SOCKET = "/run/worker-deribit/mcp.sock"


def mount_deribit(worker, socket_path=SOCKET):
    def local_client(*, timeout=None, **_unused):
        # The Unix socket is the private backend's trust boundary. Start a fresh MCP
        # session there without forwarding browser cookies or Worker OAuth tokens.
        return httpx2.AsyncClient(transport=httpx2.AsyncHTTPTransport(uds=socket_path),
                                  timeout=timeout or httpx2.Timeout(30, read=300),
                                  trust_env=False)

    transport = StreamableHttpTransport("http://localhost/mcp", httpx_client_factory=local_client)
    worker.mount(create_proxy(transport, mode="legacy", name="Deribit"), namespace="deribit")


if __name__ == "__main__":
    # Installed alongside /opt/pi-home/server.py and home_auth.py. Reuse the same
    # local tool collection and the exact authenticated HTTP startup that Worker uses.
    from server import app as local_tools

    mount_deribit(local_tools)
    runpy.run_module("home_auth", run_name="__main__")
