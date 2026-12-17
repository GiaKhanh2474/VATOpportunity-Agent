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
