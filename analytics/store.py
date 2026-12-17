"""Read-only aggregate store over validated invoice lines (DuckDB, fixed parameterized queries).

Only aggregates leave this module: no buyer or seller identifier is ever returned.
There is no way to pass raw SQL in; callers choose a query by method and supply parameters.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd

from analytics.config import DEFAULT_DATASET, load_config
from analytics.data_io import QAReport, load_csv

_WINDOW_SQL = """
WITH base AS (
    SELECT * FROM inv WHERE month BETWEEN ? AND ?
),
seller_v AS (
    SELECT buyer_region, product_category, seller_id, SUM(net_amount) AS v
    FROM base WHERE status = 'valid'
    GROUP BY 1, 2, 3
),
seller_rank AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY buyer_region, product_category ORDER BY v DESC, seller_id) AS rk,
           SUM(v) OVER (PARTITION BY buyer_region, product_category) AS tot
    FROM seller_v
),
conc AS (
    SELECT buyer_region, product_category,
           100.0 * SUM(CASE WHEN rk <= ? THEN v ELSE 0 END) / MAX(tot) AS top_n_share_pct,
           10000.0 * SUM((v / tot) * (v / tot)) AS hhi
    FROM seller_rank GROUP BY 1, 2
)
SELECT b.buyer_region AS region, b.product_category AS category,
       SUM(b.net_amount) AS value,
       SUM(CASE WHEN b.status = 'valid' THEN b.net_amount ELSE 0 END) AS gross_valid_value,
       -SUM(CASE WHEN b.status = 'credit' THEN b.net_amount ELSE 0 END) AS credit_value,
       COUNT(DISTINCT CASE WHEN b.status = 'valid' THEN b.invoice_id END) AS invoices,
       COUNT(DISTINCT CASE WHEN b.status = 'valid' THEN b.buyer_id END) AS buyers,
       COUNT(DISTINCT CASE WHEN b.status = 'valid' THEN b.seller_id END) AS sellers,
       COUNT(DISTINCT CASE WHEN b.status = 'valid' AND b.seller_region = b.buyer_region
                           THEN b.seller_id END) AS local_sellers,
       SUM(CASE WHEN b.seller_region = b.buyer_region THEN b.net_amount ELSE 0 END) AS local_value,
       SUM(CASE WHEN b.seller_region <> b.buyer_region THEN b.net_amount ELSE 0 END) AS external_value,
       SUM(b.quantity) AS quantity,
       COUNT(DISTINCT b.month) AS active_months,
       ANY_VALUE(c.top_n_share_pct) AS top_n_share_pct,
       ANY_VALUE(c.hhi) AS hhi
FROM base b
LEFT JOIN conc c ON c.buyer_region = b.buyer_region AND c.product_category = b.product_category
GROUP BY 1, 2
ORDER BY 1, 2
"""

_MONTHLY_SQL = """
SELECT buyer_region AS region, product_category AS category, month,
       SUM(net_amount) AS value,
       COUNT(DISTINCT CASE WHEN status = 'valid' THEN invoice_id END) AS invoices,
       SUM(quantity) AS quantity
FROM inv WHERE month BETWEEN ? AND ?
GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
"""


def shift_month(month: str, k: int) -> str:
    return str(pd.Period(month, "M") + k)


@dataclass(frozen=True)
class Windows:
    as_of: str
    current: tuple[str, str]
    reference: tuple[str, str]

    def as_dict(self) -> dict:
        return {"current": list(self.current), "reference": list(self.reference)}


class Store:
    def __init__(self, df: pd.DataFrame, qa: QAReport, source: str = "in-memory"):
        self.qa = qa
        self.source = source
        self.dataset_version = qa.dataset_version
        self.frame = df  # validated rows; used only by the verifier's independent recompute
        self._con = duckdb.connect(database=":memory:")
        self._con.register("inv", df)
        self._cache: dict[tuple, pd.DataFrame] = {}
        cfg = load_config()["windows"]
        as_of = qa.last_month
        self.windows = Windows(
            as_of=as_of,
            current=(shift_month(as_of, -cfg["current_months"] + 1), as_of),
            reference=(shift_month(as_of, -cfg["current_months"] - cfg["reference_months"] + 1),
                       shift_month(as_of, -cfg["current_months"])),
        )

    @classmethod
    def from_csv(cls, path: Path | str = DEFAULT_DATASET) -> "Store":
        df, qa = load_csv(Path(path))
        return cls(df, qa, source=Path(path).name)

    def _query(self, key: tuple, sql: str, params: list) -> pd.DataFrame:
        if key not in self._cache:  # cache keyed by dataset version + query + params
            self._cache[key] = self._con.execute(sql, params).df()
        return self._cache[key].copy()

    def window_stats(self, start: str, end: str) -> pd.DataFrame:
        top_n = load_config()["privacy"]["dominance_top_n"]
        return self._query((self.dataset_version, "window", start, end, top_n), _WINDOW_SQL, [start, end, top_n])

    def monthly(self, start: str | None = None, end: str | None = None) -> pd.DataFrame:
        start = start or self.qa.first_month
        end = end or self.qa.last_month
        return self._query((self.dataset_version, "monthly", start, end), _MONTHLY_SQL, [start, end])

    def segment_row(self, stats: pd.DataFrame, region: str, category: str) -> dict | None:
        hit = stats[(stats["region"] == region) & (stats["category"] == category)]
        return None if hit.empty else hit.iloc[0].to_dict()
