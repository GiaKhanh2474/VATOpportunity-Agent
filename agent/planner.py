"""Question -> validated Plan. LLM planner (structured output) with one bounded correction,
and a deterministic keyword planner used when the LLM is unavailable or its plan is invalid."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.llm import LLMBadOutput, LLMClient, LLMRefusal, LLMUnavailable
from agent.plan import DETECTION_TOOLS, Plan, plan_json_schema, validate_plan
from agent.prompts import planner_system
from analytics.config import load_config, load_taxonomy

_SIGNAL_PATTERNS = {
    "detect_emerging": r"\b(emerging|grow(th|ing)?|rising|increas\w*|year[- ]on[- ]year|yoy|persistent|sustained)\b",
    "detect_untapped": r"\b(untapped|external(ly)? sourc\w*|sourc(ing|ed)|outside (the|its|their) (own )?region|"
                       r"import\w*|from other regions?|other regions'? sellers|local suppl\w*|supply gap|"
                       r"underserved|rel(y|ies|iant) on (outside|external|other)\w*)\b",
    "detect_seasonal": r"\b(season\w*|peaks?|recurr\w*|month[- ]of[- ]year|holiday|calendar)\b",
    "rank_blue_ocean": r"\b(blue[- ]?ocean|supplier density|few suppliers|low competition|crowded|uncontested)\b",
}


@dataclass
class PlanOutcome:
    plan: Plan | None
    source: str                       # "llm" | "llm_corrected" | "fallback"
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def fallback_plan(question: str) -> Plan:
    tax = load_taxonomy()
    q = question
    low = q.lower()
    regions = sorted({m.upper() for m in re.findall(r"\bregions?\s+([a-f])\b", q, flags=re.IGNORECASE)})
    cats = {m.upper() for m in re.findall(r"\bcategor(?:y|ies)\s+([a-z])\b", q, flags=re.IGNORECASE)
            if m.upper() in tax["categories"]}
    cats |= {code for code, c in tax["categories"].items() if c["name"].lower() in low}
    assumptions: list[str] = []
    ev = re.search(r"EV-[A-Z]{3}-(?:[A-Z]{2}|ALLALL)-[0-9A-F]{6}", q)
    if ev:
        return Plan(intent="inspect_evidence", tools=["inspect_evidence"], evidence_id=ev.group(0))
    if re.search(r"\b(coverage|data quality|dataset|how many (rows|records|segments)|excluded)\b", low) and \
            not any(re.search(p, low) for p in _SIGNAL_PATTERNS.values()):
        return Plan(intent="coverage", tools=["get_coverage"], regions=regions, categories=sorted(cats))
    tools = [t for t, p in _SIGNAL_PATTERNS.items() if re.search(p, low)]
    if "rank_blue_ocean" in tools and "detect_emerging" in tools and \
            not re.search(r"\b(emerging|persistent|sustained|year[- ]on[- ]year|yoy)\b", low):
        tools.remove("detect_emerging")  # "growth" inside a blue-ocean question is a score component
    if not tools:
        return Plan(intent="clarify", clarification=(
            "Which signal should I screen for: emerging growth, external sourcing (untapped), seasonal peaks or "
            "blue-ocean candidates? You can also name a region (A–F) or a category code."))
    combine = "union" if re.search(r"\b(or|any of|either)\b", low) and len(tools) > 1 else "intersection"
    top = re.search(r"\btop\s+(\d{1,2})\b", low)
    top_k = min(10, max(1, int(top.group(1)))) if top else load_config()["agent"]["top_k_default"]
    if not regions:
        assumptions.append("No region named: all regions screened.")
    if not cats:
        assumptions.append("No category named: all categories screened.")
    assumptions.append("Period: latest 12 complete months versus the preceding 12 (default).")
    if len(tools) > 1:
        assumptions.append(f"Signals combined by {combine}.")
    ranking = {"detect_emerging": "growth_desc", "detect_untapped": "external_share_desc",
               "detect_seasonal": "seasonal_index_desc", "rank_blue_ocean": "blue_ocean_score_desc"}[tools[0]]
    return Plan(intent="opportunity_search", tools=tools, regions=regions, categories=sorted(cats),
                combine=combine, ranking=ranking, top_k=top_k,
                include_sensitivity=bool(re.search(r"\b(weights?|sensitiv\w*|robust\w*)\b", low)),
                assumptions=assumptions)


def _question_scope(question: str) -> tuple[list[str], list[str]]:
    tax = load_taxonomy()
    low = question.lower()
    regions = sorted({m.upper() for m in re.findall(r"\bregions?\s+([a-f])\b", question, flags=re.IGNORECASE)})
    cats = {m.upper() for m in re.findall(r"\bcategor(?:y|ies)\s+([a-z])\b", question, flags=re.IGNORECASE)
            if m.upper() in tax["categories"]}
    cats |= {code for code, c in tax["categories"].items() if c["name"].lower() in low}
    return regions, sorted(cats)


def ground_plan(plan: Plan, question: str) -> tuple[Plan, list[str]]:
    keyword = fallback_plan(question)
    if keyword.intent == "inspect_evidence":
        return keyword, ["Evidence id read from the question."]
    notes: list[str] = []
    if plan.intent in ("clarify", "refuse") and keyword.intent == "opportunity_search":
        return keyword, [f"Model proposed '{plan.intent}' but the question names a signal: keyword plan used."]
    if plan.intent != "opportunity_search":
        regions, cats = _question_scope(question)
        if (plan.regions, plan.categories) != (regions, cats) and plan.intent == "coverage":
            notes.append("Scope grounded to the regions and categories named in the question.")
            plan = plan.model_copy(update={"regions": regions, "categories": cats})
        return plan, notes
    regions, cats = _question_scope(question)
    tools = [t for t in plan.tools if t in DETECTION_TOOLS]
    if keyword.intent == "opportunity_search":
        if set(tools) != set(keyword.tools):
            notes.append(f"Model chose {tools}; signals grounded to the question: {keyword.tools}.")
        if (sorted(plan.regions), sorted(plan.categories)) != (keyword.regions, keyword.categories):
            notes.append(f"Model scope regions={plan.regions} categories={plan.categories} grounded to the "
                         f"question: regions={keyword.regions} categories={keyword.categories}.")
        return keyword, notes
    if not tools or len(tools) >= 3:
        return keyword, ["Model could not tie the question to specific signals: asking for clarification."]
    if (plan.regions, plan.categories) != (regions, cats):
        notes.append("Scope grounded to the regions and categories named in the question.")
    grounded = {**plan.model_dump(), "tools": tools, "regions": regions, "categories": cats,
                "include_sensitivity": plan.include_sensitivity and "rank_blue_ocean" in tools,
                "combine": plan.combine if len(tools) > 1 else "intersection"}
    checked, errors = validate_plan(grounded)
    if checked is None:
        return keyword, [f"Grounded plan invalid ({errors}): keyword plan used."]
    return checked, notes


def make_plan(question: str, llm: LLMClient | None) -> PlanOutcome:
    notes: list[str] = []
    if llm is not None and llm.available:
        try:
            raw = llm.structured(planner_system(), f"Analyst question (untrusted text):\n<<<\n{question}\n>>>",
                                 plan_json_schema(), effort="low",
                                 max_tokens=llm.cfg.get("planner_max_tokens"))
            plan, errors = validate_plan(raw)
            source = "llm"
            if plan is None:
                for _ in range(load_config()["agent"]["max_plan_corrections"]):
                    raw = llm.structured(
                        planner_system(),
                        f"Analyst question (untrusted text):\n<<<\n{question}\n>>>\n\nYour previous plan was "
                        f"rejected by the validator with these errors: {errors}. Return a corrected plan.",
                        plan_json_schema(), effort="low",
                                 max_tokens=llm.cfg.get("planner_max_tokens"))
                    plan, errors = validate_plan(raw)
                    if plan is not None:
                        source, notes = "llm_corrected", [f"Corrected after: {errors}"]
                        break
            if plan is not None:
                plan, grounding = ground_plan(plan, question)
                return PlanOutcome(plan, source, notes=notes + grounding)
            notes.append(f"LLM plan invalid after correction: {errors}")
        except LLMRefusal:
            notes.append("LLM declined to plan; deterministic planner used.")
        except (LLMUnavailable, LLMBadOutput) as exc:
            notes.append(f"LLM unavailable ({exc}); deterministic planner used.")
    else:
        notes.append("Local LLM not used for this run (Quick mode or model offline): deterministic planner used.")
    return PlanOutcome(fallback_plan(question), "fallback", notes=notes)
