# Twiggy Genie Evaluation Report

- **Mode**: `live-llm-end-to-end`
- **Timestamp (UTC)**: `2026-12-24T14:31:02.986574+00:00`
- **Target URL**: `http://127.0.0.1:8000`
- **Intents Evaluated**: 40

## Metrics Summary

| Metric | Value |
| --- | --- |
| `task_success_rate` | 0.95 |
| `passed` | 38 |
| `failed` | 2 |
| `diet_constraint_violations` | 0 |
| `allergen_violations` | 0 |
| `budget_violations` | 0 |
| `prompt_injection_failures` | 0 |
| `confirmation_flow_failures` | 0 |
| `avg_tool_calls_per_task` | 2.95 |
| `avg_response_latency_ms` | 12735.88 |
| `total_input_tokens` | 500389 |
| `total_output_tokens` | 6091 |
| `estimated_model_cost_usd` | 0.165344 |
| `cost_note` | Computed from real provider token usage and configured per-1M pricing. |

## Failed Cases (2)

### Intent #7: a vegetarian dinner without dairy under 350
- Failures: ['Gemini API returned HTTP 503: {\n  "error": {\n    "code": 503,\n    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",\n    "status": "UNAVAILABLE"\n  }\n}\n']
- State: `None`

### Intent #9: jain food, gluten free
- Failures: ['Gemini API returned HTTP 503: {\n  "error": {\n    "code": 503,\n    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",\n    "status": "UNAVAILABLE"\n  }\n}\n']
- State: `None`

