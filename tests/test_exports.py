from __future__ import annotations

import csv
import io

from openpyxl import load_workbook

from price_monitor.services.export import FIELDS, csv_bytes, xlsx_bytes


def sample_row() -> dict:
    return {
        "id": 7,
        "product": "bitume",
        "price": 528.5,
        "unit": "USD/tonne",
        "currency": "USD",
        "source": "Devis Fournisseur ABC",
        "supplier": "Fournisseur ABC",
        "source_date": "2026-09-08",
        "collected_at": "2026-09-08T12:00:00+00:00",
        "variation": 2.5,
        "variation_pct": 0.47,
        "is_unchanged": 0,
        "notes": "FOB Méditerranée",
    }


def test_csv_export_has_utf8_bom_headers_and_all_values():
    body = csv_bytes([sample_row()])

    assert body.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))

    assert rows[0]["product"] == "bitume"
    assert rows[0]["price"] == "528.5"
    assert rows[0]["notes"] == "FOB Méditerranée"
    assert tuple(rows[0]) == FIELDS


def test_excel_export_creates_readable_workbook_with_frozen_header():
    body = xlsx_bytes([sample_row()])
    workbook = load_workbook(io.BytesIO(body), read_only=False)
    sheet = workbook["Observations"]

    assert sheet.freeze_panes == "A2"
    assert [cell.value for cell in sheet[1]] == [
        "ID",
        "Product",
        "Price / index",
        "Unit",
        "Currency",
        "Source",
        "Supplier",
        "Source date",
        "Collection date",
        "Change",
        "Change %",
        "Unchanged",
        "Notes",
        "Data type",
        "Indicator code",
        "Instrument",
    ]
    assert [cell.value for cell in sheet[2]] == list(sample_row().values()) + [None, None, None]
    assert sheet[1][0].font.bold is True


def test_exports_keep_user_text_from_becoming_formulas():
    formula = '=HYPERLINK("http://example.invalid","click")'
    row = {**sample_row(), "supplier": formula, "source": "+1+1", "notes": "@SUM(A1)", "variation": -2.5}

    exported = list(csv.DictReader(io.StringIO(csv_bytes([row]).decode("utf-8-sig"))))[0]
    sheet = load_workbook(io.BytesIO(xlsx_bytes([row])))["Observations"]

    assert (exported["supplier"], exported["source"], exported["notes"]) == ("'" + formula, "'+1+1", "'@SUM(A1)")
    assert exported["variation"] == "-2.5"
    assert (sheet["G2"].value, sheet["G2"].data_type) == (formula, "s")
    assert not any(cell.data_type == "f" for cells in sheet.iter_rows() for cell in cells)
