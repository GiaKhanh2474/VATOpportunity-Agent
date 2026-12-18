from __future__ import annotations

import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from agent.guard import check as guard_check
from agent.llm import LLMClient, llm_config
from agent.narrator import SIGNAL_LABEL, key_facts
from agent.orchestrator import Orchestrator
from analytics.config import ROOT, category_label, load_config, load_taxonomy, region_label
from analytics.data_io import REQUIRED_COLUMNS, SchemaError
from analytics.evidence import Eligibility
from reports.export import brief_docx, brief_context
from web import state, views
from web.csrf import token as csrf_token, valid as csrf_valid
from web.importer import ACCEPTED_SUFFIXES, check_suffix, csv_to_xlsx

load_dotenv(ROOT / ".env")
WEB = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=_prepare, daemon=True).start()
    yield


def _prepare() -> None:
    state.screening()
    client = llm_client()
    if client is not None and client.available:
        try:
            client.warmup()
        except Exception:
            pass


app = FastAPI(title="VATOpportunity Agent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=os.getenv("VATOPP_SESSION_SECRET") or secrets.token_hex(32),
                   same_site="strict", https_only=bool(os.getenv("VERCEL")), max_age=8 * 3600)
app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")
templates = Jinja2Templates(directory=WEB / "templates")
templates.env.globals.update(region_label=region_label, category_label=category_label, signal_label=SIGNAL_LABEL)

EXAMPLES = [
    "Which categories in Region C show persistent growth and high external sourcing?",
    "Rank blue-ocean candidates for Logistics Services and check weight sensitivity",
    "Which segments have a recurring seasonal peak?",
    "How complete is the active dataset?",
]
NAV = [("overview", "/", "Overview"), ("explorer", "/explorer", "Explorer"),
       ("agent", "/agent", "Agent"), ("reports", "/reports", "Reports"),
       ("evidence", "/evidence", "Evidence"), ("methodology", "/methodology", "Methodology"),
       ("data", "/data", "Data")]
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
IMPORT_RETURN_PAGES = ("/data", "/agent")

_llm: LLMClient | None = None
_llm_status: tuple[float, dict] = (0.0, {})


def llm_client() -> LLMClient | None:
    global _llm
    if os.getenv("VERCEL") or os.getenv("VATOPP_DISABLE_LLM") == "1":
        return None
    if _llm is None:
        _llm = LLMClient()
    return _llm


def llm_status() -> dict:
    global _llm_status
    client = llm_client()
    if client is None:
        return {"ready": False, "label": "Local LLM off in this deployment: deterministic planner",
                "model": "", "device": ""}
    if time.monotonic() - _llm_status[0] > 20:
        st = client.status()
        ready = st["server_up"] and st["model_installed"]
        dev = st["recommendation"]["device"].upper()
        if st["loaded"]:
            dev = f"GPU {st['loaded']['gpu_share_pct']}%" if st["loaded"]["gpu_share_pct"] else "CPU"
        label = (f"Local LLM {st['model']} · {dev}" if ready else
                 "Local LLM not running: deterministic planner (start Ollama to enable)")
        _llm_status = (time.monotonic(), {"ready": ready, "label": label, "model": st["model"], "device": dev,
                                          "detail": st})
    return _llm_status[1]


def page(request: Request, name: str, active: str, **ctx) -> HTMLResponse:
    store = state.active_store()
    entry = state.dataset_entry(store.dataset_version) or {}
    base = {"request": request, "active": active, "nav": NAV, "readonly": state.READONLY,
            "readonly_message": state.READONLY_MESSAGE, "run_local_url": state.RUN_LOCAL_URL,
            "download_url": state.DOWNLOAD_URL, "required": REQUIRED_COLUMNS,
            "accept": ",".join(ACCEPTED_SUFFIXES), "csrf": csrf_token(request), "store": store, "dataset": entry,
            "qa": store.qa,
            "windows": store.windows, "metric_version": load_config()["metric_version"],
            "llm": llm_status(), "now": state.now(), "hot": views.hot_list(store),
            "recent": state.list_runs(5)}
    base.update(ctx)
    return templates.TemplateResponse(request, name, base)


def require_form(request: Request, token: str) -> None:
    if state.READONLY:
        raise HTTPException(status_code=403, detail=state.READONLY_MESSAGE)
    if not csrf_valid(request, token):
        raise HTTPException(status_code=400, detail="Form expired. Reload the page and try again.")


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    resp = page(request, "error.html", "", status=exc.status_code, detail=exc.detail)
    resp.status_code = exc.status_code
    return resp


@app.get("/", response_class=HTMLResponse)
def overview(request: Request):
    store = state.active_store()
    return page(request, "overview.html", "overview", ov=views.overview(store))


