from __future__ import annotations

import json
import os
import threading
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from agent.orchestrator import RunResult
from analytics.blue_ocean import rank_blue_ocean
from analytics.config import DEFAULT_DATASET, ROOT
from analytics.coverage import get_coverage
from analytics.data_io import SchemaError, file_version, load_csv
from analytics.emerging import detect_emerging
from analytics.evidence import Evidence
from analytics.seasonal import detect_seasonal
from analytics.store import Store
from analytics.untapped import detect_untapped
from web.importer import write_dataset

READONLY = os.getenv("VATOPP_READONLY") == "1" or bool(os.getenv("VERCEL"))
STATE_DIR = Path(os.getenv("VATOPP_STATE_DIR") or ("/tmp/vatopp" if os.getenv("VERCEL") else ROOT))
DATASETS_DIR = STATE_DIR / "data" / "datasets"
RUNS_DIR = STATE_DIR / "runs"
SAMPLES_DIR = ROOT / "data" / "samples"
ACTOR = "web user"
READONLY_MESSAGE = ("This public demo is read-only: Vercel accepts uploads of at most 4.5 MB and keeps no files. "
                    "To import Excel files of any size, switch datasets and record review decisions, run the app "
                    "on your computer: download the project and double-click Run-VATOpportunity.bat.")
RUN_LOCAL_URL = "https://github.com/GiaKhanh2474/VATOpportunity-Agent#run-it-on-your-computer"
DOWNLOAD_URL = "https://github.com/GiaKhanh2474/VATOpportunity-Agent/archive/refs/heads/main.zip"
_lock = threading.RLock()

