"""Approved tool registry (Project Concept §9.2). Nothing outside this table can be executed."""
from __future__ import annotations

import re
import time
from typing import Callable

from analytics.blue_ocean import rank_blue_ocean
from analytics.coverage import get_coverage
from analytics.emerging import detect_emerging
from analytics.evidence import EvidenceRegistry, ToolResult, ToolStatus
from analytics.seasonal import detect_seasonal
from analytics.store import Store
from analytics.untapped import detect_untapped

EVIDENCE_ID_RE = re.compile(r"^EV-[A-Z]{3}-(?:[A-Z]{2}|ALLALL)-[0-9A-F]{6}$")

TOOLS: dict[str, Callable[..., ToolResult]] = {
    "get_coverage": get_coverage,
    "detect_emerging": detect_emerging,
    "detect_untapped": detect_untapped,
    "detect_seasonal": detect_seasonal,
    "rank_blue_ocean": rank_blue_ocean,
}

TOOL_DESCRIPTIONS = {
    "get_coverage": "Dataset coverage, exclusions and segment eligibility",
    "detect_emerging": "Persistent year-on-year growth (value and invoice count)",
    "detect_untapped": "High external sourcing with strong demand and low local seller presence",
    "detect_seasonal": "Recurring month-of-year peaks validated in a holdout year",
    "rank_blue_ocean": "Demand and growth relative to supplier density (screening score)",
    "inspect_evidence": "Show one evidence object by id",
}


def execute(name: str, store: Store, registry: EvidenceRegistry, *, regions=None, categories=None,
            evidence_id: str = "") -> ToolResult:
    if name == "inspect_evidence":
        t0 = time.perf_counter()
        if not EVIDENCE_ID_RE.match(evidence_id or ""):
            return ToolResult(tool=name, status=ToolStatus.ERROR, message="Malformed evidence id.",
                              params={"evidence_id": evidence_id})
        ev = registry.get(evidence_id) or _lookup_by_recompute(store, evidence_id)
        if ev is None:
            return ToolResult(tool=name, status=ToolStatus.ERROR, params={"evidence_id": evidence_id},
                              message="Unknown evidence id for the active dataset and metric version.")
        return ToolResult(tool=name, status=ToolStatus.OK, message="Evidence found.", params={"evidence_id": evidence_id},
                          evidence=[ev], candidates=[ev.evidence_id] if ev.candidate else [],
                          latency_ms=(time.perf_counter() - t0) * 1000)
    if name not in TOOLS:
        return ToolResult(tool=name, status=ToolStatus.ERROR, message=f"Tool '{name}' is not approved.")
    return TOOLS[name](store, regions=regions or None, categories=categories or None)


def _lookup_by_recompute(store: Store, evidence_id: str):
    """Evidence ids are deterministic, so an id from an earlier run can be re-derived."""
    code_to_tool = {"COV": "get_coverage", "EMG": "detect_emerging", "UNT": "detect_untapped",
                    "SEA": "detect_seasonal", "BLU": "rank_blue_ocean"}
    code, seg = evidence_id.split("-")[1], evidence_id.split("-")[2]
    tool = code_to_tool.get(code)
    if tool is None:
        return None
    if tool == "get_coverage":
        res = TOOLS[tool](store)
    else:
        res = TOOLS[tool](store, regions=[seg[0]], categories=[seg[1]])
    return res.by_id(evidence_id)
