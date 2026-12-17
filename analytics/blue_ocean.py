"""Blue-ocean candidate engine (Project Concept §8.2): strong growing demand vs observed supplier presence.

The score is a screening heuristic, not market size, competition intensity, probability of
success or proof of Blue Ocean Strategy. Weight sensitivity follows the OECD composite-indicator
handbook practice of reporting rank stability under alternative weights.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from analytics.config import load_config, load_taxonomy
from analytics.evidence import (Eligibility, Evidence, Metric, ToolResult, ToolStatus, make_evidence_id,
                                scope_segments)
from analytics.gates import GateResult, cell_gate, combine, percentile_ranks
from analytics.store import Store

TOOL = "rank_blue_ocean"


def weight_sets(base: dict, delta: float) -> dict[str, tuple[float, float, float]]:
    keys = ["volume", "growth", "inverse_density"]
    b = [base[k] for k in keys]
    sets = {"base": tuple(b), "equal": (1 / 3, 1 / 3, 1 / 3)}
    for i, k in enumerate(keys):
        for sign, tag in ((1, "+"), (-1, "-")):
            w = list(b)
            w[i] = max(0.0, w[i] + sign * delta)
            tot = sum(w)
            sets[f"{k}{tag}{delta:.2f}"] = tuple(x / tot for x in w)
    return sets


def hhi_band(hhi: float) -> str:
    if hhi < 1000:
        return "unconcentrated (HHI < 1,000)"
    if hhi <= 1800:
        return "moderately concentrated (HHI 1,000–1,800)"
    return "highly concentrated (HHI > 1,800)"


def rank_blue_ocean(store: Store, regions=None, categories=None, top_k: int | None = None) -> ToolResult:
    t0 = time.perf_counter()
    cfg = load_config()
    bc = cfg["blue_ocean"]
    w = store.windows
    cur = store.window_stats(*w.current)
    ref = store.window_stats(*w.reference)
    all_regions = sorted(load_taxonomy()["regions"])
    wanted = set(scope_segments(regions, categories))
    cats = sorted({c for _, c in wanted})
    wsets = weight_sets(bc["weights"], bc["sensitivity_delta"])
    evidence: list[Evidence] = []

    for category in cats:
        rows, gates = {}, {}
        for region in all_regions:
            rc = store.segment_row(cur, region, category)
            rr = store.segment_row(ref, region, category)
            gate = combine(cell_gate(rc, cfg, "current"), cell_gate(rr, cfg, "reference"))
            if gate.ok and rr["value"] <= 0:
                gate = GateResult(Eligibility.INSUFFICIENT_EVIDENCE, ["NO_BASELINE"], ["No reference baseline."])
            rows[region], gates[region] = (rc, rr), gate
        peers = [r for r in all_regions if gates[r].ok]
        table = None
        if len(peers) >= bc["min_peers"]:
            table = pd.DataFrame({
                "region": peers,
                "V": [rows[r][0]["value"] for r in peers],
                "G": [100 * (rows[r][0]["value"] / rows[r][1]["value"] - 1) for r in peers],
                "D": [100 * rows[r][0]["sellers"] / rows[r][0]["buyers"] for r in peers],
            }).set_index("region")
            table["pV"], table["pG"], table["pD"] = (percentile_ranks(table["V"]), percentile_ranks(table["G"]),
                                                     percentile_ranks(table["D"]))
            for name, (wv, wg, wd) in wsets.items():
                table[f"score_{name}"] = 100 * (wv * table["pV"] + wg * table["pG"] + wd * (1 - table["pD"]))
                table[f"rank_{name}"] = table[f"score_{name}"].rank(ascending=False, method="min").astype(int)
            med_v, med_d = float(table["V"].median()), float(table["D"].median())

        for region in all_regions:
            if (region, category) not in wanted:
                continue
            gate = gates[region]
            ev = Evidence(
                evidence_id=make_evidence_id(TOOL, store.dataset_version, cfg["metric_version"], region, category),
                tool=TOOL, dataset_version=store.dataset_version, metric_version=cfg["metric_version"],
                region=region, category=category, windows=w.as_dict(), eligibility=gate.eligibility,
                quality_flags=list(gate.flags), reasons=list(gate.reasons),
                trace=[{"query": "window_stats", "params": list(w.current)},
                       {"query": "window_stats", "params": list(w.reference)}],
            )
            if gate.ok and table is None:
                ev.eligibility = Eligibility.INSUFFICIENT_EVIDENCE
                ev.quality_flags.append("TOO_FEW_PEERS")
                ev.reasons.append(f"Fewer than {bc['min_peers']} eligible regions in this category.")
            if ev.eligibility == Eligibility.ELIGIBLE:
                t = table.loc[region]
                rc, rr = rows[region]
                wv, wg, wd = wsets["base"]
                ev.metrics = [
                    Metric(name="demand_value", label="Net value, current 12m", formula="identity",
                           value=float(t["V"]), unit="CNY"),
                    Metric(name="value_growth", label="Net value growth vs reference 12m", formula="pct_change",
                           numerator=rc["value"], denominator=rr["value"], value=float(t["G"]), unit="%"),
                    Metric(name="supplier_density", label="Distinct sellers per 100 distinct buyers",
                           formula="per100", numerator=rc["sellers"], denominator=rc["buyers"],
                           value=float(t["D"]), unit="per 100 buyers"),
                    Metric(name="pV", label="Percentile rank of demand (within category)", formula="identity",
                           value=float(t["pV"]), unit="0–1"),
                    Metric(name="pG", label="Percentile rank of growth", formula="identity",
                           value=float(t["pG"]), unit="0–1"),
                    Metric(name="pD", label="Percentile rank of supplier density", formula="identity",
                           value=float(t["pD"]), unit="0–1"),
                    Metric(name="score", label="Blue-ocean screening score", formula="weighted_score",
                           components=[float(t["pV"]), float(t["pG"]), float(1 - t["pD"])],
                           weights=[wv, wg, wd], value=float(t["score_base"]), unit="0–100"),
                    Metric(name="peer_count", label="Eligible peer regions", formula="identity",
                           value=len(table), unit="regions"),
                ]
                ranks = {name: int(t[f"rank_{name}"]) for name in wsets}
                ev.extra = {
                    "rank_in_category": ranks["base"],
                    "sensitivity_ranks": ranks,
                    "rank_stable": min(ranks.values()) == max(ranks.values()),
                    "concentration": hhi_band(float(rc["hhi"])) if not pd.isna(rc["hhi"]) else "unavailable",
                    "peer_median_value": med_v, "peer_median_density": med_d,
                }
                passes = t["G"] > 0 and t["V"] >= med_v and t["D"] <= med_d
                ev.candidate = bool(passes and t["score_base"] >= bc["min_score"])
                if not ev.candidate:
                    ev.reasons.append("Did not meet the screening filter (growth > 0, demand ≥ peer median, "
                                      f"supplier density ≤ peer median, score ≥ {bc['min_score']:.0f}).")
                ev.caveats.append("Screening heuristic only. Low supplier density can reflect barriers, "
                                  "concentration or missing coverage; validate substitution, capacity, "
                                  "willingness to pay and feasibility before recommending entry.")
            evidence.append(ev)

    cands = sorted((e for e in evidence if e.candidate), key=lambda e: -e.value("score"))
    for i, e in enumerate(cands, start=1):
        e.rank = i
    if top_k:
        cands = cands[:top_k]
    eligible = [e for e in evidence if e.eligibility == Eligibility.ELIGIBLE]
    status = ToolStatus.OK if eligible else ToolStatus.INSUFFICIENT_EVIDENCE
    msg = (f"{len(cands)} blue-ocean screening candidate(s) among {len(eligible)} eligible of {len(evidence)} segments."
           if eligible else "No segment in scope has sufficient evidence for peer ranking.")
    return ToolResult(tool=TOOL, status=status, message=msg,
                      params={"regions": regions or [], "categories": categories or [], "top_k": top_k},
                      candidates=[e.evidence_id for e in cands], evidence=evidence,
                      latency_ms=(time.perf_counter() - t0) * 1000)
