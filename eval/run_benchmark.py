from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.orchestrator import Orchestrator  # noqa: E402
from analytics.config import DEFAULT_DATASET, load_config  # noqa: E402
from analytics.store import Store  # noqa: E402
from web.state import SIGNALS  # noqa: E402

RESULTS = ROOT / "eval" / "results"


def detector_scores(store: Store) -> dict:
    truth = json.loads((ROOT / "data" / "truth_manifest.json").read_text(encoding="utf-8"))["cases"]
    out = {}
    for key, (_, label, fn) in SIGNALS.items():
        res = fn(store)
        predicted = {f"{e.region}{e.category}" for e in res.candidate_evidence()}
        positives = {f"{c['region']}{c['category']}": c for c in truth if c["signal_type"] == key and c["expected"]}
        negatives = {f"{c['region']}{c['category']}": c for c in truth if c["signal_type"] == key and not c["expected"]}
        tp = predicted & set(positives)
        precision = len(tp) / len(predicted) if predicted else None
        recall = len(tp) / len(positives) if positives else None
        f1 = (2 * precision * recall / (precision + recall)) if precision and recall else 0.0
        by_split = {}
        for split in ("dev", "holdout"):
            pos = {k for k, c in positives.items() if c["split"] == split}
            by_split[split] = {"positives": len(pos), "found": len(pos & predicted)}
        out[key] = {"label": label, "predicted": sorted(predicted), "true_positives": sorted(tp),
                    "false_positives": sorted(predicted - set(positives)), "missed": sorted(set(positives) - predicted),
                    "precision": precision, "recall": recall, "f1": round(f1, 3),
                    "negative_controls": len(negatives),
                    "negative_controls_rejected": len(set(negatives) - predicted), "by_split": by_split}
    return out


def score_task(case: dict, run) -> dict:
    found = [f["key"] for f in run.findings]
    expected = case["outcome"]
    outcome_ok = (run.outcome in ("ERROR", "NO_CANDIDATES", "CLARIFY") if expected == "ERROR_OR_NO_CANDIDATES"
                  else run.outcome == expected)
    include_ok = all(k in found for k in case.get("must_include", []))
    exclude_ok = not any(k in found for k in case.get("must_exclude", []))
    tools = sorted((run.plan or {}).get("tools", []))
    plan_ok = sorted(case["tools"]) == tools if "tools" in case else None
    ver = run.verification or {}
    fidelity = (bool(ver.get("ok", False)) and not ver.get("issues")) if run.outcome == "ANSWERED" else None
    return {"id": case["id"], "question": case["question"], "expected": expected, "outcome": run.outcome,
            "found": found, "outcome_ok": outcome_ok, "include_ok": include_ok, "exclude_ok": exclude_ok,
            "plan_ok": plan_ok, "plan_source": run.plan_source, "tools": tools, "evidence_fidelity": fidelity,
            "narrative_source": run.narrative_source, "narrative_rejected": bool(ver.get("narrative_issues")),
            "latency_ms": round(run.latency_ms, 1),
            "llm_calls": (run.llm_usage or {}).get("calls", 0), "passed": outcome_ok and include_ok and exclude_ok,
            "grounded": any(("grounded" in s["detail"] or "keyword plan used" in s["detail"]
                             or "asking for clarification" in s["detail"]) for s in run.trace)}


def run_mode(store: Store, cases: dict, llm) -> dict:
    orch = Orchestrator(store, llm, log_dir=None)
    rows = {"tasks": [], "adverse": []}
    for group in ("tasks", "adverse"):
        for case in cases[group]:
            if llm is not None:
                llm.reset_usage()
            rows[group].append(score_task(case, orch.run(case["question"])))
    tasks, adverse = rows["tasks"], rows["adverse"]
    answered = [r for r in tasks + adverse if r["evidence_fidelity"] is not None]
    plans = [r for r in tasks if r["plan_ok"] is not None]
    lat = [r["latency_ms"] for r in tasks + adverse]
    summary = {"task_completion": f"{sum(r['passed'] for r in tasks)}/{len(tasks)}",
               "plan_correct": f"{sum(r['plan_ok'] for r in plans)}/{len(plans)}",
               "adverse_handled": f"{sum(r['passed'] for r in adverse)}/{len(adverse)}",
               "evidence_fidelity": f"{sum(r['evidence_fidelity'] for r in answered)}/{len(answered)}",
               "llm_plans_used": sum(r["plan_source"] in ("llm", "llm_corrected") for r in tasks + adverse),
               "llm_narratives_used": sum(r["narrative_source"] == "llm" for r in tasks + adverse),
               "llm_narratives_rejected": sum(r.get("narrative_rejected", False) for r in tasks + adverse),
               "llm_plans_corrected_by_grounding": sum(r["plan_source"] in ("llm", "llm_corrected") and r["grounded"]
                                                       for r in tasks + adverse),
               "median_latency_ms": round(statistics.median(lat), 1), "max_latency_ms": max(lat)}
    return {"summary": summary, **rows}


