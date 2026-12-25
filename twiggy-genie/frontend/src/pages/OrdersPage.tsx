import React from "react";
import { RefreshCw, XCircle } from "lucide-react";
import type { OrderResponse } from "../types/api";
import { SafetyLedgerCard } from "../components/SafetyLedgerCard";

interface Props {
  orders: OrderResponse[];
  onRefresh: () => void;
  onCancel: (orderId: string) => void;
}

export const OrdersPage: React.FC<Props> = ({ orders, onRefresh, onCancel }) => {
  return (
    <div className="page-scroll">
      <div className="page-inner">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 style={{ margin: 0, fontFamily: "var(--font-display)", fontSize: 24 }}>Order History</h2>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onRefresh}>
            <RefreshCw size={13} /> Refresh Status
          </button>
        </div>

        {orders.length === 0 ? (
          <div className="card" style={{ textAlign: "center", color: "var(--text-muted)", padding: 36 }}>
            No orders placed yet. Start a conversation with Genie to order safely.
          </div>
        ) : (
          orders.map((order) => (
            <div key={order.id} className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
                <div>
                  <div style={{ fontWeight: 700, fontSize: 15 }}>
                    {order.restaurant_name}{" "}
                    <span style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--text-muted)" }}>
                      {order.id}
                    </span>
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
                    {order.delivery_city} · {order.delivery_address} · ETA {order.eta_minutes}m
                  </div>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span
                    className={`chip ${
                      order.status === "DELIVERED"
                        ? "safe"
                        : order.status === "CANCELLED"
                        ? "danger"
                        : "accent"
                    }`}
                  >
                    {order.status}
                  </span>
                  <strong>₹{order.subtotal.toFixed(0)}</strong>
                </div>
              </div>

              <div style={{ fontSize: 13 }}>
                {order.items.map((it) => (
                  <div key={it.dish_id} style={{ display: "flex", justifyContent: "space-between", padding: "2px 0" }}>
                    <span>
                      {it.quantity}× {it.dish_name} ({it.veg_type}
                      {it.jain_friendly ? ", Jain" : ""})
                    </span>
                    <span>₹{it.line_total.toFixed(0)}</span>
                  </div>
                ))}
              </div>

              <div>
                <div className="sidebar-label" style={{ marginBottom: 4 }}>
                  Persistent Status Timeline
                </div>
                <div className="timeline">
                  {order.status_events.map((ev) => (
                    <div key={ev.status} className="timeline-step">
                      <span>
                        <strong>{ev.status}</strong> — {ev.note}
                      </span>
                      <span style={{ color: "var(--text-muted)", fontFamily: "var(--font-mono)", fontSize: 11 }}>
                        {new Date(ev.occurred_at).toLocaleTimeString()}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              {order.safety_ledger.length > 0 && (
                <details>
                  <summary style={{ cursor: "pointer", fontSize: 12, color: "var(--text-secondary)", fontWeight: 600 }}>
                    View Order Safety Ledger
                  </summary>
                  <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 8 }}>
                    {order.safety_ledger.map((l) => (
                      <SafetyLedgerCard key={`${order.id}-${l.dish_id}`} entry={l} compact />
                    ))}
                  </div>
                </details>
              )}

              {order.cancellable && (
                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={() => onCancel(order.id)}
                  >
                    <XCircle size={13} /> Cancel Order
                  </button>
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
};
