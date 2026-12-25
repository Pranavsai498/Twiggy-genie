import { useCallback, useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  ClipboardList,
  LogOut,
  Menu,
  MessageSquare,
  Plus,
  RotateCcw,
  Send,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Square,
  User as UserIcon,
  UtensilsCrossed,
} from "lucide-react";
import { CartPanel } from "./components/CartPanel";
import { ToolTraceCard } from "./components/ToolTraceCard";
import { AuthPage } from "./pages/AuthPage";
import { ExplorerPage } from "./pages/ExplorerPage";
import { OrdersPage } from "./pages/OrdersPage";
import { ProfilePage } from "./pages/ProfilePage";
import { api, getStoredToken, setStoredToken, streamChat } from "./services/api";
import type {
  AgentMessage,
  AgentSession,
  CartResponse,
  HealthResponse,
  OrderPreviewResponse,
  OrderResponse,
  ToolTrace,
  User,
} from "./types/api";

type View = "chat" | "explorer" | "orders" | "profile";

const SUGGESTED_PROMPTS = [
  {
    tag: "Constraint Search",
    text: "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts.",
  },
  {
    tag: "Dietary Safety",
    text: "Find me a light Jain lunch.",
  },
  {
    tag: "Allergen Check",
    text: "I want prawn curry please.",
  },
  {
    tag: "Clarification",
    text: "Something nice",
  },
];

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [view, setView] = useState<View>("chat");

  const [cart, setCart] = useState<CartResponse | null>(null);
  const [preview, setPreview] = useState<OrderPreviewResponse | null>(null);
  const [orders, setOrders] = useState<OrderResponse[]>([]);
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [cartBusy, setCartBusy] = useState(false);

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [agentState, setAgentState] = useState("DISCOVERY");
  const [pendingConfId, setPendingConfId] = useState<string | null>(null);
  const [messages, setMessages] = useState<AgentMessage[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [liveTraces, setLiveTraces] = useState<ToolTrace[]>([]);
  const [liveReply, setLiveReply] = useState("");
  const [chatError, setChatError] = useState<string | null>(null);
  const [lastPrompt, setLastPrompt] = useState<string | null>(null);

  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [mobileCartOpen, setMobileCartOpen] = useState(false);

  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const refreshCommerce = useCallback(async () => {
    try {
      const [c, o, s] = await Promise.all([api.getCart(), api.listOrders(), api.listSessions()]);
      setCart(c);
      setOrders(o);
      setSessions(s);
    } catch {
      // Ignore transient errors during refresh
    }
  }, []);

  useEffect(() => {
    api.health().then(setHealth).catch(() => {});
    const token = getStoredToken();
    if (!token) {
      setAuthChecked(true);
      return;
    }
    api
      .me()
      .then((u) => {
        setUser(u);
      })
      .catch(() => {
        setStoredToken(null);
      })
      .finally(() => {
        setAuthChecked(true);
      });
  }, []);

  useEffect(() => {
    if (user) {
      void refreshCommerce();
    }
  }, [user, refreshCommerce]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, liveTraces, liveReply]);

  const hasActiveOrders = orders.some(
    (o) => o.status !== "DELIVERED" && o.status !== "CANCELLED",
  );

  // Auto-refresh active orders while viewing Orders tab so persistent transitions appear live.
  useEffect(() => {
    if (!user || view !== "orders" || !hasActiveOrders) return;
    const timer = window.setInterval(() => {
      void api.listOrders().then(setOrders).catch(() => {});
    }, 10000);
    return () => window.clearInterval(timer);
  }, [user, view, hasActiveOrders]);

  // Allow Escape key to close mobile drawers for keyboard accessibility.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setMobileNavOpen(false);
        setMobileCartOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const handleLogout = () => {
    abortRef.current?.abort();
    setStoredToken(null);
    setUser(null);
    setCart(null);
    setPreview(null);
    setOrders([]);
    setSessions([]);
    setMessages([]);
    setSessionId(null);
    setAgentState("DISCOVERY");
    setPendingConfId(null);
  };

  const handleOpenSession = async (sid: string) => {
    // Abort any active stream so tokens from a previous session cannot leak into the opened chat.
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
    try {
      const full = await api.getSession(sid);
      setSessionId(full.id);
      setAgentState(full.state);
      setPendingConfId(full.pending_confirmation_id);
      setMessages(full.messages || []);
      setLiveReply("");
      setLiveTraces([]);
      setChatError(null);
      setView("chat");
      setMobileNavOpen(false);
    } catch {
      setChatError("Could not load that conversation.");
    }
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
  };

  const handleNewChat = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
    setSessionId(null);
    setMessages([]);
    setLiveTraces([]);
    setLiveReply("");
    setChatError(null);
    setAgentState("DISCOVERY");
    setPendingConfId(null);
    setView("chat");
  };

  const sendMessage = async (textOverride?: string, options?: { isRetry?: boolean }) => {
    const content = (textOverride ?? input).trim();
    if (!content || streaming) return;

    setInput("");
    setChatError(null);
    setLastPrompt(content);
    setStreaming(true);
    setLiveTraces([]);
    setLiveReply("");
    setView("chat");

    if (!options?.isRetry) {
      const userMsg: AgentMessage = {
        id: `local-u-${Date.now()}`,
        role: "user",
        content,
        created_at: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, userMsg]);
    }

    let accumulatedText = "";
    let finalTraces: ToolTrace[] = [];

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat(content, sessionId, {
        onSession: (s) => {
          setSessionId(s.session_id);
          setAgentState(s.state);
        },
        onToolStart: (t) => {
          setLiveTraces((prev) => [...prev, t]);
        },
        onToolEnd: (t) => {
          setLiveTraces((prev) => prev.map((existing) => (existing.id === t.id ? t : existing)));
          finalTraces = [...finalTraces.filter((x) => x.id !== t.id), t];
        },
        onToken: (delta) => {
          accumulatedText += delta;
          setLiveReply(accumulatedText);
        },
        onCartUpdated: (updatedCart) => {
          setCart(updatedCart);
          setPreview(null);
        },
        onState: (st) => {
          setAgentState(st.state);
          setPendingConfId(st.pending_confirmation_id);
        },
        onDone: (done) => {
          setSessionId(done.session_id);
          setAgentState(done.state);
          setPendingConfId(done.pending_confirmation_id);
          if (done.cart) setCart(done.cart);
          setMessages((prev) => [
            ...prev,
            {
              id: `local-a-${Date.now()}`,
              role: "assistant",
              content: done.reply,
              tool_traces: done.tool_traces,
              state_after: done.state,
              created_at: new Date().toISOString(),
            },
          ]);
          setLiveReply("");
          setLiveTraces([]);
          void refreshCommerce();
        },
        onError: (err) => {
          setChatError(`${err.message}${err.cart_preserved ? " (Your cart is safe.)" : ""}`);
        },
      }, controller.signal);
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setChatError(err instanceof Error ? err.message : "Streaming connection failed.");
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
    }
  };

  const syncAfterCartMutation = (updatedCart: CartResponse) => {
    setCart(updatedCart);
    setPreview(null);
    setPendingConfId(null);
    setAgentState(updatedCart.items.length > 0 ? "EDITING_CART" : "DISCOVERY");
  };

  // Direct commerce cart handlers (shared backend endpoints)
  const handleAddDish = async (dishId: string, quantity = 1) => {
    setCartBusy(true);
    try {
      const res = await api.addToCart(dishId, quantity);
      syncAfterCartMutation(res.cart);
    } finally {
      setCartBusy(false);
    }
  };

  const handleUpdateQty = async (dishId: string, quantity: number) => {
    setCartBusy(true);
    try {
      const res = await api.updateCartItem(dishId, quantity);
      syncAfterCartMutation(res.cart);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Could not update quantity.");
      void refreshCommerce();
    } finally {
      setCartBusy(false);
    }
  };

  const handleRemove = async (dishId: string) => {
    setCartBusy(true);
    try {
      const res = await api.removeCartItem(dishId);
      syncAfterCartMutation(res.cart);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Could not remove item from cart.");
      void refreshCommerce();
    } finally {
      setCartBusy(false);
    }
  };

  const handleClear = async () => {
    setCartBusy(true);
    try {
      const res = await api.clearCart();
      syncAfterCartMutation(res.cart);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Could not clear cart.");
    } finally {
      setCartBusy(false);
    }
  };

  const handlePreviewOrder = async (highValueAcknowledged: boolean) => {
    setCartBusy(true);
    setChatError(null);
    try {
      const res = await api.previewOrder(highValueAcknowledged);
      setPreview(res);
      setPendingConfId(res.confirmation_id);
      setAgentState(
        res.status === "HIGH_VALUE_APPROVAL_REQUIRED"
          ? "AWAITING_HIGH_VALUE_APPROVAL"
          : "AWAITING_ORDER_CONFIRMATION",
      );
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Order preview blocked by safety engine.");
    } finally {
      setCartBusy(false);
    }
  };

  const handleCancelPreview = async () => {
    setCartBusy(true);
    try {
      const res = await api.cancelPreview();
      setPreview(null);
      setPendingConfId(null);
      setAgentState(res.state);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Could not cancel preview.");
    } finally {
      setCartBusy(false);
    }
  };

  const handlePlaceOrder = async (confirmationId: string) => {
    setCartBusy(true);
    setChatError(null);
    try {
      const order = await api.placeOrder(confirmationId);
      setPreview(null);
      setPendingConfId(null);
      setAgentState("ORDER_PLACED");
      await refreshCommerce();
      setView("orders");
      setMessages((prev) => [
        ...prev,
        {
          id: `sys-ord-${Date.now()}`,
          role: "assistant",
          content: `Order ${order.id} placed at ${order.restaurant_name} for ₹${order.subtotal.toFixed(0)} (ETA ${order.eta_minutes} mins).`,
          state_after: "ORDER_PLACED",
          created_at: new Date().toISOString(),
        },
      ]);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Order placement failed.");
    } finally {
      setCartBusy(false);
    }
  };

  const handleCancelOrder = async (orderId: string) => {
    try {
      await api.cancelOrder(orderId, "Cancelled from order history.");
      await refreshCommerce();
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Could not cancel order.");
    }
  };

  if (!authChecked) {
    return (
      <div className="auth-shell">
        <div style={{ color: "var(--text-muted)", fontWeight: 600 }}>Loading Twiggy Genie...</div>
      </div>
    );
  }

  if (!user) {
    return <AuthPage onAuthenticated={(u) => setUser(u)} />;
  }

  const awaitingState =
    agentState === "AWAITING_ORDER_CONFIRMATION" || agentState === "AWAITING_HIGH_VALUE_APPROVAL";

  return (
    <div className="app-shell">
      {(mobileNavOpen || mobileCartOpen) && (
        <div
          className="mobile-backdrop"
          aria-hidden="true"
          onClick={() => {
            setMobileNavOpen(false);
            setMobileCartOpen(false);
          }}
        />
      )}

      {/* Mobile Header */}
      <div className="mobile-bar">
        <button type="button" className="btn btn-secondary btn-icon" onClick={() => setMobileNavOpen(true)} aria-label="Menu">
          <Menu size={16} />
        </button>
        <div style={{ fontFamily: "var(--font-display)", fontSize: 19 }}>Twiggy Genie</div>
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => setMobileCartOpen(true)}>
          <ShoppingBag size={14} /> {cart?.item_count || 0}
        </button>
      </div>

      {/* LEFT SIDEBAR */}
      <aside className={`sidebar ${mobileNavOpen ? "mobile-open" : ""}`}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div className="brand">
            <div className="brand-mark">
              <Sparkles size={18} />
            </div>
            <div>
              <div className="brand-title">Twiggy Genie</div>
              <div className="brand-sub">MCP v2 · Safety-First</div>
            </div>
          </div>
          {mobileNavOpen && (
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => setMobileNavOpen(false)}>
              Close
            </button>
          )}
        </div>

        <button type="button" className="btn btn-primary" onClick={handleNewChat}>
          <Plus size={15} /> New Order Chat
        </button>

        <nav className="nav-group" aria-label="Navigation">
          <button
            type="button"
            className={`nav-btn ${view === "chat" ? "active" : ""}`}
            onClick={() => {
              setView("chat");
              setMobileNavOpen(false);
            }}
          >
            <MessageSquare size={16} /> Genie Chat
          </button>
          <button
            type="button"
            className={`nav-btn ${view === "explorer" ? "active" : ""}`}
            onClick={() => {
              setView("explorer");
              setMobileNavOpen(false);
            }}
          >
            <UtensilsCrossed size={16} /> Menu Explorer
          </button>
          <button
            type="button"
            className={`nav-btn ${view === "orders" ? "active" : ""}`}
            onClick={() => {
              setView("orders");
              void refreshCommerce();
              setMobileNavOpen(false);
            }}
          >
            <ClipboardList size={16} /> Orders ({orders.length})
          </button>
          <button
            type="button"
            className={`nav-btn ${view === "profile" ? "active" : ""}`}
            onClick={() => {
              setView("profile");
              setMobileNavOpen(false);
            }}
          >
            <UserIcon size={16} /> Profile & Rules
          </button>
        </nav>

        <div className="sidebar-card">
          <div className="sidebar-label">
            <span>Active Profile</span>
            {user.is_eval && <span className="chip accent">Eval</span>}
          </div>
          <div style={{ fontWeight: 700, fontSize: 13.5 }}>{user.full_name}</div>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 8 }}>{user.profile.city}</div>
          <div className="chip-row">
            <span className="chip safe">
              <ShieldCheck size={11} /> {user.profile.diet}
            </span>
            {user.profile.default_budget && (
              <span className="chip accent">≤ ₹{user.profile.default_budget}</span>
            )}
            {user.profile.allergens.map((al) => (
              <span key={al} className="chip danger">
                no {al}
              </span>
            ))}
          </div>
        </div>

        {sessions.length > 0 && (
          <div className="sidebar-card">
            <div className="sidebar-label">Saved Chats</div>
            <div className="history-list">
              {sessions.slice(0, 4).map((s) => (
                <button
                  key={s.id}
                  type="button"
                  className="history-item"
                  style={s.id === sessionId ? { borderColor: "var(--accent)" } : undefined}
                  onClick={() => void handleOpenSession(s.id)}
                >
                  <div className="history-item-top">
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {s.title}
                    </span>
                  </div>
                  <div className="history-item-sub">{s.state}</div>
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="sidebar-card">
          <div className="sidebar-label">Recent Orders</div>
          {orders.length === 0 ? (
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>No orders yet.</div>
          ) : (
            <div className="history-list">
              {orders.slice(0, 4).map((o) => (
                <button
                  key={o.id}
                  type="button"
                  className="history-item"
                  onClick={() => {
                    setView("orders");
                    setMobileNavOpen(false);
                  }}
                >
                  <div className="history-item-top">
                    <span>{o.id}</span>
                    <span>₹{o.subtotal.toFixed(0)}</span>
                  </div>
                  <div className="history-item-sub">
                    {o.restaurant_name} · {o.status}
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="sidebar-footer">
          <div style={{ fontSize: 11, color: "var(--text-muted)", padding: "0 4px" }}>
            {health
              ? `${health.restaurants_seeded} restaurants · ${health.dishes_seeded} dishes · LLM ${
                  health.llm_configured ? "ready" : "not configured"
                }`
              : "Connecting to backend..."}
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={handleLogout}>
            <LogOut size={13} /> Sign Out
          </button>
        </div>
      </aside>

      {/* CENTER MAIN PANE */}
      <main className="main-pane">
        <header className="main-header">
          <div>
            <h1>
              {view === "chat"
                ? "Twiggy Genie Assistant"
                : view === "explorer"
                ? "Menu Explorer & Safety Ledger"
                : view === "orders"
                ? "Orders & Tracking"
                : "Profile & Dietary Policy"}
            </h1>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span
              className={`state-pill ${
                awaitingState ? "awaiting" : agentState === "ORDER_PLACED" ? "placed" : ""
              }`}
            >
              {agentState}
            </span>
          </div>
        </header>

        {chatError && view !== "chat" && (
          <div style={{ padding: "10px 24px 0" }}>
            <div className="error-banner" role="alert" style={{ marginBottom: 0, maxWidth: 820 }}>
              <span>{chatError}</span>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setChatError(null)}>
                Dismiss
              </button>
            </div>
          </div>
        )}

        {view === "explorer" && (
          <ExplorerPage defaultCity={user.profile.city} onAddDish={handleAddDish} />
        )}
        {view === "orders" && (
          <OrdersPage orders={orders} onRefresh={refreshCommerce} onCancel={handleCancelOrder} />
        )}
        {view === "profile" && (
          <ProfilePage
            user={user}
            onUpdated={(u) => {
              setUser(u);
              setPreview(null);
              void refreshCommerce();
            }}
          />
        )}

        {view === "chat" && (
          <>
            <div className="chat-scroll" role="log" aria-live="polite" aria-label="Conversation transcript">
              {messages.length === 0 && !streaming ? (
                <div className="welcome-box">
                  <h2 className="welcome-title">What are you craving, {user.full_name.split(" ")[0]}?</h2>
                  <p className="welcome-sub">
                    Every search, dish, and order passes real server-side checks for{" "}
                    <strong>{user.profile.diet}</strong> diet
                    {user.profile.allergens.length > 0
                      ? `, blocking ${user.profile.allergens.join(", ")}`
                      : ""}
                    , open hours, and explicit order confirmation.
                  </p>
                  <div className="prompt-grid">
                    {SUGGESTED_PROMPTS.map((p) => (
                      <button
                        key={p.text}
                        type="button"
                        className="prompt-card"
                        onClick={() => void sendMessage(p.text)}
                      >
                        <div className="prompt-card-tag">{p.tag}</div>
                        <div className="prompt-card-text">{p.text}</div>
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <>
                  {messages.map((msg) => (
                    <div key={msg.id} className={`msg-row ${msg.role}`}>
                      {msg.role === "assistant" && msg.tool_traces && msg.tool_traces.length > 0 && (
                        <div className="trace-stack">
                          {msg.tool_traces.map((tr) => (
                            <ToolTraceCard key={tr.id} trace={tr} />
                          ))}
                        </div>
                      )}
                      <div className={`msg-bubble ${msg.role}`}>{msg.content}</div>
                    </div>
                  ))}

                  {streaming && (
                    <div className="msg-row assistant">
                      {liveTraces.length > 0 && (
                        <div className="trace-stack">
                          {liveTraces.map((tr) => (
                            <ToolTraceCard key={tr.id} trace={tr} />
                          ))}
                        </div>
                      )}
                      <div className="msg-bubble assistant">
                        {liveReply || "Thinking and running MCP tools..."}
                      </div>
                    </div>
                  )}
                </>
              )}
              <div ref={chatEndRef} />
            </div>

            <div className="composer-wrap">
              {health && !health.llm_configured && (
                <div className="llm-notice">
                  <strong>LLM API key not configured on backend.</strong> Set <code>LLM_API_KEY</code> in{" "}
                  <code>backend/.env</code> to enable live AI tool calling. Meanwhile, the Menu Explorer, Safety Ledger,
                  Cart, Checkout Preview, and MCP server work end-to-end.
                </div>
              )}

              {chatError && (
                <div className="error-banner" role="alert">
                  <span>{chatError}</span>
                  {lastPrompt && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => void sendMessage(lastPrompt, { isRetry: true })}
                    >
                      <RotateCcw size={12} /> Retry
                    </button>
                  )}
                </div>
              )}

              {agentState === "AWAITING_HIGH_VALUE_APPROVAL" && (
                <div className="confirm-banner">
                  <div style={{ fontSize: 13 }}>
                    <strong>High-value approval required (&gt; ₹2,000).</strong> Approve explicitly before Genie issues an
                    order confirmation ID.
                  </div>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    disabled={streaming}
                    onClick={() => void sendMessage("Yes, I explicitly approve this high-value order over ₹2,000.")}
                  >
                    Approve High-Value Order
                  </button>
                </div>
              )}

              {agentState === "AWAITING_ORDER_CONFIRMATION" && pendingConfId && (
                <div className="confirm-banner" style={{ background: "var(--success-soft)", borderColor: "var(--success-border)" }}>
                  <div style={{ fontSize: 13 }}>
                    <strong>Ready to place order.</strong> Confirmation ID:{" "}
                    <code>{pendingConfId.slice(0, 14)}…</code>
                  </div>
                  <button
                    type="button"
                    className="btn btn-success btn-sm"
                    disabled={streaming}
                    onClick={() => void sendMessage("yes")}
                  >
                    <CheckCircle2 size={13} /> Confirm Order
                  </button>
                </div>
              )}

              <form
                className="composer-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  void sendMessage();
                }}
              >
                <textarea
                  className="composer-input"
                  rows={1}
                  aria-label="Message Twiggy Genie"
                  placeholder="Ask Genie: 'Spicy veg lunch under ₹300, no peanuts'..."
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      void sendMessage();
                    }
                  }}
                />
                {streaming ? (
                  <button type="button" className="btn btn-danger" onClick={handleStopStream}>
                    <Square size={14} /> Stop
                  </button>
                ) : (
                  <button type="submit" className="btn btn-primary" disabled={!input.trim()}>
                    <Send size={15} /> Send
                  </button>
                )}
              </form>
            </div>
          </>
        )}
      </main>

      {/* RIGHT CART PANEL */}
      <CartPanel
        cart={cart}
        preview={preview}
        busy={cartBusy}
        mobileOpen={mobileCartOpen}
        onCloseMobile={() => setMobileCartOpen(false)}
        onUpdateQty={handleUpdateQty}
        onRemove={handleRemove}
        onClear={handleClear}
        onPreview={handlePreviewOrder}
        onPlaceOrder={handlePlaceOrder}
        onCancelPreview={() => void handleCancelPreview()}
      />
    </div>
  );
}
