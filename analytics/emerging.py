"""Emerging-market engine (Project Concept §7.1): persistent growth, not size or a one-off spike."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from analytics.config import load_config
from analytics.evidence import (Eligibility, Evidence, Metric, ToolResult, ToolStatus, make_evidence_id,
                                scope_segments)
from analytics.gates import GateResult, cell_gate, combine
from analytics.store import Store, shift_month

TOOL = "detect_emerging"


def _series(monthly: pd.DataFrame, region: str, category: str) -> pd.Series:
    seg = monthly[(monthly["region"] == region) & (monthly["category"] == category)]
    return seg.set_index("month")["value"]


def detect_emerging(store: Store, regions=None, categories=None, top_k: int | None = None) -> ToolResult:
    t0 = time.perf_counter()
    cfg = load_config()
    ec = cfg["emerging"]
    w = store.windows
    cur = store.window_stats(*w.current)
    ref = store.window_stats(*w.reference)
    monthly = store.monthly()
    cur_months = [shift_month(w.current[0], i) for i in range(12)]
    evidence: list[Evidence] = []

    for region, category in scope_segments(regions, categories):
        rc = store.segment_row(cur, region, category)
        rr = store.segment_row(ref, region, category)
        g_cur = cell_gate(rc, cfg, "current")
        if g_cur.ok and (rr is None or rr["value"] <= 0 or rr["invoices"] == 0):
            gate = GateResult(Eligibility.INSUFFICIENT_EVIDENCE, ["NEWLY_OBSERVED"],
                              ["No reference-period activity: segment is newly observed. Growth is not "
                               "defined (not treated as infinite growth)."])
        else:
            gate = combine(g_cur, cell_gate(rr, cfg, "reference"))
        ev = Evidence(
            evidence_id=make_evidence_id(TOOL, store.dataset_version, cfg["metric_version"], region, category),
            tool=TOOL, dataset_version=store.dataset_version, metric_version=cfg["metric_version"],
            region=region, category=category, windows=w.as_dict(), eligibility=gate.eligibility,
            quality_flags=list(gate.flags), reasons=list(gate.reasons),
            trace=[{"query": "window_stats", "params": list(w.current)},
                   {"query": "window_stats", "params": list(w.reference)},
                   {"query": "monthly", "params": [store.qa.first_month, store.qa.last_month]}],
        )
        if gate.ok:
            s = _series(monthly, region, category)
            vc, vr = rc["value"], rr["value"]
            nc, nr = rc["invoices"], rr["invoices"]
            qc, qr = rc["quantity"], rr["quantity"]
            g = 100 * (vc / vr - 1)
            h = 100 * (nc / nr - 1)
            yoy = [(s.get(m, 0.0), s.get(shift_month(m, -12), 0.0)) for m in cur_months]
            persistence = sum(1 for a, b in yoy if b > 0 and a > b)
            cur_vals = np.array([s.get(m, 0.0) for m in cur_months])
            med = float(np.median(cur_vals))
            spike = med > 0 and cur_vals.max() > ec["spike_ratio"] * med
            ev.metrics = [
                Metric(name="value_growth", label="Net value growth, current vs reference 12m",
                       formula="pct_change", numerator=vc, denominator=vr, value=g, unit="%"),
                Metric(name="invoice_growth", label="Distinct invoice growth", formula="pct_change",
                       numerator=nc, denominator=nr, value=h, unit="%"),
                Metric(name="quantity_growth", label="Quantity growth (comparable units)",
                       formula="pct_change", numerator=qc, denominator=qr, value=100 * (qc / qr - 1) if qr else 0.0,
                       unit="%"),
                Metric(name="persistence", label="Months with positive YoY value growth",
                       formula="identity", numerator=persistence, denominator=12, value=persistence,
                       unit="months of 12"),
                Metric(name="current_value", label="Net value, current 12m", formula="identity",
                       value=vc, unit="CNY"),
                Metric(name="current_invoices", label="Distinct invoices, current 12m", formula="identity",
                       value=nc, unit="invoices"),
            ]
            if spike:
                ev.quality_flags.append("ONE_MONTH_SPIKE")
                ev.caveats.append("A single month dominates the current window; treated as a spike, "
                                  "not sustained demand.")
            if g >= ec["min_value_growth_pct"] and h <= ec["min_count_growth_pct"]:
                ev.quality_flags.append("PRICE_OR_VALUE_ONLY")
                ev.caveats.append("Value rose while invoice counts did not: likely price or mix change, "
                                  "not more transactions.")
            ev.candidate = (g >= ec["min_value_growth_pct"] and h > ec["min_count_growth_pct"]
                            and persistence >= ec["min_persistence"] and not spike)
            if not ev.candidate and not ev.reasons:
                ev.reasons.append("Did not meet the frozen emerging-market filter "
                                  f"(G ≥ {ec['min_value_growth_pct']:.0f}%, H > 0%, P ≥ {ec['min_persistence']}/12, "
                                  "no spike).")
            ev.series = {"months": list(s.index), "values": [float(v) for v in s.values]}
            ev.caveats.append("Observed invoice activity, not total demand; check coverage, prices and "
                              "policy context before acting.")
        evidence.append(ev)

    cands = sorted((e for e in evidence if e.candidate),
                   key=lambda e: (-e.value("value_growth"), -e.value("persistence"), -e.value("current_value")))
    for i, e in enumerate(cands, start=1):
        e.rank = i
    if top_k:
        cands = cands[:top_k]
    eligible = [e for e in evidence if e.eligibility == Eligibility.ELIGIBLE]
    status = ToolStatus.OK if eligible else ToolStatus.INSUFFICIENT_EVIDENCE
    msg = (f"{len(cands)} emerging candidate(s) among {len(eligible)} eligible of {len(evidence)} segments."
           if eligible else "No segment in scope has sufficient evidence.")
    return ToolResult(tool=TOOL, status=status, message=msg,
                      params={"regions": regions or [], "categories": categories or [], "top_k": top_k},
                      candidates=[e.evidence_id for e in cands], evidence=evidence,
                      latency_ms=(time.perf_counter() - t0) * 1000)
