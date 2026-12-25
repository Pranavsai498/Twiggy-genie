import type {
  AgentSession,
  AuthResponse,
  CartResponse,
  DietType,
  HealthResponse,
  MenuResponse,
  OrderPreviewResponse,
  OrderResponse,
  RestaurantSummary,
  SafetyLedgerItem,
  ToolTrace,
  User,
  UserProfile,
} from "../types/api";

// Empty string uses same-origin relative URLs (Vercel Services & Vite dev proxy);
// set VITE_API_BASE_URL when deploying frontend and backend on separate origins.
const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/$/, "");
const TOKEN_KEY = "twiggy_genie_token";

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export class ApiError extends Error {
  status: number;
  code: string;
  details?: Record<string, unknown>;

  constructor(status: number, code: string, message: string, details?: Record<string, unknown>) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function formatErrorMessage(body: Record<string, unknown>, status: number): string {
  const errObj = body?.error as { message?: unknown } | undefined;
  if (typeof errObj?.message === "string" && errObj.message.trim()) {
    return errObj.message;
  }
  const detail = body?.detail;
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const rec = item as { loc?: unknown[]; msg?: string };
          const field = Array.isArray(rec.loc)
            ? rec.loc.filter((p) => p !== "query" && p !== "body" && p !== "path").join(".")
            : "";
          const msg = rec.msg || "Invalid value";
          return field ? `${field}: ${msg}` : msg;
        }
        return String(item);
      })
      .join(" · ");
  }
  return `Request failed (${status})`;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (resp.status === 204) {
    return undefined as T;
  }

  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = body?.error || {};
    throw new ApiError(
      resp.status,
      err.code || "HTTP_ERROR",
      formatErrorMessage(body, resp.status),
      err.details,
    );
  }
  return body as T;
}

export const api = {
  baseUrl: API_BASE,

  health: () => request<HealthResponse>("/health"),

  signup: (payload: {
    full_name: string;
    email: string;
    password: string;
    delivery_address: string;
    city: string;
    diet: DietType;
    allergens: string[];
    default_budget: number | null;
  }) => request<AuthResponse>("/api/auth/signup", { method: "POST", body: JSON.stringify(payload) }),

  login: (email: string, password: string) =>
    request<AuthResponse>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),

  evalToken: (payload: { diet: DietType; allergens: string[]; city: string; budget?: number }) =>
    request<{ token: string }>("/api/eval/token", { method: "POST", body: JSON.stringify(payload) }),

  me: () => request<User>("/api/auth/me"),

  updateProfile: (payload: Partial<UserProfile> & { full_name?: string }) =>
    request<User>("/api/auth/profile", { method: "PUT", body: JSON.stringify(payload) }),

  searchRestaurants: (params: Record<string, string | number | boolean | undefined>) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== "" && v !== false) {
        qs.set(k, String(v));
      }
    }
    const q = qs.toString();
    return request<{ restaurants: RestaurantSummary[]; total: number; untrusted_data_notice: string }>(
      `/api/restaurants${q ? `?${q}` : ""}`,
    );
  },

  getMenu: (restaurantId: string) => request<MenuResponse>(`/api/restaurants/${restaurantId}/menu`),

  getCart: () => request<CartResponse>("/api/cart"),

  addToCart: (dishId: string, quantity = 1) =>
    request<{ message: string; dish_ledger: SafetyLedgerItem | null; cart: CartResponse }>(
      "/api/cart/items",
      { method: "POST", body: JSON.stringify({ dish_id: dishId, quantity }) },
    ),

  updateCartItem: (dishId: string, quantity: number) =>
    request<{ message: string; cart: CartResponse }>(`/api/cart/items/${dishId}`, {
      method: "PUT",
      body: JSON.stringify({ quantity }),
    }),

  removeCartItem: (dishId: string) =>
    request<{ message: string; cart: CartResponse }>(`/api/cart/items/${dishId}`, { method: "DELETE" }),

  clearCart: () => request<{ message: string; cart: CartResponse }>("/api/cart", { method: "DELETE" }),

  previewOrder: (highValueAcknowledged = false) =>
    request<OrderPreviewResponse>("/api/orders/preview", {
      method: "POST",
      body: JSON.stringify({ high_value_acknowledged: highValueAcknowledged }),
    }),

  cancelPreview: () =>
    request<{ cancelled: boolean; invalidated_confirmations: number; state: string }>(
      "/api/orders/preview/cancel",
      { method: "POST" },
    ),

  placeOrder: (confirmationId: string) =>
    request<OrderResponse>("/api/orders", {
      method: "POST",
      body: JSON.stringify({ confirmation_id: confirmationId }),
    }),

  listOrders: () => request<OrderResponse[]>("/api/orders"),

  trackOrder: (orderId: string) => request<OrderResponse>(`/api/orders/${orderId}`),

  cancelOrder: (orderId: string, reason?: string) =>
    request<OrderResponse>(`/api/orders/${orderId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  listSessions: () => request<AgentSession[]>("/api/sessions"),

  getSession: (sessionId: string) => request<AgentSession>(`/api/sessions/${sessionId}`),

  deleteSession: (sessionId: string) =>
    request<void>(`/api/sessions/${sessionId}`, { method: "DELETE" }),
};

export interface StreamHandlers {
  onSession?: (data: { session_id: string; state: string; applied_allergens: string[]; applied_budget: number | null }) => void;
  onToolStart?: (trace: ToolTrace) => void;
  onToolEnd?: (trace: ToolTrace) => void;
  onToken?: (delta: string) => void;
  onCartUpdated?: (cart: CartResponse) => void;
  onState?: (data: { session_id: string; state: string; pending_confirmation_id: string | null; last_order_id: string | null }) => void;
  onDone?: (data: {
    session_id: string;
    state: string;
    reply: string;
    tool_traces: ToolTrace[];
    pending_confirmation_id: string | null;
    last_order_id: string | null;
    cart: CartResponse | null;
  }) => void;
  onError?: (err: { code: string; message: string; retryable?: boolean; cart_preserved?: boolean }) => void;
}

export async function streamChat(
  message: string,
  sessionId: string | null,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const token = getStoredToken();
  const resp = await fetch(`${API_BASE}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({ message, session_id: sessionId }),
    signal,
  });

  if (!resp.ok || !resp.body) {
    const body = await resp.json().catch(() => ({}));
    handlers.onError?.({
      code: body?.error?.code || "STREAM_HTTP_ERROR",
      message: body?.error?.message || `Chat stream failed (${resp.status}).`,
      retryable: true,
      cart_preserved: true,
    });
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";

    for (const block of parts) {
      let eventName = "";
      let dataLine = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLine = line.slice(5).trim();
        }
      }
      if (!eventName || !dataLine) continue;
      let parsed: Record<string, unknown>;
      try {
        parsed = JSON.parse(dataLine);
      } catch {
        continue;
      }

      switch (eventName) {
        case "session":
          handlers.onSession?.(parsed as never);
          break;
        case "tool_start":
          handlers.onToolStart?.(parsed as never);
          break;
        case "tool_end":
          handlers.onToolEnd?.(parsed as never);
          break;
        case "token":
          handlers.onToken?.(String(parsed.delta || ""));
          break;
        case "cart_updated":
          if (parsed.cart) handlers.onCartUpdated?.(parsed.cart as CartResponse);
          break;
        case "state":
          handlers.onState?.(parsed as never);
          break;
        case "done":
          handlers.onDone?.(parsed as never);
          break;
        case "error":
          handlers.onError?.(parsed as never);
          break;
      }
    }
  }
}
