from __future__ import annotations

import http.client
import json
import threading

import pytest

from price_monitor import app as app_module
from price_monitor.http_wsgi import WSGIServer
from price_monitor.quotes import RecordNotFound


def price(db, value, day, source="Supplier ABC", **extra):
    return db.insert_observation({"product": "bitume", "price": value, "source": source, "source_date": day,
                                  "collected_at": f"{day}T10:00:00+00:00", **extra})


def rows(db):
    items = db.history(product="bitume", data_kind="quote")["items"]
    return sorted(items, key=lambda row: str(row["source_date"]))


def budget(db, **changes):
    return db.create_procurement({"product": "bitume", "supplier": "Supplier ABC", "quantity": 10, "currency": "USD",
                                  "unit_price": 500, "transport_cost": 100, "budget_amount": 5000,
                                  "purchase_date": "2026-10-01", **changes})


def test_correcting_a_price_restates_the_changes_and_keeps_the_earlier_vintage(empty_database):
    price(empty_database, 500, "2026-09-01")
    typo = price(empty_database, 5100, "2026-09-02")
    price(empty_database, 520, "2026-09-03")

    corrected = empty_database.update_observation(typo["id"], {"price": 510})

    assert (corrected["price"], corrected["variation"], corrected["variation_pct"]) == (510, 10, 2)
    assert [row["variation"] for row in rows(empty_database)] == [None, 10, 10]
    vintages = empty_database.provider_vintages(instrument="bitumen_quote")
    assert sorted(v["value"] for v in vintages if v["source_date"] == "2026-09-02") == [510, 5100]


def test_correcting_the_source_moves_the_supplier_and_both_series(empty_database):
    price(empty_database, 500, "2026-09-01", "Supplier ABC")
    moved = price(empty_database, 530, "2026-09-02", "Supplier ABC")
    price(empty_database, 600, "2026-09-01", "Supplier XYZ")

    corrected = empty_database.update_observation(moved["id"], {"source": "Supplier XYZ"})

    assert (corrected["supplier"], corrected["variation"]) == ("Supplier XYZ", -70)


def test_deleting_a_price_restates_the_next_change(empty_database):
    price(empty_database, 500, "2026-09-01")
    wrong = price(empty_database, 900, "2026-09-02")
    price(empty_database, 520, "2026-09-03")

    empty_database.delete_observation(wrong["id"])

    assert [(row["price"], row["variation"]) for row in rows(empty_database)] == [(500, None), (520, 20)]
    with pytest.raises(RecordNotFound):
        empty_database.delete_observation(wrong["id"])


@pytest.mark.parametrize("changes, message", [
    ({"price": -1}, "between 0 and"),
    ({"source_date": "2026-13-01"}, "calendar date"),
    ({"source": "  "}, "Source is required"),
    ({"product": "brent"}, "cannot change"),
    ({"price": 500, "source_date": "2026-09-01"}, "identical price"),
])
def test_invalid_price_corrections_change_nothing(empty_database, changes, message):
    price(empty_database, 500, "2026-09-01")
    record = price(empty_database, 520, "2026-09-02")
    before = rows(empty_database)

    with pytest.raises(ValueError, match=message):
        empty_database.update_observation(record["id"], changes)

    assert rows(empty_database) == before


def test_collected_market_prices_cannot_be_changed_or_deleted(empty_database):
    collected = empty_database.insert_observation({"product": "brent", "price": 80,
                                                   "source": "EIA/FRED - DCOILBRENTEU", "source_date": "2026-09-01"})

    with pytest.raises(ValueError, match="Only manually entered"):
        empty_database.update_observation(collected["id"], {"price": 1})
    with pytest.raises(ValueError, match="Only manually entered"):
        empty_database.delete_observation(collected["id"])


