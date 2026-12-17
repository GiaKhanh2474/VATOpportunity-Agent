"""Build the sample import files an administrator can upload in Data Management.

All files are synthetic and reproducible:
  template_invoices.csv          column template with a few example rows
  sample_append_2026H1.csv        six further months (2026-01..2026-06) for "append to active dataset"
  sample_dataset_seed7.csv        a complete alternative dataset (different seed) for "new dataset"
  sample_with_quality_issues.csv  rows the validator must exclude (bad dates, regions, categories, signs)
  sample_bad_schema.csv           missing a required column: the import must be rejected

Run: python data/make_samples.py
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from data.generator import COLUMNS, INJECTION_LABEL, generate, load_scenarios  # noqa: E402

OUT = ROOT / "data" / "samples"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    spec = load_scenarios(ROOT / "data" / "scenarios.yaml")

    # Six more months, generated with the same mechanisms so trends continue.
    ext = copy.deepcopy(spec)
    ext["n_months"] = spec["n_months"] + 6
    df_ext, _ = generate(ext, seed=42)
    month = df_ext["invoice_date"].str[:7]
    app = df_ext[month >= "2026-01"].copy()
    app["invoice_id"] = app["invoice_id"].str.replace("INV-", "INV-26H1-", regex=False)
    app.to_csv(OUT / "sample_append_2026H1.csv", index=False)

    df7, _ = generate(spec, seed=7)
    df7["invoice_id"] = df7["invoice_id"].str.replace("INV-", "INV-S7-", regex=False)
    df7.to_csv(OUT / "sample_dataset_seed7.csv", index=False)

    rng = np.random.default_rng(2026)
    q = app[app["status"] == "valid"].sample(400, random_state=1).reset_index(drop=True)
    q["invoice_id"] = q["invoice_id"].str.replace("INV-26H1-", "INV-QA-", regex=False)
    idx = rng.permutation(len(q))
    q.loc[idx[0:10], "buyer_region"] = ""
    q.loc[idx[10:15], "invoice_date"] = "2026-02-31"
    q.loc[idx[15:19], "product_category"] = "ZZ"
    q.loc[idx[19], "product_category"] = INJECTION_LABEL
    q.loc[idx[23:26], "net_amount"] = -q.loc[idx[23:26], "net_amount"]  # negative amount on a valid line
    q["net_amount"] = q["net_amount"].astype(object)
    q.loc[idx[20:23], "net_amount"] = "n/a"
    q.loc[idx[26:29], "buyer_region"] = "Q"
    q = pd.concat([q, q.iloc[idx[30:35]]], ignore_index=True)  # exact duplicates
    q.to_csv(OUT / "sample_with_quality_issues.csv", index=False)

    app.head(20).drop(columns=["seller_region"]).to_csv(OUT / "sample_bad_schema.csv", index=False)
    app[COLUMNS].head(4).to_csv(OUT / "template_invoices.csv", index=False)
    for f in sorted(OUT.glob("*.csv")):
        print(f"{f.name}: {sum(1 for _ in f.open(encoding='utf-8')) - 1} rows")


if __name__ == "__main__":
    main()
