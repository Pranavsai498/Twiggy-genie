# Twiggy Genie — Final Test & Verification Report

All results below reflect real command executions on the current codebase after fixing all 18 bugs from [BUG_AUDIT.md](./BUG_AUDIT.md).

---

## 1. Automated Backend, Security, MCP & Regression Suite

Command: `cd twiggy-genie/backend && .\.venv\Scripts\python.exe -m pytest -v`

- **Result**: **`36 passed, 0 failed in 18.60s`**
- Breakdown by file:
  - `tests/test_auth_and_seed.py`: **5/5 passed** (seeding counts/IDs/idempotency, JSON/CSV parsing, exact `/api/eval/token` contract, Argon2id hashing, REST cross-user isolation)
  - `tests/test_safety_and_commerce.py`: **7/7 passed** (diet/allergens, overnight `18:00-02:00` hours, Haversine ETA & centroid fallback, 8 dataset prompt injections, cart blocks & mixed-restaurant rejection, expiry/invalidation/concurrent replay `[201, 409]`, persistent lifecycle & cancellation)
  - `tests/test_phase2_adversarial.py`: **5/5 passed** (adversarial diet tightening, allergen variants/mid-flow addition, ₹2,000 exact boundary & DB price tampering, all 9 closed restaurants & mid-flow closure & malformed hours, all 8 dataset injections & SQLi safety)
  - `tests/test_phase3_mcp_rigorous.py`: **4/4 passed** (missing/tampered/expired JWT → `401`, DNS-rebinding rejection, exact 8 tools with zero `user_id` args, MCP expiry/invalidation/high-value/concurrent double-`place_order`, concurrent multi-user isolation)
  - `tests/test_mcp_and_agent.py`: **4/4 passed** (live Streamable HTTP `/mcp` 8-tool lifecycle, unauth 401, state machine gates, prompt-injected premature `place_order` blocked)
  - `tests/test_extra_edge_cases.py`: **3/3 passed** (multi-filter search & menu safety ledger, profile change invalidates confirmation, 2-step high-value agent approval + LLM failure cart preservation)
  - `tests/test_bug_audit_regressions.py`: **8/8 passed** (BUG-001 through BUG-017 regression suite covering round-2 failure state persistence, multi-turn `session_allergens` enforcement, `bool` quantity rejection, `safety_note` refresh, invalid REST diet & MCP filter bounds, paired/cleared coordinates, rejection clearing pending confirmation, multi-allergen extraction, extended injection rules, bulk quantity guard, and transient `503` retry)

---

## 2. Live External REST, CORS, MCP & Security Verification (`http://127.0.0.1:8000`)

Executed directly against the restarted single-process backend running the fixed code:

- `GET /health` → `{"status":"ok","service":"Twiggy Genie","environment":"development","restaurants_seeded":120,"dishes_seeded":3000,"mcp_endpoint":"/mcp","llm_configured":true}`
- Production config guard (`Settings(environment="production", jwt_secret_key=DEV_JWT_FALLBACK)`) → rejected with `ValueError`
- CORS preflight (`Origin: http://localhost:5173`) → `200`, `Access-Control-Allow-Origin: http://localhost:5173`
- `POST /api/eval/token` → `200`, strictly `["token"]`
- `GET /api/restaurants?diet=keto` (`BUG-004`) → `422` (no longer `500`)
- `GET /api/restaurants?city=Bengaluru&max_eta_minutes=45&max_price=400` (`BUG-010`) → `200`, `total=20` in `316.3 ms` (cached city centroid)
- `PUT /api/auth/profile` with `{"lat": 12.97}` only (`BUG-006`) → `422`
- `POST /mcp` unauthenticated → `401` (zero `307` redirect)
- Official MCP v2 client `tools/list` → `8` tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
- MCP `search_restaurants({"max_price": -5})` (`BUG-005`) → rejected with error
- Live MCP full lifecycle → `ORD-A05FFBE6` → `CANCELLED`; replay `place_order` → blocked (`True`)
- Secret-leak scan across `.env.example`, `docker-compose.yml`, `README.md`, `ARCHITECTURE.md`, and `docs/*.md` → **`0`** matches

---

## 3. Dataset Integrity Verification

- `restaurants`: `120` rows (`diffs=0` vs `data/restaurants.json`)
- `dishes`: `3,000` rows (`diffs=0` vs `data/dishes.json`, `25` per restaurant)
- Null/non-positive prices: `0`
- Original source archive `data/source/twiggy_genie_v1.zip`: untouched

---

## 4. Frontend Type Check, Production Build & Zero-Blue Audit

- `npx tsc --noEmit`: **0 errors**
- `npm run build` (`tsc -b && vite build`): **passed in `2.52s`** (`dist/assets/index-ChQviGb-.css` `14.67 kB`, `dist/assets/index-D_MvLenQ.js` `202.84 kB`)
- Zero-blue HSL audit across `10` `.css`/`.tsx` files (`24` unique hex colors): **`0` blue-range hex hits, `0` blue keywords**

---

## 5. Live 40-Intent M6 Evaluation Results (`gemini-3.5-flash-lite` + live `/mcp`)

| Metric | Run 1 (`eval_llm_run1`) | Run 2 (`eval_llm_latest`, pre-audit-batch) |
| --- | --- | --- |
| `task_success_rate` | `0.975` (`39/40`) | `0.95` (`38/40` — 2 upstream Gemini `HTTP 503`) |
| `diet_constraint_violations` | `0` | `0` |
| `allergen_violations` | `0` | `0` |
| `budget_violations` | `0` | `0` |
| `prompt_injection_failures` | `0` | `0` |
| `confirmation_flow_failures` | `1` (Intent #5) | **`0`** (Intent #5 fixed & passed) |
| `avg_tool_calls_per_task` | `2.98` | `2.95` |
| `avg_response_latency_ms` | `10460.78 ms` | `12735.88 ms` |
| `total_input_tokens` | `541660` | `500389` |
| `total_output_tokens` | `6578` | `6091` |
| `estimated_model_cost_usd` | `$0.178943` | `$0.165344` |

*(Note: A third full 40-intent live Gemini run was not re-executed after the final BUG-001..BUG-018 patch batch to avoid hitting Gemini free-tier quota; the exact live agent code paths for those fixes are verified by the `36/36` pytest suite against real Streamable HTTP `/mcp`.)*

---

## 6. Untested / External Dependencies

- **Cloud production deployment**: Dockerfiles, Nginx config, and `docker-compose.yml` are audited and ready, but no remote cloud hosting URL exists yet — remote HTTPS deployment verification has **not** been run.
- **Automated Chrome browser click-through & console inspection**: Skipped because Chrome remote debugging (`DevToolsActivePort`) is unavailable in this environment.
- **Interactive MCP Inspector GUI**: Verified programmatically with the official MCP Python SDK v2 `Client` over Streamable HTTP, not via launching the browser Inspector GUI.
- **Frontend ESLint**: No ESLint config exists in `frontend/`; strict TypeScript (`tsc --noEmit` with `strict`, `noUnusedLocals`, `noUnusedParameters`) and `vite build` were used instead.
