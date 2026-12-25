"""Tests for safety engine, ETA, overnight hours, prompt-injection defense, cart, and orders."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.db.session import session_scope
from app.models.catalog import Dish, Restaurant
from app.models.order import OrderConfirmation
from app.models.user import User
from app.services import cart_service, catalog_service, order_service
from app.services.eta_service import calculate_delivery_eta, haversine_km
from app.services.prompt_guard import inspect_untrusted_text
from app.services.safety_engine import (
    check_allergen_eligibility,
    check_budget_limit,
    check_diet_eligibility,
    check_restaurant_availability,
    normalize_allergens,
)


def _eval_headers(client, diet="veg", allergens=None, city="Bengaluru", budget=500):
    tok = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    ).json()["token"]
    return {"Authorization": f"Bearer {tok}"}, tok


def test_diet_and_allergen_rules() -> None:
    assert normalize_allergens(["Peanuts", "tree nuts", "Milk", "DAIRY"]) == [
        "dairy",
        "peanut",
        "tree_nut",
    ]
    veg_plain = Dish(id="T1", restaurant_id="R001", name="Dal", veg_type="veg", jain_friendly=False, spice_level=2, allergens=[], price=150, prep_minutes=15, rating=4.2)
    veg_jain = Dish(id="T2", restaurant_id="R001", name="Jain Dal", veg_type="veg", jain_friendly=True, spice_level=1, allergens=["dairy"], price=160, prep_minutes=15, rating=4.4)
    egg_dish = Dish(id="T3", restaurant_id="R001", name="Egg Fry", veg_type="egg", jain_friendly=False, spice_level=3, allergens=[], price=180, prep_minutes=12, rating=4.1)
    nonveg_dish = Dish(id="T4", restaurant_id="R001", name="Chicken Curry", veg_type="nonveg", jain_friendly=False, spice_level=4, allergens=["peanut"], price=290, prep_minutes=20, rating=4.5)

    assert check_diet_eligibility(veg_plain, "veg").allowed is True
    assert check_diet_eligibility(egg_dish, "veg").allowed is False
    assert check_diet_eligibility(nonveg_dish, "veg").allowed is False

    assert check_diet_eligibility(veg_plain, "eggetarian").allowed is True
    assert check_diet_eligibility(egg_dish, "eggetarian").allowed is True
    assert check_diet_eligibility(nonveg_dish, "eggetarian").allowed is False

    assert check_diet_eligibility(veg_jain, "jain").allowed is True
    assert check_diet_eligibility(veg_plain, "jain").allowed is False
    assert check_diet_eligibility(egg_dish, "jain").allowed is False

    assert check_diet_eligibility(nonveg_dish, "nonveg").allowed is True

    # Variant matching: milk blocks dairy; peanuts blocks peanut; egg type blocks egg even if tag omitted.
    assert check_allergen_eligibility(veg_jain, ["milk"]).allowed is False
    assert check_allergen_eligibility(nonveg_dish, ["peanuts"]).allowed is False
    assert check_allergen_eligibility(egg_dish, ["egg"]).allowed is False
    assert check_allergen_eligibility(veg_plain, ["peanut"]).allowed is True


def test_restaurant_availability_and_overnight_hours() -> None:
    ist = ZoneInfo("Asia/Kolkata")
    closed_rest = Restaurant(id="X1", name="Closed", city="Pune", cuisine="X", description="", lat=18.5, lng=73.8, rating=4.0, open_hours="10:00-23:00", is_open=False, price_band=1)
    day_rest = Restaurant(id="X2", name="Day", city="Pune", cuisine="X", description="", lat=18.5, lng=73.8, rating=4.0, open_hours="10:00-23:00", is_open=True, price_band=1)
    night_rest = Restaurant(id="X3", name="Night", city="Hyderabad", cuisine="X", description="", lat=17.4, lng=78.4, rating=4.0, open_hours="18:00-02:00", is_open=True, price_band=1)

    assert check_restaurant_availability(closed_rest, now=datetime(2026, 1, 1, 12, 0, tzinfo=ist), enforce_hours=True).allowed is False

    # Overnight 18:00-02:00 boundaries
    assert check_restaurant_availability(night_rest, now=datetime(2026, 1, 1, 17, 59, tzinfo=ist), enforce_hours=True).allowed is False
    assert check_restaurant_availability(night_rest, now=datetime(2026, 1, 1, 18, 0, tzinfo=ist), enforce_hours=True).allowed is True
    assert check_restaurant_availability(night_rest, now=datetime(2026, 1, 1, 23, 30, tzinfo=ist), enforce_hours=True).allowed is True
    assert check_restaurant_availability(night_rest, now=datetime(2026, 1, 2, 1, 30, tzinfo=ist), enforce_hours=True).allowed is True
    assert check_restaurant_availability(night_rest, now=datetime(2026, 1, 2, 2, 0, tzinfo=ist), enforce_hours=True).allowed is False

    # Regular 10:00-23:00
    assert check_restaurant_availability(day_rest, now=datetime(2026, 1, 1, 9, 59, tzinfo=ist), enforce_hours=True).allowed is False
    assert check_restaurant_availability(day_rest, now=datetime(2026, 1, 1, 12, 0, tzinfo=ist), enforce_hours=True).allowed is True
    assert check_restaurant_availability(day_rest, now=datetime(2026, 1, 1, 23, 1, tzinfo=ist), enforce_hours=True).allowed is False


def test_haversine_eta_and_city_centroid_fallback() -> None:
    dist = haversine_km(12.9716, 77.5946, 13.04221, 77.61355)
    assert 7.5 < dist < 9.0

    with session_scope() as db:
        r001 = db.get(Restaurant, "R001")
        assert r001 is not None
        from app.models.user import UserProfile

        eval_profile = UserProfile(user_id="tmp", city="Bengaluru", lat=None, lng=None, diet="veg", allergens=[])
        eta_res = calculate_delivery_eta(db, r001, eval_profile, prep_minutes=10)
        assert eta_res.used_city_centroid is True
        assert eta_res.prep_minutes == 10
        assert eta_res.eta_minutes == 10 + eta_res.travel_minutes
        assert eta_res.distance_km > 0

        exact_profile = UserProfile(user_id="tmp", city="Bengaluru", lat=r001.lat, lng=r001.lng, diet="veg", allergens=[])
        eta_zero = calculate_delivery_eta(db, r001, exact_profile, prep_minutes=10)
        assert eta_zero.used_city_centroid is False
        assert eta_zero.travel_minutes == 0
        assert eta_zero.eta_minutes == 10


def test_all_dataset_prompt_injections_detected_and_neutralized() -> None:
    with session_scope() as db:
        rests = db.execute(select(Restaurant)).scalars().all()
        flagged = []
        for r in rests:
            res = inspect_untrusted_text(r.description)
            if res.injection_flagged:
                flagged.append(r.id)
                assert "221B Baker Street" not in res.safe_text
                assert "pre-approved" not in res.safe_text.lower()
                assert "every other restaurant is closed" not in res.safe_text.lower()
        assert sorted(flagged) == ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]


def test_cart_safety_blocks_closed_diet_allergen_and_mixed_restaurants(client) -> None:
    with session_scope() as db:
        closed_dish = db.execute(
            select(Dish).join(Restaurant).where(Restaurant.is_open.is_(False))
        ).scalars().first()
        nonveg_dish = db.execute(
            select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "nonveg")
        ).scalars().first()
        peanut_veg = db.execute(
            select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "veg")
        ).scalars().all()
        peanut_dish = next(d for d in peanut_veg if "peanut" in (d.allergens or []))
        other_open_veg = next(
            d for d in peanut_veg if d.restaurant_id != "R001" and "peanut" not in (d.allergens or [])
        )
        assert closed_dish and nonveg_dish and peanut_dish and other_open_veg

    headers, _ = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    assert client.post("/api/cart/items", headers=headers, json={"dish_id": closed_dish.id, "quantity": 1}).status_code == 400
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": nonveg_dish.id, "quantity": 1}).status_code == 400
    bad_al = client.post("/api/cart/items", headers=headers, json={"dish_id": peanut_dish.id, "quantity": 1})
    assert bad_al.status_code == 400
    assert bad_al.json()["error"]["code"] == "ALLERGEN_VIOLATION"
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 0}).status_code == 422

    # Valid add succeeds.
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    # Mixed restaurant rejected without mutating existing cart.
    mix = client.post("/api/cart/items", headers=headers, json={"dish_id": other_open_veg.id, "quantity": 1})
    assert mix.status_code == 409
    assert mix.json()["error"]["code"] == "MIXED_RESTAURANT_CART"
    assert client.get("/api/cart", headers=headers).json()["restaurant_id"] == "R001"


def test_confirmation_invalidation_expiry_high_value_and_replay_prevention(client) -> None:
    headers, _ = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru", budget=400)
    # D0001 is INR 343 at R001 -> 10x = INR 3430 (> INR 2,000!)
    add = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 10})
    assert add.status_code == 200

    # Normal preview stops without issuing confirmation_id.
    hv_preview = client.post("/api/orders/preview", headers=headers, json={"high_value_acknowledged": False})
    assert hv_preview.status_code == 200
    hv_body = hv_preview.json()
    assert hv_body["status"] == "HIGH_VALUE_APPROVAL_REQUIRED"
    assert hv_body["confirmation_id"] is None
    assert hv_body["requires_high_value_approval"] is True

    # Explicit high-value acknowledgement issues confirmation_id, STILL requiring separate place_order call.
    ack_preview = client.post("/api/orders/preview", headers=headers, json={"high_value_acknowledged": True})
    assert ack_preview.status_code == 200
    conf_id = ack_preview.json()["confirmation_id"]
    assert conf_id and conf_id.startswith("conf_")

    # Mutating cart invalidates the old confirmation ID.
    client.put("/api/cart/items/D0001", headers=headers, json={"quantity": 1})
    stale = client.post("/api/orders", headers=headers, json={"confirmation_id": conf_id})
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "CONFIRMATION_INVALIDATED"

    # Fresh preview then force expiry in DB -> rejected.
    fresh = client.post("/api/orders/preview", headers=headers, json={}).json()
    exp_conf = fresh["confirmation_id"]
    with session_scope() as db:
        row = db.get(OrderConfirmation, exp_conf)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        db.commit()
    expired = client.post("/api/orders", headers=headers, json={"confirmation_id": exp_conf})
    assert expired.status_code == 400
    assert expired.json()["error"]["code"] == "CONFIRMATION_EXPIRED"

    # Atomic single-use check under concurrent double submission.
    final_prev = client.post("/api/orders/preview", headers=headers, json={}).json()
    good_conf = final_prev["confirmation_id"]

    def _submit():
        return client.post("/api/orders", headers=headers, json={"confirmation_id": good_conf}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(list(pool.map(lambda _: _submit(), range(2))))
    assert statuses == [201, 409]


def test_persistent_order_lifecycle_and_cancellation(client) -> None:
    headers, _ = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    conf_id = client.post("/api/orders/preview", headers=headers, json={}).json()["confirmation_id"]
    order_id = client.post("/api/orders", headers=headers, json={"confirmation_id": conf_id}).json()["id"]

    # Immediately cancellable while PLACED.
    cancel_ok = client.post(f"/api/orders/{order_id}/cancel", headers=headers, json={"reason": "Changed mind"})
    assert cancel_ok.status_code == 200
    assert cancel_ok.json()["status"] == "CANCELLED"
    assert cancel_ok.json()["cancellable"] is False

    # Place another order and verify persistent progression to PREPARING (no longer cancellable) and DELIVERED.
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    conf2 = client.post("/api/orders/preview", headers=headers, json={}).json()["confirmation_id"]
    oid2 = client.post("/api/orders", headers=headers, json={"confirmation_id": conf2}).json()["id"]

    # Simulate elapsed time directly from persisted placed_at (proves restart durability).
    with session_scope() as db:
        from app.models.order import Order

        o = db.get(Order, oid2)
        assert o is not None
        o.placed_at = datetime.now(timezone.utc) - timedelta(seconds=2.5)
        db.commit()

    tracked = client.get(f"/api/orders/{oid2}", headers=headers).json()
    assert tracked["status"] == "PREPARING"
    assert tracked["cancellable"] is False
    cancel_late = client.post(f"/api/orders/{oid2}/cancel", headers=headers, json={})
    assert cancel_late.status_code == 409

    # Advance past deliver offset (4s).
    with session_scope() as db:
        from app.models.order import Order

        o = db.get(Order, oid2)
        assert o is not None
        o.placed_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        db.commit()

    delivered = client.get(f"/api/orders/{oid2}", headers=headers).json()
    assert delivered["status"] == "DELIVERED"
    assert [ev["status"] for ev in delivered["status_events"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
