"""Tests for dataset seeding, CSV/JSON parsing, auth, profile, and /api/eval/token."""

from __future__ import annotations

from sqlalchemy import func, select

from app.db.seed import EXPECTED_DISH_COUNT, EXPECTED_RESTAURANT_COUNT, load_dataset, parse_allergens, parse_bool, seed_database
from app.db.session import session_scope
from app.models.catalog import Dish, Restaurant
from app.models.user import User


def test_seed_counts_ids_and_idempotency(client) -> None:
    with session_scope() as db:
        rest_count = int(db.execute(select(func.count(Restaurant.id))).scalar_one())
        dish_count = int(db.execute(select(func.count(Dish.id))).scalar_one())
        assert rest_count == EXPECTED_RESTAURANT_COUNT
        assert dish_count == EXPECTED_DISH_COUNT
        assert db.get(Restaurant, "R001") is not None
        assert db.get(Restaurant, "R120") is not None
        assert db.get(Dish, "D0001") is not None
        assert db.get(Dish, "D3000") is not None

        # Re-running seed must insert zero duplicates.
        report = seed_database(db)
        assert report.restaurants_inserted == 0
        assert report.dishes_inserted == 0
        assert report.total_restaurants == 120
        assert report.total_dishes == 3000


def test_csv_and_json_dataset_parsing() -> None:
    assert parse_bool("True") is True
    assert parse_bool("false") is False
    assert parse_bool(True) is True
    assert parse_allergens("peanuts;milk;Tree Nuts") == ["dairy", "peanut", "tree_nut"]
    assert parse_allergens("") == []

    r_json, d_json = load_dataset(source="json")
    r_csv, d_csv = load_dataset(source="csv")
    assert len(r_json) == len(r_csv) == 120
    assert len(d_json) == len(d_csv) == 3000
    assert r_json[0]["id"] == r_csv[0]["id"] == "R001"
    assert d_json[0]["id"] == d_csv[0]["id"] == "D0001"


def test_eval_token_exact_contract_and_fresh_users(client) -> None:
    payload = {
        "diet": "veg",
        "allergens": ["peanut"],
        "city": "Bengaluru",
        "budget": 500,
    }
    r1 = client.post("/api/eval/token", json=payload)
    r2 = client.post("/api/eval/token", json=payload)
    assert r1.status_code == 200
    assert r2.status_code == 200

    body1 = r1.json()
    body2 = r2.json()
    # Must contain strictly {"token": "..."} with NO extra fields.
    assert list(body1.keys()) == ["token"]
    assert isinstance(body1["token"], str) and len(body1["token"]) > 20
    assert body1["token"] != body2["token"]

    me1 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body1['token']}"})
    me2 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body2['token']}"})
    assert me1.status_code == 200 and me2.status_code == 200
    assert me1.json()["id"] != me2.json()["id"]
    assert me1.json()["profile"]["diet"] == "veg"
    assert me1.json()["profile"]["allergens"] == ["peanut"]
    assert me1.json()["profile"]["city"] == "Bengaluru"
    assert me1.json()["profile"]["default_budget"] == 500


def test_signup_login_password_hashing_and_profile_update(client) -> None:
    signup = client.post(
        "/api/auth/signup",
        json={
            "full_name": "Aarav Rao",
            "email": "aarav.test@example.com",
            "password": "StrongPassword!9",
            "delivery_address": "12 MG Road, Bengaluru",
            "city": "Bengaluru",
            "lat": 12.9716,
            "lng": 77.5946,
            "diet": "veg",
            "allergens": ["peanuts", "milk"],
            "default_budget": 450,
        },
    )
    assert signup.status_code == 201
    token = signup.json()["token"]
    user_id = signup.json()["user"]["id"]

    # Password must never be stored in plaintext.
    with session_scope() as db:
        u = db.get(User, user_id)
        assert u is not None
        assert "StrongPassword!9" not in u.password_hash
        assert u.password_hash.startswith("$argon2")

    # Duplicate signup blocked.
    dup = client.post(
        "/api/auth/signup",
        json={
            "full_name": "Aarav Dup",
            "email": "aarav.test@example.com",
            "password": "StrongPassword!9",
        },
    )
    assert dup.status_code == 409

    # Wrong password rejected.
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "aarav.test@example.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401

    # Valid login succeeds.
    login = client.post(
        "/api/auth/login",
        json={"email": "aarav.test@example.com", "password": "StrongPassword!9"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["profile"]["allergens"] == ["dairy", "peanut"]

    # Update profile.
    upd = client.put(
        "/api/auth/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={"diet": "jain", "allergens": ["tree nuts"], "default_budget": 600},
    )
    assert upd.status_code == 200
    assert upd.json()["profile"]["diet"] == "jain"
    assert upd.json()["profile"]["allergens"] == ["tree_nut"]
    assert upd.json()["profile"]["default_budget"] == 600


def test_user_data_isolation_rest(client) -> None:
    t1 = client.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"}).json()["token"]
    t2 = client.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"}).json()["token"]
    h1 = {"Authorization": f"Bearer {t1}"}
    h2 = {"Authorization": f"Bearer {t2}"}

    add = client.post("/api/cart/items", headers=h1, json={"dish_id": "D0001", "quantity": 1})
    assert add.status_code == 200
    assert client.get("/api/cart", headers=h2).json()["item_count"] == 0

    prev = client.post("/api/orders/preview", headers=h1, json={}).json()
    conf_id = prev["confirmation_id"]
    # User 2 must NOT be able to consume user 1's confirmation ID.
    steal = client.post("/api/orders", headers=h2, json={"confirmation_id": conf_id})
    assert steal.status_code in (400, 403, 409)

    order = client.post("/api/orders", headers=h1, json={"confirmation_id": conf_id})
    assert order.status_code == 201
    oid = order.json()["id"]
    assert client.get(f"/api/orders/{oid}", headers=h2).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", headers=h2, json={}).status_code == 404
