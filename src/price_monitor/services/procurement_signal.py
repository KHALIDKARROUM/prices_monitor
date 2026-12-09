"""Quote-timing signal: should a buyer request or refresh supplier quotes now?

This is decision support, not a purchase order and not financial advice. A
market forecast never authorises a purchase and a benchmark is not an
executable supplier price, so the signal only speaks about *requesting or
refreshing quotes* and downgrades to "insufficient_information" whenever the
evidence is weak, stale or not comparable.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Iterable

# Same trigger the offline RFQ-timing evaluation uses (analysis.procurement_decision).
RFQ_TRIGGER_PCT = 0.02
QUOTE_EXPIRY_WARNING_DAYS = 3
SIGNAL_HORIZON = "7"
PRODUCTS = ("gasoil", "brent", "bitume")
# Quotes in these states are not live offers.
INACTIVE_QUOTE_STATUSES = {"rejected", "withdrawn", "cancelled", "canceled", "expired", "superseded"}

REQUEST_QUOTES = "request_quotes"
WAIT = "wait"
INSUFFICIENT = "insufficient_information"


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def quote_state(quotes: Iterable[dict[str, Any]], today: date) -> dict[str, Any]:
    """Summarise how fresh the buyer's active supplier quotes are."""
    active = [
        quote for quote in quotes
        if str(quote.get("status", "")).lower() not in INACTIVE_QUOTE_STATUSES and _as_date(quote.get("valid_until"))
    ]
    if not active:
        return {"state": "none", "days_left": None, "count": 0}
    days_left = max((_as_date(quote["valid_until"]) - today).days for quote in active)
    if days_left < 0:
        state = "expired"
    elif days_left <= QUOTE_EXPIRY_WARNING_DAYS:
        state = "expiring"
    else:
        state = "valid"
    return {"state": state, "days_left": days_left, "count": len(active)}


def _forecast_view(forecast: dict[str, Any] | None) -> dict[str, Any]:
    """Extract the short-horizon expectation and whether it can be trusted."""
    view: dict[str, Any] = {"usable": False, "problem": None, "change_pct": None, "horizon": None, "unit": None}
    if not forecast or forecast.get("status") != "ready":
        view["problem"] = "No forecast is available yet."
        return view
    horizons = forecast.get("horizons") or []
    horizon = SIGNAL_HORIZON if SIGNAL_HORIZON in {str(item) for item in horizons} else str(horizons[0]) if horizons else None
    points = (forecast.get("forecasts") or {}).get(horizon) if horizon else None
    last = (forecast.get("last_actual") or {}).get("value")
    if not points or not last:
        view["problem"] = "The forecast has no usable end point."
        return view
    view["horizon"] = int(horizon)
    view["unit"] = forecast.get("horizon_unit")
    if forecast.get("is_stale"):
        view["problem"] = "The latest market data is stale."
        return view
    if not (forecast.get("model_selection") or {}).get(horizon, {}).get("selection_available"):
        view["problem"] = "The model could not be validated against a baseline on enough history."
        return view
    view["change_pct"] = (points[-1]["value"] / last - 1) * 100
    view["usable"] = True
    return view


def _quote_phrase(state: dict[str, Any]) -> str:
    if state["state"] == "none":
        return "you have no active supplier quote on file"
    days = state["days_left"]
    if state["state"] == "expired":
        return "your newest supplier quote has expired"
    if state["state"] == "expiring":
        return f"your best supplier quote expires in {days} day{'s' if days != 1 else ''}"
    return f"your supplier quote is valid for another {days} days"


def product_signal(
    product: str, forecast: dict[str, Any] | None, quotes: Iterable[dict[str, Any]],
    *, today: date | None = None, trigger_pct: float = RFQ_TRIGGER_PCT,
) -> dict[str, Any]:
    today = today or date.today()
    quote = quote_state(quotes, today)
    view = _forecast_view(forecast)
    threshold = trigger_pct * 100
    horizon_text = ""
    if view["horizon"]:
        horizon_text = f"{view['horizon']} {'months' if view['unit'] == 'months' else 'days'}"

    if view["usable"] and view["change_pct"] >= threshold:
        signal = REQUEST_QUOTES
        reason = (
            f"The validated forecast expects a rise of {view['change_pct']:.1f}% within {horizon_text} "
            f"(trigger: {threshold:.0f}%), and {_quote_phrase(quote)}."
        )
    elif quote["state"] in {"expired", "expiring"}:
        signal = REQUEST_QUOTES
        reason = f"Refresh your quotes: {_quote_phrase(quote)}."
        if view["usable"]:
            reason += f" The forecast change within {horizon_text} is {view['change_pct']:+.1f}%."
    elif view["usable"]:
        signal = WAIT
        reason = (
            f"The validated forecast shows {view['change_pct']:+.1f}% within {horizon_text}, below the "
            f"{threshold:.0f}% trigger, and {_quote_phrase(quote)}."
        )
    else:
        signal = INSUFFICIENT
        reason = f"{view['problem']} No reliable timing advice can be given; {_quote_phrase(quote)}."

    if product == "bitume":
        reason += " The bitumen forecast tracks a U.S. trend index, not a USD/tonne supplier price."
    return {
        "product": product,
        "signal": signal,
        "reason": reason,
        "forecast_change_pct": None if view["change_pct"] is None else round(view["change_pct"], 2),
        "horizon": view["horizon"],
        "horizon_unit": view["unit"],
        "trigger_pct": threshold,
        "quote": quote,
    }


def build_procurement_signals(
    forecast_payload: dict[str, Any], quotes_by_product: dict[str, list[dict[str, Any]]],
    *, today: date | None = None, trigger_pct: float = RFQ_TRIGGER_PCT,
) -> dict[str, Any]:
    products = forecast_payload.get("products") or {}
    return {
        "generated_at": forecast_payload.get("generated_at"),
        "disclaimer": (
            "Decision support for timing supplier quote requests. It is not financial advice, "
            "a purchase recommendation or an executable supplier price."
        ),
        "signals": {
            product: product_signal(
                product, products.get(product), quotes_by_product.get(product, []),
                today=today, trigger_pct=trigger_pct,
            )
            for product in PRODUCTS
        },
    }
