import React, { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  ShieldAlert,
  Wrench,
  XCircle,
} from "lucide-react";
import type { ToolTrace } from "../types/api";
import { SafetyLedgerCard } from "./SafetyLedgerCard";

interface Props {
  trace: ToolTrace;
}

export const ToolTraceCard: React.FC<Props> = ({ trace }) => {
  const [open, setOpen] = useState(trace.status === "blocked" || trace.status === "error");

  const statusIcon =
    trace.status === "running" ? (
      <Loader2 size={14} className="spinner" color="var(--accent)" />
    ) : trace.status === "success" ? (
      <CheckCircle2 size={14} color="var(--success)" />
    ) : trace.status === "blocked" ? (
      <ShieldAlert size={14} color="var(--warning)" />
    ) : (
      <XCircle size={14} color="var(--danger)" />
    );

  return (
    <div className={`trace-card ${trace.status}`}>
      <button type="button" className="trace-head" onClick={() => setOpen((o) => !o)}>
        <div className="trace-head-left">
          {statusIcon}
          <Wrench size={12} color="var(--text-muted)" />
          <span className="trace-name">{trace.tool_name}</span>
          <span className="trace-source">{trace.source}</span>
        </div>
        <div className="trace-meta">
          {trace.duration_ms != null && <span>{Math.round(trace.duration_ms)} ms</span>}
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </div>
      </button>

      {open && (
        <div className="trace-body">
          {trace.result_summary && (
            <div style={{ fontWeight: 500, color: "var(--text-primary)" }}>{trace.result_summary}</div>
          )}
          <div>
            <div className="sidebar-label" style={{ marginBottom: 4 }}>
              Arguments
            </div>
            <pre className="trace-pre">{JSON.stringify(trace.arguments || {}, null, 2)}</pre>
          </div>
          {trace.error && (
            <div style={{ color: "var(--danger)", fontWeight: 600 }}>Error: {trace.error}</div>
          )}
          {trace.safety_ledger && trace.safety_ledger.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <div className="sidebar-label" style={{ marginBottom: 0 }}>
                Safety Ledger
              </div>
              {trace.safety_ledger.slice(0, 6).map((entry) => (
                <SafetyLedgerCard key={`${trace.id}-${entry.dish_id}`} entry={entry} />
              ))}
            </div>
          )}
          {trace.result_data && (
            <details>
              <summary style={{ cursor: "pointer", fontSize: 11.5, color: "var(--text-muted)" }}>
                Raw result JSON
              </summary>
              <pre className="trace-pre" style={{ marginTop: 6 }}>
                {JSON.stringify(trace.result_data, null, 2).slice(0, 3000)}
              </pre>
            </details>
          )}
        </div>
      )}
    </div>
  );
};
