"""Discover Deribit and call its local guide through the same mount used by Worker."""

import argparse
import asyncio
from fastmcp import Client, FastMCP

from worker_deribit import SOCKET, mount_deribit


async def check(socket_path):
    local = FastMCP("Worker tools")
    mount_deribit(local, socket_path)
    worker = FastMCP("Worker")
    worker.mount(local)  # Match the local_tools mount in home_auth.py.
    async with Client(worker) as client:
        tools = await client.list_tools()
        names = {tool.name for tool in tools}
        if len(names) != 16 or not all(name.startswith("deribit_") for name in names):
            raise RuntimeError(f"Expected 16 Deribit tools, discovered {sorted(names)}")
        for tool in tools:
            if not (tool.annotations and tool.annotations.read_only_hint and tool.output_schema):
                raise RuntimeError(f"Incomplete contract for {tool.name}")
        result = await client.call_tool("deribit_get_usage_guide", {})
        guide = result.structured_content
        references = {tool for step in guide["workflow"] for tool in step["tools"]}
        references.update(example["tool"] for example in guide["examples"])
        if not {"deribit_get_market", "deribit_get_account_snapshot"} <= references <= names:
            raise RuntimeError("The guide points to missing tools or omits market/account workflows.")
        print(f"Discovered {len(names)} read-only Deribit tools. Combined usage guide passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", default=SOCKET)
    asyncio.run(check(parser.parse_args().socket))
