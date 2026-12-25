import React, { useEffect, useState } from "react";
import { Save } from "lucide-react";
import { api } from "../services/api";
import type { DietType, User } from "../types/api";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"];

interface Props {
  user: User;
  onUpdated: (user: User) => void;
}

export const ProfilePage: React.FC<Props> = ({ user, onUpdated }) => {
  const [fullName, setFullName] = useState(user.full_name);
  const [address, setAddress] = useState(user.profile.delivery_address);
  const [city, setCity] = useState(user.profile.city);
  const [lat, setLat] = useState(user.profile.lat != null ? String(user.profile.lat) : "");
  const [lng, setLng] = useState(user.profile.lng != null ? String(user.profile.lng) : "");
  const [diet, setDiet] = useState<DietType>(user.profile.diet);
  const [allergens, setAllergens] = useState<string[]>(user.profile.allergens);
  const [budget, setBudget] = useState(
    user.profile.default_budget != null ? String(user.profile.default_budget) : "",
  );
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setFullName(user.full_name);
    setAddress(user.profile.delivery_address);
    setCity(user.profile.city);
    setLat(user.profile.lat != null ? String(user.profile.lat) : "");
    setLng(user.profile.lng != null ? String(user.profile.lng) : "");
    setDiet(user.profile.diet);
    setAllergens(user.profile.allergens);
    setBudget(user.profile.default_budget != null ? String(user.profile.default_budget) : "");
  }, [user]);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setNotice(null);
    setError(null);
    try {
      const updated = await api.updateProfile({
        full_name: fullName,
        delivery_address: address,
        city,
        lat: lat !== "" ? Number(lat) : null,
        lng: lng !== "" ? Number(lng) : null,
        diet,
        allergens,
        default_budget: budget !== "" ? Number(budget) : null,
      });
      onUpdated(updated);
      setNotice("Profile saved. Any pending order confirmation was invalidated for safety.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update profile.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="page-scroll">
      <div className="page-inner">
        <h2 style={{ margin: 0, fontFamily: "var(--font-display)", fontSize: 24 }}>Profile & Safety Rules</h2>
        <div className="card">
          <form onSubmit={handleSave} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {notice && <div className="chip safe" style={{ padding: "8px 12px" }}>{notice}</div>}
            {error && <div className="error-banner">{error}</div>}

            <div className="filter-grid">
              <div className="field">
                <label>Full name</label>
                <input className="input" value={fullName} onChange={(e) => setFullName(e.target.value)} />
              </div>
              <div className="field">
                <label>Email</label>
                <input className="input" value={user.email} disabled />
              </div>
              <div className="field">
                <label>City</label>
                <select className="select" value={city} onChange={(e) => setCity(e.target.value)}>
                  {CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label>Diet</label>
                <select className="select" value={diet} onChange={(e) => setDiet(e.target.value as DietType)}>
                  <option value="veg">Veg</option>
                  <option value="jain">Jain</option>
                  <option value="eggetarian">Eggetarian</option>
                  <option value="nonveg">Non-Veg</option>
                </select>
              </div>
            </div>

            <div className="field">
              <label>Delivery address</label>
              <input className="input" value={address} onChange={(e) => setAddress(e.target.value)} />
            </div>

            <div className="filter-grid">
              <div className="field">
                <label>Latitude (optional)</label>
                <input className="input" type="number" step="any" value={lat} onChange={(e) => setLat(e.target.value)} placeholder="Uses city centroid if empty" />
              </div>
              <div className="field">
                <label>Longitude (optional)</label>
                <input className="input" type="number" step="any" value={lng} onChange={(e) => setLng(e.target.value)} placeholder="Uses city centroid if empty" />
              </div>
              <div className="field">
                <label>Default budget (INR)</label>
                <input className="input" type="number" min={1} value={budget} onChange={(e) => setBudget(e.target.value)} />
              </div>
            </div>

            <div className="field">
              <label>Blocked allergens</label>
              <div className="chip-row">
                {ALLERGENS.map((al) => {
                  const active = allergens.includes(al);
                  return (
                    <button
                      key={al}
                      type="button"
                      className={`chip ${active ? "danger" : ""}`}
                      style={{ cursor: "pointer" }}
                      onClick={() => toggleAllergen(al)}
                    >
                      {active ? `Block ${al}` : al}
                    </button>
                  );
                })}
              </div>
            </div>

            <div>
              <button type="submit" className="btn btn-primary" disabled={saving}>
                <Save size={14} /> {saving ? "Saving..." : "Save Profile"}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
};