@app.get("/explorer", response_class=HTMLResponse)
def explorer(request: Request, signal: str = "emerging", region: str = "", category: str = ""):
    if signal not in state.SIGNALS:
        signal = "emerging"
    tax = load_taxonomy()
    region = region if region in tax["regions"] else ""
    category = category if category in tax["categories"] else ""
    rows = views.explorer_rows(signal, region, category)
    return page(request, "explorer.html", "explorer", signal=signal, region=region, category=category,
                rows=rows, columns=[c for c, _ in views.COLUMNS[signal]], signals=state.SIGNALS, tax=tax,
                column_help=views.COLUMN_HELP,
                n_candidates=sum(r["status"] == "candidate" for r in rows))


def _evidence_ctx(evidence_id: str) -> dict:
    store = state.active_store()
    ev = state.evidence_by_id(evidence_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="Unknown evidence id for the active dataset.")
    return {"ev": ev, "facts": key_facts(ev), "status": views.status_of(ev),
            "series": views.segment_series(store, ev), "peers": views.peer_benchmark(ev),
            "suppressed": ev.eligibility == Eligibility.SUPPRESSED}


@app.get("/evidence", response_class=HTMLResponse)
def evidence_library(request: Request, q: str = ""):
    res = state.screening()
    items = []
    for key, (_, label, _) in state.SIGNALS.items():
        for ev in res[key].candidate_evidence():
            items.append({"id": ev.evidence_id, "signal": label, "segment":
                          f"{region_label(ev.region)} · {category_label(ev.category)}", "facts": key_facts(ev)[:2]})
    cov = res["coverage"].evidence[0]
    items.append({"id": cov.evidence_id, "signal": "Coverage", "segment": "All segments", "facts": key_facts(cov)[:2]})
    if q:
        items = [i for i in items if q.lower() in (i["id"] + i["segment"] + i["signal"]).lower()]
    return page(request, "evidence_library.html", "evidence", items=items, q=q)


@app.get("/evidence/{evidence_id}", response_class=HTMLResponse)
def evidence_detail(request: Request, evidence_id: str):
    return page(request, "evidence.html", "evidence", **_evidence_ctx(evidence_id))


@app.get("/evidence/{evidence_id}/drawer", response_class=HTMLResponse)
def evidence_drawer(request: Request, evidence_id: str):
    return templates.TemplateResponse(request, "_drawer.html", {"request": request, **_evidence_ctx(evidence_id)})


@app.get("/agent", response_class=HTMLResponse)
def agent_page(request: Request, run: str = "", msg: str = "", err: str = ""):
    result = state.get_run(run) if run else None
    return page(request, "agent.html", "agent", examples=EXAMPLES, run=result, question=result.question if result else "",
                mode="thorough" if llm_status()["ready"] else "quick", findings=_findings_ctx(result), msg=msg, err=err)


def _findings_ctx(run) -> list[dict]:
    if run is None:
        return []
    return [{**f, "facts": [{"ev": e, "facts": key_facts(e)} for e in f["evidence"]]} for f in run.findings]


@app.post("/agent", response_class=HTMLResponse)
def agent_run(request: Request, question: str = Form(...), mode: str = Form("quick")):
    question = question.strip()[:1000]
    store = state.active_store()
    llm = llm_client() if mode == "thorough" and llm_status()["ready"] else None
    if llm is not None:
        llm.reset_usage()
    orchestrator = Orchestrator(store, llm, log_dir=state.RUNS_DIR)
    run = orchestrator.run(question)
    state.save_run(run)
    return page(request, "agent.html", "agent", examples=EXAMPLES, run=run, question=question, mode=mode,
                findings=_findings_ctx(run))


@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request):
    return page(request, "reports.html", "reports", runs=state.list_runs())


@app.get("/reports/{run_id}", response_class=HTMLResponse)
def report_detail(request: Request, run_id: str):
    run = state.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unknown run id. Runs on the public demo are kept briefly.")
    ctx = brief_context(run, state.load_reviews().get(run_id, {}))
    return page(request, "report.html", "reports", run=run, b=ctx, findings=_findings_ctx(run))


@app.post("/reports/{run_id}/review")
def report_review(request: Request, run_id: str, status: str = Form(...), opinion: str = Form(""),
                  csrf: str = Form("")):
    require_form(request, csrf)
    if state.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail="Unknown run id.")
    try:
        state.set_review(run_id, status, opinion, state.ACTOR)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return RedirectResponse(f"/reports/{run_id}", status_code=303)


@app.get("/reports/{run_id}/export.html", response_class=HTMLResponse)
def report_export_html(request: Request, run_id: str):
    run = state.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unknown run id.")
    ctx = brief_context(run, state.load_reviews().get(run_id, {}))
    resp = templates.TemplateResponse(request, "report_export.html",
                                      {"request": request, "run": run, "b": ctx, "findings": _findings_ctx(run)})
    resp.headers["Content-Disposition"] = f'attachment; filename="{run_id}.html"'
    return resp


@app.get("/reports/{run_id}/export.docx")
def report_export_docx(run_id: str):
    run = state.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unknown run id.")
    data = brief_docx(run, state.load_reviews().get(run_id, {}))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{run_id}.docx"'})


