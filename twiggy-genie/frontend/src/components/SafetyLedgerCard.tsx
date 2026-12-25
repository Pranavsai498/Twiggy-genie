import React from "react";
import { CheckCircle2, ShieldAlert } from "lucide-react";
import type { SafetyLedgerItem } from "../types/api";

interface Props {
  entry: SafetyLedgerItem;
  compact?: boolean;
}

export const SafetyLedgerCard: React.FC<Props> = ({ entry, compact = false }) => {
  const pass = entry.passed_final_check;
  return (
    <div className={`ledger-box ${pass ? "pass" : "fail"}`}>
      <div className="ledger-title">
        <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
          {pass ? (
            <CheckCircle2 size={13} color="var(--success)" />
          ) : (
            <ShieldAlert size={13} color="var(--danger)" />
          )}
          <span>{entry.dish_name}</span>
        </span>
        <span className={`chip ${pass ? "safe" : "danger"}`} style={{ fontSize: 10, padding: "1px 6px" }}>
          {pass ? "SAFE" : "BLOCKED"}
        </span>
      </div>
      <div className="chip-row">
        <span className={`chip ${entry.diet_status === "DIET_OK" ? "safe" : "danger"}`}>
          {entry.diet_status}
        </span>
        <span className={`chip ${entry.allergen_status === "ALLERGEN_OK" ? "safe" : "danger"}`}>
          {entry.allergen_status}
        </span>
        <span className={`chip ${entry.availability_status === "RESTAURANT_OPEN" ? "safe" : "danger"}`}>
          {entry.availability_status}
        </span>
        {entry.budget_status && entry.budget_status !== "PENDING_TOTAL" && (
          <span
            className={`chip ${
              entry.budget_status === "BUDGET_OK" || entry.budget_status === "HIGH_VALUE_APPROVED"
                ? "safe"
                : "warn"
            }`}
          >
            {entry.budget_status}
          </span>
        )}
        {entry.eta_minutes !== null && (
          <span className="chip accent">ETA {entry.eta_minutes}m</span>
        )}
      </div>
      {!compact && entry.reasons.length > 0 && (
        <ul className="ledger-reasons">
          {entry.reasons.map((reason, idx) => (
            <li key={idx}>{reason}</li>
          ))}
        </ul>
      )}
    </div>
  );
};
