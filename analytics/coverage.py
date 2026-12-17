"""Coverage tool: dataset quality report and per-segment eligibility in the current window."""
from __future__ import annotations

import time
from collections import Counter

from analytics.config import load_config
from analytics.evidence import (Eligibility, Evidence, Metric, ToolResult, ToolStatus, make_evidence_id,
                                scope_segments)
from analytics.gates import cell_gate
from analytics.store import Store

TOOL = "get_coverage"


def get_coverage(store: Store, regions=None, categories=None, top_k: int | None = None) -> ToolResult:
    t0 = time.perf_counter()
    cfg = load_config()
    w = store.windows
    cur = store.window_stats(*w.current)
    qa = store.qa
    seg_status = {}
    for region, category in scope_segments(regions, categories):
        seg_status[f"{region}{category}"] = cell_gate(store.segment_row(cur, region, category), cfg,
                                                      "current").eligibility.value
    counts = Counter(seg_status.values())
    ev = Evidence(
        evidence_id=make_evidence_id(TOOL, store.dataset_version, cfg["metric_version"], "ALL", "ALL"),
        tool=TOOL, dataset_version=store.dataset_version, metric_version=cfg["metric_version"],
        region="ALL", category="ALL", windows=w.as_dict(), eligibility=Eligibility.ELIGIBLE,
        metrics=[
            Metric(name="valid_coverage", label="Eligible rows / total rows", formula="pct",
                   numerator=qa.eligible_rows, denominator=qa.total_rows,
                   value=100 * qa.eligible_rows / qa.total_rows, unit="%"),
            Metric(name="months", label="Months covered", formula="identity", value=qa.n_months, unit="months"),
            Metric(name="segments_eligible", label="Segments eligible (current window)", formula="identity",
                   value=counts.get("ELIGIBLE", 0), unit="segments"),
            Metric(name="segments_suppressed", label="Segments suppressed (privacy)", formula="identity",
                   value=counts.get("SUPPRESSED", 0), unit="segments"),
            Metric(name="segments_insufficient", label="Segments with insufficient evidence", formula="identity",
                   value=counts.get("INSUFFICIENT_EVIDENCE", 0), unit="segments"),
        ],
        extra={"excluded_rows": qa.excluded, "period": [qa.first_month, qa.last_month],
               "segment_status": seg_status},
        caveats=["Invoice records cover recorded transactions only; they are not a complete measure of demand."],
        trace=[{"query": "window_stats", "params": list(w.current)}],
    )
    return ToolResult(tool=TOOL, status=ToolStatus.OK, message=f"{qa.eligible_rows} eligible rows, "
                      f"{qa.n_months} months.", params={"regions": regions or [], "categories": categories or []},
                      evidence=[ev], latency_ms=(time.perf_counter() - t0) * 1000)
