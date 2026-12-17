"""Untapped-market engine (Project Concept §7.2): geographic supply-gap hypotheses."""
from __future__ import annotations

import time

import numpy as np

from analytics.config import load_config, load_taxonomy
from analytics.evidence import (Eligibility, Evidence, Metric, ToolResult, ToolStatus, make_evidence_id,
                                scope_segments)
from analytics.gates import GateResult, cell_gate
from analytics.store import Store

TOOL = "detect_untapped"
INTERPRETATION = ("High external sourcing may reflect specialisation, scale economies, logistics or "
                  "headquarters registration rather than unmet demand. Do not infer import substitution; "
                  "request capacity, transport-cost and customer evidence first.")


def detect_untapped(store: Store, regions=None, categories=None, top_k: int | None = None) -> ToolResult:
    t0 = time.perf_counter()
    cfg = load_config()
    uc, priv = cfg["untapped"], cfg["privacy"]
    w = store.windows
    cur = store.window_stats(*w.current)
    all_regions = sorted(load_taxonomy()["regions"])
    wanted = set(scope_segments(regions, categories))
    cats = sorted({c for _, c in wanted})
    evidence: list[Evidence] = []

    for category in cats:
        rows, gates = {}, {}
        for region in all_regions:  # peers always use every region, whatever the filter
            row = store.segment_row(cur, region, category)
            gate = cell_gate(row, cfg, "current")
            if gate.ok:
                if 0 < row["local_sellers"] < priv["min_component_units"]:
                    gate = GateResult(Eligibility.SUPPRESSED, ["COMPONENT_SUPPRESSED"],
                                      ["Local/external split suppressed: local supplier component below "
                                       "minimum support."])
                elif row["gross_valid_value"] > 0 and \
                        100 * row["credit_value"] / row["gross_valid_value"] > cfg["volume"]["max_credit_share_pct"]:
                    gate = GateResult(Eligibility.INSUFFICIENT_EVIDENCE, ["CREDIT_DISTORTION"],
                                      ["Credit notes distort the sourcing ratio; abstaining."])
            rows[region], gates[region] = row, gate
        peers = [r for r in all_regions if gates[r].ok]
        enough = len(peers) >= uc["min_peers"]
        if peers:
            med_v = float(np.median([rows[r]["value"] for r in peers]))
            med_dl = float(np.median([100 * rows[r]["local_sellers"] / rows[r]["buyers"] for r in peers]))
        for region in all_regions:
            if (region, category) not in wanted:
                continue
            gate, row = gates[region], rows[region]
            ev = Evidence(
                evidence_id=make_evidence_id(TOOL, store.dataset_version, cfg["metric_version"], region, category),
                tool=TOOL, dataset_version=store.dataset_version, metric_version=cfg["metric_version"],
                region=region, category=category, windows={"current": list(w.current)},
                eligibility=gate.eligibility, quality_flags=list(gate.flags), reasons=list(gate.reasons),
                trace=[{"query": "window_stats", "params": list(w.current)}],
            )
            if gate.ok and not enough:
                ev.eligibility = Eligibility.INSUFFICIENT_EVIDENCE
                ev.quality_flags.append("TOO_FEW_PEERS")
                ev.reasons.append(f"Fewer than {uc['min_peers']} eligible regions in this category for a peer "
                                  "comparison.")
            if ev.eligibility == Eligibility.ELIGIBLE:
                v, ext, b = row["value"], row["external_value"], row["buyers"]
                local, sellers = row["local_sellers"], row["sellers"]
                e_share = 100 * ext / v
                d_l = 100 * local / b
                ev.metrics = [
                    Metric(name="external_share", label="Share of net purchases from sellers outside the region",
                           formula="pct", numerator=ext, denominator=v, value=e_share, unit="%"),
                    Metric(name="local_seller_density", label="Local sellers per 100 buyers", formula="per100",
                           numerator=local, denominator=b, value=d_l, unit="per 100 buyers"),
                    Metric(name="local_supplier_share", label="Local share of distinct sellers", formula="pct",
                           numerator=local, denominator=sellers, value=100 * local / sellers, unit="%"),
                    Metric(name="demand_value", label="Net purchases, current 12m", formula="identity",
                           value=v, unit="CNY"),
                    Metric(name="peer_median_value", label="Peer median net purchases (same category)",
                           formula="identity", value=med_v, unit="CNY"),
                    Metric(name="peer_median_density", label="Peer median local sellers per 100 buyers",
                           formula="identity", value=med_dl, unit="per 100 buyers"),
                    Metric(name="peer_count", label="Eligible peer regions", formula="identity",
                           value=len(peers), unit="regions"),
                ]
                ev.candidate = e_share >= uc["min_external_share_pct"] and v >= med_v and d_l <= med_dl
                if not ev.candidate:
                    ev.reasons.append(f"Did not meet the frozen untapped filter (E ≥ {uc['min_external_share_pct']:.0f}%, "
                                      "demand ≥ peer median, local density ≤ peer median).")
                ev.caveats.append(INTERPRETATION)
            evidence.append(ev)

    cands = sorted((e for e in evidence if e.candidate),
                   key=lambda e: (-e.value("external_share"), -e.value("demand_value")))
    for i, e in enumerate(cands, start=1):
        e.rank = i
    if top_k:
        cands = cands[:top_k]
    eligible = [e for e in evidence if e.eligibility == Eligibility.ELIGIBLE]
    status = ToolStatus.OK if eligible else ToolStatus.INSUFFICIENT_EVIDENCE
    msg = (f"{len(cands)} untapped candidate(s) among {len(eligible)} eligible of {len(evidence)} segments."
           if eligible else "No segment in scope has sufficient evidence for a sourcing comparison.")
    return ToolResult(tool=TOOL, status=status, message=msg,
                      params={"regions": regions or [], "categories": categories or [], "top_k": top_k},
                      candidates=[e.evidence_id for e in cands], evidence=evidence,
                      latency_ms=(time.perf_counter() - t0) * 1000)
