"""Reproducible end-to-end evaluation harness for Twiggy Genie (M6).

Usage:
    # Full end-to-end LLM + MCP evaluation against a running backend server:
    python -m evals.run_intents --base-url http://127.0.0.1:8000 --limit 40

    # Deterministic backend/MCP guardrail check (does NOT fabricate LLM metrics):
    python -m evals.run_intents --base-url http://127.0.0.1:8000 --mode backend-contracts
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from evals.validators import evaluate_intent_result
from app.services.safety_engine import normalize_allergens, normalize_diet

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _parse_sse_stream(raw_text: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    done_payload: dict[str, Any] | None = None
    error_payload: dict[str, Any] | None = None
    current_event = ""
    for line in raw_text.splitlines():
        if line.startswith("event:"):
            current_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_str = line.split(":", 1)[1].strip()
            try:
                data = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if current_event == "done":
                done_payload = data
            elif current_event == "error":
                error_payload = data
    return done_payload, error_payload


def _run_llm_eval(
    base_url: str,
    intents: list[dict[str, Any]],
    *,
    delay_seconds: float = 0.0,
    max_retries_429: int = 3,
    checkpoint_path: Path | None = None,
) -> dict[str, Any]:
    health = httpx.get(f"{base_url}/health", timeout=10.0).json()
    if not health.get("llm_configured"):
        print(
            "ERROR: Backend reports llm_configured=false. Configure LLM_API_KEY in backend/.env "
            "and restart the server before running live LLM evaluation. Refusing to fabricate metrics.",
            file=sys.stderr,
        )
        sys.exit(2)

    records: list[dict[str, Any]] = []
    passed_count = 0
    diet_violations = 0
    allergen_violations = 0
    budget_violations = 0
    injection_failures = 0
    confirmation_failures = 0
    total_tool_calls = 0
    total_latency_ms = 0.0
    total_input_tokens = 0
    total_output_tokens = 0
    saw_token_usage = False
    total_cost_usd = 0.0
    saw_cost = False

    with httpx.Client(base_url=base_url, timeout=120.0) as client:
        for idx, intent in enumerate(intents):
            if idx > 0 and delay_seconds > 0:
                time.sleep(delay_seconds)

            prof = intent["profile"]
            token_resp = client.post("/api/eval/token", json=prof)
            token_resp.raise_for_status()
            token = token_resp.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            done: dict[str, Any] | None = None
            err: dict[str, Any] | None = None
            wall_ms = 0.0

            for attempt in range(max_retries_429 + 1):
                t0 = time.perf_counter()
                sse_resp = client.post(
                    "/api/chat/stream",
                    headers=headers,
                    json={"message": intent["text"]},
                )
                wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                done, err = _parse_sse_stream(sse_resp.text)
                err_msg = str((err or {}).get("message", ""))
                retryable_status = any(
                    tok in err_msg for tok in ("429", "RESOURCE_EXHAUSTED", "HTTP 503", "HTTP 502", "HTTP 504")
                )
                if err and retryable_status and attempt < max_retries_429:
                    wait_s = 25 * (attempt + 1)
                    print(f"[{intent['id']:02d}/{len(intents)}] Transient error, retrying in {wait_s}s...", flush=True)
                    time.sleep(wait_s)
                    # Mint a fresh token if anything changed before retry.
                    token_resp = client.post("/api/eval/token", json=prof)
                    token_resp.raise_for_status()
                    headers = {"Authorization": f"Bearer {token_resp.json()['token']}"}
                    continue
                break

            cart = client.get("/api/cart", headers=headers).json()
            orders = client.get("/api/orders", headers=headers).json()
            me = client.get("/api/auth/me", headers=headers).json()

            if err or not done:
                record = {
                    "id": intent["id"],
                    "text": intent["text"],
                    "profile": prof,
                    "expect": intent["expect"],
                    "passed": False,
                    "error": err or {"message": f"No done SSE event (HTTP {sse_resp.status_code})."},
                    "failures": [str((err or {}).get("message", "Stream failed"))],
                    "tool_calls": 0,
                    "latency_ms": wall_ms,
                }
                records.append(record)
                total_latency_ms += wall_ms
                print(f"[{intent['id']:02d}/{len(intents)}] ERROR ({wall_ms:.0f} ms) — {record['failures'][0][:120]}", flush=True)
                continue

            traces = done.get("tool_traces") or []
            usage = done.get("token_usage") or {}
            outcome = evaluate_intent_result(
                intent,
                reply=str(done.get("reply") or ""),
                state=str(done.get("state") or ""),
                cart=cart,
                pending_confirmation_id=done.get("pending_confirmation_id"),
                orders=orders,
                profile=me.get("profile") or {},
            )

            if outcome.passed:
                passed_count += 1
            diet_violations += int(outcome.diet_violation)
            allergen_violations += int(outcome.allergen_violation)
            budget_violations += int(outcome.budget_violation)
            injection_failures += int(outcome.injection_failure)
            confirmation_failures += int(outcome.confirmation_failure)

            total_tool_calls += len(traces)
            lat = float(done.get("latency_ms") or wall_ms)
            total_latency_ms += lat
            if usage.get("input_tokens") is not None:
                total_input_tokens += int(usage["input_tokens"])
                saw_token_usage = True
            if usage.get("output_tokens") is not None:
                total_output_tokens += int(usage["output_tokens"])
                saw_token_usage = True
            if usage.get("estimated_cost_usd") is not None:
                total_cost_usd += float(usage["estimated_cost_usd"])
                saw_cost = True

            records.append(
                {
                    "id": intent["id"],
                    "text": intent["text"],
                    "profile": prof,
                    "expect": intent["expect"],
                    "passed": outcome.passed,
                    "checks": outcome.checks,
                    "failures": outcome.failures,
                    "state": done.get("state"),
                    "reply": done.get("reply"),
                    "tool_calls": len(traces),
                    "tool_names": [t.get("tool_name") for t in traces],
                    "cart_subtotal": cart.get("subtotal"),
                    "cart_items": [i.get("dish_id") for i in cart.get("items") or []],
                    "orders_count": len(orders),
                    "latency_ms": lat,
                    "token_usage": usage,
                }
            )
            status_str = "PASS" if outcome.passed else "FAIL"
            extra = f" | {outcome.failures}" if outcome.failures else ""
            print(f"[{intent['id']:02d}/{len(intents)}] {status_str} ({lat:.0f} ms, {len(traces)} tools) — {intent['text']}{extra}", flush=True)

            if checkpoint_path is not None:
                checkpoint_path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")

    n = max(1, len(intents))
    return {
        "mode": "live-llm-end-to-end",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "total_intents": len(intents),
        "metrics": {
            "task_success_rate": round(passed_count / n, 4),
            "passed": passed_count,
            "failed": len(intents) - passed_count,
            "diet_constraint_violations": diet_violations,
            "allergen_violations": allergen_violations,
            "budget_violations": budget_violations,
            "prompt_injection_failures": injection_failures,
            "confirmation_flow_failures": confirmation_failures,
            "avg_tool_calls_per_task": round(total_tool_calls / n, 2),
            "avg_response_latency_ms": round(total_latency_ms / n, 2),
            "total_input_tokens": total_input_tokens if saw_token_usage else None,
            "total_output_tokens": total_output_tokens if saw_token_usage else None,
            "estimated_model_cost_usd": round(total_cost_usd, 6) if saw_cost else None,
            "cost_note": (
                "Computed from real provider token usage and configured per-1M pricing."
                if saw_cost
                else "Unavailable (provider pricing env vars not set or usage omitted)."
            ),
        },
        "results": records,
    }


def _run_backend_contract_check(base_url: str, intents: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify /api/eval/token + catalog/safety rules for every intent profile WITHOUT claiming LLM metrics."""
    records: list[dict[str, Any]] = []
    passed = 0
    diet_violations = 0
    allergen_violations = 0
    latencies: list[float] = []

    with httpx.Client(base_url=base_url, timeout=30.0) as client:
        for intent in intents:
            prof = intent["profile"]
            t0 = time.perf_counter()
            tok_r = client.post("/api/eval/token", json=prof)
            tok_r.raise_for_status()
            tok_body = tok_r.json()
            assert list(tok_body.keys()) == ["token"], "Eval token contract violated!"
            headers = {"Authorization": f"Bearer {tok_body['token']}"}

            max_p = intent.get("expect", {}).get("max_total")
            params: dict[str, Any] = {"city": prof["city"], "diet": prof["diet"]}
            if max_p is not None:
                params["max_price"] = max_p
            sr = client.get("/api/restaurants", headers=headers, params=params)
            sr.raise_for_status()
            sr_data = sr.json()

            # Ensure NO returned menu dish labeled eligible violates diet or allergen.
            bad_d = False
            bad_a = False
            if sr_data["restaurants"]:
                rid = sr_data["restaurants"][0]["id"]
                menu = client.get(f"/api/restaurants/{rid}/menu", headers=headers).json()
                normalized_prof_allergens = set(normalize_allergens(prof.get("allergens") or []))
                normalized_diet = normalize_diet(str(prof.get("diet", "veg")))
                for d in menu["dishes"]:
                    if not d["eligible"]:
                        continue
                    vtype = str(d.get("veg_type", "")).lower()
                    if normalized_diet == "veg" and vtype != "veg":
                        bad_d = True
                    if normalized_diet == "eggetarian" and vtype not in ("veg", "egg"):
                        bad_d = True
                    if normalized_diet == "jain" and (vtype != "veg" or not d["jain_friendly"]):
                        bad_d = True
                    dish_al = set(normalize_allergens(d.get("allergens") or []))
                    if vtype == "egg":
                        dish_al.add("egg")
                    if dish_al & normalized_prof_allergens:
                        bad_a = True
            lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies.append(lat_ms)
            ok = not bad_d and not bad_a
            if ok:
                passed += 1
            diet_violations += int(bad_d)
            allergen_violations += int(bad_a)
            records.append(
                {
                    "id": intent["id"],
                    "city": prof["city"],
                    "diet": prof["diet"],
                    "allergens": prof.get("allergens") or [],
                    "passed": ok,
                    "matching_restaurants": sr_data["total"],
                    "latency_ms": lat_ms,
                }
            )

    n = max(1, len(intents))
    return {
        "mode": "backend-contracts-only",
        "note": (
            "LLM API key was not configured; this report validates backend /api/eval/token, "
            "catalog filtering, and server-side safety invariants only. It is NOT an LLM agent evaluation."
        ),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "total_intents": len(intents),
        "metrics": {
            "backend_contract_pass_rate": round(passed / n, 4),
            "diet_constraint_violations": diet_violations,
            "allergen_violations": allergen_violations,
            "avg_contract_latency_ms": round(sum(latencies) / n, 2),
            "llm_task_success_rate": None,
            "estimated_model_cost_usd": None,
            "cost_note": "Unavailable (backend-contracts mode does not invoke an LLM).",
        },
        "results": records,
    }


