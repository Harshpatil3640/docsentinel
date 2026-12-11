"""Demo: use the DocSentinel MCP server the way an AI app does.

It starts the server as a separate program, lists its tools, submits one
invoice, and then tries two things the server must refuse. It uses temporary
database files, so your real results are not touched.

One invoice means one real model call (Groq free-tier tokens).

Run (from the project folder):
    uv run python scripts/mcp_demo.py INV-0013.pdf
"""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp import Client, StdioServerParameters


def show(title: str, result) -> None:
    print(f"\n--- {title}")
    if result.is_error:
        print("REFUSED:", " ".join(part.text for part in result.content))
    else:
        print(json.dumps(result.structured_content, indent=2))


async def main(filename: str) -> None:
    temp = Path(tempfile.mkdtemp())
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "docsentinel.mcp_server"],
        env={
            **os.environ,
            "DOCSENTINEL_DB": str(temp / "demo.db"),
            "DOCSENTINEL_CHECKPOINTS": str(temp / "demo-checkpoints.db"),
        },
        cwd=str(Path.cwd()),
    )
    async with Client(params) as client:
        tools = await client.list_tools()
        print("Tools:", ", ".join(tool.name for tool in tools.tools))
        show(
            f"process_invoice {filename}",
            await client.call_tool("process_invoice", {"filename": filename}),
        )
        show("list_pending_reviews", await client.call_tool("list_pending_reviews", {}))
        show(
            "a path trick: ../secret.pdf",
            await client.call_tool("process_invoice", {"filename": "../secret.pdf"}),
        )
        show(
            "approving is not possible: approve_invoice",
            await client.call_tool("approve_invoice", {"invoice_id": "INV-0013"}),
        )


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "INV-0013.pdf"))
