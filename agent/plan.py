"""Analysis plan schema and validator (Project Concept §9–10.1).

The planner (LLM or fallback) must emit this object; the validator enforces enums, allowlists
and ranges before any tool runs.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from analytics.config import load_config, load_taxonomy

DETECTION_TOOLS = ["detect_emerging", "detect_untapped", "detect_seasonal", "rank_blue_ocean"]
ALL_TOOLS = ["get_coverage", *DETECTION_TOOLS, "inspect_evidence"]
SIGNAL_OF_TOOL = {"detect_emerging": "emerging", "detect_untapped": "untapped",
                  "detect_seasonal": "seasonal", "rank_blue_ocean": "blue_ocean"}
EVIDENCE_ID_MAX_CHARS = 24
FREE_TEXT_MAX_CHARS = 160
MAX_ASSUMPTIONS = 3
Intent = Literal["opportunity_search", "coverage", "inspect_evidence", "refuse", "clarify"]
Ranking = Literal["default", "growth_desc", "external_share_desc", "seasonal_index_desc", "blue_ocean_score_desc"]


class Plan(BaseModel):
    intent: Intent
    tools: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    period: Literal["latest_complete_12m"] = "latest_complete_12m"
    combine: Literal["intersection", "union"] = "intersection"
    ranking: Ranking = "default"
    top_k: int = 5
    include_sensitivity: bool = False
    evidence_id: str = ""
    clarification: str = ""
    refusal_reason: str = ""
    assumptions: list[str] = Field(default_factory=list)

    @field_validator("tools")
    @classmethod
    def _tools_allowed(cls, v: list[str]) -> list[str]:
        bad = [t for t in v if t not in ALL_TOOLS]
        if bad:
            raise ValueError(f"unknown tool(s): {bad}; allowed: {ALL_TOOLS}")
        if len(v) != len(set(v)):
            raise ValueError("duplicate tools")
        return v

    @field_validator("regions")
    @classmethod
    def _regions_allowed(cls, v: list[str]) -> list[str]:
        allowed = load_taxonomy()["regions"]
        bad = [r for r in v if r not in allowed]
        if bad:
            raise ValueError(f"unknown region code(s): {bad}; allowed: {sorted(allowed)}")
        return sorted(set(v))

    @field_validator("categories")
    @classmethod
    def _categories_allowed(cls, v: list[str]) -> list[str]:
        allowed = load_taxonomy()["categories"]
        bad = [c for c in v if c not in allowed]
        if bad:
            raise ValueError(f"unknown category code(s): {bad}; allowed: {sorted(allowed)}")
        return sorted(set(v))

    @field_validator("top_k")
    @classmethod
    def _top_k_range(cls, v: int) -> int:
        if not 1 <= v <= 10:
            raise ValueError("top_k must be between 1 and 10")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> "Plan":
        budget = load_config()["agent"]["max_tool_calls"]
        if len(self.tools) > budget:
            raise ValueError(f"plan uses {len(self.tools)} tools; budget is {budget}")
        if self.intent == "opportunity_search" and not any(t in DETECTION_TOOLS for t in self.tools):
            raise ValueError("opportunity_search needs at least one detection tool")
        if self.intent == "inspect_evidence" and (not self.evidence_id or self.tools != ["inspect_evidence"]):
            raise ValueError("inspect_evidence needs evidence_id and tools == ['inspect_evidence']")
        if self.intent in ("refuse", "clarify") and self.tools:
            raise ValueError(f"intent {self.intent} must not call tools")
        if self.intent == "refuse" and not self.refusal_reason:
            raise ValueError("refuse needs refusal_reason")
        if self.intent == "clarify" and not self.clarification:
            raise ValueError("clarify needs clarification")
        if self.intent == "coverage" and self.tools != ["get_coverage"]:
            raise ValueError("coverage intent uses exactly ['get_coverage']")
        return self

    def detection_tools(self) -> list[str]:
        return [t for t in self.tools if t in DETECTION_TOOLS]


def validate_plan(raw: dict) -> tuple[Plan | None, list[str]]:
    try:
        return Plan.model_validate(raw), []
    except ValidationError as exc:
        return None, [f"{'.'.join(str(p) for p in e['loc']) or 'plan'}: {e['msg']}" for e in exc.errors()]


def plan_json_schema() -> dict:
    """Schema for structured outputs: enums inline, every key required, no extra keys."""
    tax = load_taxonomy()
    return {
        "type": "object",
        "properties": {
            "intent": {"type": "string", "enum": list(Intent.__args__)},
            "tools": {"type": "array", "maxItems": len(ALL_TOOLS), "items": {"type": "string", "enum": ALL_TOOLS}},
            "regions": {"type": "array", "maxItems": len(tax["regions"]),
                        "items": {"type": "string", "enum": sorted(tax["regions"])}},
            "categories": {"type": "array", "maxItems": len(tax["categories"]),
                           "items": {"type": "string", "enum": sorted(tax["categories"])}},
            "period": {"type": "string", "enum": ["latest_complete_12m"]},
            "combine": {"type": "string", "enum": ["intersection", "union"]},
            "ranking": {"type": "string", "enum": list(Ranking.__args__)},
            "top_k": {"type": "integer"},
            "include_sensitivity": {"type": "boolean"},
            "evidence_id": {"type": "string", "maxLength": EVIDENCE_ID_MAX_CHARS},
            "clarification": {"type": "string", "maxLength": FREE_TEXT_MAX_CHARS},
            "refusal_reason": {"type": "string", "maxLength": FREE_TEXT_MAX_CHARS},
            "assumptions": {"type": "array", "maxItems": MAX_ASSUMPTIONS,
                            "items": {"type": "string", "maxLength": FREE_TEXT_MAX_CHARS}},
        },
        "required": ["intent", "tools", "regions", "categories", "period", "combine", "ranking", "top_k",
                     "include_sensitivity", "evidence_id", "clarification", "refusal_reason", "assumptions"],
        "additionalProperties": False,
    }
