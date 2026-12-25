"""Authenticated MCP Python SDK v2 client used by the Genie agent.

Invokes the real `/mcp` Streamable HTTP endpoint using the authenticated user's
Bearer JWT token so the agent shares identical tool schemas, auth verification,
and domain enforcement with external MCP clients.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.agent.llm_client import ToolDefinition
from app.core.config import get_settings


class AuthenticatedMCPClient:
    """Wrapper around official MCP v2 Client scoped to one user's bearer token."""

    def __init__(
        self,
        bearer_token: str,
        *,
        server_url: str | None = None,
        http_transport: Any | None = None,
    ) -> None:
        self.bearer_token = bearer_token
        self.server_url = server_url or get_settings().mcp_internal_url
        self.http_transport = http_transport

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[Client]:
        headers = {"Authorization": f"Bearer {self.bearer_token}"}
        client_kwargs: dict[str, Any] = {
            "headers": headers,
            "timeout": httpx2.Timeout(30.0, read=120.0),
        }
        if self.http_transport is not None:
            client_kwargs["transport"] = self.http_transport

        async with httpx2.AsyncClient(**client_kwargs) as http_client:
            transport = streamable_http_client(
                self.server_url,
                http_client=http_client,
            )
            async with Client(transport) as client:
                yield client


def mcp_tools_to_definitions(tools_list: list[Any]) -> list[ToolDefinition]:
    """Convert MCP tools/list response items into provider-agnostic ToolDefinitions."""
    defs: list[ToolDefinition] = []
    for tool in tools_list:
        schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
        defs.append(
            ToolDefinition(
                name=tool.name,
                description=tool.description or "",
                parameters=schema if isinstance(schema, dict) else {"type": "object", "properties": {}},
            )
        )
    return defs


def parse_call_tool_result(result: Any) -> tuple[bool, dict[str, Any], str]:
    """Extract (is_error, structured_payload, text_summary) from an MCP CallToolResult."""
    is_error = bool(getattr(result, "is_error", False) or getattr(result, "isError", False))
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)

    text_chunks: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            text_chunks.append(str(text))
    raw_text = "\n".join(text_chunks).strip()

    payload: dict[str, Any] = {}
    if isinstance(structured, dict):
        payload = structured
    elif raw_text:
        try:
            decoded = json.loads(raw_text)
            payload = decoded if isinstance(decoded, dict) else {"value": decoded}
        except json.JSONDecodeError:
            payload = {"message": raw_text}

    if is_error:
        err_msg = payload.get("message") or raw_text or "Tool execution failed."
        return True, payload, str(err_msg)

    summary = _summarize_tool_output(payload, raw_text)
    return False, payload, summary


def _summarize_tool_output(payload: dict[str, Any], fallback_text: str) -> str:
    if "restaurants" in payload and isinstance(payload["restaurants"], list):
        return f"Found {payload.get('total', len(payload['restaurants']))} matching restaurant(s)."
    if "dishes" in payload and isinstance(payload["dishes"], list):
        rest = payload.get("restaurant") or {}
        eligible = sum(1 for d in payload["dishes"] if d.get("eligible"))
        return f"Loaded {len(payload['dishes'])} dishes for {rest.get('name', 'restaurant')} ({eligible} safe for profile)."
    if "confirmation_id" in payload or payload.get("status") in (
        "CONFIRMATION_REQUIRED",
        "HIGH_VALUE_APPROVAL_REQUIRED",
    ):
        return str(payload.get("message") or f"Preview status: {payload.get('status')}")
    if "cart" in payload and isinstance(payload["cart"], dict):
        return str(payload.get("message") or f"Cart updated ({payload['cart'].get('item_count', 0)} items).")
    if "items" in payload and "subtotal" in payload and "status" in payload:
        return f"Order {payload.get('id', '')} — status {payload.get('status')}, INR {payload.get('subtotal')}."
    if "items" in payload and "subtotal" in payload:
        return f"Cart has {payload.get('item_count', 0)} item(s), subtotal INR {payload.get('subtotal')}."
    return fallback_text[:240] if fallback_text else "Completed."
