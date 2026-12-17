from __future__ import annotations

import pandas as pd

from analytics.config import category_label, load_config, load_taxonomy, region_label
from analytics.evidence import Eligibility, Evidence
from analytics.store import Store
from web.state import SIGNALS, screening

STATUS_LABEL = {"candidate": "Candidate", "screened": "Screened out", "insufficient": "Insufficient evidence",
                "suppressed": "Suppressed"}


def status_of(ev: Evidence) -> str:
    if ev.eligibility == Eligibility.SUPPRESSED:
        return "suppressed"
    if ev.eligibility == Eligibility.INSUFFICIENT_EVIDENCE:
        return "insufficient"
    return "candidate" if ev.candidate else "screened"


def cell(ev: Evidence, name: str) -> dict:
    m = ev.metric(name)
    if m is None or ev.eligibility == Eligibility.SUPPRESSED:
        return {"text": "—", "sort": None, "cls": "na"}
    v = m.value
    if m.formula == "pct_change":
        arrow, cls = ("▲", "up") if v > 0 else (("▼", "down") if v < 0 else ("", ""))
        return {"text": f"{arrow} {v:+.1f}%", "sort": v, "cls": cls}
    if m.unit == "%":
        return {"text": f"{v:.1f}%", "sort": v, "cls": ""}
    if m.unit == "CNY":
        return {"text": f"{v:,.0f}", "sort": v, "cls": ""}
    if m.unit == "months of 12":
        return {"text": f"{v:.0f}/12", "sort": v, "cls": ""}
    if m.unit == "0–100":
        return {"text": f"{v:.1f}", "sort": v, "cls": ""}
    if m.unit in ("segments", "months", "regions", "peers", "invoices"):
        return {"text": f"{v:,.0f}", "sort": v, "cls": ""}
    return {"text": f"{v:.2f}", "sort": v, "cls": ""}


def _seasonal_cells(ev: Evidence) -> list[dict]:
    if ev.eligibility == Eligibility.SUPPRESSED:
        return [{"text": "—", "sort": None, "cls": "na"}] * 3
    peaks = ev.extra.get("peak_months") or []
    if not peaks:
        return [{"text": "none", "sort": 0, "cls": "na"}, {"text": "—", "sort": None, "cls": "na"},
                {"text": "—", "sort": None, "cls": "na"}]
    top = max(peaks, key=lambda p: ev.value(f"seasonal_index_{p}") or 0)
    return [{"text": ", ".join(peaks), "sort": len(peaks), "cls": ""}, cell(ev, f"seasonal_index_{top}"),
            cell(ev, f"holdout_index_{top}")]


COLUMNS = {
    "emerging": [("Value growth", "value_growth"), ("Invoice growth", "invoice_growth"),
                 ("Persistence", "persistence"), ("Current value (CNY)", "current_value")],
    "untapped": [("External share", "external_share"), ("Local sellers /100 buyers", "local_seller_density"),
                 ("Demand (CNY)", "demand_value"), ("Peer median demand", "peer_median_value")],
    "seasonal": [("Peak months", None), ("Seasonal index", None), ("Holdout index", None)],
    "blue_ocean": [("Score", "score"), ("Value growth", "value_growth"), ("Sellers /100 buyers", "supplier_density"),
                   ("Demand (CNY)", "demand_value")],
}


COLUMN_HELP = {
    "Value growth": "Net invoice value in the latest 12 complete months compared with the previous 12 (%).",
    "Invoice growth": "Change in the number of invoices between the two windows (%).",
    "Persistence": "Months of the latest 12 whose value exceeded the same month a year earlier.",
    "Current value (CNY)": "Net invoice value bought by the segment in the latest 12 months.",
    "External share": "Share of purchase value bought from sellers registered in other regions.",
    "Local sellers /100 buyers": "Distinct local sellers per 100 distinct buyers in the segment.",
    "Demand (CNY)": "Net purchase value of the segment in the latest 12 months.",
    "Peer median demand": "Median demand for the same category across the other regions.",
    "Peak months": "Months whose seasonal index is at least 1.25 in both training years.",
    "Seasonal index": "Mean of the two training years' monthly index for the strongest peak (1 = average month).",
    "Holdout index": "The same month's index in the held-out third year.",
    "Score": "Blue-ocean screening score from 0 to 100: percentile of volume, growth and inverse seller density.",
    "Sellers /100 buyers": "Distinct sellers serving the segment per 100 distinct buyers.",
}


def explorer_rows(signal: str, region: str = "", category: str = "", store: Store | None = None) -> list[dict]:
    res = screening(store)[signal]
    rows = []
    for ev in res.evidence:
        if (region and ev.region != region) or (category and ev.category != category):
            continue
        st = status_of(ev)
        cells = _seasonal_cells(ev) if signal == "seasonal" else [cell(ev, n) for _, n in COLUMNS[signal]]
        extra = ""
        if signal == "blue_ocean" and st == "candidate":
            extra = "stable" if ev.extra.get("rank_stable") else "weight-sensitive"
        rows.append({"id": ev.evidence_id, "region": ev.region, "category": ev.category,
                     "segment": f"{region_label(ev.region)} · {category_label(ev.category)}", "status": st,
                     "status_label": STATUS_LABEL[st], "rank": ev.rank, "cells": cells, "flags": ev.quality_flags,
                     "note": extra})
    order = {"candidate": 0, "screened": 1, "insufficient": 2, "suppressed": 3}
    rows.sort(key=lambda r: (order[r["status"]], r["rank"] if r["rank"] is not None else 999, r["id"]))
    return rows


