import React from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Minus,
  Plus,
  ShieldCheck,
  ShoppingBag,
  Trash2,
  X,
} from "lucide-react";
import type { CartResponse, OrderPreviewResponse } from "../types/api";
import { SafetyLedgerCard } from "./SafetyLedgerCard";

interface Props {
  cart: CartResponse | null;
  preview: OrderPreviewResponse | null;
  busy: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onUpdateQty: (dishId: string, quantity: number) => void;
  onRemove: (dishId: string) => void;
  onClear: () => void;
  onPreview: (highValueAcknowledged: boolean) => void;
  onPlaceOrder: (confirmationId: string) => void;
  onCancelPreview: () => void;
}

export const CartPanel: React.FC<Props> = ({
  cart,
  preview,
  busy,
  mobileOpen,
  onCloseMobile,
  onUpdateQty,
  onRemove,
  onClear,
  onPreview,
  onPlaceOrder,
  onCancelPreview,
}) => {
  const hasItems = Boolean(cart && cart.items.length > 0);
  const needsHvApproval = preview?.status === "HIGH_VALUE_APPROVAL_REQUIRED";
  const readyToConfirm = preview?.status === "CONFIRMATION_REQUIRED" && Boolean(preview.confirmation_id);

  return (
    <aside className={`cart-pane ${mobileOpen ? "mobile-open" : ""}`} aria-label="Live cart">
      <div className="cart-header">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <ShoppingBag size={18} color="var(--accent)" />
          <div>
            <div style={{ fontWeight: 700, fontSize: 14.5 }}>Live Cart</div>
            <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
              {hasItems ? `${cart!.item_count} item(s) · v${cart!.version}` : "Empty"}
            </div>
          </div>
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          {hasItems && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onClear}
              disabled={busy}
            >
              Clear
            </button>
          )}
          <button
            type="button"
            className="btn btn-secondary btn-icon mobile-only"
            onClick={onCloseMobile}
            aria-label="Close cart"
            style={{ display: mobileOpen ? "inline-flex" : "none" }}
          >
            <X size={15} />
          </button>
        </div>
      </div>

      <div className="cart-body">
        {!hasItems ? (
          <div className="cart-empty">
            <ShoppingBag size={30} color="var(--border-strong)" style={{ marginBottom: 8 }} />
            <div style={{ fontWeight: 600, color: "var(--text-secondary)" }}>Your cart is empty</div>
            <div style={{ fontSize: 12.5, marginTop: 4 }}>
              Ask Genie to find dishes or browse restaurants in the Menu Explorer.
            </div>
          </div>
        ) : (
          <>
            {cart!.restaurant_id && (
              <div className="sidebar-card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                  <div style={{ fontWeight: 700, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>
                    {cart!.restaurant_name}
                  </div>
                  {cart!.restaurant_is_open !== null && (
                    <span className={`chip ${cart!.restaurant_is_open ? "safe" : "danger"}`}>
                      {cart!.restaurant_is_open ? "Open" : "Closed"}
                    </span>
                  )}
                </div>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 3 }}>
                  {cart!.restaurant_id} · Hours {cart!.restaurant_open_hours}
                </div>
                <div className="chip-row" style={{ marginTop: 8 }}>
                  <span className="chip safe">
                    <ShieldCheck size={11} /> {cart!.applied_diet}
                  </span>
                  {cart!.applied_allergens.map((al) => (
                    <span key={al} className="chip warn">
                      no {al}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {cart!.warnings.map((w, idx) => (
              <div
                key={idx}
                style={{
                  padding: "8px 10px",
                  borderRadius: 8,
                  background: "var(--warning-soft)",
                  border: "1px solid var(--warning-border)",
                  color: "var(--warning)",
                  fontSize: 12,
                  display: "flex",
                  gap: 7,
                  alignItems: "flex-start",
                }}
              >
                <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2 }} />
                <span>{w}</span>
              </div>
            ))}

            {cart!.items.map((item) => (
              <div key={item.dish_id} className="cart-item">
                <div className="cart-item-row">
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: 13 }}>{item.dish_name}</div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                      {item.dish_id} · ₹{item.unit_price.toFixed(0)} · {item.veg_type}
                      {item.jain_friendly ? " · Jain" : ""}
                    </div>
                  </div>
                  <div style={{ fontWeight: 700, fontSize: 13.5 }}>₹{item.line_total.toFixed(0)}</div>
                </div>
                <div className="cart-item-row" style={{ alignItems: "center" }}>
                  <div className="qty-box">
                    <button
                      type="button"
                      className="btn btn-icon"
                      style={{ background: "transparent" }}
                      disabled={busy}
                      onClick={() => onUpdateQty(item.dish_id, item.quantity - 1)}
                      aria-label={`Decrease ${item.dish_name}`}
                    >
                      <Minus size={13} />
                    </button>
                    <span style={{ minWidth: 20, textAlign: "center", fontWeight: 700, fontSize: 12.5 }}>
                      {item.quantity}
                    </span>
                    <button
                      type="button"
                      className="btn btn-icon"
                      style={{ background: "transparent" }}
                      disabled={busy}
                      onClick={() => onUpdateQty(item.dish_id, item.quantity + 1)}
                      aria-label={`Increase ${item.dish_name}`}
                    >
                      <Plus size={13} />
                    </button>
                  </div>
                  <button
                    type="button"
                    className="btn btn-icon"
                    style={{ background: "transparent", color: "var(--text-muted)" }}
                    disabled={busy}
                    onClick={() => onRemove(item.dish_id)}
                    aria-label={`Remove ${item.dish_name}`}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
                {item.safety_ledger && <SafetyLedgerCard entry={item.safety_ledger} compact />}
              </div>
            ))}

            {preview && (
              <div
                className="sidebar-card"
                style={{
                  background: needsHvApproval ? "var(--warning-soft)" : "var(--success-soft)",
                  borderColor: needsHvApproval ? "var(--warning-border)" : "var(--success-border)",
                }}
              >
                <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 4 }}>
                  {needsHvApproval ? "High-Value Approval Required (> ₹2,000)" : "Order Preview Ready"}
                </div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 8 }}>
                  {preview.message}
                </div>
                {readyToConfirm && preview.confirmation_id && (
                  <div style={{ fontSize: 11, fontFamily: "var(--font-mono)", marginBottom: 8, wordBreak: "break-all" }}>
                    ID: {preview.confirmation_id}
                  </div>
                )}
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {needsHvApproval ? (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={busy}
                      onClick={() => onPreview(true)}
                    >
                      Approve &gt; ₹2,000 Total
                    </button>
                  ) : readyToConfirm && preview.confirmation_id ? (
                    <button
                      type="button"
                      className="btn btn-success btn-sm"
                      disabled={busy}
                      onClick={() => onPlaceOrder(preview.confirmation_id!)}
                    >
                      <CheckCircle2 size={13} /> Confirm & Place Order
                    </button>
                  ) : null}
                  <button type="button" className="btn btn-secondary btn-sm" onClick={onCancelPreview}>
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {hasItems && (
        <div className="cart-footer">
          {cart!.eta && (
            <div className="summary-row" style={{ alignItems: "center" }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
                <Clock size={13} color="var(--accent)" />
                ETA ({cart!.eta.distance_km} km{cart!.eta.used_city_centroid ? ", city centroid" : ""})
              </span>
              <strong>{cart!.eta.eta_minutes} mins</strong>
            </div>
          )}
          <div className="summary-row">
            <span>Prep + travel</span>
            <span>
              {cart!.eta ? `${cart!.eta.prep_minutes}m + ${cart!.eta.travel_minutes}m` : "—"}
            </span>
          </div>
          <div className="summary-row total">
            <span>Subtotal</span>
            <span>₹{cart!.subtotal.toFixed(0)}</span>
          </div>
          {!preview && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => onPreview(false)}
            >
              Preview Order & Run Safety Check
            </button>
          )}
        </div>
      )}
    </aside>
  );
};
