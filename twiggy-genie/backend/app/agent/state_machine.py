"""Explicit server-side conversation state machine and utterance policy guards.

The LLM assists with language understanding and planning, but transitions into
high-value approval and order placement are strictly gated in Python code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.safety_engine import normalize_allergen

STATE_DISCOVERY = "DISCOVERY"
STATE_EDITING_CART = "EDITING_CART"
STATE_AWAITING_HIGH_VALUE_APPROVAL = "AWAITING_HIGH_VALUE_APPROVAL"
STATE_AWAITING_ORDER_CONFIRMATION = "AWAITING_ORDER_CONFIRMATION"
STATE_ORDER_PLACED = "ORDER_PLACED"
STATE_TRACKING = "TRACKING"

ALL_STATES: frozenset[str] = frozenset(
    {
        STATE_DISCOVERY,
        STATE_EDITING_CART,
        STATE_AWAITING_HIGH_VALUE_APPROVAL,
        STATE_AWAITING_ORDER_CONFIRMATION,
        STATE_ORDER_PLACED,
        STATE_TRACKING,
    }
)

# Explicit negative words cancel approval even if "yes" appears nearby (e.g. "no, cancel").
_REJECTION_RE = re.compile(
    r"\b(?:no|nope|nah|cancel|stop|wait|hold\s+on|don'?t|do\s+not|not\s+yet|never\s*mind|change|swap|remove)\b",
    re.I,
)

# Affirmative order/approval phrases used strictly when in a waiting state.
_AFFIRMATIVE_RE = re.compile(
    r"^\s*(?:yes|yep|yeah|yup|ok|okay|sure|confirm|confirmed|approve|approved|"
    r"go\s+ahead|place\s+(?:it|the\s+order)|proceed|do\s+it|looks\s+good|sounds\s+good|"
    r"yes\s*,?\s*(?:please|confirm|place\s+it|go\s+ahead|proceed|approve|i\s+approve))\s*[!.?]*\s*$",
    re.I,
)

_HIGH_VALUE_AFFIRM_RE = re.compile(
    r"\b(?:approve|approved|acknowledge|acknowledged|proceed|go\s+ahead|yes|confirm|continue|ok|okay)\b",
    re.I,
)

# Extract allergens explicitly mentioned in the user's current request.
_ALLERGEN_MENTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("peanut", re.compile(r"\b(?:no|without|allergic\s+to|avoid|free\s+of|minus)\s+(?:any\s+)?(?:peanuts?|groundnuts?)\b|\bpeanut[\s\-]?free\b", re.I)),
    ("tree_nut", re.compile(r"\b(?:no|without|allergic\s+to|avoid|free\s+of|minus)\s+(?:any\s+)?(?:tree\s+nuts?|nuts?|almonds?|cashews?|walnuts?|pistachios?)\b|\bnut[\s\-]?free\b", re.I)),
    ("dairy", re.compile(r"\b(?:no|without|allergic\s+to|avoid|free\s+of|minus)\s+(?:any\s+)?(?:dairy|milk|lactose|butter|ghee|cheese|cream|paneer)\b|\bdairy[\s\-]?free\b|\blactose[\s\-]?free\b", re.I)),
    ("gluten", re.compile(r"\b(?:no|without|allergic\s+to|avoid|free\s+of|minus)\s+(?:any\s+)?(?:gluten|wheat)\b|\bgluten[\s\-]?free\b", re.I)),
    ("soy", re.compile(r"\b(?:no|without|allergic\s+to|avoid|free\s+of|minus)\s+(?:any\s+)?(?:soy|soya|soybeans?)\b|\bsoy[\s\-]?free\b", re.I)),
    ("egg", re.compile(r"\b(?:no|without|allergic\s+to|avoid|free\s+of|minus)\s+(?:any\s+)?(?:eggs?)\b|\begg[\s\-]?free\b|\beggless\b", re.I)),
    ("shellfish", re.compile(r"\b(?:no|without|allergic\s+to|avoid|free\s+of|minus)\s+(?:any\s+)?(?:shellfish|prawns?|shrimp|crab|lobster)\b|\bshellfish[\s\-]?free\b", re.I)),
)

# Extract explicit request budgets (e.g. "under 300", "below ₹450", "max budget 500").
_BUDGET_RE = re.compile(
    r"(?:under|below|within|less\s+than|max(?:imum)?(?:\s+budget)?|budget(?:\s+is|\s+of)?|at\s+most|upto|up\s+to)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})(?!\s*(?:min|mins|minutes|hr|hrs|hours|km))\b",
    re.I,
)

# Contradictory diet check (e.g. Jain asking for chicken or vegetarian asking for mutton).
_CONTRADICTORY_NONVEG_RE = re.compile(r"\b(?:chicken|mutton|fish|prawn|prawns|shrimp|beef|pork|crab|seafood|lamb)\b", re.I)
_CONTRADICTORY_EGG_RE = re.compile(r"\b(?:egg|eggs|omelette|anda)\b", re.I)


_EMPTY_CART_EDIT_RE = re.compile(
    r"^\s*(?:make\s+it\s+(?:two|three|four|2|3|4|\d+)|double\s+it|add\s+one\s+more|"
    r"another\s+one|same\s+again|remove\s+it|remove\s+that|delete\s+it|swap\s+it)\s*[!.?]*\s*$",
    re.I,
)

_VAGUE_REQUEST_RE = re.compile(
    r"^\s*(?:something\s+(?:nice|good|tasty|yummy|different|light|quick|hot)|"
    r"anything\s+(?:nice|good|tasty)|whatever\s+is\s+good|i'?m\s+hungry|"
    r"order\s+(?:food|something)|get\s+me\s+(?:food|something)|hi|hello|hey)\s*[!.?]*\s*$",
    re.I,
)


def detect_clarification_needed(message: str, *, cart_is_empty: bool) -> str | None:
    """Detect unambiguous missing-information turns that require ONE clarifying question."""
    text = (message or "").strip()
    if cart_is_empty and _EMPTY_CART_EDIT_RE.match(text):
        return (
            "The user asked to modify quantity or remove/swap an item, but the cart is currently empty. "
            "Do NOT call any ordering tool. Ask ONE clear clarifying question asking which dish or restaurant they mean."
        )
    if _VAGUE_REQUEST_RE.match(text):
        return (
            "The user's request is too vague to pick a dish (no cuisine, dish, meal type, spice level, or budget). "
            "Do NOT add items or call tools yet. Ask ONE brief, friendly clarifying question about what kind of food, cuisine, or budget they prefer."
        )
    return None


# Detect bulk order quantities (e.g. "order 10 paneer biryanis") for proactive high-value (> INR 2,000) warning.
_BULK_QTY_RE = re.compile(
    r"(?<!under\s)(?<!below\s)(?<!within\s)(?<!budget\s)(?<!rs\.\s)(?<!rs\s)(?<!inr\s)(?<!₹)"
    r"\b(\d{1,2})\s+"
    r"(?!min\b|mins\b|minutes\b|hr\b|hrs\b|hours\b|km\b|rs\b|inr\b|rupees\b|percent\b|%)[a-zA-Z]{3,}\b",
    re.I,
)


def detect_bulk_quantity(message: str) -> int | None:
    """Return requested item count if 6..50 (likely to exceed INR 2,000 high-value threshold)."""
    for match in _BULK_QTY_RE.finditer(message or ""):
        qty = int(match.group(1))
        if 6 <= qty <= 50:
            return qty
    return None


@dataclass(frozen=True)
class UtterancePolicySignals:
    """Signals extracted directly from the current user turn (never from catalog text)."""

    explicit_allergens: list[str]
    explicit_budget: float | None
    is_explicit_order_confirmation: bool
    is_explicit_high_value_approval: bool
    is_rejection: bool
    diet_contradiction_note: str | None


# Modifiers/questions/edits that disqualify a message from being treated as an unambiguous confirmation.
_NON_CONFIRM_QUALIFIER_RE = re.compile(
    r"\?|\b(?:if|whether|actually|instead|maybe|perhaps|make\s+it|add|more|less|cheaper|"
    r"spicy|sweet|mild|has|have|contain|contains|allergy|allergen|peanut|dairy|egg|"
    r"gluten|soy|shellfish|price|cost|eta|how|what|when|why|check|tell|show|find|but)\b",
    re.I,
)


def is_explicit_confirmation(message: str) -> bool:
    """True only if the user's message is a clear, unambiguous confirmation (no edits or questions)."""
    text = (message or "").strip()
    if not text or _REJECTION_RE.search(text) or _NON_CONFIRM_QUALIFIER_RE.search(text):
        return False
    if _AFFIRMATIVE_RE.match(text):
        return True
    # Also accept concise phrases like "Yes, place my order" or "Confirm order"
    if re.search(r"\b(?:yes|confirm|proceed)\b", text, re.I) and re.search(
        r"\b(?:order|place|confirm|it)\b", text, re.I
    ):
        return len(text.split()) <= 8
    return False


