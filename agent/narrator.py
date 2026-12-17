"""Explanation layer. Numbers are always rendered by code from evidence; the LLM only writes
interpretation and uncertainty in words. If the LLM output fails verification, the deterministic
summary below is used instead."""
from __future__ import annotations

import json

from agent.llm import LLMClient
from agent.prompts import NARRATOR_SYSTEM, narrator_schema
from analytics.config import category_label, region_label
from analytics.evidence import Evidence

SIGNAL_LABEL = {"detect_emerging": "Emerging", "detect_untapped": "Untapped",
                "detect_seasonal": "Seasonal", "rank_blue_ocean": "Blue-ocean", "get_coverage": "Coverage"}
KEY_METRICS = {
    "detect_emerging": ["value_growth", "invoice_growth", "persistence"],
    "detect_untapped": ["external_share", "local_seller_density", "demand_value"],
    "detect_seasonal": [],
    "rank_blue_ocean": ["score", "value_growth", "supplier_density"],
    "get_coverage": ["valid_coverage", "months", "segments_eligible", "segments_suppressed", "segments_insufficient"],
}


def fmt_metric(ev: Evidence, name: str) -> str:
    m = ev.metric(name)
    if m is None:
        return ""
    if m.unit == "%":
        arrow = "▲" if m.value > 0 else ("▼" if m.value < 0 else "")
        return f"{m.label}: {arrow}{m.value:+.1f}%" if m.formula == "pct_change" else f"{m.label}: {m.value:.1f}%"
    if m.unit == "CNY":
        return f"{m.label}: {m.value:,.0f} CNY"
    if m.unit == "months of 12":
        return f"{m.label}: {m.value:.0f}/12"
    if m.unit == "0–100":
        return f"{m.label}: {m.value:.1f} / 100"
    if m.formula == "identity" and float(m.value).is_integer():
        return f"{m.label}: {m.value:,.0f} {m.unit}"
    return f"{m.label}: {m.value:.2f} {m.unit}"


def key_facts(ev: Evidence) -> list[str]:
    facts = [fmt_metric(ev, n) for n in KEY_METRICS.get(ev.tool, [])]
    if ev.tool == "detect_seasonal" and ev.extra.get("peak_months"):
        for mn in ev.extra["peak_months"]:
            facts.append(fmt_metric(ev, f"seasonal_index_{mn}"))
            facts.append(fmt_metric(ev, f"holdout_index_{mn}"))
    return [f for f in facts if f]


def deterministic_summary(question: str, findings: list[dict], outcome: str, message: str) -> dict:
    if outcome != "ANSWERED":
        return {"summary": message, "findings": [], "next_steps": []}
    if findings and all(e.tool == "get_coverage" for f in findings for e in f["evidence"]):
        ev = findings[0]["evidence"][0]
        return {"summary": "Coverage and eligibility of the active dataset. Suppressed or insufficient segments "
                           "are unavailable, not zero.",
                "findings": [{"evidence_ids": [ev.evidence_id], "interpretation": "; ".join(key_facts(ev)),
                              "uncertainty": "Coverage reflects invoices issued in the dataset, not total activity."}],
                "next_steps": []}
    out = []
    for f in findings:
        evs: list[Evidence] = f["evidence"]
        signals = " + ".join(SIGNAL_LABEL[e.tool] for e in evs)
        caveat = next((c for e in evs for c in e.caveats), "")
        out.append({"evidence_ids": [e.evidence_id for e in evs],
                    "interpretation": f"{f['label']} meets the frozen {signals} screening rule(s).",
                    "uncertainty": caveat})
    return {
        "summary": (f"{len(findings)} segment(s) meet the requested criteria on the active dataset. "
                    "They are hypotheses for further study, not verified opportunities."),
        "findings": out,
        "next_steps": ["Check invoicing coverage and price changes for each segment.",
                       "Corroborate with capacity, transport-cost and customer evidence before any decision.",
                       "Record a reviewer opinion before circulating the brief."],
    }


def llm_payload(question: str, findings: list[dict]) -> str:
    items = []
    for f in findings:
        items.append({
            "segment": f["label"],
            "evidence": [{"evidence_id": e.evidence_id, "signal": SIGNAL_LABEL[e.tool],
                          "metrics_named": [m.label for m in e.metrics if m.formula != "identity"][:6],
                          "quality_flags": e.quality_flags, "caveats": e.caveats[:2]} for e in f["evidence"]],
        })
    return json.dumps({"question": question, "findings": items}, ensure_ascii=False)


def llm_narrate(llm: LLMClient, question: str, findings: list[dict]) -> dict:
    return llm.structured(NARRATOR_SYSTEM, llm_payload(question, findings), narrator_schema(), effort="medium")


def segment_label(region: str, category: str) -> str:
    return f"{region_label(region)} · {category_label(category)}"
