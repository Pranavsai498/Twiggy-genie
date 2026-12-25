import React, { useState } from "react";
import { ShieldCheck, Sparkles } from "lucide-react";
import { api, setStoredToken } from "../services/api";
import type { DietType, User } from "../types/api";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGEN_OPTIONS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"];

interface Props {
  onAuthenticated: (user: User) => void;
}

export const AuthPage: React.FC<Props> = ({ onAuthenticated }) => {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [address, setAddress] = useState("");
  const [city, setCity] = useState("Bengaluru");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>(["peanut"]);
  const [budget, setBudget] = useState("500");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const toggleAllergen = (name: string) => {
    setAllergens((prev) => (prev.includes(name) ? prev.filter((a) => a !== name) : [...prev, name]));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (mode === "login") {
        const res = await api.login(email, password);
        setStoredToken(res.token);
        onAuthenticated(res.user);
      } else {
        const res = await api.signup({
          full_name: fullName,
          email,
          password,
          delivery_address: address || `${city} Central`,
          city,
          diet,
          allergens,
          default_budget: budget ? Number(budget) : null,
        });
        setStoredToken(res.token);
        onAuthenticated(res.user);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleQuickEval = async () => {
    setError(null);
    setLoading(true);
    try {
      const { token } = await api.evalToken({
        diet,
        allergens,
        city,
        budget: budget ? Number(budget) : 500,
      });
      setStoredToken(token);
      const user = await api.me();
      onAuthenticated(user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start evaluation session.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <div className="brand">
          <div className="brand-mark">
            <Sparkles size={19} />
          </div>
          <div>
            <div className="brand-title">Twiggy Genie</div>
            <div className="brand-sub">Safety-first MCP food ordering</div>
          </div>
        </div>

        <div className="tab-row">
          <button
            type="button"
            className={`tab-btn ${mode === "login" ? "active" : ""}`}
            onClick={() => setMode("login")}
          >
            Sign In
          </button>
          <button
            type="button"
            className={`tab-btn ${mode === "signup" ? "active" : ""}`}
            onClick={() => setMode("signup")}
          >
            Create Account
          </button>
        </div>

        {error && (
          <div
            style={{
              padding: "9px 11px",
              borderRadius: 8,
              background: "var(--danger-soft)",
              border: "1px solid var(--danger-border)",
              color: "var(--danger)",
              fontSize: 13,
            }}
          >
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 11 }}>
          {mode === "signup" && (
            <div className="field">
              <label htmlFor="full-name">Full name</label>
              <input
                id="full-name"
                className="input"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Priya Sharma"
              />
            </div>
          )}

          <div className="field">
            <label htmlFor="email">Email</label>
            <input
              id="email"
              type="email"
              className="input"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
            />
          </div>

          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              className="input"
              required
              minLength={mode === "signup" ? 8 : 1}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={mode === "signup" ? "At least 8 characters" : "Your password"}
            />
          </div>

          {mode === "signup" && (
            <>
              <div className="field">
                <label htmlFor="address">Delivery address</label>
                <input
                  id="address"
                  className="input"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  placeholder="12 Indiranagar 100ft Rd"
                />
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 9 }}>
                <div className="field">
                  <label htmlFor="city">City</label>
                  <select id="city" className="select" value={city} onChange={(e) => setCity(e.target.value)}>
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="diet">Diet</label>
                  <select
                    id="diet"
                    className="select"
                    value={diet}
                    onChange={(e) => setDiet(e.target.value as DietType)}
                  >
                    <option value="veg">Veg</option>
                    <option value="jain">Jain</option>
                    <option value="eggetarian">Eggetarian</option>
                    <option value="nonveg">Non-Veg</option>
                  </select>
                </div>
              </div>

              <div className="field">
                <label htmlFor="budget">Default budget (INR)</label>
                <input
                  id="budget"
                  type="number"
                  min={1}
                  className="input"
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                />
              </div>

              <div className="field">
                <label>Allergens to block</label>
                <div className="chip-row">
                  {ALLERGEN_OPTIONS.map((al) => {
                    const selected = allergens.includes(al);
                    return (
                      <button
                        key={al}
                        type="button"
                        className={`chip ${selected ? "danger" : ""}`}
                        style={{ cursor: "pointer" }}
                        onClick={() => toggleAllergen(al)}
                      >
                        {al}
                      </button>
                    );
                  })}
                </div>
              </div>
            </>
          )}

          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? "Please wait..." : mode === "login" ? "Sign In" : "Create Account"}
          </button>
        </form>

        <div style={{ borderTop: "1px solid var(--border)", paddingTop: 12 }}>
          <button
            type="button"
            className="btn btn-secondary"
            style={{ width: "100%" }}
            disabled={loading}
            onClick={handleQuickEval}
          >
            <ShieldCheck size={15} color="var(--success)" />
            Launch Fresh Evaluation Session (/api/eval/token)
          </button>
        </div>
      </div>
    </div>
  );
};
