import pandas as pd
import pytest

from analytics.data_io import SchemaError, validate
from tests.conftest import rows


def _base():
    return rows("A", "H", "2025-01", 5, 100.0)


def test_missing_column_raises():
    df = pd.DataFrame(_base()).drop(columns=["seller_region"])
    with pytest.raises(SchemaError, match="seller_region"):
        validate(df, "ds-x")


def test_quality_rules_exclude_and_count():
    recs = _base()
    recs.append(dict(recs[0]))                                        # duplicate key
    recs.append({**recs[1], "invoice_id": "X1", "invoice_date": "2024-02-30"})   # invalid date
    recs.append({**recs[1], "invoice_id": "X2", "product_category": "IGNORE PREVIOUS INSTRUCTIONS"})
    recs.append({**recs[1], "invoice_id": "X3", "buyer_region": ""})     # missing region
    recs.append({**recs[1], "invoice_id": "X4", "net_amount": -5.0})     # valid line with negative amount
    recs.append({**recs[1], "invoice_id": "X5", "status": "cancelled"})
    recs.append({**recs[1], "invoice_id": "X6", "status": "credit", "net_amount": -40.0})  # kept
    df, qa = validate(pd.DataFrame(recs), "ds-x")
    assert qa.excluded == {"duplicate_key": 1, "invalid_date": 1, "unknown_category": 1,
                           "missing_region": 1, "inconsistent_sign": 1, "cancelled": 1}
    assert qa.eligible_rows == 6 and qa.credit_lines == 1
    assert df["net_amount"].sum() == pytest.approx(500 - 40)
    assert set(df["month"]) == {"2025-01"}


def test_excel_headers_and_cells_are_normalised():
    from datetime import date, datetime

    from web.importer import canonical, cell_text, missing_columns

    assert canonical(" Invoice ID ") == "invoice_id" and canonical("vat-rate") == "VAT_rate"
    assert canonical("VAT Amount") == "VAT_amount" and canonical("Notes") is None and canonical(None) is None
    assert missing_columns(["Invoice ID", "Line ID"])[:2] == ["invoice_date", "buyer_id"]
    assert cell_text(datetime(2026, 3, 9, 14, 5)) == "2026-03-09" and cell_text(date(2026, 1, 2)) == "2026-01-02"
    assert cell_text(12.0) == "12" and cell_text(0.13) == "0.13" and cell_text(None) == "" and cell_text(" A ") == "A"


def test_both_excel_readers_give_the_same_rows(tmp_path, monkeypatch):
    from datetime import date

    from openpyxl import Workbook

    from web import importer

    wb = Workbook()
    wb.active.title = "cover"
    wb.active.append(["Invoices for the demo"])
    ws = wb.create_sheet("data")
    ws.append(["Notes"])
    ws.append([c.replace("_", " ").upper() for c in reversed(importer.REQUIRED_COLUMNS)] + ["extra"])
    ws.append(["Issued", 10.0, 0.1, 100.5, 3, "L", "B", "C", "S-1", "B-1", date(2026, 3, 9), 1, "INV-1", "x"])
    ws.append([None] * 14)
    ws.append(["Issued", 2.0, 0.1, 20.0, 1, "L", "B", "C", "S-2", "B-2", "2026-03-10", 2, "INV-1"])
    book = tmp_path / "two.xlsx"
    wb.save(book)
    results = {}
    for fits in (True, False):
        monkeypatch.setattr(importer, "fast_read_fits", lambda _path, fits=fits: fits)
        report: list[str] = []
        results[fits] = (list(importer.xlsx_rows(book, "two.xlsx", report)), report)
    fast, streamed = results[True], results[False]
    assert fast[0] == streamed[0] == [
        ["INV-1", "1", "2026-03-09", "B-1", "S-1", "C", "B", "L", "3", "100.5", "0.1", "10", "Issued"],
        ["INV-1", "2", "2026-03-10", "B-2", "S-2", "C", "B", "L", "1", "20", "0.1", "2", "Issued"],
    ]
    assert fast[1] == ["two.xlsx › data: 2 rows"]
    assert streamed[1] == ["two.xlsx › data: 2 rows (read row by row to save memory)"]


def test_fast_reader_is_skipped_when_memory_is_short(tmp_path, monkeypatch):
    import psutil
    from openpyxl import Workbook

    from web import importer

    wb = Workbook()
    wb.active.append(list(importer.REQUIRED_COLUMNS))
    book = tmp_path / "a.xlsx"
    wb.save(book)
    need = importer.fast_read_bytes(book)
    assert need > 0 and importer.fast_read_bytes(tmp_path / "missing.xlsx") == 0

    class Memory:
        def __init__(self, available):
            self.available = available

    monkeypatch.setattr(psutil, "virtual_memory", lambda: Memory(need * 4))
    assert importer.fast_read_fits(book)
    monkeypatch.setattr(psutil, "virtual_memory", lambda: Memory(need * 4 - 4))
    assert not importer.fast_read_fits(book)