@app.get("/methodology", response_class=HTMLResponse)
def methodology(request: Request):
    return page(request, "methodology.html", "methodology", **views.methodology())


@app.get("/data", response_class=HTMLResponse)
def data_page(request: Request, msg: str = "", err: str = ""):
    reg = state.load_registry()
    samples = sorted(p.name for p in state.SAMPLES_DIR.glob("*.csv"))
    return page(request, "data.html", "data", reg=reg, samples=samples, audit=state.audit_tail(),
                msg=msg, err=err, llm_detail=llm_status().get("detail", {}), llm_cfg=llm_config())


def _import_message(entry: dict, activated: bool) -> str:
    qa = entry["qa"]
    sheets = entry["sheets"]
    read = "; ".join(sheets[:4]) + (f"; and {len(sheets) - 4} more" if len(sheets) > 4 else "")
    status = ("It is now the active dataset, so the agent analyses it." if activated
              else "It is staged: activate it on the Data page to analyse it.")
    joined = (f"added to the {qa['total_rows'] - entry['added_rows']:,} rows already in use"
              if entry["mode"] == "append" else "as a new dataset")
    return (f"Imported {entry['added_rows']:,} rows ({read}), {joined}. Dataset {entry['version']} has "
            f"{qa['total_rows']:,} rows; {qa['eligible_rows']:,} pass the quality rules. {status}")


@app.post("/data/import")
async def data_import(request: Request, files: list[UploadFile] = File(...), mode: str = Form("append"),
                      activate: str = Form(""), back: str = Form("/data"), csrf: str = Form("")):
    back = back if back in IMPORT_RETURN_PAGES else "/data"
    require_form(request, csrf)
    saved: list[tuple[Path, str]] = []
    try:
        for upload in files:
            label = Path(upload.filename or "").name
            if not label:
                continue
            suffix = check_suffix(label)
            dest = state.incoming_dir() / f"{secrets.token_hex(8)}{suffix}"
            with dest.open("wb") as out:
                while chunk := await upload.read(1 << 20):
                    out.write(chunk)
            saved.append((dest, label))
        entry = await run_in_threadpool(state.import_files, saved, "new" if mode == "new" else "append",
                                        activate == "1")
    except (SchemaError, PermissionError, KeyError) as exc:
        return RedirectResponse(f"{back}?err={_q(str(exc))}", status_code=303)
    finally:
        for path, _ in saved:
            path.unlink(missing_ok=True)
    return RedirectResponse(f"{back}?msg={_q(_import_message(entry, activate == '1'))}", status_code=303)


@app.post("/data/generate")
def data_generate(request: Request, seed: int = Form(...), csrf: str = Form("")):
    require_form(request, csrf)
    if not 0 <= seed <= 1_000_000:
        return RedirectResponse(f"/data?err={_q('Seed must be between 0 and 1,000,000.')}", status_code=303)
    entry = state.generate_dataset(seed, state.ACTOR)
    return RedirectResponse(f"/data?msg={_q('Generated ' + entry['version'] + '. Activate it to analyse it.')}",
                            status_code=303)


@app.post("/data/{version}/activate")
def data_activate(request: Request, version: str, csrf: str = Form("")):
    require_form(request, csrf)
    try:
        state.activate(version, state.ACTOR)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown dataset version.")
    return RedirectResponse(f"/data?msg={_q(version + ' is now the active dataset for all users and the agent.')}",
                            status_code=303)


@app.post("/data/{version}/delete")
def data_delete(request: Request, version: str, csrf: str = Form("")):
    require_form(request, csrf)
    try:
        state.delete_dataset(version, state.ACTOR)
    except PermissionError as exc:
        return RedirectResponse(f"/data?err={_q(str(exc))}", status_code=303)
    return RedirectResponse(f"/data?msg={_q(version + ' deleted.')}", status_code=303)


@app.get("/data/samples/{name}")
def data_sample(name: str):
    path = state.SAMPLES_DIR / name
    source = path.with_suffix(".csv") if path.suffix == ".xlsx" else path
    if (source.resolve().parent != state.SAMPLES_DIR.resolve() or source.suffix != ".csv"
            or not source.is_file()):
        raise HTTPException(status_code=404, detail="Unknown sample file.")
    if path.suffix == ".xlsx":
        return Response(csv_to_xlsx(source), media_type=XLSX_MIME,
                        headers={"Content-Disposition": f'attachment; filename="{path.name}"'})
    return FileResponse(source, media_type="text/csv", filename=source.name)


@app.get("/api/health")
def health():
    store = state.active_store()
    return {"ok": True, "dataset_version": store.dataset_version, "readonly": state.READONLY,
            "llm": llm_status().get("label")}


@app.get("/api/guard")
def api_guard(q: str):
    d = guard_check(q)
    return {"allowed": d.allowed, "category": d.category}


def _q(text: str) -> str:
    from urllib.parse import quote
    return quote(text[:700])
