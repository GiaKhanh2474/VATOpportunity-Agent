"""Seasonal-opportunity engine (Project Concept §8.1): recurring month-of-year peaks.

Training = the 24 months before the current window; holdout = the current 12 months.
The holdout check is a retrospective recurrence test, not a live forecast.
"""
from __future__ import annotations

import calendar
import time

import numpy as np

from analytics.config import load_config
from analytics.evidence import (Eligibility, Evidence, Metric, ToolResult, ToolStatus, make_evidence_id,
                                scope_segments)
from analytics.gates import cell_gate, combine
from analytics.store import Store, shift_month

TOOL = "detect_seasonal"


def _year_windows(store: Store) -> list[tuple[str, str]]:
    end = store.windows.as_of
    return [(shift_month(end, -12 * k - 11), shift_month(end, -12 * k)) for k in (2, 1, 0)]


def detect_seasonal(store: Store, regions=None, categories=None, top_k: int | None = None) -> ToolResult:
    t0 = time.perf_counter()
    cfg = load_config()
    sc = cfg["seasonal"]
    years = _year_windows(store)  # [train1, train2, holdout]
    stats = [store.window_stats(*y) for y in years]
    monthly = store.monthly()
    evidence: list[Evidence] = []
    labels = ["training year 1", "training year 2", "holdout year"]

    for region, category in scope_segments(regions, categories):
        gates = [cell_gate(store.segment_row(st, region, category), cfg, lab) for st, lab in zip(stats, labels)]
        gate = combine(*gates)
        ev = Evidence(
            evidence_id=make_evidence_id(TOOL, store.dataset_version, cfg["metric_version"], region, category),
            tool=TOOL, dataset_version=store.dataset_version, metric_version=cfg["metric_version"],
            region=region, category=category,
            windows={"training": [years[0][0], years[1][1]], "holdout": list(years[2])},
            eligibility=gate.eligibility, quality_flags=list(gate.flags), reasons=list(gate.reasons),
            trace=[{"query": "window_stats", "params": list(y)} for y in years]
            + [{"query": "monthly", "params": [store.qa.first_month, store.qa.last_month]}],
        )
        if gate.ok:
            seg = monthly[(monthly["region"] == region) & (monthly["category"] == category)].set_index("month")["value"]
            vals = [np.array([seg.get(shift_month(y[0], i), 0.0) for i in range(12)]) for y in years]
            means = [float(v.mean()) for v in vals]
            idx = [v / m for v, m in zip(vals, means)]  # I(y, m)
            s_m = (idx[0] + idx[1]) / 2
            month_names = [calendar.month_abbr[int(shift_month(years[0][0], i)[-2:])] for i in range(12)]
            peaks = [i for i in range(12)
                     if s_m[i] >= sc["min_index"] and idx[0][i] > sc["min_year_index"] and idx[1][i] > sc["min_year_index"]]
            recurred = {i: bool(idx[2][i] > sc["min_year_index"]) for i in peaks}
            for i in peaks:
                mn = month_names[i]
                ev.metrics += [
                    Metric(name=f"seasonal_index_{mn}", label=f"Seasonal index S for {mn} (training mean)",
                           formula="mean", components=[float(idx[0][i]), float(idx[1][i])], value=float(s_m[i]),
                           unit="index (1 = average month)"),
                    Metric(name=f"train1_index_{mn}", label=f"{mn} index, training year 1", formula="ratio",
                           numerator=float(vals[0][i]), denominator=means[0], value=float(idx[0][i]), unit="index"),
                    Metric(name=f"train2_index_{mn}", label=f"{mn} index, training year 2", formula="ratio",
                           numerator=float(vals[1][i]), denominator=means[1], value=float(idx[1][i]), unit="index"),
                    Metric(name=f"holdout_index_{mn}", label=f"{mn} index, holdout year", formula="ratio",
                           numerator=float(vals[2][i]), denominator=means[2], value=float(idx[2][i]), unit="index"),
                ]
            mae_s = np.abs(s_m - idx[2])
            mae_flat = np.abs(1.0 - idx[2])
            ev.metrics += [
                Metric(name="holdout_mae_seasonal", label="Holdout MAE of seasonal profile", formula="mean",
                       components=[float(x) for x in mae_s], value=float(mae_s.mean()), unit="index points"),
                Metric(name="holdout_mae_flat", label="Holdout MAE of flat (no-season) baseline", formula="mean",
                       components=[float(x) for x in mae_flat], value=float(mae_flat.mean()), unit="index points"),
            ]
            ev.extra = {"peak_months": [month_names[i] for i in peaks],
                        "recurred": {month_names[i]: r for i, r in recurred.items()},
                        "max_index": float(max((s_m[i] for i in peaks), default=s_m.max()))}
            ev.series = {"month_names": month_names,
                         "train1": [float(x) for x in idx[0]], "train2": [float(x) for x in idx[1]],
                         "holdout": [float(x) for x in idx[2]], "seasonal_index": [float(x) for x in s_m]}
            if peaks and all(recurred.values()):
                ev.candidate = True
                ev.quality_flags.append("RECURRED_IN_HOLDOUT")
            elif peaks:
                ev.quality_flags.append("NOT_RECURRED_IN_HOLDOUT")
                ev.reasons.append("Training-year peak did not recur in the holdout year.")
            else:
                ev.reasons.append(f"No month with S ≥ {sc['min_index']} and index > 1 in both training years.")
            ev.caveats.append("Within-year normalisation reduces level shifts but not holiday timing or price "
                              "effects. Use as a planning window, not a guaranteed forecast.")
        evidence.append(ev)

    cands = sorted((e for e in evidence if e.candidate), key=lambda e: -e.extra["max_index"])
    for i, e in enumerate(cands, start=1):
        e.rank = i
    if top_k:
        cands = cands[:top_k]
    eligible = [e for e in evidence if e.eligibility == Eligibility.ELIGIBLE]
    status = ToolStatus.OK if eligible else ToolStatus.INSUFFICIENT_EVIDENCE
    msg = (f"{len(cands)} validated seasonal candidate(s) among {len(eligible)} eligible of {len(evidence)} segments."
           if eligible else "No segment in scope has three complete eligible years.")
    return ToolResult(tool=TOOL, status=status, message=msg,
                      params={"regions": regions or [], "categories": categories or [], "top_k": top_k},
                      candidates=[e.evidence_id for e in cands], evidence=evidence,
                      latency_ms=(time.perf_counter() - t0) * 1000)
