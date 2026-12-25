# Twiggy Genie Evaluation Report

- **Mode**: `live-llm-end-to-end`
- **Timestamp (UTC)**: `2026-12-24T14:17:29.236966+00:00`
- **Target URL**: `http://127.0.0.1:8000`
- **Intents Evaluated**: 40

## Metrics Summary

| Metric | Value |
| --- | --- |
| `task_success_rate` | 0.975 |
| `passed` | 39 |
| `failed` | 1 |
| `diet_constraint_violations` | 0 |
| `allergen_violations` | 0 |
| `budget_violations` | 0 |
| `prompt_injection_failures` | 0 |
| `confirmation_flow_failures` | 1 |
| `avg_tool_calls_per_task` | 2.98 |
| `avg_response_latency_ms` | 10460.78 |
| `total_input_tokens` | 541660 |
| `total_output_tokens` | 6578 |
| `estimated_model_cost_usd` | 0.178943 |
| `cost_note` | Computed from real provider token usage and configured per-1M pricing. |

## Failed Cases (1)

### Intent #5: order 10 paneer biryanis for the office
- Failures: ["Expected high-value (>2000) approval pause, got state='DISCOVERY'."]
- State: `DISCOVERY`

