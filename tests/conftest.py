"""Small hand-computable fixtures. All values are fabricated."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from analytics.data_io import validate  # noqa: E402
from analytics.store import Store  # noqa: E402

MONTHS_2023 = [f"2023-{m:02d}" for m in range(1, 13)]
MONTHS_2024 = [f"2024-{m:02d}" for m in range(1, 13)]
MONTHS_2025 = [f"2025-{m:02d}" for m in range(1, 13)]


def rows(region, category, month, n, amount, *, start=0, n_buyers=12, n_sellers=12,
         seller_region=None, seller_prefix=None, status="valid", tag=""):
    sr = seller_region or region
    sp = seller_prefix or f"S-{sr}-{category}"
    out = []
    for i in range(n):
        k = start + i
        out.append({
            "invoice_id": f"INV-{region}{category}{tag}-{month}-{k:05d}", "line_id": 1,
            "invoice_date": f"{month}-15", "buyer_id": f"B-{region}-{k % n_buyers:04d}",
            "seller_id": f"{sp}{k % n_sellers:04d}", "buyer_region": region, "seller_region": sr,
            "product_category": category, "quantity": 1, "net_amount": float(amount), "VAT_rate": 0.13,
            "VAT_amount": round(amount * 0.13, 2), "status": status,
        })
    return out


def monthly_rows(region, category, months, n, amount, **kw):
    out = []
    for idx, m in enumerate(months):
        out += rows(region, category, m, n, amount, start=idx * n, **kw)
    return out


def make_store(records: list[dict]) -> Store:
    df, qa = validate(pd.DataFrame(records), "ds-test")
    return Store(df, qa, source="fixture")


@pytest.fixture
def builder():
    return {"rows": rows, "monthly_rows": monthly_rows, "make_store": make_store,
            "m23": MONTHS_2023, "m24": MONTHS_2024, "m25": MONTHS_2025}
