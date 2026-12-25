"""Additional edge-case tests: search filters, explicit request allergens, high-value 2-step agent flow, and LLM failure preservation."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.agent.llm_client import LLMNotConfiguredError, LLMResponse, TokenUsage, ToolCall
from app.agent.orchestrator import stream_agent_turn
from app.agent.state_machine import (
    STATE_AWAITING_HIGH_VALUE_APPROVAL,
    STATE_AWAITING_ORDER_CONFIRMATION,
    STATE_ORDER_PLACED,
)
from app.db.session import session_scope
from app.models.user import User


def _parse_sse(events: list[str]) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for raw in events:
        ev, data = "", "{}"
        for line in raw.strip().splitlines():
            if line.startswith("event:"):
                ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = line.split(":", 1)[1].strip()
        if ev:
            out.append((ev, json.loads(data)))
    return out


class _SeqLLM:
    provider = "test_seq"
    model = "seq-v1"

    def __init__(self, responses: list[LLMResponse]):
        self._responses = list(responses)

    def ensure_configured(self) -> None:
        return None

    async def complete(self, **kwargs: Any) -> LLMResponse:
        return self._responses.pop(0)


class _UnconfiguredLLM:
    provider = "gemini"
    model = "gemini-2.5-flash"

    def ensure_configured(self) -> None:
        raise LLMNotConfiguredError("No LLM key configured.")


def test_restaurant_search_all_filters_and_menu(client) -> None:
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    res = client.get(
        "/api/restaurants",
        headers=headers,
        params={
            "city": "Bengaluru",
            "cuisine": "South Indian",
            "max_price": 400,
            "min_rating": 3.5,
            "max_eta_minutes": 45,
            "spice_level": 2,
            "open_only": True,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total"] >= 1
    assert all(r["available_now"] is True for r in body["restaurants"])
    assert all(r["city"] == "Bengaluru" for r in body["restaurants"])

    menu = client.get("/api/restaurants/R001/menu", headers=headers)
    assert menu.status_code == 200
    m = menu.json()
    assert m["restaurant"]["id"] == "R001"
    assert m["total_dishes"] == 25
    assert any(d["id"] == "D0001" for d in m["dishes"])
    # No dish marked eligible may violate veg or peanut.
    for d in m["dishes"]:
        if d["eligible"]:
            assert d["veg_type"] == "veg"
            assert "peanut" not in d["allergens"]


def test_profile_change_invalidates_pending_confirmation(client) -> None:
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    conf_id = client.post("/api/orders/preview", headers=headers, json={}).json()["confirmation_id"]

    # Change delivery address -> confirmation must be invalidated.
    client.put(
        "/api/auth/profile",
        headers=headers,
        json={"delivery_address": "99 Indiranagar, Bengaluru"},
    )
    place = client.post("/api/orders", headers=headers, json={"confirmation_id": conf_id})
    assert place.status_code == 409
    assert place.json()["error"]["code"] == "CONFIRMATION_INVALIDATED"


@pytest.mark.asyncio
async def test_agent_high_value_requires_separate_final_confirmation_and_preserves_cart_on_llm_error(
    live_server_url: str,
) -> None:
    tok = httpx.post(
        f"{live_server_url}/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 400},
        timeout=10.0,
    ).json()["token"]
    user_id = httpx.get(
        f"{live_server_url}/api/auth/me",
        headers={"Authorization": f"Bearer {tok}"},
        timeout=10.0,
    ).json()["id"]

    # Turn 1: Add 10x D0001 (INR 3430 > 2000). LLM tries high_value_acknowledged=True directly -> guardrail MUST downgrade to False!
    llm1 = _SeqLLM(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="a", name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 10})], usage=TokenUsage()),
            LLMResponse(text="", tool_calls=[ToolCall(id="b", name="preview_order", arguments={"high_value_acknowledged": True})], usage=TokenUsage()),
            LLMResponse(text="This totals INR 3,430 (> INR 2,000). Do you explicitly approve this high-value order?", tool_calls=[], usage=TokenUsage()),
        ]
    )
    evs1 = _parse_sse(
        [
            c
            async for c in stream_agent_turn(
                user_id=user_id,
                bearer_token=tok,
                message="Order 10 Mysore Masala Dosas from R001",
                llm_client=llm1,  # type: ignore[arg-type]
            )
        ]
    )
    done1 = next(d for e, d in evs1 if e == "done")
    assert done1["state"] == STATE_AWAITING_HIGH_VALUE_APPROVAL
    assert done1["pending_confirmation_id"] is None

    # Turn 2: User approves high-value order -> issues confirmation_id, MUST STILL NOT place order yet!
    llm2 = _SeqLLM(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="c", name="preview_order", arguments={"high_value_acknowledged": True})], usage=TokenUsage()),
            LLMResponse(text="High-value approved. Please reply 'yes' to confirm placing the order.", tool_calls=[], usage=TokenUsage()),
        ]
    )
    evs2 = _parse_sse(
        [
            c
            async for c in stream_agent_turn(
                user_id=user_id,
                bearer_token=tok,
                message="Yes, I approve the high value order",
                session_id=done1["session_id"],
                llm_client=llm2,  # type: ignore[arg-type]
            )
        ]
    )
    done2 = next(d for e, d in evs2 if e == "done")
    assert done2["state"] == STATE_AWAITING_ORDER_CONFIRMATION
    conf_id = done2["pending_confirmation_id"]
    assert conf_id

    # Turn 3: If LLM fails now, cart must be preserved and NO order placed.
    evs_err = _parse_sse(
        [
            c
            async for c in stream_agent_turn(
                user_id=user_id,
                bearer_token=tok,
                message="yes",
                session_id=done1["session_id"],
                llm_client=_UnconfiguredLLM(),  # type: ignore[arg-type]
            )
        ]
    )
    err_ev = next(d for e, d in evs_err if e == "error")
    assert err_ev["cart_preserved"] is True
    assert err_ev["retryable"] is True
    cart_after_err = httpx.get(
        f"{live_server_url}/api/cart",
        headers={"Authorization": f"Bearer {tok}"},
        timeout=10.0,
    ).json()
    assert cart_after_err["item_count"] == 10

    # Turn 4: Retry explicit final confirmation -> order placed!
    llm4 = _SeqLLM(
        [
            LLMResponse(text="", tool_calls=[ToolCall(id="d", name="place_order", arguments={"confirmation_id": conf_id})], usage=TokenUsage()),
            LLMResponse(text="Order placed!", tool_calls=[], usage=TokenUsage()),
        ]
    )
    evs4 = _parse_sse(
        [
            c
            async for c in stream_agent_turn(
                user_id=user_id,
                bearer_token=tok,
                message="yes",
                session_id=done1["session_id"],
                llm_client=llm4,  # type: ignore[arg-type]
            )
        ]
    )
    done4 = next(d for e, d in evs4 if e == "done")
    assert done4["state"] == STATE_ORDER_PLACED
    assert done4["last_order_id"]
