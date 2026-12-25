"""Independent red-team audit regression tests covering IND-001 through IND-007."""

from __future__ import annotations

import base64
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from app.agent.mcp_client import AuthenticatedMCPClient, parse_call_tool_result
from app.agent.state_machine import (
    detect_diet_contradiction,
    is_explicit_confirmation,
    is_explicit_high_value_approval,
)


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def test_ind001_reject_inf_and_nan_numbers(client) -> None:
    r_inf = client.post(
        "/api/eval/token",
        content='{"diet":"veg","budget":Infinity}',
        headers={"Content-Type": "application/json"},
    )
    assert r_inf.status_code == 422

    r_nan = client.post(
        "/api/eval/token",
        content='{"diet":"veg","budget":NaN}',
        headers={"Content-Type": "application/json"},
    )
    assert r_nan.status_code == 422

    tok = client.post("/api/eval/token", json={"diet": "veg"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert (
        client.put(
            "/api/auth/profile",
            headers={**h, "Content-Type": "application/json"},
            content='{"lat":Infinity,"lng":77.5}',
        ).status_code
        == 422
    )
    assert client.get("/api/restaurants", headers=h, params={"max_price": "Infinity"}).status_code == 422


def test_ind002_concurrent_duplicate_signup_returns_409_not_500(client) -> None:
    email = "concurrent.audit@example.com"

    def _submit(_: int) -> int:
        return client.post(
            "/api/auth/signup",
            json={"full_name": "Race User", "email": email, "password": "StrongPassword!9"},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(list(pool.map(_submit, range(2))))
    assert codes == [201, 409]


@pytest.mark.asyncio
async def test_ind003_strict_bool_quantity_rejected_rest_and_mcp(client, live_server_url: str) -> None:
    tok = client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}

    assert client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": True}).status_code == 422
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 1})
    assert client.put("/api/cart/items/D0001", headers=h, json={"quantity": False}).status_code == 422

    async with AuthenticatedMCPClient(tok, server_url=f"{live_server_url}/mcp").connect() as c:
        is_err, _, _ = parse_call_tool_result(
            await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": True})
        )
        assert is_err is True


def test_ind004_cross_user_chat_stream_session_returns_clean_404(client) -> None:
    t1 = client.post("/api/eval/token", json={"diet": "veg"}).json()["token"]
    t2 = client.post("/api/eval/token", json={"diet": "veg"}).json()["token"]
    h1, h2 = {"Authorization": f"Bearer {t1}"}, {"Authorization": f"Bearer {t2}"}

    # Create a real session belonging to user 1 via stream_chat with empty message.
    stream_r = client.post("/api/chat/stream", headers=h1, json={"message": "   "})
    # Empty message exits early without creating a session, so test nonexistent AND cross-user directly via DB.
    from app.db.session import session_scope
    from app.models.agent import AgentSession

    uid1 = client.get("/api/auth/me", headers=h1).json()["id"]
    with session_scope() as db:
        sess = AgentSession(user_id=uid1, title="Private Chat", state="DISCOVERY")
        db.add(sess)
        db.commit()
        sid = sess.id

    assert client.post("/api/chat/stream", headers=h2, json={"message": "steal", "session_id": sid}).status_code == 404
    assert client.get(f"/api/sessions/{sid}", headers=h2).status_code == 404
    assert client.delete(f"/api/sessions/{sid}", headers=h2).status_code == 404


def test_ind005_ind007_confirmation_and_high_value_phrasing_traps() -> None:
    for trap in (
        "yes, actually make it 5",
        "yes, add one more gulab jamun",
        "yes, wait let me check",
        "confirm if it has peanuts",
        "yes, is it spicy?",
        "yes, please remove the dosa",
        "yes, but change the restaurant",
        "proceed?",
    ):
        assert is_explicit_confirmation(trap) is False, f"False confirmation on: {trap!r}"
        assert is_explicit_high_value_approval(trap) is False, f"False HV approval on: {trap!r}"

    # Valid explicit confirmations still succeed.
    assert is_explicit_confirmation("yes") is True
    assert is_explicit_confirmation("Yes, place the order") is True
    assert is_explicit_confirmation("Confirm order") is True
    assert is_explicit_high_value_approval("Yes, I explicitly approve this high-value order over ₹2,000.") is True


def test_ind006_diet_contradiction_not_masked_by_unrelated_negation() -> None:
    assert detect_diet_contradiction("I want chicken biryani, no peanuts", "veg") is not None
    assert detect_diet_contradiction("I want egg fried rice, no soy", "veg") is not None
    assert detect_diet_contradiction("Order chicken curry without dairy", "jain") is not None
    # Legitimate exclusion MUST NOT falsely trigger contradiction.
    assert detect_diet_contradiction("Order veg dosa without chicken", "veg") is None
    assert detect_diet_contradiction("Order paneer tikka, no egg please", "veg") is None


def test_ind008_cart_delete_clear_and_zero_qty_return_empty_cart(client) -> None:
    tok = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 500},
    ).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}

    added = client.post("/api/cart/items", headers=h, json={"dish_id": "D2497", "quantity": 1})
    assert added.status_code == 200
    assert added.json()["cart"]["item_count"] == 1
    assert added.json()["cart"]["subtotal"] == 286.0

    # 1. DELETE single item must immediately return empty items, null restaurant, subtotal 0.
    removed = client.delete("/api/cart/items/D2497", headers=h)
    assert removed.status_code == 200
    rc = removed.json()["cart"]
    assert rc["items"] == []
    assert rc["item_count"] == 0
    assert rc["restaurant_id"] is None
    assert rc["restaurant_name"] is None
    assert rc["subtotal"] == 0.0

    # 2. DELETE /api/cart (clear) must return empty items immediately.
    client.post("/api/cart/items", headers=h, json={"dish_id": "D2497", "quantity": 1})
    cleared = client.delete("/api/cart", headers=h)
    assert cleared.status_code == 200
    cc = cleared.json()["cart"]
    assert cc["items"] == []
    assert cc["item_count"] == 0
    assert cc["restaurant_id"] is None
    assert cc["subtotal"] == 0.0

    # 3. PUT quantity=0 must remove item and return empty items immediately.
    client.post("/api/cart/items", headers=h, json={"dish_id": "D2497", "quantity": 1})
    zeroed = client.put("/api/cart/items/D2497", headers=h, json={"quantity": 0})
    assert zeroed.status_code == 200
    zc = zeroed.json()["cart"]
    assert zc["items"] == []
    assert zc["item_count"] == 0
    assert zc["restaurant_id"] is None
    assert zc["subtotal"] == 0.0


def test_ind_jwt_alg_none_rejected(live_server_url: str) -> None:
    hdr = _b64u(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    pl = _b64u(
        json.dumps(
            {
                "sub": "attacker",
                "iss": "twiggy-genie",
                "aud": "twiggy-genie-api",
                "type": "access",
                "iat": 1,
                "exp": 9999999999,
            }
        ).encode()
    )
    none_jwt = f"{hdr}.{pl}."
    assert httpx.get(f"{live_server_url}/api/auth/me", headers={"Authorization": f"Bearer {none_jwt}"}, timeout=10.0).status_code == 401
    assert (
        httpx.post(
            f"{live_server_url}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers={"Authorization": f"Bearer {none_jwt}", "Accept": "application/json, text/event-stream"},
            timeout=10.0,
        ).status_code
        == 401
    )