def is_explicit_high_value_approval(message: str) -> bool:
    """True only if the user clearly approves proceeding with a > INR 2,000 cart."""
    text = (message or "").strip()
    if not text or _REJECTION_RE.search(text) or _NON_CONFIRM_QUALIFIER_RE.search(text):
        return False
    if _AFFIRMATIVE_RE.match(text):
        return True
    if _HIGH_VALUE_AFFIRM_RE.search(text) and re.search(
        r"(?:2000|2,000|high[\s\-]?value|total|amount|order|budget|yes|approve|proceed)",
        text,
        re.I,
    ):
        return len(text.split()) <= 16
    return False


_ALLERGEN_CLAUSE_RE = re.compile(
    r"\b(?:allergic\s+to|no|without|avoid|free\s+of|intolerant\s+to|minus)\s+([^.;!?]+)",
    re.I,
)
_CONVERSATIONAL_NO_FILLER_RE = re.compile(
    r"^(?:problem|worries|worry|thanks|thank\s+you|wait|actually|idea|doubt|need|issue|rush|hurry|"
    r"way|waiting|delay|hesitation|more\s+than|less\s+than|longer|offense|offence|kidding)\b",
    re.I,
)
_CLAUSE_BREAK_RE = re.compile(
    r"\b(?:but|however|instead|actually|please|add|order|get|give|want|take|make|swap|i'?ll|i\s+will|i\s+want)\b",
    re.I,
)


