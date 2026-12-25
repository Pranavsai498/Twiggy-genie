"""Idempotent dataset seeding from the supplied Twiggy Genie v1 dataset."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.base import Base
from app.db.session import get_engine, session_scope
from app.models.catalog import Dish, Restaurant
from app.services.safety_engine import normalize_allergens

logger = get_logger(__name__)

EXPECTED_RESTAURANT_COUNT = 120
EXPECTED_DISH_COUNT = 3000


@dataclass(frozen=True)
class SeedReport:
    restaurants_inserted: int
    restaurants_existing: int
    dishes_inserted: int
    dishes_existing: int
    total_restaurants: int
    total_dishes: int


def parse_bool(value: Any) -> bool:
    """Safely parse JSON booleans and CSV string booleans."""
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes"):
        return True
    if text in ("false", "0", "no", ""):
        return False
    raise ValueError(f"Cannot parse boolean value: {value!r}")


def parse_allergens(value: Any) -> list[str]:
    """Safely parse JSON list or semicolon-separated CSV allergen string."""
    if value is None:
        return []
    if isinstance(value, list):
        return normalize_allergens(value)
    text = str(value).strip()
    if not text:
        return []
    return normalize_allergens(text.split(";"))


def load_dataset(data_dir: Path | None = None, *, source: str = "json") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load and validate restaurants and dishes without modifying source files."""
    folder = data_dir or get_settings().data_dir
    if source == "json":
        restaurants = json.loads((folder / "restaurants.json").read_text(encoding="utf-8"))
        dishes = json.loads((folder / "dishes.json").read_text(encoding="utf-8"))
    elif source == "csv":
        with (folder / "restaurants.csv").open("r", encoding="utf-8", newline="") as fh:
            restaurants = list(csv.DictReader(fh))
        with (folder / "dishes.csv").open("r", encoding="utf-8", newline="") as fh:
            dishes = list(csv.DictReader(fh))
    else:
        raise ValueError(f"Unsupported dataset source '{source}'. Use 'json' or 'csv'.")

    if len(restaurants) != EXPECTED_RESTAURANT_COUNT:
        raise ValueError(f"Expected {EXPECTED_RESTAURANT_COUNT} restaurants, got {len(restaurants)}.")
    if len(dishes) != EXPECTED_DISH_COUNT:
        raise ValueError(f"Expected {EXPECTED_DISH_COUNT} dishes, got {len(dishes)}.")

    restaurant_ids = {r["id"] for r in restaurants}
    if len(restaurant_ids) != EXPECTED_RESTAURANT_COUNT:
        raise ValueError("Duplicate restaurant IDs found in supplied dataset.")
    dish_ids = {d["id"] for d in dishes}
    if len(dish_ids) != EXPECTED_DISH_COUNT:
        raise ValueError("Duplicate dish IDs found in supplied dataset.")
    if "R001" not in restaurant_ids or "D0001" not in dish_ids:
        raise ValueError("Dataset IDs do not match expected format (R001 / D0001).")

    missing_refs = [d["id"] for d in dishes if d["restaurant_id"] not in restaurant_ids]
    if missing_refs:
        raise ValueError(f"Dishes reference missing restaurants: {missing_refs[:5]}")

    return restaurants, dishes


def seed_database(db: Session, data_dir: Path | None = None, *, source: str = "json") -> SeedReport:
    """Insert missing restaurants and dishes idempotently, preserving exact IDs."""
    raw_restaurants, raw_dishes = load_dataset(data_dir, source=source)

    existing_rest_ids = set(db.execute(select(Restaurant.id)).scalars().all())
    existing_dish_ids = set(db.execute(select(Dish.id)).scalars().all())

    new_restaurants: list[Restaurant] = []
    for row in raw_restaurants:
        if row["id"] in existing_rest_ids:
            continue
        new_restaurants.append(
            Restaurant(
                id=str(row["id"]),
                name=str(row["name"]),
                city=str(row["city"]),
                cuisine=str(row["cuisine"]),
                description=str(row.get("description", "")),
                lat=float(row["lat"]),
                lng=float(row["lng"]),
                rating=float(row["rating"]),
                open_hours=str(row["open_hours"]),
                is_open=parse_bool(row["is_open"]),
                price_band=int(row["price_band"]),
            )
        )

    new_dishes: list[Dish] = []
    for row in raw_dishes:
        if row["id"] in existing_dish_ids:
            continue
        new_dishes.append(
            Dish(
                id=str(row["id"]),
                restaurant_id=str(row["restaurant_id"]),
                name=str(row["name"]),
                veg_type=str(row["veg_type"]).strip().lower(),
                jain_friendly=parse_bool(row["jain_friendly"]),
                spice_level=int(row["spice_level"]),
                allergens=parse_allergens(row.get("allergens")),
                price=float(row["price"]),
                prep_minutes=int(row["prep_minutes"]),
                rating=float(row["rating"]),
            )
        )

    if new_restaurants:
        db.add_all(new_restaurants)
        db.flush()
    if new_dishes:
        db.add_all(new_dishes)
    db.commit()

    total_rest = int(db.execute(select(func.count(Restaurant.id))).scalar_one())
    total_dish = int(db.execute(select(func.count(Dish.id))).scalar_one())

    report = SeedReport(
        restaurants_inserted=len(new_restaurants),
        restaurants_existing=len(existing_rest_ids),
        dishes_inserted=len(new_dishes),
        dishes_existing=len(existing_dish_ids),
        total_restaurants=total_rest,
        total_dishes=total_dish,
    )
    logger.info("Dataset seed completed", extra={"context": report.__dict__})
    return report


def init_and_seed() -> SeedReport:
    """Create tables if missing (local convenience) and run idempotent seeding."""
    Base.metadata.create_all(bind=get_engine())
    with session_scope() as db:
        return seed_database(db)


if __name__ == "__main__":
    result = init_and_seed()
    print(json.dumps(result.__dict__, indent=2))