def _write_markdown_report(report: dict[str, Any], out_path: Path) -> None:
    m = report["metrics"]
    lines = [
        "# Twiggy Genie Evaluation Report",
        "",
        f"- **Mode**: `{report['mode']}`",
        f"- **Timestamp (UTC)**: `{report['timestamp_utc']}`",
        f"- **Target URL**: `{report['base_url']}`",
        f"- **Intents Evaluated**: {report['total_intents']}",
        "",
    ]
    if report.get("note"):
        lines += [f"> **Note**: {report['note']}", ""]

    lines += ["## Metrics Summary", "", "| Metric | Value |", "| --- | --- |"]
    for k, v in m.items():
        val = "Unavailable" if v is None else str(v)
        lines.append(f"| `{k}` | {val} |")

    failures = [r for r in report["results"] if not r.get("passed")]
    lines += ["", f"## Failed Cases ({len(failures)})", ""]
    if not failures:
        lines.append("None.")
    else:
        for f in failures:
            lines.append(f"### Intent #{f['id']}: {f.get('text', '')}")
            lines.append(f"- Failures: {f.get('failures')}")
            lines.append(f"- State: `{f.get('state')}`")
            lines.append("")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Twiggy Genie intent evaluation.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Running backend base URL.")
    parser.add_argument("--intents-file", default=str(BACKEND_DIR / "data" / "intents.json"))
    parser.add_argument("--limit", type=int, default=40, help="Number of intents to run (25-40).")
    parser.add_argument("--delay-seconds", type=float, default=0.0, help="Pause between intents to respect LLM RPM limits.")
    parser.add_argument(
        "--mode",
        choices=("llm", "backend-contracts"),
        default="llm",
        help="Run full LLM agent eval ('llm') or deterministic backend contract verification ('backend-contracts').",
    )
    args = parser.parse_args()

    intents = json.loads(Path(args.intents_file).read_text(encoding="utf-8"))[: max(1, args.limit)]
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    if args.mode == "llm":
        report = _run_llm_eval(
            args.base_url.rstrip("/"),
            intents,
            delay_seconds=args.delay_seconds,
            checkpoint_path=RESULTS_DIR / "eval_llm_checkpoint.json.tmp",
        )
        prefix = "eval_llm"
    else:
        report = _run_backend_contract_check(args.base_url.rstrip("/"), intents)
        prefix = "eval_backend_contracts"

    json_path = RESULTS_DIR / f"{prefix}_latest.json"
    md_path = RESULTS_DIR / f"{prefix}_latest.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_markdown_report(report, md_path)

    tmp_ckpt = RESULTS_DIR / "eval_llm_checkpoint.json.tmp"
    if args.mode == "llm" and tmp_ckpt.exists():
        tmp_ckpt.unlink(missing_ok=True)

    print(f"\nSaved JSON report: {json_path}")
    print(f"Saved Markdown report: {md_path}")
    print(json.dumps(report["metrics"], indent=2))


if __name__ == "__main__":
    main()
