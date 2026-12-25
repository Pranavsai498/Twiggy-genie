export type DietType = "veg" | "nonveg" | "jain" | "eggetarian";

export interface UserProfile {
  delivery_address: string;
  city: string;
  lat: number | null;
  lng: number | null;
  diet: DietType;
  allergens: string[];
  default_budget: number | null;
}

export interface User {
  id: string;
  full_name: string;
  email: string;
  is_eval: boolean;
  created_at: string;
  profile: UserProfile;
}

export interface AuthResponse {
  token: string;
  token_type: string;
  user: User;
}

export interface SafetyLedgerItem {
  dish_id: string;
  dish_name: string;
  restaurant_id: string;
  diet_status: string;
  allergen_status: string;
  availability_status: string;
  budget_status: string;
  eta_minutes: number | null;
  passed_final_check: boolean;
  reasons: string[];
}

export interface ETAInfo {
  eta_minutes: number;
  prep_minutes: number;
  travel_minutes: number;
  distance_km: number;
  used_city_centroid: boolean;
  speed_kmh: number;
}

export interface BudgetCheck {
  within_budget: boolean;
  requires_high_value_approval: boolean;
  subtotal: number;
  effective_budget: number | null;
  high_value_threshold: number;
  high_value_acknowledged: boolean;
  code: string;
  reason: string;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  injection_flagged: boolean;
  security_notice: string | null;
  lat: number;
  lng: number;
  rating: number;
  open_hours: string;
  is_open: boolean;
  available_now: boolean;
  availability_reason: string;
  price_band: number;
  estimated_eta_minutes: number | null;
  distance_km: number | null;
  matching_dish_count: number;
  min_matching_price: number | null;
}

export interface DishItem {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  eligible: boolean;
  safety_ledger: SafetyLedgerItem;
}

export interface MenuResponse {
  restaurant: RestaurantSummary;
  dishes: DishItem[];
  total_dishes: number;
  untrusted_data_notice: string;
}

export interface CartItem {
  dish_id: string;
  dish_name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  quantity: number;
  unit_price: number;
  line_total: number;
  prep_minutes: number;
  safety_ledger: SafetyLedgerItem | null;
}

export interface CartResponse {
  cart_id: string;
  version: number;
  restaurant_id: string | null;
  restaurant_name: string | null;
  restaurant_is_open: boolean | null;
  restaurant_open_hours: string | null;
  items: CartItem[];
  item_count: number;
  subtotal: number;
  eta: ETAInfo | null;
  applied_diet: string;
  applied_allergens: string[];
  budget_check: BudgetCheck | null;
  safety_ledger: SafetyLedgerItem[];
  warnings: string[];
}

export interface OrderPreviewResponse {
  status: "CONFIRMATION_REQUIRED" | "HIGH_VALUE_APPROVAL_REQUIRED";
  confirmation_id: string | null;
  expires_at: string | null;
  requires_high_value_approval: boolean;
  high_value_acknowledged: boolean;
  restaurant_id: string;
  restaurant_name: string;
  items: CartItem[];
  subtotal: number;
  eta: ETAInfo;
  delivery_address: string;
  delivery_city: string;
  applied_diet: string;
  applied_allergens: string[];
  budget_check: BudgetCheck;
  safety_ledger: SafetyLedgerItem[];
  warnings: string[];
  message: string;
}

export interface OrderStatusEvent {
  status: string;
  note: string;
  occurred_at: string;
}

export interface OrderItem {
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: string;
  jain_friendly: boolean;
  allergens: string[];
}

export interface OrderResponse {
  id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  subtotal: number;
  eta_minutes: number;
  delivery_address: string;
  delivery_city: string;
  applied_diet: string;
  applied_allergens: string[];
  items: OrderItem[];
  status_events: OrderStatusEvent[];
  safety_ledger: SafetyLedgerItem[];
  cancellable: boolean;
  placed_at: string;
  delivered_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
}

export interface ToolTrace {
  id: string;
  tool_name: string;
  source: "mcp" | "commerce_service" | "guardrail" | string;
  arguments: Record<string, unknown>;
  status: "running" | "success" | "error" | "blocked";
  result_summary?: string | null;
  result_data?: Record<string, unknown> | null;
  error?: string | null;
  duration_ms?: number | null;
  safety_ledger?: SafetyLedgerItem[];
}

export interface AgentMessage {
  id: number | string;
  role: "user" | "assistant";
  content: string;
  tool_traces?: ToolTrace[] | null;
  state_after?: string | null;
  created_at: string;
}

export interface AgentSession {
  id: string;
  title: string;
  state: string;
  pending_confirmation_id: string | null;
  last_order_id: string | null;
  session_allergens: string[];
  session_budget: number | null;
  created_at: string;
  updated_at: string;
  messages: AgentMessage[];
}

export interface HealthResponse {
  status: string;
  service: string;
  environment: string;
  restaurants_seeded: number;
  dishes_seeded: number;
  mcp_endpoint: string;
  llm_configured: boolean;
}
