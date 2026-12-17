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
from starlette.middleware.sessions import SessionMiddleware

from agent.guard import check as guard_check
from agent.llm import LLMClient, llm_config
from agent.narrator import SIGNAL_LABEL, key_facts
from agent.orchestrator import Orchestrator
from analytics.config import ROOT, SYNTHETIC_BANNER, category_label, load_config, load_taxonomy, region_label
from analytics.data_io import REQUIRED_COLUMNS, SchemaError
from analytics.evidence import Eligibility
from reports.export import brief_docx, brief_context
from web import auth, state, views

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
templates.env.globals.update(region_label=region_label, category_label=category_label, banner=SYNTHETIC_BANNER,
                             signal_label=SIGNAL_LABEL)

EXAMPLES = [
    "Which categories in Region C show persistent growth and high external sourcing?",
    "Rank blue-ocean candidates for Logistics Services and check weight sensitivity",
    "Which segments have a recurring seasonal peak?",
    "How complete is the active dataset?",
]
NAV = [("overview", "/", "Overview"), ("explorer", "/explorer", "Explorer"),
       ("agent", "/agent", "Agent"), ("reports", "/reports", "Reports"),
       ("evidence", "/evidence", "Evidence"), ("methodology", "/methodology", "Methodology")]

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
    nav = list(NAV)
    if auth.is_admin(request):
        nav.append(("data", "/data", "Data"))
    base = {"request": request, "active": active, "nav": nav, "role": auth.role(request),
            "admin_enabled": auth.admin_login_enabled(), "readonly": state.READONLY,
            "csrf": auth.csrf_token(request), "store": store, "dataset": entry, "qa": store.qa,
            "windows": store.windows, "metric_version": load_config()["metric_version"],
            "llm": llm_status(), "now": state.now(), "hot": views.hot_list(store),
            "recent": state.list_runs(5)}
    base.update(ctx)
    return templates.TemplateResponse(request, name, base)


def require_admin(request: Request, token: str | None = None) -> None:
    if not auth.is_admin(request):
        raise HTTPException(status_code=403, detail="Administrator sign-in required.")
    if token is not None and not auth.csrf_ok(request, token):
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
def agent_page(request: Request, run: str = ""):
    result = state.get_run(run) if run else None
    return page(request, "agent.html", "agent", examples=EXAMPLES, run=result, question=result.question if result else "",
                mode="thorough" if llm_status()["ready"] else "quick", findings=_findings_ctx(result))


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
    require_admin(request, csrf)
    if state.get_run(run_id) is None:
        raise HTTPException(status_code=404, detail="Unknown run id.")
    state.set_review(run_id, status, opinion, auth.actor(request))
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


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, error: str = ""):
    return page(request, "login.html", "", error=error)


@app.post("/login")
def login(request: Request, username: str = Form(""), password: str = Form("")):
    if auth.locked_out(request):
        return RedirectResponse("/login?error=locked", status_code=303)
    if auth.try_login(request, username, password):
        state.audit(auth.actor(request), "auth.login", {})
        return RedirectResponse("/data", status_code=303)
    return RedirectResponse("/login?error=invalid", status_code=303)


@app.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    if auth.is_admin(request) and auth.csrf_ok(request, csrf):
        state.audit(auth.actor(request), "auth.logout", {})
    auth.logout(request)
    return RedirectResponse("/", status_code=303)


@app.get("/data", response_class=HTMLResponse)
def data_page(request: Request, msg: str = "", err: str = ""):
    require_admin(request)
    reg = state.load_registry()
    samples = sorted(p.name for p in state.SAMPLES_DIR.glob("*.csv"))
    return page(request, "data.html", "data", reg=reg, samples=samples, audit=state.audit_tail(),
                msg=msg, err=err, max_mb=state.MAX_UPLOAD_MB, llm_detail=llm_status().get("detail", {}),
                llm_cfg=llm_config(), required=REQUIRED_COLUMNS)


@app.post("/data/import")
async def data_import(request: Request, file: UploadFile = File(...), mode: str = Form("new"),
                      csrf: str = Form("")):
    require_admin(request, csrf)
    content = await file.read(state.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    try:
        entry = state.import_csv(content, file.filename or "upload.csv", mode, auth.actor(request))
    except (SchemaError, PermissionError, KeyError) as exc:
        return RedirectResponse(f"/data?err={_q(str(exc))}", status_code=303)
    qa = entry["qa"]
    return RedirectResponse(f"/data?msg={_q(f'Validated {qa['total_rows']:,} rows ({qa['eligible_rows']:,} eligible) as {entry['version']}. Review the QA report, then activate.')}",
                            status_code=303)


@app.post("/data/generate")
def data_generate(request: Request, seed: int = Form(...), csrf: str = Form("")):
    require_admin(request, csrf)
    if not 0 <= seed <= 1_000_000:
        return RedirectResponse(f"/data?err={_q('Seed must be between 0 and 1,000,000.')}", status_code=303)
    entry = state.generate_dataset(seed, auth.actor(request))
    return RedirectResponse(f"/data?msg={_q('Generated ' + entry['version'] + '. Activate it to analyse it.')}",
                            status_code=303)


@app.post("/data/{version}/activate")
def data_activate(request: Request, version: str, csrf: str = Form("")):
    require_admin(request, csrf)
    try:
        state.activate(version, auth.actor(request))
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown dataset version.")
    return RedirectResponse(f"/data?msg={_q(version + ' is now the active dataset for all users and the agent.')}",
                            status_code=303)


@app.post("/data/{version}/delete")
def data_delete(request: Request, version: str, csrf: str = Form("")):
    require_admin(request, csrf)
    try:
        state.delete_dataset(version, auth.actor(request))
    except PermissionError as exc:
        return RedirectResponse(f"/data?err={_q(str(exc))}", status_code=303)
    return RedirectResponse(f"/data?msg={_q(version + ' deleted.')}", status_code=303)


@app.get("/data/samples/{name}")
def data_sample(request: Request, name: str):
    require_admin(request)
    path = state.SAMPLES_DIR / name
    if path.parent != state.SAMPLES_DIR or path.suffix != ".csv" or not path.exists():
        raise HTTPException(status_code=404, detail="Unknown sample file.")
    return FileResponse(path, media_type="text/csv", filename=name)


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
    return quote(text[:300])
