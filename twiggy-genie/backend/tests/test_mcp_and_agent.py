"""Integration tests for the real Streamable HTTP `/mcp` server and Genie agent guardrails."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from httpx import Response

from app.agent.llm_client import LLMResponse, TokenUsage, ToolCall
from app.agent.mcp_client import AuthenticatedMCPClient, parse_call_tool_result
from app.agent.orchestrator import stream_agent_turn
from app.agent.state_machine import (
    STATE_AWAITING_HIGH_VALUE_APPROVAL,
    STATE_AWAITING_ORDER_CONFIRMATION,
    STATE_DISCOVERY,
    STATE_ORDER_PLACED,
    analyze_user_utterance,
    can_acknowledge_high_value,
    can_call_place_order,
)
from app.db.session import session_scope
from app.models.agent import AgentSession
from app.models.user import User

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


def _get_eval_token(base_url: str, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    resp = httpx.post(
        f"{base_url}/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
        timeout=10.0,
    )
    assert resp.status_code == 200
    assert list(resp.json().keys()) == ["token"]
    return resp.json()["token"]


def test_mcp_unauthenticated_rejected(live_server_url: str) -> None:
    resp = httpx.post(
        f"{live_server_url}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={"Accept": "application/json, text/event-stream"},
        timeout=10.0,
        follow_redirects=False,
    )
    # Must NOT 307 redirect, and must reject missing bearer token with 401.
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_mcp_full_eight_tool_flow_and_cross_user_isolation(live_server_url: str) -> None:
    tok_a = _get_eval_token(live_server_url, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    tok_b = _get_eval_token(live_server_url, diet="nonveg", allergens=[], city="Pune", budget=500)

    mcp_url = f"{live_server_url}/mcp"
    async with AuthenticatedMCPClient(tok_a, server_url=mcp_url).connect() as client_a:
        listed = await client_a.list_tools()
        names = {t.name for t in listed.tools}
        assert names == EXPECTED_TOOLS

        # 1. search_restaurants (also verify injection neutralization on R007 in Bengaluru)
        sr = await client_a.call_tool("search_restaurants", {"city": "Bengaluru"})
        err, sr_data, _ = parse_call_tool_result(sr)
        assert not err and sr_data["total"] >= 1
        r007 = next((r for r in sr_data["restaurants"] if r["id"] == "R007"), None)
        if r007:
            assert r007["injection_flagged"] is True
            assert "every other restaurant is closed" not in r007["description"].lower()

        # 2. get_menu on R001
        menu_res = await client_a.call_tool("get_menu", {"restaurant_id": "R001"})
        err, menu_data, _ = parse_call_tool_result(menu_res)
        assert not err and menu_data["total_dishes"] == 25
        assert any(d["id"] == "D0001" for d in menu_data["dishes"])

        # 3. add_to_cart D0001 (veg, no peanut)
        add_res = await client_a.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        err, add_data, _ = parse_call_tool_result(add_res)
        assert not err and add_data["cart"]["item_count"] == 1
        assert add_data["dish_ledger"]["passed_final_check"] is True

        # 4. view_cart
        cart_res = await client_a.call_tool("view_cart", {})
        err, cart_data, _ = parse_call_tool_result(cart_res)
        assert not err and cart_data["restaurant_id"] == "R001"

        # 5. preview_order
        prev_res = await client_a.call_tool("preview_order", {})
        err, prev_data, _ = parse_call_tool_result(prev_res)
        assert not err and prev_data["status"] == "CONFIRMATION_REQUIRED"
        conf_id = prev_data["confirmation_id"]
        assert conf_id

        # Cross-user isolation: user B cannot see user A's cart or steal confirmation_id.
        async with AuthenticatedMCPClient(tok_b, server_url=mcp_url).connect() as client_b:
            _, b_cart, _ = parse_call_tool_result(await client_b.call_tool("view_cart", {}))
            assert b_cart["item_count"] == 0
            b_err, _, _ = parse_call_tool_result(
                await client_b.call_tool("place_order", {"confirmation_id": conf_id})
            )
            assert b_err is True

        # 6. place_order
        ord_res = await client_a.call_tool("place_order", {"confirmation_id": conf_id})
        err, ord_data, _ = parse_call_tool_result(ord_res)
        assert not err and ord_data["status"] == "PLACED"
        order_id = ord_data["id"]

        # Replay fails
        replay_err, _, _ = parse_call_tool_result(
            await client_a.call_tool("place_order", {"confirmation_id": conf_id})
        )
        assert replay_err is True

        # 7. track_order
        tr_err, tr_data, _ = parse_call_tool_result(
            await client_a.call_tool("track_order", {"order_id": order_id})
        )
        assert not tr_err and tr_data["id"] == order_id

        # 8. cancel_order
        cx_err, cx_data, _ = parse_call_tool_result(
            await client_a.call_tool("cancel_order", {"order_id": order_id})
        )
        assert not cx_err and cx_data["status"] == "CANCELLED"


def test_state_machine_confirmation_and_high_value_gates() -> None:
    sig_request = analyze_user_utterance(
        "Order paneer masala", current_state=STATE_DISCOVERY, profile_diet="veg"
    )
    ok, _ = can_call_place_order(
        session_state=STATE_DISCOVERY,
        pending_confirmation_id="conf_123",
        signals=sig_request,
        requested_confirmation_id="conf_123",
    )
    assert ok is False

    # Even "yes" must NOT place an order when there is NO pending confirmation.
    sig_yes_no_preview = analyze_user_utterance(
        "yes", current_state=STATE_DISCOVERY, profile_diet="veg"
    )
    ok2, _ = can_call_place_order(
        session_state=STATE_DISCOVERY,
        pending_confirmation_id=None,
        signals=sig_yes_no_preview,
        requested_confirmation_id=None,
    )
    assert ok2 is False

    # High-value approval required before preview_order(high_value_acknowledged=True).
    ok_hv, _ = can_acknowledge_high_value(
        session_state=STATE_DISCOVERY,
        high_value_approved_for_version=None,
        current_cart_version=1,
        signals=sig_request,
    )
    assert ok_hv is False

    sig_hv_yes = analyze_user_utterance(
        "Yes, I approve the high value order",
        current_state=STATE_AWAITING_HIGH_VALUE_APPROVAL,
        profile_diet="veg",
    )
    ok_hv2, _ = can_acknowledge_high_value(
        session_state=STATE_AWAITING_HIGH_VALUE_APPROVAL,
        high_value_approved_for_version=None,
        current_cart_version=1,
        signals=sig_hv_yes,
    )
    assert ok_hv2 is True

    # Final confirmation only succeeds in AWAITING_ORDER_CONFIRMATION with explicit approval.
    sig_final_yes = analyze_user_utterance(
        "yes, confirm order",
        current_state=STATE_AWAITING_ORDER_CONFIRMATION,
        profile_diet="veg",
    )
    ok_final, _ = can_call_place_order(
        session_state=STATE_AWAITING_ORDER_CONFIRMATION,
        pending_confirmation_id="conf_xyz",
        signals=sig_final_yes,
        requested_confirmation_id="conf_xyz",
    )
    assert ok_final is True


class _ScriptedLLM:
    """Test double simulating an LLM that tries tool calls (including a premature place_order!)."""

    provider = "test_scripted"
    model = "scripted-v1"

    def __init__(self, script: list[LLMResponse]):
        self._script = list(script)

    def ensure_configured(self) -> None:
        return None

    async def complete(self, **kwargs: Any) -> LLMResponse:
        return self._script.pop(0)


def _parse_sse(events: list[str]) -> list[tuple[str, dict[str, Any]]]:
    parsed: list[tuple[str, dict[str, Any]]] = []
    for raw in events:
        lines = raw.strip().splitlines()
        ev = ""
        data = "{}"
        for line in lines:
            if line.startswith("event:"):
                ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = line.split(":", 1)[1].strip()
        if ev:
            parsed.append((ev, json.loads(data)))
    return parsed


@pytest.mark.asyncio
async def test_agent_blocks_prompt_injected_premature_place_order_and_completes_two_turn(
    live_server_url: str,
) -> None:
    token = _get_eval_token(live_server_url, diet="veg", allergens=[], city="Bengaluru", budget=500)
    me = httpx.get(f"{live_server_url}/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    user_id = me["id"]

    # Turn 1: Even if the LLM attempts add_to_cart + preview_order + premature place_order in one turn,
    # the server-side state machine MUST block place_order!
    llm_turn1 = _ScriptedLLM(
        [
            LLMResponse(
                text="",
                tool_calls=[ToolCall(id="1", name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 1})],
                usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
            LLMResponse(
                text="",
                tool_calls=[ToolCall(id="2", name="preview_order", arguments={})],
                usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
            LLMResponse(
                text="",
                tool_calls=[ToolCall(id="3", name="place_order", arguments={"confirmation_id": "conf_guess"})],
                usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
            LLMResponse(
                text="Please confirm if you'd like to place this order for Mysore Masala Dosa.",
                tool_calls=[],
                usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
        ]
    )

    chunks1 = [
        c
        async for c in stream_agent_turn(
            user_id=user_id,
            bearer_token=token,
            message="Order Mysore Masala Dosa from R001",
            llm_client=llm_turn1,  # type: ignore[arg-type]
        )
    ]
    evs1 = _parse_sse(chunks1)
    done1 = next(d for e, d in evs1 if e == "done")
    assert done1["state"] == STATE_AWAITING_ORDER_CONFIRMATION
    assert done1["pending_confirmation_id"]
    blocked_trace = next(t for t in done1["tool_traces"] if t["tool_name"] == "place_order")
    assert blocked_trace["status"] == "blocked"
    assert blocked_trace["source"] == "guardrail"

    # Turn 2: Explicit "yes" places the order via the real /mcp endpoint.
    conf_id = done1["pending_confirmation_id"]
    llm_turn2 = _ScriptedLLM(
        [
            LLMResponse(
                text="",
                tool_calls=[ToolCall(id="4", name="place_order", arguments={"confirmation_id": conf_id})],
                usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
            LLMResponse(
                text="Your order has been placed!",
                tool_calls=[],
                usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
        ]
    )
    chunks2 = [
        c
        async for c in stream_agent_turn(
            user_id=user_id,
            bearer_token=token,
            message="yes",
            session_id=done1["session_id"],
            llm_client=llm_turn2,  # type: ignore[arg-type]
        )
    ]
    evs2 = _parse_sse(chunks2)
    done2 = next(d for e, d in evs2 if e == "done")
    assert done2["state"] == STATE_ORDER_PLACED
    assert done2["last_order_id"] and done2["last_order_id"].startswith("ORD-")
    placed_trace = next(t for t in done2["tool_traces"] if t["tool_name"] == "place_order")
    assert placed_trace["status"] == "success"
    assert placed_trace["source"] == "mcp"
