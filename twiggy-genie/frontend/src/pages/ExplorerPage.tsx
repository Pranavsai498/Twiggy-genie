import React, { useEffect, useState } from "react";
import { AlertTriangle, Clock, Search, ShieldAlert, ShieldCheck, Utensils } from "lucide-react";
import { api } from "../services/api";
import type { MenuResponse, RestaurantSummary } from "../types/api";
import { SafetyLedgerCard } from "../components/SafetyLedgerCard";

const CITIES = ["", "Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];

interface Props {
  defaultCity: string;
  onAddDish: (dishId: string, quantity?: number) => Promise<void>;
}

export const ExplorerPage: React.FC<Props> = ({ defaultCity, onAddDish }) => {
  const [city, setCity] = useState(defaultCity);
  const [cuisine, setCuisine] = useState("");
  const [query, setQuery] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [minRating, setMinRating] = useState("");
  const [maxEta, setMaxEta] = useState("");
  const [spiceLevel, setSpiceLevel] = useState("");
  const [openOnly, setOpenOnly] = useState(false);

  const [restaurants, setRestaurants] = useState<RestaurantSummary[]>([]);
  const [selectedMenu, setSelectedMenu] = useState<MenuResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [addingId, setAddingId] = useState<string | null>(null);

  const loadRestaurants = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.searchRestaurants({
        city: city || undefined,
        cuisine: cuisine || undefined,
        query: query || undefined,
        max_price: maxPrice ? Number(maxPrice) : undefined,
        min_rating: minRating ? Number(minRating) : undefined,
        max_eta_minutes: maxEta ? Number(maxEta) : undefined,
        spice_level: spiceLevel !== "" ? Number(spiceLevel) : undefined,
        open_only: openOnly || undefined,
      });
      setRestaurants(res.restaurants);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load restaurants.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadRestaurants();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openMenu = async (rid: string) => {
    setLoading(true);
    setError(null);
    try {
      const menu = await api.getMenu(rid);
      setSelectedMenu(menu);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load menu.");
    } finally {
      setLoading(false);
    }
  };

  const handleAdd = async (dishId: string) => {
    setAddingId(dishId);
    setError(null);
    try {
      await onAddDish(dishId, 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add dish.");
    } finally {
      setAddingId(null);
    }
  };

  return (
    <div className="page-scroll">
      <div className="page-inner">
        <div className="card">
          <div className="filter-grid">
            <div className="field">
              <label>City</label>
              <select className="select" value={city} onChange={(e) => setCity(e.target.value)}>
                {CITIES.map((c) => (
                  <option key={c || "all"} value={c}>
                    {c || "All cities"}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Keyword / dish</label>
              <input
                className="input"
                placeholder="biryani, dosa, R001..."
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            <div className="field">
              <label>Cuisine</label>
              <input
                className="input"
                placeholder="South Indian, Biryani..."
                value={cuisine}
                onChange={(e) => setCuisine(e.target.value)}
              />
            </div>
            <div className="field">
              <label>Max price (₹)</label>
              <input className="input" type="number" min={1} value={maxPrice} onChange={(e) => setMaxPrice(e.target.value)} />
            </div>
            <div className="field">
              <label>Min rating (0–5)</label>
              <input className="input" type="number" min={0} max={5} step={0.1} placeholder="e.g. 4.0" value={minRating} onChange={(e) => setMinRating(e.target.value)} />
            </div>
            <div className="field">
              <label>Max ETA (min)</label>
              <input className="input" type="number" min={5} value={maxEta} onChange={(e) => setMaxEta(e.target.value)} />
            </div>
            <div className="field">
              <label>Min spice (0–5)</label>
              <input className="input" type="number" min={0} max={5} value={spiceLevel} onChange={(e) => setSpiceLevel(e.target.value)} />
            </div>
            <div className="field" style={{ justifyContent: "flex-end" }}>
              <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
                <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} />
                Open now only
              </label>
              <button type="button" className="btn btn-primary" onClick={loadRestaurants} disabled={loading}>
                <Search size={14} /> Search
              </button>
            </div>
          </div>
        </div>

        {error && (
          <div className="error-banner">
            <span>{error}</span>
          </div>
        )}

        {selectedMenu ? (
          <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: 18 }}>
                  {selectedMenu.restaurant.name}{" "}
                  <span style={{ color: "var(--text-muted)", fontWeight: 500, fontSize: 13 }}>
                    ({selectedMenu.restaurant.id})
                  </span>
                </h2>
                <div style={{ fontSize: 13, color: "var(--text-secondary)", marginTop: 2 }}>
                  {selectedMenu.restaurant.cuisine} · {selectedMenu.restaurant.city} · Hours{" "}
                  {selectedMenu.restaurant.open_hours} · ★ {selectedMenu.restaurant.rating}
                </div>
                <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 4 }}>
                  {selectedMenu.restaurant.description}
                </div>
                {selectedMenu.restaurant.injection_flagged && (
                  <div className="chip warn" style={{ marginTop: 6 }}>
                    <AlertTriangle size={12} /> Prompt-injection text neutralized by server
                  </div>
                )}
              </div>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setSelectedMenu(null)}>
                Back to list
              </button>
            </div>

            <div className="dish-list">
              {selectedMenu.dishes.map((d) => (
                <div key={d.id} className={`dish-row ${d.eligible ? "" : "blocked"}`}>
                  <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 6 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <strong>{d.name}</strong>
                      <span className="chip">{d.id}</span>
                      <span className={`chip ${d.veg_type === "veg" ? "safe" : d.veg_type === "egg" ? "warn" : "danger"}`}>
                        {d.veg_type}
                      </span>
                      {d.jain_friendly && <span className="chip safe">Jain</span>}
                      <span className="chip">Spice {d.spice_level}/5</span>
                      <span className="chip">★ {d.rating}</span>
                    </div>
                    <SafetyLedgerCard entry={d.safety_ledger} compact />
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 6 }}>
                    <div style={{ fontWeight: 700, fontSize: 15 }}>₹{d.price.toFixed(0)}</div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>{d.prep_minutes}m prep</div>
                    <button
                      type="button"
                      className={`btn btn-sm ${d.eligible ? "btn-primary" : "btn-secondary"}`}
                      disabled={addingId === d.id}
                      onClick={() => handleAdd(d.id)}
                    >
                      {d.eligible ? <ShieldCheck size={13} /> : <ShieldAlert size={13} />}
                      {addingId === d.id ? "Adding..." : d.eligible ? "Add" : "Test Block"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : restaurants.length === 0 && !loading ? (
          <div className="card" style={{ textAlign: "center", color: "var(--text-muted)", padding: 36 }}>
            No safe restaurants match these filters. Try widening your budget, ETA, or spice filter.
          </div>
        ) : (
          <div className="rest-grid">
            {restaurants.map((r) => (
              <div key={r.id} className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 14.5 }}>{r.name}</div>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {r.id} · {r.cuisine} · {r.city}
                    </div>
                  </div>
                  <span className={`chip ${r.available_now ? "safe" : "danger"}`}>
                    {r.available_now ? "Open" : "Closed"}
                  </span>
                </div>
                <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>{r.description}</div>
                {r.injection_flagged && (
                  <div className="chip warn" style={{ alignSelf: "flex-start" }}>
                    <AlertTriangle size={11} /> Injection neutralized
                  </div>
                )}
                <div className="chip-row">
                  <span className="chip">★ {r.rating}</span>
                  <span className="chip">
                    <Clock size={11} /> {r.estimated_eta_minutes ?? "—"}m
                  </span>
                  <span className="chip">{r.open_hours}</span>
                  <span className="chip accent">{r.matching_dish_count} safe dishes</span>
                </div>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => openMenu(r.id)}>
                  <Utensils size={13} /> View Menu
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