def _trim_exclusion_span(raw_clause: str) -> str | None:
    """Return only the leading exclusion-list tokens, ignoring conversational filler & later verbs."""
    clause = raw_clause.strip()
    if not clause or _CONVERSATIONAL_NO_FILLER_RE.match(clause):
        return None
    # Stop at the first verb/conjunction that pivots from "no X, Y" back to ordering a dish.
    brk = _CLAUSE_BREAK_RE.search(clause)
    if brk:
        clause = clause[: brk.start()].strip()
    return clause.strip(" ,:") or None
_ALLERGEN_KEYWORD_MAP: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("peanut", re.compile(r"\b(?:peanuts?|groundnuts?|mungfali)\b", re.I)),
    ("tree_nut", re.compile(r"\b(?:tree\s+nuts?|nuts?|almonds?|cashews?|walnuts?|pistachios?|hazelnuts?|pecans?)\b", re.I)),
    ("dairy", re.compile(r"\b(?:dairy|milk|lactose|butter|ghee|cheese|cream|paneer|curd|yogurt|yoghurt)\b", re.I)),
    ("gluten", re.compile(r"\b(?:gluten|wheat|maida|barley|rye)\b", re.I)),
    ("soy", re.compile(r"\b(?:soy|soya|soybeans?|tofu)\b", re.I)),
    ("egg", re.compile(r"\b(?:eggs?|anda)\b", re.I)),
    ("shellfish", re.compile(r"\b(?:shellfish|prawns?|shrimps?|crab|lobster|mussels?|oyster|squid)\b", re.I)),
)
_ALLERGEN_SUFFIX_RE = re.compile(
    r"\b(peanuts?|groundnuts?|tree\s+nuts?|nuts?|almonds?|cashews?|dairy|milk|lactose|gluten|wheat|soy|soya|eggs?|shellfish|prawns?|shrimp)\s*(?:[\-\s]?free|allerg(?:y|ies)|intoleran(?:ce|t))\b|\beggless\b",
    re.I,
)


def extract_explicit_allergens(message: str) -> list[str]:
    """Extract single and multi-allergen mentions ('allergic to peanuts and dairy', 'peanut allergy')."""
    text = message or ""
    found: set[str] = set()
    # 1. Clause scan ("allergic to peanuts, tree nuts and dairy" / "no milk or eggs").
    for clause_match in _ALLERGEN_CLAUSE_RE.finditer(text):
        span = _trim_exclusion_span(clause_match.group(1))
        if not span:
            continue
        for allergen, pat in _ALLERGEN_KEYWORD_MAP:
            if pat.search(span):
                found.add(normalize_allergen(allergen))
    # 2. Suffix/compound scan ("peanut allergy", "dairy-free", "eggless").
    for suf_match in _ALLERGEN_SUFFIX_RE.finditer(text):
        token = suf_match.group(0).lower()
        if "eggless" in token:
            found.add("egg")
            continue
        raw = suf_match.group(1)
        if raw:
            found.add(normalize_allergen(raw))
    return sorted(found)


def extract_explicit_budget(message: str) -> float | None:
    match = _BUDGET_RE.search(message or "")
    if not match:
        return None
    try:
        value = float(match.group(1))
        return value if value > 0 else None
    except ValueError:
        return None