def matrix(store: Store | None = None) -> dict:
    tax = load_taxonomy()
    res = screening(store)
    seg_status = res["coverage"].evidence[0].extra.get("segment_status", {})
    regions, cats = sorted(tax["regions"]), sorted(tax["categories"])
    hits: dict[str, list[str]] = {}
    for key, (_, label, _) in SIGNALS.items():
        for ev in res[key].candidate_evidence():
            hits.setdefault(f"{ev.region}{ev.category}", []).append(label)
    cells = []
    for yi, r in enumerate(regions):
        for xi, c in enumerate(cats):
            st = seg_status.get(f"{r}{c}", "ELIGIBLE")
            sig = hits.get(f"{r}{c}", [])
            value = -1 if st == "SUPPRESSED" else (-0.5 if st == "INSUFFICIENT_EVIDENCE" and not sig else len(sig))
            cells.append({"x": xi, "y": yi, "value": value, "signals": sig, "status": st,
                          "label": f"{region_label(r)} · {category_label(c)}", "region": r, "category": c})
    return {"regions": [region_label(r) for r in regions], "region_codes": regions,
            "categories": [f"{c} {tax['categories'][c]['name']}" for c in cats], "category_codes": cats,
            "cells": cells, "hits": hits}


def hot_list(store: Store | None = None, n: int = 10) -> list[dict]:
    res = screening(store)
    segs: dict[str, dict] = {}
    for key, (_, label, _) in SIGNALS.items():
        for ev in res[key].candidate_evidence():
            seg = segs.setdefault(f"{ev.region}{ev.category}", {"region": ev.region, "category": ev.category,
                                                                 "signals": [], "evidence": [], "score": 0.0})
            seg["signals"].append(label)
            seg["evidence"].append(ev.evidence_id)
            if key == "blue_ocean":
                seg["score"] = ev.value("score") or 0.0
    ranked = sorted(segs.values(), key=lambda x: (-len(x["signals"]), -x["score"], x["region"], x["category"]))
    for item in ranked:
        item["label"] = f"{region_label(item['region'])} · {category_label(item['category'])}"
    return ranked[:n]


def overview(store: Store) -> dict:
    res = screening(store)
    cov = res["coverage"].evidence[0]
    m = matrix(store)
    counts = {key: len(res[key].candidates) for key in SIGNALS}
    multi = sorted(((k, v) for k, v in m["hits"].items() if len(v) >= 2), key=lambda kv: (-len(kv[1]), kv[0]))
    n_seg = len(m["cells"])
    suppressed = int(cov.value("segments_suppressed") or 0)
    insufficient = int(cov.value("segments_insufficient") or 0)
    w = store.windows
    lead = ""
    if multi:
        k, sig = multi[0]
        lead = f" The strongest overlap is {region_label(k[0])} · {category_label(k[1])} ({' + '.join(sig)})."
    conclusion = (f"In the latest 12 complete months ({w.current[0]} to {w.current[1]}) compared with the previous 12, "
                  f"{counts['emerging']} segments show persistent growth, {counts['untapped']} rely mainly on sellers "
                  f"from other regions, {counts['seasonal']} have a recurring seasonal peak and {counts['blue_ocean']} "
                  f"rank as blue-ocean candidates. {len(multi)} segments meet two or more signals.{lead} "
                  f"{suppressed} of {n_seg} segments are suppressed for privacy and {insufficient} lack enough "
                  f"evidence; they are shown as unavailable, not as zero.")
    return {"conclusion": conclusion, "counts": counts, "multi": [
        {"key": k, "label": f"{region_label(k[0])} · {category_label(k[1])}", "signals": v} for k, v in multi],
        "matrix": m, "coverage": cov, "n_segments": n_seg, "suppressed": suppressed, "insufficient": insufficient,
        "eligible": int(cov.value("segments_eligible") or 0)}


def segment_series(store: Store, ev: Evidence) -> dict | None:
    if ev.eligibility == Eligibility.SUPPRESSED or ev.region == "ALL":
        return None
    if ev.tool == "detect_seasonal" and ev.series:
        return {"kind": "seasonal", **ev.series}
    w = store.windows
    mon = store.monthly(w.reference[0], w.current[1])
    seg = mon[(mon["region"] == ev.region) & (mon["category"] == ev.category)].set_index("month")["value"]
    ref_months = [str(p) for p in pd.period_range(w.reference[0], w.reference[1], freq="M")]
    cur_months = [str(p) for p in pd.period_range(w.current[0], w.current[1], freq="M")]
    return {"kind": "trend", "labels": [m[5:] for m in cur_months],
            "reference": [round(float(seg.get(m, 0.0)), 2) for m in ref_months],
            "current": [round(float(seg.get(m, 0.0)), 2) for m in cur_months],
            "reference_label": f"{w.reference[0]} to {w.reference[1]}",
            "current_label": f"{w.current[0]} to {w.current[1]}"}


def peer_benchmark(ev: Evidence, store: Store | None = None) -> list[dict]:
    key = next((k for k, (tool, _, _) in SIGNALS.items() if tool == ev.tool), None)
    metric = {"untapped": "external_share", "blue_ocean": "score", "emerging": "value_growth"}.get(key or "")
    if not metric:
        return []
    out = []
    for peer in screening(store)[key].evidence:
        if peer.category != ev.category:
            continue
        val = None if peer.eligibility == Eligibility.SUPPRESSED else peer.value(metric)
        out.append({"region": region_label(peer.region), "value": None if val is None else round(val, 2),
                    "self": peer.region == ev.region, "status": status_of(peer)})
    return out


def methodology() -> dict:
    cfg = load_config()
    return {"cfg": cfg, "tax": load_taxonomy()}
