"""Bounded state machine (Project Concept §10.1):
QUESTION -> INTENT & SCOPE -> PLAN VALIDATION -> TOOL EXECUTION -> EVIDENCE VERIFICATION -> EXPLANATION -> HUMAN REVIEW.

The LLM never executes anything: it proposes a plan that is validated, and writes words that are verified.
All numbers shown to the user come from evidence objects.
"""
from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from agent import guard
from agent.llm import LLMBadOutput, LLMClient, LLMRefusal, LLMUnavailable
from agent.narrator import deterministic_summary, llm_narrate, segment_label
from agent.plan import SIGNAL_OF_TOOL, Plan
from agent.planner import make_plan
from agent.prompts import PROMPT_VERSION
from agent.registry import execute
from agent.verifier import VerificationReport, verify_evidence, verify_narrative
from analytics.config import ROOT, load_config
from analytics.evidence import Eligibility, Evidence, EvidenceRegistry, ToolResult, ToolStatus
from analytics.store import Store

RUNS_DIR = ROOT / "runs"
RANK_METRIC = {"growth_desc": "value_growth", "external_share_desc": "external_share",
               "seasonal_index_desc": None, "blue_ocean_score_desc": "score"}


@dataclass
class RunResult:
    run_id: str
    question: str
    created_at: str
    outcome: str = "ERROR"     # ANSWERED | NO_CANDIDATES | REFUSED | CLARIFY | ERROR
    message: str = ""
    plan: dict = field(default_factory=dict)
    plan_source: str = ""
    trace: list[dict] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    scope_notes: list[dict] = field(default_factory=list)
    narrative: dict = field(default_factory=dict)
    narrative_source: str = "deterministic"
    verification: dict = field(default_factory=dict)
    llm_usage: dict = field(default_factory=dict)
    model: str = ""
    prompt_version: str = PROMPT_VERSION
    dataset_version: str = ""
    metric_version: str = ""
    latency_ms: float = 0.0
    review_status: str = "Draft"

    def all_evidence(self) -> list[Evidence]:
        seen, out = set(), []
        for f in self.findings:
            for e in f["evidence"]:
                if e.evidence_id not in seen:
                    seen.add(e.evidence_id)
                    out.append(e)
        return out

    def to_json(self) -> dict:
        return {
            **{k: v for k, v in self.__dict__.items() if k not in ("tool_results", "findings")},
            "tool_results": [{"tool": r.tool, "status": r.status.value, "message": r.message,
                              "candidates": r.candidates, "latency_ms": round(r.latency_ms, 1)}
                             for r in self.tool_results],
            "findings": [{**{k: v for k, v in f.items() if k != "evidence"},
                          "evidence": [e.model_dump(mode="json") for e in f["evidence"]]} for f in self.findings],
        }


