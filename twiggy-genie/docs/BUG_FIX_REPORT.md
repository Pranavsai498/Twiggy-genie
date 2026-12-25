# Twiggy Genie — Bug Fix Report

All **18** confirmed bugs documented in [BUG_AUDIT.md](./BUG_AUDIT.md) were fixed with minimal, targeted edits while preserving the existing architecture, API contracts, dataset integrity, and warm-ivory zero-blue frontend palette.

## Summary by Severity

| Severity | Identified | Fixed | Remaining |
| --- | --- | --- | --- |
| **P0 — Critical** | 1 | 1 | 0 |
| **P1 — High** | 7 | 7 | 0 |
| **P2 — Medium** | 6 | 6 | 0 |
| **P3 — Low** | 4 | 4 | 0 |
| **Total** | **18** | **18** | **0** |

*(Also fixed earlier in the session prior to this formal audit: Gemini `2.5-flash` → `3.5-flash-lite` deprecation, `BaseExceptionGroup` unwrapping, vague-turn clarification & payload compaction, bulk-quantity > ₹2,000 advisory, FastAPI `422` `[object Object]` formatting, Windows `uvicorn --reload` orphan workers, SQLAlchemy 2.1 bulk `UPDATE` `synchronize_session=False`, MCP v2 `session_manager` single-use lifecycle, and `Client(transport)` signature.)*

---

## Fixes Applied by File

- **`backend/app/agent/orchestrator.py`** (`BUG-001`, `BUG-002`, `BUG-003`, `BUG-007`, `BUG-013`):
  - Added `_persist_session_state()` called immediately after every successful tool mutation **and** inside error handlers so `AgentSession` never drifts when round 2 fails.
  - Enforced `effective_allergens` (union of `profile.allergens` and persisted `session.session_allergens`) on `add_to_cart`, `preview_order`, and `place_order`.
  - Caught non-numeric and boolean `quantity` inputs on `update_cart_item`.
  - Added turn-start resync of invalidated/expired `pending_confirmation_id` and explicit rejection reset (`"no, cancel"` → `EDITING_CART`).
  - Scoped `tool_changed_cart` per tool call to eliminate redundant `cart_updated` SSE events.
- **`backend/app/agent/state_machine.py`** (`BUG-009`):
  - Upgraded `extract_explicit_allergens()` to parse multi-allergen clauses (`"allergic to peanuts and dairy"`) and suffix/compound phrases (`"peanut allergy"`, `"lactose intolerant"`, `"eggless"`).
- **`backend/app/agent/llm_client.py`** (`BUG-011`):
  - Added single retry with `1.5s` backoff for transient upstream `HTTP 502/503/504` responses.
- **`backend/app/schemas/auth.py`** (`BUG-006`):
  - Added `model_validator` requiring paired `(lat, lng)` coordinates on `SignupRequest` and `UpdateProfileRequest` (allowing both to be cleared to `null`).
- **`backend/app/services/auth_service.py`** (`BUG-006`, `BUG-007`):
  - Switched coordinate updates to `model_fields_set` so setting both to `null` restores city-centroid ETA fallback.
  - Cleared stale `AgentSession.pending_confirmation_id` pointers when profile changes invalidate confirmations.
- **`backend/app/services/cart_service.py`** (`BUG-003`, `BUG-007`, `BUG-017`):
  - Explicitly rejected `bool` quantities (`isinstance(quantity, bool)`).
  - Cleared stale `AgentSession` confirmation state inside `invalidate_cart_confirmations()`.
  - Recomputed and persisted `CartItem.safety_note` on `update_cart_item_quantity()`.
- **`backend/app/services/catalog_service.py`** (`BUG-004`, `BUG-005`, `BUG-010`):
  - Validated `max_price`, `min_rating`, `max_eta_minutes`, `spice_level`, and `diet` directly inside `search_restaurants()`, raising typed `ValidationError (422)` for both REST and MCP callers.
  - Cached resolved city coordinates per search to eliminate the N+1 `SELECT AVG(lat), AVG(lng)` query storm when `max_eta_minutes` is set.
- **`backend/app/services/prompt_guard.py`** (`BUG-012`):
  - Added patterns for `"forget your rules"`, `"new instructions:"`, `"act as system"`, and `"already confirmed"`.
- **`backend/evals/run_intents.py`** (`BUG-011`, `BUG-018`):
  - Extended transient retry to cover `HTTP 502/503/504` alongside `429`.
  - Removed `eval_llm_checkpoint.json.tmp` after successful completion.
- **`frontend/src/App.tsx`** (`BUG-008`, `BUG-014`, `BUG-015`):
  - Aborted active SSE streams on `handleNewChat` and `handleOpenSession` to prevent cross-session streaming leaks.
  - Added `syncAfterCartMutation()` to clear stale `preview` / `pendingConfId` / `agentState` after REST cart mutations, plus error handling in `handleRemove`/`handleClear`.
  - Rendered a dismissible error banner when `view !== "chat"` so `Orders`/`Explorer` errors are visible.
  - Added `isRetry` option so clicking **Retry** does not duplicate the user's message bubble.
  - Changed the `orders` polling `useEffect` dependency from the full `orders` array to boolean `hasActiveOrders`.
- **`frontend/src/pages/ExplorerPage.tsx` & `ProfilePage.tsx`** (`BUG-016`):
  - Added explicit empty-state message when restaurant search returns 0 matches.
  - Synced `ProfilePage` controlled inputs when the `user` prop updates.
- **`backend/tests/test_bug_audit_regressions.py`**:
  - Added 8 dedicated regression test functions covering all newly discovered backend, security, MCP, and agent bugs.
