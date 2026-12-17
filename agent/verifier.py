"""Evidence verification (Project Concept §10.2).

1. Every metric is recomputed from its numerator/denominator/components and checked for valid
   denominators and impossible proportions.
2. Key value figures are recomputed independently with pandas from the validated rows (a second
   code path, not the DuckDB query that produced them).
3. Narrative text may cite only known evidence ids, and any number in it must match a verified value.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from analytics.config import load_config
from analytics.evidence import Eligibility, Evidence, Metric
from analytics.store import Store

TOL = 1e-6
BOUNDED_PCT = {"external_share", "local_supplier_share", "valid_coverage"}


@dataclass
class VerificationReport:
    checked_metrics: int = 0
    independent_checks: int = 0
    issues: list[str] = field(default_factory=list)
    narrative_issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def as_dict(self) -> dict:
        return {"checked_metrics": self.checked_metrics, "independent_checks": self.independent_checks,
                "issues": list(self.issues), "ok": self.ok, "narrative_issues": list(self.narrative_issues)}


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))


def recompute(m: Metric) -> float | None:
    if m.formula in ("pct_change", "pct", "per100", "ratio"):
        if m.numerator is None or m.denominator is None or m.denominator <= 0:
            raise ValueError("invalid or non-positive denominator")
        r = m.numerator / m.denominator
        return {"pct_change": 100 * (r - 1), "pct": 100 * r, "per100": 100 * r, "ratio": r}[m.formula]
    if m.formula == "mean":
        if not m.components:
            raise ValueError("mean without components")
        return sum(m.components) / len(m.components)
    if m.formula == "weighted_score":
        if len(m.components) != len(m.weights) or not _close(sum(m.weights), 1.0):
            raise ValueError("weights must match components and sum to 1")
        if any(c < -TOL or c > 1 + TOL for c in m.components):
            raise ValueError("score component outside [0, 1]")
        return 100 * sum(w * c for w, c in zip(m.weights, m.components))
    if m.formula == "identity":
        return m.numerator if m.numerator is not None else None
    raise ValueError(f"unknown formula {m.formula}")


def verify_evidence(ev: Evidence, store: Store, report: VerificationReport) -> None:
    cfg = load_config()
    where = ev.evidence_id
    if ev.dataset_version != store.dataset_version:
        report.issues.append(f"{where}: dataset version mismatch")
    if ev.metric_version != cfg["metric_version"]:
        report.issues.append(f"{where}: metric version mismatch")
    if ev.candidate and ev.eligibility != Eligibility.ELIGIBLE:
        report.issues.append(f"{where}: candidate without eligibility")
    if ev.eligibility == Eligibility.SUPPRESSED and (ev.metrics or ev.series):
        report.issues.append(f"{where}: suppressed evidence discloses values")
    win = store.windows.as_dict()
    if "current" in ev.windows and ev.windows["current"] != win["current"]:
        report.issues.append(f"{where}: current window mismatch")
    if "reference" in ev.windows and ev.windows["reference"] != win["reference"]:
        report.issues.append(f"{where}: reference window mismatch")
    for m in ev.metrics:
        report.checked_metrics += 1
        if m.value is None or math.isnan(m.value) or math.isinf(m.value):
            report.issues.append(f"{where}.{m.name}: non-finite value")
            continue
        try:
            expected = recompute(m)
        except ValueError as exc:
            report.issues.append(f"{where}.{m.name}: {exc}")
            continue
        if expected is not None and not _close(expected, m.value):
            report.issues.append(f"{where}.{m.name}: value {m.value} != recomputed {expected}")
        if m.name in BOUNDED_PCT and not (-TOL <= m.value <= 100 + TOL):
            report.issues.append(f"{where}.{m.name}: impossible proportion {m.value}")
    _independent(ev, store, report)


def _independent(ev: Evidence, store: Store, report: VerificationReport) -> None:
    if ev.eligibility != Eligibility.ELIGIBLE or ev.region == "ALL":
        return
    df = store.frame
    seg = df[(df["buyer_region"] == ev.region) & (df["product_category"] == ev.category)]

    def total(window) -> float:
        lo, hi = window
        return float(seg.loc[(seg["month"] >= lo) & (seg["month"] <= hi), "net_amount"].sum())

    checks: list[tuple[str, float | None, float]] = []
    vg = ev.metric("value_growth")
    if vg is not None and "reference" in ev.windows:
        checks += [("value_growth.numerator", vg.numerator, total(ev.windows["current"])),
                   ("value_growth.denominator", vg.denominator, total(ev.windows["reference"]))]
    es = ev.metric("external_share")
    if es is not None:
        cur = seg[(seg["month"] >= ev.windows["current"][0]) & (seg["month"] <= ev.windows["current"][1])]
        ext = float(cur.loc[cur["seller_region"] != cur["buyer_region"], "net_amount"].sum())
        checks += [("external_share.numerator", es.numerator, ext),
                   ("external_share.denominator", es.denominator, total(ev.windows["current"]))]
    for name, got, want in checks:
        report.independent_checks += 1
        if got is None or abs(got - want) > 0.01 + 1e-9 * abs(want):
            report.issues.append(f"{ev.evidence_id}.{name}: {got} differs from independent recompute {want}")


_NUM = re.compile(r"(?<![A-Za-z0-9-])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![A-Za-z0-9-])\d+(?:\.\d+)?")
_EVID = re.compile(r"EV-[A-Z]{3}-(?:[A-Z]{2}|ALLALL)-[0-9A-F]{6}")


def allowed_numbers(evidence: list[Evidence]) -> set[float]:
    cfg = load_config()
    vals: set[float] = {12.0, 100.0}
    for ev in evidence:
        for m in ev.metrics:
            for x in (m.value, m.numerator, m.denominator, *m.components):
                if x is not None:
                    vals |= {round(x, 0), round(x, 1), round(x, 2)}
        for w in ev.windows.values():
            for s in w:
                vals |= {float(s[:4])}
    for section in ("emerging", "untapped", "seasonal", "blue_ocean"):
        for v in cfg[section].values():
            if isinstance(v, (int, float)):
                vals.add(float(v))
    return vals


def verify_narrative(narrative: dict, cited: list[Evidence], report: VerificationReport) -> None:
    known = {e.evidence_id for e in cited}
    allowed = allowed_numbers(cited)
    for f in narrative.get("findings", []):
        for eid in f.get("evidence_ids", []):
            if eid not in known:
                report.issues.append(f"narrative cites unknown evidence id {eid!r}")
    texts = [narrative.get("summary", "")] + narrative.get("next_steps", []) + \
        [f.get("interpretation", "") + " " + f.get("uncertainty", "") for f in narrative.get("findings", [])]
    for text in texts:
        for eid in _EVID.findall(text):
            if eid not in known:
                report.issues.append(f"narrative mentions unknown evidence id {eid!r}")
        for token in _NUM.findall(_EVID.sub(" ", text)):
            x = float(token.replace(",", ""))
            if not any(abs(x - a) <= 0.051 for a in allowed):
                report.issues.append(f"narrative contains unverified number {token!r}")
