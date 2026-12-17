"""Quality and disclosure gates applied before any scoring (Project Concept §6.3 + SDC dominance rule).

Small-cell suppression and the (n,k) dominance rule are prototype controls, not a formal
privacy guarantee. Suppression reasons deliberately do not reveal which threshold failed by how much.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from analytics.evidence import Eligibility

_ORDER = {Eligibility.ELIGIBLE: 0, Eligibility.INSUFFICIENT_EVIDENCE: 1, Eligibility.SUPPRESSED: 2}


@dataclass
class GateResult:
    eligibility: Eligibility
    flags: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.eligibility == Eligibility.ELIGIBLE


def cell_gate(row: dict | None, cfg: dict, label: str) -> GateResult:
    priv, vol = cfg["privacy"], cfg["volume"]
    if row is None:
        return GateResult(Eligibility.INSUFFICIENT_EVIDENCE, ["NO_DATA"],
                          [f"No eligible activity in the {label} window (unavailable, not zero)."])
    if row["buyers"] < priv["min_buyers"] or row["sellers"] < priv["min_sellers"]:
        return GateResult(Eligibility.SUPPRESSED, ["SMALL_CELL"],
                          [f"Suppressed in the {label} window: below minimum distinct buyer/seller support."])
    share = row.get("top_n_share_pct")
    if share is not None and not pd.isna(share) and share > priv["dominance_k_pct"]:
        return GateResult(Eligibility.SUPPRESSED, ["DOMINANCE"],
                          [f"Suppressed in the {label} window: a few sellers dominate the cell (dominance rule)."])
    if row["invoices"] < vol["min_invoices_per_window"]:
        return GateResult(Eligibility.INSUFFICIENT_EVIDENCE, ["LOW_VOLUME"],
                          [f"Too few invoices in the {label} window for a reliable comparison."])
    if row["value"] <= 0:
        return GateResult(Eligibility.INSUFFICIENT_EVIDENCE, ["NON_POSITIVE_VALUE"],
                          [f"Non-positive net value in the {label} window."])
    return GateResult(Eligibility.ELIGIBLE)


def combine(*results: GateResult) -> GateResult:
    worst = max(results, key=lambda g: _ORDER[g.eligibility]).eligibility
    flags = [f for g in results for f in g.flags]
    reasons = [r for g in results for r in g.reasons]
    return GateResult(worst, list(dict.fromkeys(flags)), list(dict.fromkeys(reasons)))


def safe_total(values: list[float | None], suppressed: list[bool]) -> float | None:
    """Complementary suppression for displayed totals: if any member of a group is suppressed,
    the group total is withheld, since total minus visible members would reveal the hidden cell."""
    if any(suppressed):
        return None
    return float(sum(v for v in values if v is not None))


def percentile_ranks(values: pd.Series) -> pd.Series:
    """Average ranks for ties, scaled to [0, 1]."""
    n = len(values)
    if n <= 1:
        return pd.Series([0.5] * n, index=values.index)
    return (values.rank(method="average") - 1) / (n - 1)
