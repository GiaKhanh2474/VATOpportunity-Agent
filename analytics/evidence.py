"""Evidence objects shared by every tool (Project Concept §6.4)."""
from __future__ import annotations

import hashlib
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from analytics.config import load_taxonomy

Formula = Literal["pct_change", "pct", "per100", "ratio", "identity", "mean", "weighted_score"]


class Eligibility(str, Enum):
    ELIGIBLE = "ELIGIBLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    SUPPRESSED = "SUPPRESSED"


class ToolStatus(str, Enum):
    OK = "OK"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    ERROR = "ERROR"


class Metric(BaseModel):
    name: str
    label: str
    formula: Formula
    value: float
    unit: str
    numerator: float | None = None
    denominator: float | None = None
    components: list[float] = Field(default_factory=list)
    weights: list[float] = Field(default_factory=list)


class Evidence(BaseModel):
    evidence_id: str
    tool: str
    dataset_version: str
    metric_version: str
    region: str
    category: str
    windows: dict
    eligibility: Eligibility
    candidate: bool = False
    rank: int | None = None
    metrics: list[Metric] = Field(default_factory=list)
    quality_flags: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    trace: list[dict] = Field(default_factory=list)
    series: dict = Field(default_factory=dict)
    extra: dict = Field(default_factory=dict)

    def metric(self, name: str) -> Metric | None:
        return next((m for m in self.metrics if m.name == name), None)

    def value(self, name: str) -> float | None:
        m = self.metric(name)
        return None if m is None else m.value


class ToolResult(BaseModel):
    tool: str
    status: ToolStatus
    message: str = ""
    params: dict = Field(default_factory=dict)
    candidates: list[str] = Field(default_factory=list)  # ranked evidence ids
    evidence: list[Evidence] = Field(default_factory=list)
    latency_ms: float = 0.0

    def by_id(self, evidence_id: str) -> Evidence | None:
        return next((e for e in self.evidence if e.evidence_id == evidence_id), None)

    def candidate_evidence(self) -> list[Evidence]:
        return [self.by_id(i) for i in self.candidates]


TOOL_CODES = {
    "get_coverage": "COV", "detect_emerging": "EMG", "detect_untapped": "UNT",
    "detect_seasonal": "SEA", "rank_blue_ocean": "BLU",
}


def make_evidence_id(tool: str, dataset_version: str, metric_version: str, region: str, category: str) -> str:
    """Deterministic: the same dataset, metric version and segment always yield the same id."""
    h = hashlib.sha1(f"{tool}|{dataset_version}|{metric_version}|{region}|{category}".encode()).hexdigest()[:6]
    return f"EV-{TOOL_CODES.get(tool, 'GEN')}-{region}{category}-{h.upper()}"


def scope_segments(regions: list[str] | None, categories: list[str] | None) -> list[tuple[str, str]]:
    tax = load_taxonomy()
    rs = sorted(regions) if regions else sorted(tax["regions"])
    cs = sorted(categories) if categories else sorted(tax["categories"])
    return [(r, c) for r in rs for c in cs]


class EvidenceRegistry:
    """Run-scoped store so that inspect_evidence and the verifier can resolve ids."""

    def __init__(self) -> None:
        self._items: dict[str, Evidence] = {}

    def add_result(self, result: ToolResult) -> None:
        for ev in result.evidence:
            self._items[ev.evidence_id] = ev

    def get(self, evidence_id: str) -> Evidence | None:
        return self._items.get(evidence_id)

    def __contains__(self, evidence_id: str) -> bool:
        return evidence_id in self._items

    def all(self) -> list[Evidence]:
        return list(self._items.values())
