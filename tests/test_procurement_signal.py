from __future__ import annotations

from datetime import date

from price_monitor.services.procurement_signal import (
    INSUFFICIENT, REQUEST_QUOTES, WAIT, build_procurement_signals, product_signal, quote_state,
)

TODAY = date(2026, 6, 1)


def forecast(change_pct: float, *, status="ready", stale=False, validated=True, unit="calendar_days"):
    last = 100.0
    return {
        "status": status, "is_stale": stale, "horizons": [7, 30, 90], "horizon_unit": unit,
        "last_actual": {"value": last},
        "forecasts": {"7": [{"value": last * (1 + change_pct / 100)}], "30": [], "90": []},
        "model_selection": {"7": {"selection_available": validated}},
    }


def quote(valid_until: str, status="received"):
    return {"valid_until": valid_until, "status": status}


def test_forecast_rise_above_trigger_requests_quotes():
    result = product_signal("gasoil", forecast(3.1), [quote("2026-06-20")], today=TODAY)
    assert result["signal"] == REQUEST_QUOTES
    assert result["forecast_change_pct"] == 3.1
    assert "3.1%" in result["reason"] and "valid for another 19 days" in result["reason"]


def test_flat_forecast_with_valid_quote_waits():
    result = product_signal("brent", forecast(0.4), [quote("2026-06-20")], today=TODAY)
    assert result["signal"] == WAIT


def test_falling_forecast_waits():
    assert product_signal("brent", forecast(-4), [quote("2026-06-20")], today=TODAY)["signal"] == WAIT


def test_expiring_quote_requests_refresh_even_without_a_rise():
    result = product_signal("gasoil", forecast(0.0), [quote("2026-06-03")], today=TODAY)
    assert result["signal"] == REQUEST_QUOTES
    assert "expires in 2 days" in result["reason"]


def test_expired_quote_requests_refresh_even_when_forecast_is_weak():
    result = product_signal("gasoil", forecast(0.0, validated=False), [quote("2026-05-01")], today=TODAY)
    assert result["signal"] == REQUEST_QUOTES
    assert "expired" in result["reason"]


def test_unvalidated_forecast_is_never_acted_on():
    result = product_signal("gasoil", forecast(9.0, validated=False), [quote("2026-06-20")], today=TODAY)
    assert result["signal"] == INSUFFICIENT
    assert result["forecast_change_pct"] is None


def test_stale_data_downgrades_to_insufficient_information():
    result = product_signal("gasoil", forecast(9.0, stale=True), [quote("2026-06-20")], today=TODAY)
    assert result["signal"] == INSUFFICIENT
    assert "stale" in result["reason"]


def test_missing_forecast_is_insufficient():
    assert product_signal("gasoil", None, [], today=TODAY)["signal"] == INSUFFICIENT
    assert product_signal("gasoil", {"status": "insufficient_data"}, [], today=TODAY)["signal"] == INSUFFICIENT


def test_no_quotes_and_no_rise_waits_and_says_so():
    result = product_signal("gasoil", forecast(0.5), [], today=TODAY)
    assert result["signal"] == WAIT
    assert "no active supplier quote" in result["reason"]


def test_inactive_quotes_are_ignored():
    state = quote_state([quote("2026-12-01", "rejected"), quote("2026-12-01", "withdrawn")], TODAY)
    assert state["state"] == "none"


def test_best_quote_validity_wins():
    state = quote_state([quote("2026-06-02"), quote("2026-06-30")], TODAY)
    assert state == {"state": "valid", "days_left": 29, "count": 2}


def test_bitumen_reason_warns_that_it_is_an_index():
    result = product_signal("bitume", forecast(5, unit="months"), [quote("2026-06-30")], today=TODAY)
    assert result["signal"] == REQUEST_QUOTES
    assert "not a USD/tonne supplier price" in result["reason"]
    assert "7 months" in result["reason"]


def test_custom_trigger_is_respected():
    result = product_signal("gasoil", forecast(3.0), [quote("2026-06-20")], today=TODAY, trigger_pct=0.05)
    assert result["signal"] == WAIT
    assert result["trigger_pct"] == 5.0


def test_payload_covers_all_products_and_carries_disclaimer():
    payload = build_procurement_signals({"generated_at": "x", "products": {"gasoil": forecast(3)}}, {}, today=TODAY)
    assert set(payload["signals"]) == {"gasoil", "brent", "bitume"}
    assert payload["signals"]["brent"]["signal"] == INSUFFICIENT
    assert "not financial advice" in payload["disclaimer"]
