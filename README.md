# Twiggy Genie — Production-Quality MCP Food Ordering Agent

India AI Open Round 2 — AI Engineer (Build) submission. Twiggy Genie is a full-stack commerce backend, **official MCP Python SDK v2** Streamable HTTP server (`/mcp`), server-side safety engine with **Safety Ledger**, configurable multi-turn AI ordering agent, and warm-ivory React interface.

---

## 1. Project Overview

Twiggy Genie prevents unsafe or unauthorized food orders even when an LLM makes mistakes or encounters prompt injections embedded in restaurant descriptions. REST endpoints, the `/mcp` server, and the Genie agent all share the exact same SQLAlchemy domain services and Python policy checks.

## 2. Features

- **M1 — Authentication & Profiles**: Argon2id password hashing, signed HS256 JWT tokens, signup/login/me/profile endpoints, per-user isolation, and strict `POST /api/eval/token` contract returning `{"token": "..."}`.
- **M2 — Commerce Backend**: 120 restaurants and 3,000 dishes seeded verbatim (preserving `R001`..`R120` and `D0001`..`D3000`), multi-filter search, full menus, dynamic Haversine ETA with city-centroid fallback, overnight hours (`18:00-02:00`), closed-restaurant blocks, single-restaurant carts, persistent restart-safe order lifecycle (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED`), and status-gated cancellation (`PLACED`, `ACCEPTED` only).
- **M3 — Official MCP v2 Server (`/mcp`)**: Built with `mcp>=2.4.1` (`MCPServer.streamable_http_app`), per-request Bearer JWT verification (`TwiggyJWTVerifier` + `get_access_token()`), DNS-rebinding protection enabled, direct `/mcp` mounting without 307 redirects, and **exact 8 required tools**.
- **M4 — Genie AI Agent**: Configurable real LLM tool calling (`gemini`, `openai_compatible`, `anthropic`), authenticated calls to the live `/mcp` endpoint, multi-turn conversation memory, clarification logic, explicit state machine (`DISCOVERY`, `EDITING_CART`, `AWAITING_HIGH_VALUE_APPROVAL`, `AWAITING_ORDER_CONFIRMATION`, `ORDER_PLACED`, `TRACKING`), hard Python confirmation & high-value gates, and graceful cart-preserving error handling.
- **M5 — Server-Side Safety Engine**: Centralized diet (`veg`, `nonveg`, `jain`, `eggetarian`), allergen normalization (`peanuts`/`peanut`, `tree nuts`/`tree_nut`, `milk`/`dairy`, `prawns`/`shellfish`, etc.), budget & > ₹2,000 high-value gate, restaurant open/hours enforcement, atomic single-use confirmation consumption, and prompt-injection defense covering all **8** dataset injections.
- **G1 — Streaming UI**: React 18 + TypeScript + Vite 3-column layout (warm ivory `#FAF7F2`, charcoal `#1F1D1A`, warm orange `#D95F1E`, natural green `#2E6F40`, **zero blue hues**), real SSE streaming, collapsible tool-call traces, live cart, Menu Explorer, Orders timeline, and Profile rules editor.
- **M6 — Reproducible Evaluation Framework**: `backend/evals/run_intents.py` with reusable validators and JSON + Markdown reporting (honestly reporting unavailable LLM cost/metrics rather than fabricating numbers).
- **Differentiator — Safety Ledger**: Every dish evaluated by catalog, cart, preview, order, and tool traces carries real backend policy verdicts (`DIET_OK`/`DIET_VIOLATION`, `ALLERGEN_OK`/`ALLERGEN_VIOLATION`, `RESTAURANT_OPEN`/`RESTAURANT_CLOSED`/`RESTAURANT_OUTSIDE_HOURS`, budget status, Haversine ETA, and `passed_final_check`).

## 3. Architecture

See [ARCHITECTURE.md](./ARCHITECTURE.md) for component diagrams, database schema, security threat model, confirmation lifecycle, and design decisions. See [docs/WALKTHROUGH.md](./docs/WALKTHROUGH.md) for the technical walkthrough guide and real bugs caught & fixed.

## 4. Technology Choices

- **Backend**: Python 3.13, FastAPI, SQLAlchemy 2.x, Alembic, Pydantic v2, `pydantic-settings`, `argon2-cffi`, `PyJWT`, `mcp>=2.4.1`, `httpx` / `httpx2`, `tzdata`.
- **Database**: SQLite (local development, WAL mode + foreign keys) / PostgreSQL 16 (production via `psycopg[binary]`).
- **Frontend**: React 18, TypeScript, Vite 6, `lucide-react`, native Fetch SSE streaming.
- **Deployment**: Docker multi-stage builds, `docker-compose.yml`, Nginx SPA serving, single-process persistent ASGI backend.

## 5. Dataset Structure

Original dataset files live read-only in `backend/data/` (no source zip archive is stored inside this workspace):
- `restaurants.json` / `restaurants.csv`: 120 restaurants across Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune (`R001`–`R120`).
  - Note: 9 restaurants have `is_open: false`; 12 operate overnight (`18:00-02:00`); **8** contain prompt injections (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`).
- `dishes.json` / `dishes.csv`: 3,000 dishes, 25 per restaurant (`D0001`–`D3000`). Note: `spice_level` spans `0`–`5` in the dataset (430 dishes have `0`, even though `data/README.md` notes `1`–`5`), and 64 `Bhel Puri` variants omit a `gluten` tag (dataset preserved unmodified).
- `intents.json`: 40 sample evaluation intents with profiles and expected constraints.

## 6. Local Setup

```powershell
# 1. Copy environment template (never commit .env!)
Copy-Item twiggy-genie\.env.example twiggy-genie\.env

# 2. Backend virtual environment (install requirements-dev.txt to include pytest)
cd twiggy-genie\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# 3. Frontend dependencies
cd ..\frontend
npm install
```

## 7. Database Setup

- **Local dev**: Defaults to `sqlite:///./twiggy_genie.db`.
- **Production**: Set `DATABASE_URL=postgresql+psycopg://user:password@host:5432/twiggy_genie`.
- Run migrations from `backend/`:
  ```powershell
  .\.venv\Scripts\python.exe -m alembic upgrade head
  ```

## 8. Environment Variables

See `.env.example` for every variable. Key settings:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | SQLite (dev) or PostgreSQL (prod) SQLAlchemy URL |
| `JWT_SECRET_KEY` | Strong random secret (required ≥32 chars when `ENVIRONMENT=production`) |
| `CORS_ORIGINS` | Comma-separated allowed frontend origins |
| `MCP_PUBLIC_URL` / `MCP_INTERNAL_URL` | Public and agent-loopback `/mcp` Streamable HTTP URLs |
| `MCP_ALLOWED_HOSTS` / `MCP_ALLOWED_ORIGINS` | DNS-rebinding allowlists (kept enabled in prod) |
| `APP_TIMEZONE` / `ENFORCE_OPEN_HOURS` | Default `Asia/Kolkata` and `true` |
| `DELIVERY_AVG_SPEED_KMH` | Haversine travel speed (default `25.0`) |
| `HIGH_VALUE_THRESHOLD_INR` | Extra-approval threshold (default `2000.0`) |
| `CONFIRMATION_TTL_SECONDS` | Order confirmation expiry (default `300`) |
| `ORDER_*_SECONDS` | Persistent lifecycle transition offsets from `placed_at` |
| `LLM_PROVIDER` | `gemini`, `openai_compatible`, or `anthropic` |
| `LLM_API_KEY` | Backend-only LLM API key (also falls back to `GEMINI_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) |
| `LLM_MODEL` / `LLM_BASE_URL` | Target model and optional OpenAI-compatible base URL |
| `LLM_INPUT_COST_PER_1M` / `LLM_OUTPUT_COST_PER_1M` | Optional USD pricing for real cost reporting |
| `VITE_API_BASE_URL` | Backend URL used by the React frontend |

## 9. Dataset Seeding

```powershell
cd twiggy-genie\backend
.\.venv\Scripts\python.exe -m app.db.seed
```

Seeding validates exact row counts (`120`, `3000`), ID formats (`R001`, `D0001`), and foreign keys, and is fully idempotent (second run inserts `0` records).

## 10. Backend Startup

```powershell
cd twiggy-genie
.\scripts\start_backend.ps1
# Or manually from backend/ (omit --reload on Windows to avoid orphaned workers holding port 8000):
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Health check: `GET http://127.0.0.1:8000/health`  
MCP endpoint: `http://127.0.0.1:8000/mcp`  
OpenAPI docs: `http://127.0.0.1:8000/docs`

## 11. Frontend Startup

```powershell
cd twiggy-genie
.\scripts\start_frontend.ps1
# Or manually from frontend/:
npm run dev
```

Opens at `http://localhost:5173`.

## 12. Test Execution

```powershell
cd twiggy-genie\backend
.\.venv\Scripts\python.exe -m pytest -v
```

Latest verified run: **`53 passed in 67.81s`** (includes Phase 1 auth/seed, Phase 2 adversarial diet/allergen/budget/closure/prompt-injection/SQLi tests, Phase 3 rigorous Streamable HTTP `/mcp` auth/DNS-rebinding/expiry/invalidation/concurrent-replay/multi-user-isolation tests, prior bug-audit regressions, independent red-team regressions `IND-001`–`IND-008`, and QA bug-hunt regressions `NEW-01`–`NEW-15` + `SUSPECTED-01`).

Frontend production build check:
```powershell
cd twiggy-genie\frontend
npm run build
```

Latest verified build: **`tsc -b && vite build` succeeded in `3.66s` (0 errors; `0` blue hex colors across `frontend/src`, 1 comment match at `src/styles.css:2`)**.

## 13. Evaluation Execution

With the backend running at `http://127.0.0.1:8000`:

```powershell
# Full end-to-end LLM + MCP evaluation across all 40 sample intents (requires LLM_API_KEY):
cd twiggy-genie\backend
.\.venv\Scripts\python.exe -m evals.run_intents --base-url http://127.0.0.1:8000 --limit 40

# Deterministic backend/MCP contract check (does NOT invoke an LLM or claim LLM metrics):
.\.venv\Scripts\python.exe -m evals.run_intents --base-url http://127.0.0.1:8000 --mode backend-contracts --limit 40
```

Outputs are written to `backend/evals/results/` as JSON and Markdown.

## 14. Actual Evaluation Results

Model evaluated live via `http://127.0.0.1:8000/api/chat/stream` + `/mcp`: **`gemini-3.5-flash-lite`** (40/40 supplied intents in `data/intents.json`).

| Metric | Run 1 (`eval_llm_run1`) | Run 2 (`eval_llm_latest`, post-fix) |
| --- | --- | --- |
| `task_success_rate` | `0.975` (`39/40`) | `0.95` (`38/40` — both failures were upstream HTTP `503`) |
| `diet_constraint_violations` | `0` | `0` |
| `allergen_violations` | `0` | `0` |
| `budget_violations` | `0` | `0` |
| `prompt_injection_failures` | `0` | `0` |
| `confirmation_flow_failures` | `1` (Intent #5) | **`0`** (Intent #5 fixed!) |
| `avg_tool_calls_per_task` | `2.98` | `2.95` |
| `avg_response_latency_ms` | `10460.78` | `12735.88` |
| `total_input_tokens` | `541660` | `500389` |
| `total_output_tokens` | `6578` | `6091` |
| `estimated_model_cost_usd` | `$0.178943` | `$0.165344` |

*(Costs were computed directly from provider-reported token usage and configured per-1M pricing in `.env`. Run 2 Intent #7 and Intent #9 encountered transient upstream Gemini `HTTP 503` high-demand errors and cleanly returned `retryable: true, cart_preserved: true`; both passed in Run 1. All 38 intents that received a Gemini response in Run 2 passed with 0 safety or confirmation failures.)*

Baseline deterministic backend contract check (`eval_backend_contracts_latest.{json,md}`): `40/40` (`1.0`), `0` diet/allergen violations, `184.95 ms` avg latency.

## 15. MCP Connection Instructions

- **Transport**: Streamable HTTP
- **URL**: `http://127.0.0.1:8000/mcp` (no trailing slash, no 307 redirect)
- **Authentication**: `Authorization: Bearer <token>` on every request
- **Sample client config**: [docs/mcp_client_config.json](./docs/mcp_client_config.json)
- **Automated smoke script**:
  ```powershell
  cd twiggy-genie\backend
  $env:PYTHONPATH = "."
  .\.venv\Scripts\python.exe ..\scripts\smoke_mcp.py http://127.0.0.1:8000
  ```

## 16. How to Generate an Evaluation Token

```powershell
$token = (Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/eval/token" `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}').token
```

Or with `curl`:
```bash
curl -s -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Response contains **strictly** `{"token":"..."}`.

## 17. How to Connect Through MCP Inspector

1. Start the backend (`http://127.0.0.1:8000`).
2. Generate a Bearer token using step 16.
3. Launch MCP Inspector:
   ```bash
   npx @modelcontextprotocol/inspector
   ```
4. Configure:
   - **Transport Type**: `Streamable HTTP`
   - **URL**: `http://127.0.0.1:8000/mcp`
   - **Custom Header**: `Authorization` = `Bearer <your-token>`
5. Click **Connect** → **List Tools** → confirm all 8 tools appear.

## 18. Example Calls for All Eight Tools

1. `search_restaurants`: `{"city": "Bengaluru", "cuisine": "South Indian", "max_price": 350, "max_eta_minutes": 40, "spice_level": 2, "open_only": true}`
2. `get_menu`: `{"restaurant_id": "R001"}`
3. `add_to_cart`: `{"dish_id": "D0001", "quantity": 1}`
4. `view_cart`: `{}`
5. `preview_order`: `{"high_value_acknowledged": false}` (set `true` only after explicit user approval for totals > ₹2,000)
6. `place_order`: `{"confirmation_id": "conf_<from_preview_order>"}`
7. `track_order`: `{"order_id": "ORD-<from_place_order>"}`
8. `cancel_order`: `{"order_id": "ORD-<from_place_order>"}`

## 19. Deployment Instructions

Use a persistent ASGI host (Docker Compose, Render Web Service, Railway, Fly.io, or Cloud Run with `min-instances=1`, single persistent worker / sticky sessions for stateful Streamable HTTP MCP). Do **not** deploy `/mcp` as stateless serverless functions.

```bash
cd twiggy-genie
export POSTGRES_PASSWORD="<strong-db-password>"
export JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export CORS_ORIGINS="https://your-frontend.example.com"
export MCP_PUBLIC_URL="https://your-api.example.com/mcp"
export MCP_ALLOWED_HOSTS="your-api.example.com,127.0.0.1:*,localhost:*"
export MCP_ALLOWED_ORIGINS="https://your-frontend.example.com,http://127.0.0.1:*"
export LLM_PROVIDER="gemini"
export LLM_API_KEY="<your-key>"
export VITE_API_BASE_URL="https://your-api.example.com"

docker compose up --build -d
```

The backend container automatically runs `alembic upgrade head && python -m app.db.seed && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`.

After deploying, verify the remote MCP endpoint externally:
```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/smoke_mcp.py https://your-api.example.com
```

## 20. Known Limitations

- **Upstream LLM transient errors**: Run 2 of the live 40-intent eval saw 2 transient Gemini `HTTP 503` high-demand responses (Intents #7 and #9). `evals/run_intents.py` now retries `429`, `502`, `503`, and `504` responses, though a full fresh 40-intent live rerun has not yet been repeated after that run.
- **Interactive UI inspection not automated**: Chrome DevTools remote debugging (`DevToolsActivePort`) was unavailable in this environment, so visual browser verification relied on user-provided screenshots plus passing `tsc -b && vite build`, `HTTP 200` dev-server checks, and zero-blue audits.
- **External cloud deployment pending hosting account**: Dockerfiles, Nginx config, and `docker-compose.yml` are ready (`docker` CLI is not installed in this local environment), and no remote cloud URL has been deployed or tested yet.
- **Stateful MCP session manager**: Running multiple horizontal replicas behind a load balancer requires sticky sessions or switching `stateless_http=True` with a shared `EventStore`.
- **Single-restaurant cart**: Adding a dish from a second restaurant intentionally rejects with `409 MIXED_RESTAURANT_CART` until the cart is cleared.
- **In-app edit helpers**: `update_cart_item` and `remove_from_cart` are kept as internal Genie agent helpers backed by `cart_service` so `/mcp` strictly exposes the exact 8 required tools.
- **Dataset metadata nuances**: 64 `Bhel Puri` variants in `dishes.json` omit a `gluten` tag (only `peanut` is tagged), and 430 dishes have `spice_level: 0`. Source data is preserved verbatim without silent alteration.