class Orchestrator:
    def __init__(self, store: Store, llm: LLMClient | None = None, log_dir: Path | None = RUNS_DIR):
        self.store = store
        self.llm = llm
        self.cfg = load_config()
        self.log_dir = log_dir

    def _step(self, run: RunResult, state: str, status: str, detail: str, t0: float) -> None:
        run.trace.append({"state": state, "status": status, "detail": detail,
                          "ms": round((time.perf_counter() - t0) * 1000, 1)})

    def run(self, question: str) -> RunResult:
        t_start = time.perf_counter()
        run = RunResult(run_id=f"RUN-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2).upper()}",
                        question=question, created_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
                        dataset_version=self.store.dataset_version, metric_version=self.cfg["metric_version"],
                        model=(self.llm.model if self.llm is not None and self.llm.available else "none (deterministic)"))
        try:
            self._run(run, question, t_start)
        except Exception as exc:  # never crash the UI; record the failure
            run.outcome, run.message = "ERROR", f"Internal error: {type(exc).__name__}: {exc}"
            self._step(run, "ERROR", "failed", run.message, time.perf_counter())
        run.latency_ms = round((time.perf_counter() - t_start) * 1000, 1)
        if self.llm is not None:
            run.llm_usage = self.llm.usage.as_dict()
        self._log(run)
        return run

    def _run(self, run: RunResult, question: str, t_start: float) -> None:
        t = time.perf_counter()
        decision = guard.check(question)
        if not decision.allowed:
            self._step(run, "QUESTION", "refused", f"Policy guard: {decision.category}", t)
            run.outcome, run.message = "REFUSED", decision.message
            run.narrative = {"summary": decision.message, "findings": [], "next_steps": []}
            return
        self._step(run, "QUESTION", "ok", "Policy guard passed", t)

        t = time.perf_counter()
        outcome = make_plan(question, self.llm)
        plan = outcome.plan
        run.plan, run.plan_source = plan.model_dump(), outcome.source
        detail = f"{plan.intent} via {outcome.source}; tools={plan.tools}"
        if outcome.notes:
            detail += " | " + "; ".join(outcome.notes)
        self._step(run, "INTENT & SCOPE", "ok", detail, t)
        self._step(run, "PLAN VALIDATION", "ok", "Plan matches schema, allowlist and budget", time.perf_counter())

        if plan.intent == "refuse":
            run.outcome, run.message = "REFUSED", (plan.refusal_reason + " " + guard.AGGREGATE_ALTERNATIVE).strip()
            run.narrative = {"summary": run.message, "findings": [], "next_steps": []}
            return
        if plan.intent == "clarify":
            run.outcome, run.message = "CLARIFY", plan.clarification
            run.narrative = {"summary": plan.clarification, "findings": [], "next_steps": []}
            return

        registry = EvidenceRegistry()
        results = self._execute(run, plan, registry)
        if any(r.status == ToolStatus.ERROR for r in results) and not any(r.status != ToolStatus.ERROR for r in results):
            run.outcome = "ERROR"
            run.message = "; ".join(r.message for r in results)
            run.narrative = {"summary": run.message, "findings": [], "next_steps": []}
            return

        self._build_findings(run, plan, results)

        t = time.perf_counter()
        report = VerificationReport()
        bad: set[str] = set()
        for ev in self._evidence_to_verify(run, results):
            before = len(report.issues)
            verify_evidence(ev, self.store, report)
            if len(report.issues) > before:
                bad.add(ev.evidence_id)
        if bad:
            run.findings = [f for f in run.findings if not any(e.evidence_id in bad for e in f["evidence"])]
        self._step(run, "EVIDENCE VERIFICATION", "ok" if report.ok else "issues",
                   f"{report.checked_metrics} metrics recomputed, {report.independent_checks} independent checks, "
                   f"{len(report.issues)} issue(s)", t)

        if plan.intent == "opportunity_search" and not run.findings:
            run.outcome = "NO_CANDIDATES"
            run.message = ("No segment meets all requested criteria on the active dataset. Segments that are "
                           "suppressed or lack evidence are not treated as zero.")
        else:
            run.outcome = "ANSWERED"
            run.message = f"{len(run.findings)} result(s)."

        t = time.perf_counter()
        run.narrative = deterministic_summary(question, run.findings, run.outcome, run.message)
        elapsed = time.perf_counter() - t_start
        if run.outcome == "ANSWERED" and plan.intent == "opportunity_search" and self.llm is not None \
                and self.llm.available and elapsed < self.cfg["agent"]["time_budget_seconds"]:
            try:
                narrative = llm_narrate(self.llm, question, run.findings)
                nrep = VerificationReport()
                verify_narrative(narrative, run.all_evidence(), nrep)
                if nrep.ok:
                    run.narrative, run.narrative_source = narrative, "llm"
                    self._step(run, "EXPLANATION", "ok", "LLM explanation passed claim checks", t)
                else:
                    report.issues += [f"narrative: {i}" for i in nrep.issues]
                    self._step(run, "EXPLANATION", "fallback",
                               f"LLM text rejected ({len(nrep.issues)} issue(s)); deterministic text used", t)
            except (LLMUnavailable, LLMBadOutput, LLMRefusal) as exc:
                self._step(run, "EXPLANATION", "fallback", f"{type(exc).__name__}: deterministic text used", t)
        else:
            self._step(run, "EXPLANATION", "ok", "Deterministic explanation", t)
        run.verification = report.as_dict()
        self._step(run, "HUMAN REVIEW", "pending", "Brief saved as Draft; reviewer decision required", time.perf_counter())

    def _execute(self, run: RunResult, plan: Plan, registry: EvidenceRegistry) -> list[ToolResult]:
        budget = self.cfg["agent"]["max_tool_calls"]
        retries = self.cfg["agent"]["max_tool_retries"]
        results, calls = [], 0
        for name in plan.tools:
            for attempt in range(retries + 1):
                if calls >= budget:
                    self._step(run, "TOOL EXECUTION", "stopped", "Tool-call budget exhausted", time.perf_counter())
                    return results
                t = time.perf_counter()
                calls += 1
                try:
                    res = execute(name, self.store, registry, regions=plan.regions, categories=plan.categories,
                                  evidence_id=plan.evidence_id)
                except Exception as exc:
                    res = ToolResult(tool=name, status=ToolStatus.ERROR, message=f"{type(exc).__name__}: {exc}")
                self._step(run, "TOOL EXECUTION", res.status.value.lower(),
                           f"{name}: {res.message or res.status.value} ({len(res.candidates)} candidate(s))", t)
                if res.status != ToolStatus.ERROR or attempt == retries or name == "inspect_evidence":
                    break
            registry.add_result(res)
            results.append(res)
        run.tool_results = results
        return results

    def _build_findings(self, run: RunResult, plan: Plan, results: list[ToolResult]) -> None:
        if plan.intent in ("coverage", "inspect_evidence"):
            for r in results:
                for e in r.evidence:
                    label = "Dataset coverage" if e.region == "ALL" else segment_label(e.region, e.category)
                    run.findings.append({"key": f"{e.region}{e.category}", "label": label, "signals": [e.tool],
                                         "evidence": [e]})
            return
        det = [r for r in results if r.tool in SIGNAL_OF_TOOL and r.status != ToolStatus.ERROR]
        per_tool = {r.tool: {(e.region, e.category): e for e in r.candidate_evidence()} for r in det}
        if not per_tool:
            return
        keys = [set(v) for v in per_tool.values()]
        chosen = set.intersection(*keys) if plan.combine == "intersection" else set.union(*keys)
        lead = det[0]
        lead_order = {(e.region, e.category): i for i, e in enumerate(lead.candidate_evidence())}
        metric = RANK_METRIC.get(plan.ranking)

        def sort_key(seg):
            if metric:
                vals = [per_tool[t][seg].value(metric) for t in per_tool if seg in per_tool[t]
                        and per_tool[t][seg].value(metric) is not None]
                if vals:
                    return (0, -max(vals), seg)
            return (1, lead_order.get(seg, 999), seg)

        for seg in sorted(chosen, key=sort_key)[: plan.top_k]:
            evs = [per_tool[t][seg] for t in per_tool if seg in per_tool[t]]
            run.findings.append({"key": f"{seg[0]}{seg[1]}", "label": segment_label(*seg),
                                 "signals": [e.tool for e in evs], "evidence": evs})
        # Explain requested segments that did not qualify (zero vs unavailable vs suppressed).
        if plan.regions and plan.categories and len(plan.regions) * len(plan.categories) <= 6:
            for r in det:
                for e in r.evidence:
                    if not e.candidate:
                        run.scope_notes.append({"segment": segment_label(e.region, e.category), "tool": r.tool,
                                                "eligibility": e.eligibility.value, "flags": e.quality_flags,
                                                "reasons": e.reasons})

    @staticmethod
    def _evidence_to_verify(run: RunResult, results: list[ToolResult]) -> list[Evidence]:
        out = run.all_evidence()
        ids = {e.evidence_id for e in out}
        for r in results:  # suppressed evidence must not disclose values either
            out += [e for e in r.evidence if e.eligibility == Eligibility.SUPPRESSED and e.evidence_id not in ids]
        return out

    def _log(self, run: RunResult) -> None:
        if self.log_dir is None:
            return
        self.log_dir.mkdir(parents=True, exist_ok=True)
        (self.log_dir / f"{run.run_id}.json").write_text(json.dumps(run.to_json(), indent=1, default=str),
                                                         encoding="utf-8")
