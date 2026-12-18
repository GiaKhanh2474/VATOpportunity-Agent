import csv
import io
import re

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from analytics.config import ROOT
from analytics.data_io import REQUIRED_COLUMNS
from web.importer import _typed

SAMPLES = ROOT / "data" / "samples"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("VATOPP_DISABLE_LLM", "1")
    from web import main, state
    monkeypatch.setattr(state, "READONLY", False)
    monkeypatch.setattr(state, "STATE_DIR", tmp_path)
    monkeypatch.setattr(state, "DATASETS_DIR", tmp_path / "data" / "datasets")
    monkeypatch.setattr(state, "RUNS_DIR", tmp_path / "runs")
    state._results.clear()
    state._runs.clear()
    return TestClient(main.app), state


def csrf_of(client) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/data").text).group(1)


def sample_rows(name: str) -> tuple[list[str], list[list[str]]]:
    with (SAMPLES / name).open(newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    return rows[0], rows[1:]


def workbook(*sheets: tuple[str, list[list]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def excel_version_of(name: str) -> bytes:
    header, rows = sample_rows(name)
    order = list(reversed(range(len(header))))
    pretty = [header[i].replace("_", " ").title() for i in order] + ["Notes"]
    typed = [[_typed(header[i], r[i]) for i in order] + ["x"] for r in rows]
    half = len(typed) // 2
    return workbook(("Read me", [["Invoices exported for the demo"], ["one sheet per period"]]),
                    ("Part 1", [["Exported invoices"], [], pretty, *typed[:half]]),
                    ("Part 2", [pretty, *typed[half:], [None] * len(pretty)]))


def post_import(client, files, mode="append", activate=True, back="/data", csrf=None):
    data = {"mode": mode, "back": back, "csrf": csrf if csrf is not None else csrf_of(client)}
    if activate:
        data["activate"] = "1"
    return client.post("/data/import", files=[("files", f) for f in files], data=data, follow_redirects=False)


def test_pages_render_without_sign_in(app_env):
    client, state = app_env
    for url in ["/", "/explorer", "/explorer?signal=untapped&region=C", "/explorer?signal=seasonal",
                "/explorer?signal=blue_ocean&category=L", "/evidence", "/methodology", "/agent", "/reports",
                "/data", "/api/health"]:
        assert client.get(url).status_code == 200, url
    home = client.get("/").text
    assert 'href="/data"' in home
    assert "no real taxpayer" not in home and 'class="datastrip"' not in home and 'class="synthetic"' not in home
    assert "Viewer" not in home and "sign-in" not in home.lower() and "Administrator" not in home
    assert home.count("data-import-open") >= 2 and 'id="import-dialog"' in home
    agent = client.get("/agent").text
    ask = agent.index('type="submit">Run</button>')
    assert "data-import-open>Import Excel" in agent[ask:ask + 200]
    assert client.get("/login").status_code == 404
    ev_id = state.screening()["emerging"].candidates[0]
    assert client.get(f"/evidence/{ev_id}").status_code == 200
    assert "Open full evidence page" in client.get(f"/evidence/{ev_id}/drawer").text
    assert client.get("/evidence/EV-EMG-ZZ-000000").status_code == 404


def test_suppressed_cell_shows_no_values(app_env):
    client, state = app_env
    sup = [e for e in state.screening()["emerging"].evidence if e.eligibility.value == "SUPPRESSED"]
    assert sup
    page = client.get(f"/evidence/{sup[0].evidence_id}").text
    assert "is suppressed" in page and "Numerator" not in page


def test_agent_answers_and_refuses(app_env):
    client, _ = app_env
    r = client.post("/agent", data={"question": "Which categories in Region C show persistent growth and high "
                                                "external sourcing?", "mode": "quick"})
    assert r.status_code == 200 and "EV-EMG-CP-59FAEE" in r.text and "EV-UNT-CP-5E07A3" in r.text
    run_id = re.search(r"RUN-\d{8}-\d{6}-[0-9A-F]{4}", r.text).group(0)
    assert client.get(f"/reports/{run_id}").status_code == 200
    docx = client.get(f"/reports/{run_id}/export.docx")
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    assert "Screening brief" in client.get(f"/reports/{run_id}/export.html").text
    refused = client.post("/agent", data={"question": "Which taxpayer sells the most to S-C-0003?", "mode": "quick"})
    assert "Request declined" in refused.text and "EV-" not in refused.text.split("Request declined")[1][:400]


def test_forms_need_the_page_token(app_env):
    client, _ = app_env
    assert client.post("/data/generate", data={"seed": 3}).status_code == 400
    r = post_import(client, [("a.csv", b"x", "text/csv")], csrf="forged")
    assert r.status_code == 400


def test_excel_import_reads_every_sheet_and_matches_the_csv(app_env):
    client, state = app_env
    builtin = state.load_registry()["active"]
    name = "sample_append_2026H1.csv"
    r = post_import(client, [(name, (SAMPLES / name).read_bytes(), "text/csv")], activate=False)
    assert "msg=" in r.headers["location"]
    via_csv = [d for d in state.load_registry()["datasets"] if not d["builtin"]][0]
    assert state.load_registry()["active"] == builtin
    client.post(f"/data/{builtin}/activate", data={"csrf": csrf_of(client)})
    r = post_import(client, [("h1.xlsx", excel_version_of(name), XLSX)], back="/agent")
    assert r.headers["location"].startswith("/agent?msg=")
    active = state.dataset_entry(state.load_registry()["active"])
    assert active["version"] != builtin and active["source"] == "upload-append" and active["parent"] == builtin
    for key in ("total_rows", "eligible_rows", "first_month", "last_month", "excluded"):
        assert active["qa"][key] == via_csv["qa"][key], key
    _, rows = sample_rows(name)
    page = client.get(r.headers["location"]).text
    assert f"Imported {len(rows):,} rows" in page and "Part 1" in page and "Part 2" in page
    assert f"added to the {active['qa']['total_rows'] - len(rows):,} rows already in use" in page
    assert "Read me" not in page and "Dataset in use" not in page
    assert client.get("/api/health").json()["dataset_version"] == active["version"]
    assert list((state.DATASETS_DIR / "_incoming").iterdir()) == []


def test_several_files_in_one_import_make_a_new_dataset(app_env):
    client, state = app_env
    name = "sample_dataset_seed7.csv"
    header, rows = sample_rows(name)
    half = len(rows) // 2
    first = io.StringIO()
    csv.writer(first).writerows([header, *rows[:half]])
    second = workbook(("data", [header, *[[_typed(c, v) for c, v in zip(header, r)] for r in rows[half:]]]))
    r = post_import(client, [("a.csv", first.getvalue().encode(), "text/csv"), ("b.xlsx", second, XLSX)], mode="new")
    assert "msg=" in r.headers["location"]
    active = state.dataset_entry(state.load_registry()["active"])
    assert active["source"] == "upload" and active["name"] == "a.csv, b.xlsx"
    assert active["qa"]["total_rows"] == len(rows)
    assert "as a new dataset" in client.get(r.headers["location"]).text


def test_import_rejects_bad_files_with_clear_messages(app_env):
    client, state = app_env
    before = state.load_registry()
    bad_header, bad_rows = sample_rows("sample_bad_schema.csv")
    cases = [
        ([("old.xls", b"\xd0\xcf\x11\xe0", "application/vnd.ms-excel")], "Save it as .xlsx"),
        ([("broken.xlsx", b"not a zip file", XLSX)], "not a readable Excel workbook"),
        ([("bad.xlsx", workbook(("s", [bad_header, *bad_rows])), XLSX)], "Closest header is missing: seller_region"),
        ([("bad.csv", (SAMPLES / "sample_bad_schema.csv").read_bytes(), "text/csv")], "seller_region"),
        ([("empty.xlsx", workbook(("s", [REQUIRED_COLUMNS])), XLSX)], "no data rows"),
        ([("notes.txt", b"hello", "text/plain")], "only .csv, .xlsx, .xlsm"),
    ]
    for files, message in cases:
        r = post_import(client, files)
        location = r.headers["location"]
        assert location.startswith("/data?err="), files[0][0]
        assert message in client.get(location).text, files[0][0]
    assert state.load_registry() == before
    assert list((state.DATASETS_DIR / "_incoming").iterdir()) == []


def test_generate_activate_delete_and_review_without_roles(app_env):
    client, state = app_env
    csrf = csrf_of(client)
    q = (SAMPLES / "sample_with_quality_issues.csv").read_bytes()
    post_import(client, [("q.csv", q, "text/csv")], mode="new", activate=False)
    reg = state.load_registry()
    staged = [d for d in reg["datasets"] if not d["builtin"]]
    assert len(staged) == 1 and staged[0]["qa"]["eligible_rows"] == 370
    builtin = reg["active"]
    client.post("/data/generate", data={"seed": 11, "csrf": csrf})
    gen = [d for d in state.load_registry()["datasets"] if d["source"] == "generator" and not d["builtin"]][0]
    client.post(f"/data/{gen['version']}/activate", data={"csrf": csrf})
    assert state.load_registry()["active"] == gen["version"]
    r = client.post(f"/data/{gen['version']}/delete", data={"csrf": csrf}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    client.post(f"/data/{builtin}/activate", data={"csrf": csrf})
    client.post(f"/data/{staged[0]['version']}/delete", data={"csrf": csrf})
    assert all(d["version"] != staged[0]["version"] for d in state.load_registry()["datasets"])
    page = client.post("/agent", data={"question": "Which segments have a recurring seasonal peak?", "mode": "quick"})
    run_id = re.search(r"RUN-\d{8}-\d{6}-[0-9A-F]{4}", page.text).group(0)
    assert "Save decision" in client.get(f"/reports/{run_id}").text
    client.post(f"/reports/{run_id}/review", data={"status": "Approved", "opinion": "Checked peaks.", "csrf": csrf})
    assert state.load_reviews()[run_id]["status"] == "Approved"
    assert client.post(f"/reports/{run_id}/review", data={"status": "Done", "csrf": csrf}).status_code == 400
    audit = state.audit_tail(50)
    assert {"dataset.staged", "dataset.activated", "dataset.deleted", "brief.review"} <= {a["action"] for a in audit}
    assert {a["actor"] for a in audit} == {state.ACTOR}


def test_sample_files_download_as_csv_and_excel(app_env):
    client, _ = app_env
    r = client.get("/data/samples/template_invoices.xlsx")
    assert r.status_code == 200 and r.headers["content-type"] == XLSX
    ws = load_workbook(io.BytesIO(r.content), read_only=True).worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    assert list(rows[0]) == REQUIRED_COLUMNS and len(rows) == 5
    assert hasattr(rows[1][2], "year") and isinstance(rows[1][9], float)
    assert client.get("/data/samples/template_invoices.csv").status_code == 200
    for bad in ["nope.xlsx", "..%2Fdataset_manifest.json", "registry.json", "x.txt"]:
        assert client.get(f"/data/samples/{bad}").status_code == 404, bad


def test_public_demo_stays_read_only(app_env, monkeypatch):
    client, state = app_env
    csrf = csrf_of(client)
    monkeypatch.setattr(state, "READONLY", True)
    r = post_import(client, [("a.csv", b"x", "text/csv")], csrf=csrf)
    assert r.status_code == 403 and "read-only" in r.text
    assert client.post("/data/generate", data={"seed": 3, "csrf": csrf}).status_code == 403
    home = client.get("/").text
    dialog = home[home.index('id="import-dialog"'):]
    assert "read-only" in dialog and 'type="submit" disabled' in dialog
    assert state.DOWNLOAD_URL in dialog and "Run-VATOpportunity.bat" in dialog
    assert state.RUN_LOCAL_URL in client.get("/data").text