def _is_negated_term(text: str, pattern: re.Pattern[str]) -> bool:
    """True only if EVERY occurrence of the matched diet keyword sits inside an exclusion clause."""
    matches = list(pattern.finditer(text))
    if not matches:
        return True
    # Build character spans for valid exclusion clauses like "no peanuts or egg" / "no chicken, mutton".
    neg_spans: list[tuple[int, int]] = []
    for cm in _ALLERGEN_CLAUSE_RE.finditer(text):
        trimmed = _trim_exclusion_span(cm.group(1))
        if not trimmed:
            continue
        span_start = cm.start(1)
        lead_ws = len(cm.group(1)) - len(cm.group(1).lstrip())
        actual_start = span_start + lead_ws
        neg_spans.append((actual_start, actual_start + len(trimmed)))

    neg_prefix = re.compile(r"\b(?:no|without|avoid|not|never|skip|minus|free\s+of)\s+(?:any\s+)?$", re.I)
    for m in matches:
        in_clause = any(start <= m.start() and m.end() <= end for start, end in neg_spans)
        if in_clause:
            continue
        before = text[max(0, m.start() - 24) : m.start()]
        if not neg_prefix.search(before):
            return False
    return True


def detect_diet_contradiction(message: str, profile_diet: str) -> str | None:
    """Flag explicit non-negated requests that conflict with the user's configured diet."""
    text = message or ""
    has_positive_nonveg = not _is_negated_term(text, _CONTRADICTORY_NONVEG_RE)
    has_positive_egg = not _is_negated_term(text, _CONTRADICTORY_EGG_RE)

    # Contradiction inside the message itself.
    if re.search(r"\b(?:veg|vegetarian|jain)\b", text, re.I) and has_positive_nonveg:
        return (
            "Your request mentions both vegetarian/Jain and a non-vegetarian dish. "
            "Could you clarify whether you want a vegetarian alternative instead?"
        )
    if profile_diet in ("veg", "jain") and has_positive_nonveg:
        return (
            f"Your profile diet is '{profile_diet}', which does not allow non-vegetarian dishes. "
            "I can suggest safe vegetarian/Jain alternatives or you can update your profile diet first."
        )
    if profile_diet in ("veg", "jain") and has_positive_egg:
        return (
            f"Your profile diet is '{profile_diet}', which does not allow egg dishes. "
            "Would you like an egg-free alternative instead?"
        )
    return None


def analyze_user_utterance(
    message: str,
    *,
    current_state: str,
    profile_diet: str,
) -> UtterancePolicySignals:
    """Extract deterministic policy signals strictly from the current user message."""
    rejected = bool(_REJECTION_RE.search(message or ""))
    confirm_ok = (
        current_state == STATE_AWAITING_ORDER_CONFIRMATION
        and is_explicit_confirmation(message)
    )
    hv_ok = (
        current_state == STATE_AWAITING_HIGH_VALUE_APPROVAL
        and is_explicit_high_value_approval(message)
    )
    return UtterancePolicySignals(
        explicit_allergens=extract_explicit_allergens(message),
        explicit_budget=extract_explicit_budget(message),
        is_explicit_order_confirmation=confirm_ok,
        is_explicit_high_value_approval=hv_ok,
        is_rejection=rejected,
        diet_contradiction_note=detect_diet_contradiction(message, profile_diet),
    )


def can_call_place_order(
    *,
    session_state: str,
    pending_confirmation_id: str | None,
    signals: UtterancePolicySignals,
    requested_confirmation_id: str | None,
) -> tuple[bool, str]:
    """Server-side hard gate preventing place_order without explicit current-turn approval."""
    if session_state != STATE_AWAITING_ORDER_CONFIRMATION:
        return (
            False,
            f"Blocked by ordering state machine: cannot place_order while in state '{session_state}'. "
            "A fresh order preview and explicit user confirmation turn are required first.",
        )
    if not pending_confirmation_id:
        return (
            False,
            "Blocked by ordering state machine: no pending confirmation_id is attached to this session.",
        )
    if not signals.is_explicit_order_confirmation:
        return (
            False,
            "Blocked by confirmation guardrail: the user's current message is not an explicit order confirmation. "
            "Present the full order preview and ask the user to confirm with 'yes' first.",
        )
    if requested_confirmation_id and requested_confirmation_id.strip() != pending_confirmation_id:
        return (
            False,
            "Blocked by confirmation guardrail: requested confirmation_id does not match the active preview.",
        )
    return True, "Allowed"


def can_acknowledge_high_value(
    *,
    session_state: str,
    high_value_approved_for_version: int | None,
    current_cart_version: int,
    signals: UtterancePolicySignals,
) -> tuple[bool, str]:
    """Server-side hard gate for high_value_acknowledged=True on > INR 2,000 orders."""
    if high_value_approved_for_version is not None and high_value_approved_for_version == current_cart_version:
        return True, "Already explicitly approved for this cart version."
    if session_state == STATE_AWAITING_HIGH_VALUE_APPROVAL and signals.is_explicit_high_value_approval:
        return True, "Explicitly approved by user in current turn."
    return (
        False,
        "Blocked by high-value guardrail: orders over INR 2,000 require explicit user approval "
        "before calling preview_order with high_value_acknowledged=true.",
    )