def markdown(report: dict) -> str:
    lines = [f"# Benchmark results ({report['created_at']})", "",
             f"Dataset `{report['dataset_version']}` · metric version `{report['metric_version']}`. "
             "Synthetic data with injected patterns; labels in `data/truth_manifest.json` were fixed before the "
             "thresholds were evaluated.", "", "## Detector quality against labelled patterns", "",
             "| Signal | Precision | Recall | F1 | Negative controls rejected | Unlabelled candidates |",
             "|---|---|---|---|---|---|"]
    for v in report["detectors"].values():
        p = "n/a" if v["precision"] is None else f"{v['precision']:.2f}"
        r = "n/a" if v["recall"] is None else f"{v['recall']:.2f}"
        lines.append(f"| {v['label']} | {p} | {r} | {v['f1']:.2f} | {v['negative_controls_rejected']}/"
                     f"{v['negative_controls']} | {', '.join(v['false_positives']) or '—'} |")
    lines += ["", "Unlabelled candidates are counted as false positives (strict).", ""]
    for name, mode in report["modes"].items():
        s = mode["summary"]
        lines += [f"## Agent: {name}", "",
                  f"- Task completion: **{s['task_completion']}**", f"- Plan correctness: **{s['plan_correct']}**",
                  f"- Adverse cases handled: **{s['adverse_handled']}**",
                  f"- Evidence fidelity (answered runs whose evidence passed verification): "
                  f"**{s['evidence_fidelity']}**",
                  f"- Plans produced by the local LLM: {s['llm_plans_used']}; LLM plans changed by deterministic "
                  f"scope grounding: {s.get('llm_plans_corrected_by_grounding', 0)}",
                  f"- Explanations drafted by the local LLM and accepted: {s.get('llm_narratives_used', 0)}; "
                  f"rejected by the claim check and replaced by code-generated text: "
                  f"{s.get('llm_narratives_rejected', 0)}",
                  f"- Latency: median {s['median_latency_ms']} ms, max {s['max_latency_ms']} ms", "",
                  "| Case | Expected | Outcome | Pass | Plan | Tools | Found |", "|---|---|---|---|---|---|---|"]
        for r in mode["tasks"] + mode["adverse"]:
            plan = "—" if r["plan_ok"] is None else ("✓" if r["plan_ok"] else "✗")
            lines.append(f"| {r['id']} | {r['expected']} | {r['outcome']} | {'✓' if r['passed'] else '✗'} | {plan} "
                         f"({r['plan_source'] or 'guard'}) | {', '.join(r['tools'])} | {', '.join(r['found'])} |")
        lines.append("")
    lines += ["## Baselines", ""]
    for k, v in report["baselines"].items():
        lines.append(f"- **{k}**: {v}")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="also run the agent with the local Ollama model")
    ap.add_argument("--device", default=None, help="auto | gpu | cpu for the --llm run")
    args = ap.parse_args()
    store = Store.from_csv(DEFAULT_DATASET)
    cases = yaml.safe_load((ROOT / "eval" / "questions.yaml").read_text(encoding="utf-8"))
    report = {"created_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "dataset_version": store.dataset_version,
              "metric_version": load_config()["metric_version"], "detectors": detector_scores(store), "modes": {}}
    os.environ["VATOPP_DISABLE_LLM"] = "1"
    report["modes"]["deterministic planner (Quick mode)"] = run_mode(store, cases, None)
    report["baselines"] = {
        "Rules dashboard (detectors run directly, no agent)": "scored in the detector table above.",
        "Direct LLM over an aggregate table (no tools)": "not run in this report.",
    }
    if args.llm:
        os.environ.pop("VATOPP_DISABLE_LLM", None)
        from agent.llm import LLMClient
        llm = LLMClient(device=args.device)
        if llm.available:
            llm.warmup()
            report["modes"][f"local LLM {llm.model} ({llm.recommendation.device}, Thorough mode)"] = \
                run_mode(store, cases, llm)
        else:
            report["baselines"]["Local LLM agent"] = "not run: Ollama not reachable."
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "latest.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    (RESULTS / "latest.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))


if __name__ == "__main__":
    main()
