# Verify the live `/mcp` Streamable HTTP endpoint externally using the official MCP Python SDK v2 client.
from __future__ import annotations

import asyncio
import json
import sys

import httpx
from app.agent.mcp_client import AuthenticatedMCPClient, parse_call_tool_result


async def main() -> None:
    base_url = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    tok_resp = httpx.post(
        f"{base_url}/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        timeout=10.0,
    )
    tok_resp.raise_for_status()
    token = tok_resp.json()["token"]

    async with AuthenticatedMCPClient(token, server_url=f"{base_url}/mcp").connect() as client:
        tools = await client.list_tools()
        print("Tools exposed:", [t.name for t in tools.tools])

        sr = await client.call_tool("search_restaurants", {"city": "Bengaluru", "max_price": 300})
        _, sr_data, sr_summary = parse_call_tool_result(sr)
        print("search_restaurants:", sr_summary, f"(sample: {sr_data['restaurants'][0]['id'] if sr_data.get('restaurants') else 'none'})")

        menu = await client.call_tool("get_menu", {"restaurant_id": "R001"})
        _, menu_data, menu_summary = parse_call_tool_result(menu)
        print("get_menu:", menu_summary)
        print(json.dumps(menu_data["dishes"][0], indent=2))


if __name__ == "__main__":
    asyncio.run(main())
