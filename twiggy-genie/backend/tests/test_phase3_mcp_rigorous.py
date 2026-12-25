"""Rigorous Phase 3 Streamable HTTP `/mcp` tests via official MCP Python SDK v2 Client."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import jwt
import pytest

from app.agent.mcp_client import AuthenticatedMCPClient, parse_call_tool_result
from app.core.config import get_settings
from app.db.session import session_scope
from app.models.order import OrderConfirmation

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _eval_tok(base_url: str, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    r = httpx.post(
        f"{base_url}/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
        timeout=10.0,
    )
    assert r.status_code == 200
    assert list(r.json().keys()) == ["token"]
    return r.json()["token"]


def test_mcp_auth_tampered_expired_and_dns_rebinding(live_server_url: str) -> None:
    mcp_url = f"{live_server_url}/mcp"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    hdrs = {"Accept": "application/json, text/event-stream"}

    # Missing token -> 401 (no 307 redirect)
    r_missing = httpx.post(mcp_url, json=body, headers=hdrs, follow_redirects=False, timeout=10.0)
    assert r_missing.status_code == 401

    # Invalid / tampered token -> 401
    r_bad = httpx.post(
        mcp_url,
        json=body,
        headers={**hdrs, "Authorization": "Bearer not-a-real-jwt"},
        follow_redirects=False,
        timeout=10.0,
    )
    assert r_bad.status_code == 401

    # Expired properly-signed JWT -> 401
    cfg = get_settings()
    now = datetime.now(timezone.utc)
    expired_jwt = jwt.encode(
        {
            "sub": "some-user",
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
            "iss": cfg.jwt_issuer,
            "aud": cfg.jwt_audience,
            "type": "access",
            "scopes": ["twiggy:access"],
        },
        cfg.jwt_secret_key,
        algorithm=cfg.jwt_algorithm,
    )
    r_exp = httpx.post(
        mcp_url,
        json=body,
        headers={**hdrs, "Authorization": f"Bearer {expired_jwt}"},
        follow_redirects=False,
        timeout=10.0,
    )
    assert r_exp.status_code == 401

    # DNS-rebinding protection enabled: spoofed Host header must be rejected (421).
    valid_tok = _eval_tok(live_server_url)
    r_rebind = httpx.post(
        mcp_url,
        json=body,
        headers={**hdrs, "Authorization": f"Bearer {valid_tok}", "Host": "evil.attacker.example"},
        follow_redirects=False,
        timeout=10.0,
    )
    assert r_rebind.status_code in (400, 403, 421)


@pytest.mark.asyncio
async def test_mcp_schemas_have_no_user_id_and_exact_eight_tools(live_server_url: str) -> None:
    tok = _eval_tok(live_server_url)
    async with AuthenticatedMCPClient(tok, server_url=f"{live_server_url}/mcp").connect() as client:
        tools_res = await client.list_tools()
        assert len(tools_res.tools) == 8
        assert {t.name for t in tools_res.tools} == EXPECTED_TOOLS
        for tool in tools_res.tools:
            assert tool.description and len(tool.description) > 20
            schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
            props = schema.get("properties") or {}
            assert "user_id" not in props, f"Tool {tool.name} must NOT accept model-supplied user_id!"


@pytest.mark.asyncio
async def test_mcp_preview_mutation_expiry_high_value_and_concurrent_replay(live_server_url: str) -> None:
    mcp_url = f"{live_server_url}/mcp"
    tok = _eval_tok(live_server_url, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)

    async with AuthenticatedMCPClient(tok, server_url=mcp_url).connect() as client:
        # Safety checks directly over MCP
        err_qty, _, _ = parse_call_tool_result(await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 0}))
        assert err_qty is True

        # High-value (> INR 2,000) preview check
        err_add10, _, _ = parse_call_tool_result(await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 7}))
        assert err_add10 is False  # 7 * 343 = 2401 > 2000
        err_hv, hv_data, _ = parse_call_tool_result(await client.call_tool("preview_order", {"high_value_acknowledged": False}))
        assert err_hv is False
        assert hv_data["status"] == "HIGH_VALUE_APPROVAL_REQUIRED"
        assert hv_data["confirmation_id"] is None

        # Acknowledge high-value -> mints conf_id
        err_ack, ack_data, _ = parse_call_tool_result(await client.call_tool("preview_order", {"high_value_acknowledged": True}))
        assert err_ack is False
        old_conf = ack_data["confirmation_id"]
        assert old_conf and old_conf.startswith("conf_")

        # Cart mutation invalidates prior confirmation_id
        err_mut, _, _ = parse_call_tool_result(await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1}))
        assert err_mut is False
        err_stale, stale_data, _ = parse_call_tool_result(await client.call_tool("place_order", {"confirmation_id": old_conf}))
        assert err_stale is True
        assert "CONFIRMATION_INVALIDATED" in str(stale_data)

        # Confirmation expiry check
        _, exp_prev, _ = parse_call_tool_result(await client.call_tool("preview_order", {"high_value_acknowledged": True}))
        exp_conf = exp_prev["confirmation_id"]
        with session_scope() as db:
            row = db.get(OrderConfirmation, exp_conf)
            assert row is not None
            row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
            db.commit()
        err_exp, exp_data, _ = parse_call_tool_result(await client.call_tool("place_order", {"confirmation_id": exp_conf}))
        assert err_exp is True
        assert "CONFIRMATION_EXPIRED" in str(exp_data)

        # Concurrent replay protection: fire 2 simultaneous place_order calls over separate MCP client sessions
        _, good_prev, _ = parse_call_tool_result(await client.call_tool("preview_order", {"high_value_acknowledged": True}))
        good_conf = good_prev["confirmation_id"]

    async def _try_place() -> tuple[bool, dict]:
        async with AuthenticatedMCPClient(tok, server_url=mcp_url).connect() as c:
            is_err, payload, _ = parse_call_tool_result(
                await c.call_tool("place_order", {"confirmation_id": good_conf})
            )
            return is_err, payload

    outcomes = await asyncio.gather(_try_place(), _try_place())
    error_flags = sorted(flag for flag, _ in outcomes)
    assert error_flags == [False, True], f"Expected exactly 1 success and 1 failure, got {outcomes}"

    # Verify post-order replay still fails
    async with AuthenticatedMCPClient(tok, server_url=mcp_url).connect() as client:
        err_rep, _, _ = parse_call_tool_result(await client.call_tool("place_order", {"confirmation_id": good_conf}))
        assert err_rep is True


@pytest.mark.asyncio
async def test_mcp_concurrent_cross_user_isolation(live_server_url: str) -> None:
    mcp_url = f"{live_server_url}/mcp"
    tok_a = _eval_tok(live_server_url, diet="veg", allergens=["peanut"], city="Bengaluru")
    tok_b = _eval_tok(live_server_url, diet="nonveg", allergens=[], city="Pune")

    async def _user_flow(token: str, dish_id: str, qty: int) -> tuple[str, dict, dict]:
        async with AuthenticatedMCPClient(token, server_url=mcp_url).connect() as c:
            await c.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": qty})
            _, cart, _ = parse_call_tool_result(await c.call_tool("view_cart", {}))
            _, prev, _ = parse_call_tool_result(await c.call_tool("preview_order", {}))
            return prev["confirmation_id"], cart, prev

    (conf_a, cart_a, _), (conf_b, cart_b, _) = await asyncio.gather(
        _user_flow(tok_a, "D0001", 1),
        _user_flow(tok_b, "D0001", 2),
    )
    assert cart_a["item_count"] == 1
    assert cart_b["item_count"] == 2
    assert conf_a != conf_b

    # Neither user can consume the other's confirmation_id.
    async with AuthenticatedMCPClient(tok_a, server_url=mcp_url).connect() as ca:
        err_ab, _, _ = parse_call_tool_result(await ca.call_tool("place_order", {"confirmation_id": conf_b}))
        assert err_ab is True
    async with AuthenticatedMCPClient(tok_b, server_url=mcp_url).connect() as cb:
        err_ba, _, _ = parse_call_tool_result(await cb.call_tool("place_order", {"confirmation_id": conf_a}))
        assert err_ba is True

    # Each user still succeeds with their own confirmation_id.
    async with AuthenticatedMCPClient(tok_a, server_url=mcp_url).connect() as ca:
        err_ok_a, ord_a, _ = parse_call_tool_result(await ca.call_tool("place_order", {"confirmation_id": conf_a}))
        assert err_ok_a is False and ord_a["id"].startswith("ORD-")
    async with AuthenticatedMCPClient(tok_b, server_url=mcp_url).connect() as cb:
        err_ok_b, ord_b, _ = parse_call_tool_result(await cb.call_tool("place_order", {"confirmation_id": conf_b}))
        assert err_ok_b is False and ord_b["id"].startswith("ORD-")
        # User B cannot track or cancel User A's order.
        err_tr, _, _ = parse_call_tool_result(await cb.call_tool("track_order", {"order_id": ord_a["id"]}))
        err_cx, _, _ = parse_call_tool_result(await cb.call_tool("cancel_order", {"order_id": ord_a["id"]}))
        assert err_tr is True and err_cx is True
