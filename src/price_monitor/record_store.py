"""Corrections and deletion for records people typed in themselves.

Only manually entered bitumen prices and budget estimates can change. Collected
market data stays as published, and captured price vintages stay append-only: a
correction adds a revision, and a deletion leaves the earlier vintages in place.
Shared methods work with SQLite and the MySQL adapter.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from typing import Any

from .quote_store import iso_value
from .quotes import COST_FIELDS, RecordNotFound

MANUAL_INSTRUMENT = "bitumen_quote"
# Everything a quote-linked budget takes from its quote.
QUOTED_FIELDS = ("product", "supplier", "quantity", "unit", "currency", "unit_price", "exchange_rate",
                 *COST_FIELDS, "other_costs")
BUDGET_OWN_FIELDS = ("purchase_date", "budget_amount", "notes")


class RecordStoreMixin:
    def _manual_observation(self, conn: Any, observation_id: int) -> dict:
        row = conn.execute("SELECT * FROM price_observations WHERE id=?", (observation_id,)).fetchone()
        if row is None:
            raise RecordNotFound("Price not found.")
        record = dict(row)
        if record["instrument"] != MANUAL_INSTRUMENT:
            raise ValueError("Only manually entered bitumen prices can be corrected or deleted.")
        return record

    @staticmethod
    def _recompute_variations(conn: Any, record: dict, source: str) -> None:
        """Restate each change against its predecessor after one entry moved."""
        rows = conn.execute(
            """SELECT id, price, source_date FROM price_observations
            WHERE product=? AND instrument=? AND source=? ORDER BY source_date, collected_at, id""",
            (record["product"], record["instrument"], source),
        ).fetchall()
        previous = None
        for row in rows:
            price = float(row["price"])
            variation = round(price - float(previous["price"]), 6) if previous else None
            variation_pct = round(variation / float(previous["price"]) * 100, 4) if previous else None
            unchanged = 1 if previous and previous["source_date"] == row["source_date"] else 0
            conn.execute("UPDATE price_observations SET variation=?, variation_pct=?, is_unchanged=? WHERE id=?",
                         (variation, variation_pct, unchanged, row["id"]))
            previous = row

    def update_observation(self, observation_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self.connect() as conn:
            current = self._manual_observation(conn, observation_id)
            for field in ("product", "unit", "instrument"):
                if payload.get(field) not in (None, current[field]):
                    raise ValueError(f"The {field} of a saved price cannot change. Delete it and enter a new one.")
            try:
                price = float(payload.get("price", current["price"]))
            except (TypeError, ValueError):
                raise ValueError("Price must be numeric.") from None
            if not math.isfinite(price) or price <= 0 or price > 1_000_000:
                raise ValueError("Price must be between 0 and 1,000,000.")
            current_date = iso_value(current["source_date"])[:10]
            source_date = self._source_date_value(payload.get("source_date", current_date))
            source = str(payload.get("source", current["source"]) or "").strip()[:150]
            if not source:
                raise ValueError("Source is required.")
            # A supplier copied from the source follows a corrected source name.
            follows_source = current["supplier"] in ("", current["source"])
            supplier = str(payload.get("supplier", source if follows_source else current["supplier"]) or "").strip()[:150]
            notes = str(payload.get("notes", current["notes"]) or "")[:500]
            duplicate = conn.execute(
                """SELECT id FROM price_observations
                WHERE product=? AND instrument=? AND source=? AND source_date=? AND price=? AND id<>?""",
                (current["product"], current["instrument"], source, source_date, price, observation_id),
            ).fetchone()
            if duplicate:
                raise ValueError("An identical price is already saved for this source and date.")
            conn.execute(
                "UPDATE price_observations SET price=?, source_date=?, source=?, supplier=?, notes=? WHERE id=?",
                (price, source_date, source, supplier, notes, observation_id),
            )
            for affected in {current["source"], source}:
                self._recompute_variations(conn, current, affected)
            if (price, source_date, source) != (float(current["price"]), current_date, current["source"]):
                self._capture_provider_vintage(
                    conn, data_kind="quote", product=current["product"], instrument=current["instrument"],
                    source=source, source_date=source_date, value=price, unit=current["unit"],
                    currency=current["currency"], captured_at=datetime.now(timezone.utc).isoformat(),
                    availability_basis="manual_entry",
                )
            return dict(conn.execute("SELECT * FROM price_observations WHERE id=?", (observation_id,)).fetchone())

    def delete_observation(self, observation_id: int) -> None:
        with self._lock, self.connect() as conn:
            current = self._manual_observation(conn, observation_id)
            conn.execute("DELETE FROM price_observations WHERE id=?", (observation_id,))
            self._recompute_variations(conn, current, current["source"])

    def _procurement_row(self, conn: Any, purchase_id: int) -> dict:
        row = conn.execute("SELECT * FROM procurement_purchases WHERE id=?", (purchase_id,)).fetchone()
        if row is None:
            raise RecordNotFound("Budget not found.")
        return dict(row)

    def update_procurement(self, purchase_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Correct a budget; fields that are not sent keep their saved values."""
        with self._lock, self.connect() as conn:
            current = self._procurement_row(conn, purchase_id)
            linked = current["quote_id"] is not None
            if linked and any(field in payload for field in (*QUOTED_FIELDS, "quote_id", "quote_version")):
                raise ValueError("This budget uses a quote: only the purchase date, budget, and notes can change.")
            if not linked and payload.get("quote_id") not in (None, ""):
                raise ValueError("Prepare a new budget to use a quote.")
            saved = {key: current[key] for key in (*QUOTED_FIELDS, *BUDGET_OWN_FIELDS) if key != "other_costs"}
            saved["other_costs"] = json.loads(current["other_costs_json"] or "[]")
            saved["purchase_date"] = iso_value(current["purchase_date"])[:10]
            if payload.get("product") not in (None, current["product"]):
                saved.pop("unit")
            merged = {**saved, **{key: value for key, value in payload.items() if key not in ("quote_id", "quote_version")}}
            fields = self._procurement_fields(merged)
            if linked:
                quote = json.loads(current["quote_snapshot_json"])
                if not quote["quote_date"] <= fields["purchase_date"] <= quote["valid_until"]:
                    raise ValueError("The quote must be valid on the planned purchase date.")
            # Keep the market reference seen when the estimate was made, unless
            # the correction is to a different product.
            if fields["product"] == current["product"]:
                market_price = None if current["market_price_usd"] is None else float(current["market_price_usd"])
            else:
                market_price = self._market_price_usd(fields["product"])
            fields.update(self._price_impact(fields, market_price))
            conn.execute(f"UPDATE procurement_purchases SET {','.join(key + '=?' for key in fields)} WHERE id=?",
                         (*fields.values(), purchase_id))
            return self._procurement_record(self._procurement_row(conn, purchase_id))

    def delete_procurement(self, purchase_id: int) -> None:
        with self._lock, self.connect() as conn:
            self._procurement_row(conn, purchase_id)
            conn.execute("DELETE FROM procurement_purchases WHERE id=?", (purchase_id,))
