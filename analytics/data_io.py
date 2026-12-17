"""Load the invoice CSV and apply data-quality rules (Project Concept §5.3).

Rules: reject duplicate keys (keep first occurrence), invalid dates, unknown taxonomy
codes, unknown statuses and inconsistent signs; exclude cancelled lines; flag and exclude
missing regions (never silently filled). Valid credit notes are kept as signed adjustments
in the month they are issued (documented linkage rule for the prototype).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from analytics.config import load_taxonomy

REQUIRED_COLUMNS = [
    "invoice_id", "line_id", "invoice_date", "buyer_id", "seller_id", "buyer_region",
    "seller_region", "product_category", "quantity", "net_amount", "VAT_rate", "VAT_amount", "status",
]


class SchemaError(ValueError):
    """Raised when the input file does not satisfy the data contract."""


@dataclass
class QAReport:
    dataset_version: str
    total_rows: int
    eligible_rows: int
    excluded: dict[str, int] = field(default_factory=dict)
    first_month: str = ""
    last_month: str = ""
    n_months: int = 0
    regions: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    eligible_invoices: int = 0
    credit_lines: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def file_version(path: Path) -> str:
    h = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return f"ds-{h[:12]}"


def validate(raw: pd.DataFrame, dataset_version: str) -> tuple[pd.DataFrame, QAReport]:
    missing = [c for c in REQUIRED_COLUMNS if c not in raw.columns]
    if missing:
        raise SchemaError(f"Missing required columns: {', '.join(missing)}")
    tax = load_taxonomy()
    df = raw.copy()
    total = len(df)
    excluded: dict[str, int] = {}

    def drop(mask: pd.Series, reason: str) -> None:
        nonlocal df
        n = int(mask.sum())
        if n:
            excluded[reason] = excluded.get(reason, 0) + n
            df = df[~mask]

    drop(df.duplicated(["invoice_id", "line_id"], keep="first"), "duplicate_key")
    df = df.assign(_date=pd.to_datetime(df["invoice_date"], format="%Y-%m-%d", errors="coerce"))
    drop(df["_date"].isna(), "invalid_date")
    drop(~df["product_category"].isin(list(tax["categories"])), "unknown_category")
    drop(~df["status"].isin(tax["statuses"]), "unknown_status")
    for col in ("buyer_region", "seller_region"):
        df[col] = df[col].fillna("").astype(str).str.strip()
    drop((df["buyer_region"] == "") | (df["seller_region"] == ""), "missing_region")
    drop(~df["buyer_region"].isin(list(tax["regions"])) | ~df["seller_region"].isin(list(tax["regions"])),
         "unknown_region")
    df["net_amount"] = pd.to_numeric(df["net_amount"], errors="coerce")
    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce")
    drop(df["net_amount"].isna() | df["quantity"].isna(), "non_numeric_amount")
    bad_sign = ((df["status"] == "valid") & (df["net_amount"] <= 0)) | \
               ((df["status"] == "credit") & (df["net_amount"] >= 0))
    drop(bad_sign, "inconsistent_sign")
    drop(df["status"] == "cancelled", "cancelled")

    df = df.assign(month=df["_date"].dt.strftime("%Y-%m")).drop(columns="_date")
    df = df[REQUIRED_COLUMNS + ["month"]].reset_index(drop=True)
    months = sorted(df["month"].unique())
    report = QAReport(
        dataset_version=dataset_version,
        total_rows=total,
        eligible_rows=len(df),
        excluded=excluded,
        first_month=months[0] if months else "",
        last_month=months[-1] if months else "",
        n_months=len(months),
        regions=sorted(df["buyer_region"].unique()),
        categories=sorted(df["product_category"].unique()),
        eligible_invoices=int(df.loc[df["status"] == "valid", "invoice_id"].nunique()),
        credit_lines=int((df["status"] == "credit").sum()),
    )
    return df, report


def load_csv(path: Path) -> tuple[pd.DataFrame, QAReport]:
    path = Path(path)
    raw = pd.read_csv(path, dtype={"buyer_region": str, "seller_region": str, "product_category": str,
                                   "invoice_date": str, "status": str}, keep_default_na=False)
    return validate(raw, file_version(path))
