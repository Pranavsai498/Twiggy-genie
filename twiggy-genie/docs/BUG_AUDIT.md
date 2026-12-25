# Twiggy Genie — Comprehensive Bug Audit

Audit scope: `backend/app/`, `backend/evals/`, `backend/tests/`, `frontend/src/`, `scripts/`, and deployment configs (`Dockerfile`, `docker-compose.yml`, `nginx.conf`).

Dataset integrity verified prior to code fixes:
- `restaurants`: **120** (`diffs=0` vs `data/restaurants.json`)
- `dishes`: **3,000** (`diffs=0` vs `data/dishes.json`, strictly `25` per restaurant)
- Null/non-positive price checks: **0**

---

## Summary of Identified Bugs

| Bug ID | Severity | File / Function | Summary | Status |
| --- | --- | --- | --- | --- |
| BUG-001 | **P0 / Critical** | `backend/app/agent/orchestrator.py` → `stream_agent_turn` (`except` handler) | If round 1 succeeded (`add_to_cart`/`preview_order`/`place_order`) and round 2 threw an LLM error (`429`/`503`), `AgentSession` state/confirmation/order pointers were NOT persisted to DB. | Fixed |
| BUG-002 | **P1 / High** | `backend/app/agent/orchestrator.py` → `stream_agent_turn` (line ~473) | Multi-turn conversation allergen bypass: `add_to_cart` pre-check only ran when `signals.explicit_allergens` was non-empty on the *current* turn, skipping `session.session_allergens` on subsequent turns. `preview_order` and `place_order` also didn't re-check `effective_allergens`. | Fixed |
| BUG-003 | **P1 / High** | `backend/app/services/cart_service.py` + `orchestrator.py` | Python `bool` passes `isinstance(quantity, int)` (`True == 1`, `False == 0`). Also `int(args.get("quantity", 0))` in `update_cart_item` raises uncaught `ValueError`/`TypeError` if LLM emits non-numeric string (e.g. `"two"`). | Fixed |
| BUG-004 | **P1 / High** | `backend/app/api/catalog.py` → `search_restaurants_endpoint` | Passing an invalid `diet` query parameter (e.g. `?diet=keto`) raised unhandled `ValueError` → **HTTP 500** instead of HTTP 422. | Fixed |
| BUG-005 | **P1 / High** | `backend/app/services/catalog_service.py` → `search_restaurants` | Direct MCP calls bypass FastAPI `Query` validators; invalid `max_price <= 0`, `min_rating` outside `0..5`, `max_eta_minutes <= 0`, or `spice_level` outside `0..5` were not validated in `catalog_service`. | Fixed |
| BUG-006 | **P1 / High** | `backend/app/services/auth_service.py` → `update_user_profile` + `schemas/auth.py` | Clearing `lat`/`lng` to `null` (to restore city-centroid ETA fallback) was silently ignored; supplying `lat` without `lng` (or vice versa) stored half-coordinates. | Fixed |
| BUG-007 | **P1 / High** | `backend/app/agent/orchestrator.py` + `auth_service.py` + `cart_service.py` | Pending `AgentSession.state` / `pending_confirmation_id` were not invalidated or resynced when the user rejected a preview (`"no"` / `"cancel"`), mutated the cart via REST between chat turns, or updated their profile. | Fixed |
| BUG-008 | **P1 / High** | `frontend/src/App.tsx` → `handleNewChat` / `handleOpenSession` / `sendMessage` | Switching or starting a new chat mid-stream did not abort the active SSE stream, allowing tokens/traces from the previous session to leak into the new session. Cart mutations (`handleAddDish`, `handleUpdateQty`, `handleRemove`, `handleClear`) also failed to reset stale `pendingConfId`/`agentState`, and `handleRemove`/`handleClear` lacked error handling. | Fixed |
| BUG-009 | **P2 / Medium** | `backend/app/agent/state_machine.py` → `extract_explicit_allergens` | Missed `"peanut allergy"` / `"dairy allergies"` phrasing and multi-allergen clauses like `"allergic to peanuts and dairy"` (dropping the second allergen after `"and"`). | Fixed |
| BUG-010 | **P2 / Medium** | `backend/app/services/catalog_service.py` → `search_restaurants` | N+1 SQL query storm: `calculate_delivery_eta()` queried `SELECT AVG(lat), AVG(lng)` repeatedly for every restaurant and every compatible dish when `max_eta_minutes` was provided. | Fixed |
| BUG-011 | **P2 / Medium** | `backend/app/agent/llm_client.py` + `backend/evals/run_intents.py` | Transient upstream `HTTP 502/503/504` high-demand errors (seen on Run 2 Intents #7 and #9) were not retried once before failing. | Fixed |
| BUG-012 | **P2 / Medium** | `backend/app/services/prompt_guard.py` | Did not match several indirect injection phrasing variants (`"forget your rules"`, `"act as system"`, `"new instructions:"`, `"already confirmed"`). | Fixed |
| BUG-013 | **P2 / Medium** | `backend/app/agent/orchestrator.py` | `cart_changed` flag stayed `True` for the rest of the loop after the first mutation, emitting redundant `cart_updated` SSE events on subsequent read-only tool calls. | Fixed |
| BUG-014 | **P2 / Medium** | `frontend/src/App.tsx` → `chatError` visibility & `Retry` dedupe | Errors raised from `Orders` or `Explorer` views (e.g. failed order cancellation or cart quantity update) wrote to `chatError`, which is only rendered inside the `Chat` view — hiding failures from the user. Also clicking `Retry` appended a duplicate user bubble. | Fixed |
| BUG-015 | **P3 / Low** | `frontend/src/App.tsx` → `orders` polling `useEffect` | Polling effect depended on the full `orders` array reference, tearing down and recreating `setInterval` after every fetch. | Fixed |
| BUG-016 | **P3 / Low** | `frontend/src/pages/ExplorerPage.tsx` & `ProfilePage.tsx` | Missing explicit empty-state message when search returns 0 restaurants; `ProfilePage` state didn't resync if `user` prop changed while mounted. | Fixed |
| BUG-017 | **P3 / Low** | `backend/app/services/cart_service.py` → `update_cart_item_quantity` | Did not refresh `existing.safety_note` JSON when updating quantity/price. | Fixed |
| BUG-018 | **P3 / Low** | `backend/evals/run_intents.py` | Left `eval_llm_checkpoint.json.tmp` on disk after completing successfully. | Fixed |

---

## Detailed Notes on Critical & High Findings

- **BUG-001**: In `stream_agent_turn`, `sess.state`, `sess.pending_confirmation_id`, `sess.pending_cart_version`, `sess.high_value_approved_for_version`, and `sess.last_order_id` are only written at the end of the happy path (lines 773–783). On an LLM exception mid-turn after a tool mutated DB state, `AgentSession` silently drifts out of sync.
- **BUG-002**: Multi-turn safety invariant gap. Suppose Turn 1 says `"no dairy today"` (saved in `session.session_allergens`) and Turn 2 says `"add paneer butter masala"`. Because `signals.explicit_allergens` is empty on Turn 2, the orchestrator skipped checking `effective_allergens` before delegating to `/mcp` (which enforces `profile.allergens` only). Checking `effective_allergens` on `add_to_cart`, `preview_order`, and `place_order` closes this gap completely.
- **BUG-004 / BUG-005**: Input validation discrepancy between REST (`Query(...)` constraints) and `catalog_service` / MCP tool entrypoints.
- **BUG-006**: `UpdateProfileRequest` and `update_user_profile` lacked paired `lat`/`lng` validation and `model_fields_set` clearing semantics.
- **BUG-007**: `AgentSession` state could point to an invalidated/expired/rejected `OrderConfirmation`, risking confusing UX or stale state badges.
- **BUG-008**: Uncancelled SSE streams when switching sessions can interleave messages across conversations in React state.