SIGNALS = {
    "emerging": ("detect_emerging", "Emerging", detect_emerging),
    "untapped": ("detect_untapped", "Untapped", detect_untapped),
    "seasonal": ("detect_seasonal", "Seasonal", detect_seasonal),
    "blue_ocean": ("rank_blue_ocean", "Blue-ocean", rank_blue_ocean),
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def audit(actor: str, action: str, detail: dict) -> None:
    if READONLY:
        return
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    with (RUNS_DIR / "audit.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now(), "actor": actor, "action": action, **detail}) + "\n")


def audit_tail(n: int = 30) -> list[dict]:
    p = RUNS_DIR / "audit.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").strip().splitlines()[-n:]
    return [json.loads(x) for x in reversed(lines)]


def _builtin_entry() -> dict:
    manifest = json.loads((ROOT / "data" / "dataset_manifest.json").read_text(encoding="utf-8"))
    return {"version": file_version(DEFAULT_DATASET), "name": "Bundled synthetic dataset (seed 42)",
            "file": str(DEFAULT_DATASET), "source": "generator", "builtin": True,
            "sha256": manifest.get("sha256", ""), "imported_at": "", "imported_by": "system"}


def _registry_path() -> Path:
    return DATASETS_DIR / "registry.json"


def load_registry() -> dict:
    with _lock:
        reg = {"active": None, "datasets": []}
        p = _registry_path()
        if p.exists() and not READONLY:
            reg = json.loads(p.read_text(encoding="utf-8"))
        builtin = _builtin_entry()
        if not any(d["version"] == builtin["version"] for d in reg["datasets"]):
            reg["datasets"].insert(0, builtin)
        if not reg.get("active") or not any(d["version"] == reg["active"] for d in reg["datasets"]):
            reg["active"] = builtin["version"]
        return reg


def save_registry(reg: dict) -> None:
    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    _registry_path().write_text(json.dumps(reg, indent=1), encoding="utf-8")


def dataset_entry(version: str) -> dict | None:
    return next((d for d in load_registry()["datasets"] if d["version"] == version), None)


_stores: OrderedDict[str, Store] = OrderedDict()


def get_store(version: str | None = None) -> Store:
    with _lock:
        reg = load_registry()
        version = version or reg["active"]
        if version in _stores:
            _stores.move_to_end(version)
            return _stores[version]
        entry = dataset_entry(version)
        if entry is None:
            raise KeyError(version)
        store = Store.from_csv(Path(entry["file"]))
        _stores[version] = store
        while len(_stores) > 3:
            _stores.popitem(last=False)
        return store


def active_store() -> Store:
    return get_store()


def _register(path: Path, name: str, source: str, actor: str, parent: str | None = None) -> dict:
    try:
        df, qa = load_csv(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if qa.eligible_rows == 0:
        path.unlink(missing_ok=True)
        raise SchemaError("No row passed the data-quality rules; nothing to import.")
    version = qa.dataset_version
    final = DATASETS_DIR / f"{version}.csv"
    if final != path:
        path.replace(final)
    entry = {"version": version, "name": name, "file": str(final), "source": source, "builtin": False,
             "parent": parent, "imported_at": now(), "imported_by": actor, "qa": qa.as_dict()}
    with _lock:
        reg = load_registry()
        reg["datasets"] = [d for d in reg["datasets"] if d["version"] != version] + [entry]
        save_registry(reg)
    audit(actor, "dataset.staged", {"version": version, "name": name, "source": source,
                                    "rows": qa.total_rows, "eligible": qa.eligible_rows})
    return entry


def incoming_dir() -> Path:
    path = DATASETS_DIR / "_incoming"
    path.mkdir(parents=True, exist_ok=True)
    return path


def import_files(uploads: list[tuple[Path, str]], mode: str, activate_now: bool, actor: str = ACTOR) -> dict:
    if READONLY:
        raise PermissionError(READONLY_MESSAGE)
    if not uploads:
        raise SchemaError("Choose at least one Excel or CSV file.")
    labels = [Path(label).name for _, label in uploads]
    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DATASETS_DIR / f"_upload_{os.getpid()}_{threading.get_ident()}.csv"
    parent = None
    base = None
    if mode == "append":
        parent = load_registry()["active"]
        base = Path(dataset_entry(parent)["file"])
        name = f"{dataset_entry(parent)['name']} + {', '.join(labels)}"
    else:
        name = ", ".join(labels)
    added, sheets = write_dataset(uploads, tmp, base)
    entry = _register(tmp, name[:200], "upload-append" if mode == "append" else "upload", actor, parent)
    entry = {**entry, "added_rows": added, "sheets": sheets, "mode": mode}
    if activate_now:
        activate(entry["version"], actor)
    return entry


def generate_dataset(seed: int, actor: str) -> dict:
    if READONLY:
        raise PermissionError(READONLY_MESSAGE)
    from data.generator import generate, load_scenarios
    df, _ = generate(load_scenarios(ROOT / "data" / "scenarios.yaml"), seed=seed)
    df["invoice_id"] = df["invoice_id"].str.replace("INV-", f"INV-G{seed}-", regex=False)
    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DATASETS_DIR / f"_gen_{seed}.csv"
    df.to_csv(tmp, index=False)
    return _register(tmp, f"Generated synthetic dataset (seed {seed})", "generator", actor)


def activate(version: str, actor: str) -> None:
    if READONLY:
        raise PermissionError(READONLY_MESSAGE)
    with _lock:
        reg = load_registry()
        if not any(d["version"] == version for d in reg["datasets"]):
            raise KeyError(version)
        previous, reg["active"] = reg["active"], version
        save_registry(reg)
    _results.clear()
    audit(actor, "dataset.activated", {"version": version, "previous": previous})


def delete_dataset(version: str, actor: str) -> None:
    if READONLY:
        raise PermissionError(READONLY_MESSAGE)
    with _lock:
        reg = load_registry()
        entry = dataset_entry(version)
        if entry is None or entry.get("builtin"):
            raise PermissionError("The bundled dataset cannot be deleted.")
        if reg["active"] == version:
            raise PermissionError("Activate another dataset before deleting this one.")
        reg["datasets"] = [d for d in reg["datasets"] if d["version"] != version]
        save_registry(reg)
        Path(entry["file"]).unlink(missing_ok=True)
        _stores.pop(version, None)
    audit(actor, "dataset.deleted", {"version": version})


_results: dict[str, dict] = {}


def screening(store: Store | None = None) -> dict:
    store = store or active_store()
    with _lock:
        if store.dataset_version not in _results:
            out = {key: fn(store) for key, (_, _, fn) in SIGNALS.items()}
            out["coverage"] = get_coverage(store)
            _results[store.dataset_version] = out
        return _results[store.dataset_version]


def evidence_by_id(evidence_id: str, store: Store | None = None) -> Evidence | None:
    for r in screening(store).values():
        ev = r.by_id(evidence_id)
        if ev is not None:
            return ev
    return None


_runs: OrderedDict[str, RunResult] = OrderedDict()


def save_run(run: RunResult) -> None:
    with _lock:
        _runs[run.run_id] = run
        while len(_runs) > 50:
            _runs.popitem(last=False)


def get_run(run_id: str) -> RunResult | None:
    if run_id in _runs:
        return _runs[run_id]
    if not run_id.startswith("RUN-") or any(ch in run_id for ch in "/\\."):
        return None
    p = RUNS_DIR / f"{run_id}.json"
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    run = RunResult(run_id=data["run_id"], question=data["question"], created_at=data["created_at"])
    for k, v in data.items():
        if k not in ("findings", "tool_results"):
            setattr(run, k, v)
    run.findings = [{**{k: v for k, v in f.items() if k != "evidence"},
                     "evidence": [Evidence.model_validate(e) for e in f["evidence"]]} for f in data["findings"]]
    _runs[run_id] = run
    return run


def list_runs(limit: int = 50) -> list[dict]:
    items = {r.run_id: {"run_id": r.run_id, "question": r.question, "created_at": r.created_at,
                        "outcome": r.outcome, "findings": len(r.findings), "dataset_version": r.dataset_version}
             for r in _runs.values()}
    if RUNS_DIR.exists():
        for p in sorted(RUNS_DIR.glob("RUN-*.json"), reverse=True)[:limit]:
            if p.stem not in items:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
                items[p.stem] = {"run_id": d["run_id"], "question": d["question"], "created_at": d["created_at"],
                                 "outcome": d["outcome"], "findings": len(d.get("findings", [])),
                                 "dataset_version": d.get("dataset_version", "")}
    reviews = load_reviews()
    out = sorted(items.values(), key=lambda x: x["run_id"], reverse=True)[:limit]
    for it in out:
        it["review"] = reviews.get(it["run_id"], {}).get("status", "Draft")
    return out


def load_reviews() -> dict:
    p = RUNS_DIR / "reviews.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def set_review(run_id: str, status: str, opinion: str, actor: str) -> dict:
    if READONLY:
        raise PermissionError(READONLY_MESSAGE)
    if status not in ("Draft", "Submitted", "Approved", "Rejected"):
        raise ValueError("Unknown review status.")
    with _lock:
        reviews = load_reviews()
        reviews[run_id] = {"status": status, "opinion": opinion.strip()[:2000], "reviewer": actor, "updated_at": now()}
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        (RUNS_DIR / "reviews.json").write_text(json.dumps(reviews, indent=1), encoding="utf-8")
    audit(actor, "brief.review", {"run_id": run_id, "status": status})
    return reviews[run_id]