def test_correcting_a_budget_recalculates_it_and_keeps_the_market_reference(empty_database):
    price(empty_database, 480, "2026-09-01")
    saved = budget(empty_database, quantity=100, other_costs=[{"label": "Port", "amount": 50}])
    price(empty_database, 700, "2026-09-05")

    corrected = empty_database.update_procurement(saved["id"], {"quantity": 10})

    assert (corrected["total_cost"], corrected["budget_variance"]) == (5150, 150)
    assert (corrected["market_price_usd"], corrected["price_impact_total_usd"]) == (480, 200)
    assert corrected["other_costs"] == [{"label": "Port", "amount": 50}]
    assert corrected["created_at"] == saved["created_at"]
    assert empty_database.update_procurement(saved["id"], {"budget_amount": ""})["budget_variance"] is None


def test_a_rejected_budget_correction_changes_nothing(empty_database):
    saved = budget(empty_database)

    with pytest.raises(ValueError, match="greater than zero"):
        empty_database.update_procurement(saved["id"], {"quantity": 0})
    with pytest.raises(ValueError, match="new budget"):
        empty_database.update_procurement(saved["id"], {"quote_id": 1, "quote_version": 1})

    assert empty_database.procurements() == [saved]


def test_a_quote_budget_keeps_the_quoted_terms(empty_database):
    quote = empty_database.create_quote({
        "product": "bitume", "supplier": "Quoted supplier", "grade": "50/70", "specification": "EN 12591",
        "origin": "Maroc", "incoterm": "DAP", "incoterm_place": "Casablanca", "destination": "Casablanca",
        "payment_terms": "30 days", "quote_date": "2026-10-01", "valid_until": "2026-10-31",
        "delivery_date": "2026-11-15", "quantity": 10, "unit_price": 500, "currency": "USD"})
    saved = empty_database.create_procurement({"quote_id": quote["id"], "quote_version": 1,
                                               "purchase_date": "2026-10-02"})

    corrected = empty_database.update_procurement(saved["id"], {"budget_amount": 4800, "notes": "Revised"})

    assert (corrected["budget_variance"], corrected["notes"], corrected["quote_id"]) == (200, "Revised", quote["id"])
    assert corrected["quote_snapshot"] == saved["quote_snapshot"]
    with pytest.raises(ValueError, match="only the purchase date"):
        empty_database.update_procurement(saved["id"], {"unit_price": 1})
    with pytest.raises(ValueError, match="valid on the planned purchase date"):
        empty_database.update_procurement(saved["id"], {"purchase_date": "2026-12-01"})


def test_deleting_a_budget(empty_database):
    saved = budget(empty_database)

    empty_database.delete_procurement(saved["id"])

    assert empty_database.procurements() == []
    with pytest.raises(RecordNotFound):
        empty_database.update_procurement(saved["id"], {"quantity": 1})


def test_http_corrections_and_deletions_are_audited(empty_database, monkeypatch):
    record = price(empty_database, 500, "2026-09-01")
    saved = budget(empty_database)
    monkeypatch.setattr(app_module, "database", empty_database)
    server = WSGIServer(("127.0.0.1", 0), app_module.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call(method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        connection.request(method, path, body=None if body is None else json.dumps(body),
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    try:
        status, result = call("PUT", f"/api/observations/{record['id']}", {"price": 505})
        assert (status, result["record"]["price"]) == (200, 505)
        status, result = call("PUT", f"/api/procurements/{saved['id']}", {"quantity": 20})
        assert (status, result["record"]["total_cost"]) == (200, 10100)
        assert call("PUT", f"/api/procurements/{saved['id']}", {"quantity": -1})[0] == 400
        assert call("DELETE", f"/api/observations/{record['id']}")[0] == 200
        assert call("DELETE", f"/api/procurements/{saved['id']}")[0] == 200
        assert call("DELETE", f"/api/procurements/{saved['id']}")[0] == 404
    finally:
        server.shutdown()
        thread.join(5)

    events = empty_database.audit_events()["events"]
    assert [(e["action"], e["resource_id"]) for e in reversed(events)] == [
        ("observation.corrected", str(record["id"])), ("budget.corrected", str(saved["id"])),
        ("observation.deleted", str(record["id"])), ("budget.deleted", str(saved["id"]))]
    assert empty_database.procurements() == []
