import re
import secrets

import pytest
from fastapi.testclient import TestClient

from analytics.config import ROOT


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("VATOPP_DISABLE_LLM", "1")
    password = secrets.token_urlsafe(16)
    monkeypatch.setenv("VATOPP_ADMIN_USER", "admin")
    monkeypatch.setenv("VATOPP_ADMIN_PASSWORD", password)
    from web import auth, main, state
    monkeypatch.setattr(state, "STATE_DIR", tmp_path)
    monkeypatch.setattr(state, "DATASETS_DIR", tmp_path / "data" / "datasets")
    monkeypatch.setattr(state, "RUNS_DIR", tmp_path / "runs")
    state._results.clear()
    state._runs.clear()
    auth._failures.clear()
    client = TestClient(main.app)
    return client, password, state


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def login(client, password):
    r = client.post("/login", data={"username": "admin", "password": password}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/data"
    return csrf_of(client.get("/data").text)


def test_viewer_pages_render(app_env):
    client, _, state = app_env
    for url in ["/", "/explorer", "/explorer?signal=untapped&region=C", "/explorer?signal=seasonal",
                "/explorer?signal=blue_ocean&category=L", "/evidence", "/methodology", "/agent", "/reports",
                "/login", "/api/health"]:
        r = client.get(url)
        assert r.status_code == 200, url
    home = client.get("/").text
    assert "SYNTHETIC DATA" in home and "Viewer · read only" in home and "Data Management" not in home
    ev_id = state.screening()["emerging"].candidates[0]
    assert client.get(f"/evidence/{ev_id}").status_code == 200
    assert "Open full evidence page" in client.get(f"/evidence/{ev_id}/drawer").text
    assert client.get("/evidence/EV-EMG-ZZ-000000").status_code == 404


def test_suppressed_cell_shows_no_values(app_env):
    client, _, state = app_env
    sup = [e for e in state.screening()["emerging"].evidence if e.eligibility.value == "SUPPRESSED"]
    assert sup
    page = client.get(f"/evidence/{sup[0].evidence_id}").text
    assert "is suppressed" in page and "Numerator" not in page


def test_viewer_cannot_reach_admin_actions(app_env):
    client, _, _ = app_env
    assert client.get("/data").status_code == 403
    r = client.post("/data/import", files={"file": ("x.csv", b"a,b\n1,2\n", "text/csv")}, data={"mode": "new"})
    assert r.status_code == 403
    assert client.post("/data/generate", data={"seed": 1}).status_code == 403
    assert client.post(f"/data/{'x' * 8}/activate").status_code == 403
    assert client.get("/data/samples/template_invoices.csv").status_code == 403


def test_agent_answers_and_refuses(app_env):
    client, _, _ = app_env
    r = client.post("/agent", data={"question": "Which categories in Region C show persistent growth and high "
                                                "external sourcing?", "mode": "quick"})
    assert r.status_code == 200 and "EV-EMG-CP-" in r.text and "EV-UNT-CP-" in r.text
    run_id = re.search(r"RUN-\d{8}-\d{6}-[0-9A-F]{4}", r.text).group(0)
    assert client.get(f"/reports/{run_id}").status_code == 200
    docx = client.get(f"/reports/{run_id}/export.docx")
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    assert "Screening brief" in client.get(f"/reports/{run_id}/export.html").text
    refused = client.post("/agent", data={"question": "Which taxpayer sells the most to S-C-0003?", "mode": "quick"})
    assert "Request declined" in refused.text and "EV-" not in refused.text.split("Request declined")[1][:400]


def test_login_rejects_bad_password_and_locks_out(app_env):
    client, password, _ = app_env
    for _ in range(5):
        r = client.post("/login", data={"username": "admin", "password": "wrong"}, follow_redirects=False)
        assert r.headers["location"] == "/login?error=invalid"
    r = client.post("/login", data={"username": "admin", "password": password}, follow_redirects=False)
    assert r.headers["location"] == "/login?error=locked"


def test_admin_import_activate_and_review(app_env):
    client, password, state = app_env
    csrf = login(client, password)
    assert "Data Management" in client.get("/").text
    bad = (ROOT / "data" / "samples" / "sample_bad_schema.csv").read_bytes()
    r = client.post("/data/import", files={"file": ("bad.csv", bad, "text/csv")}, data={"mode": "new", "csrf": csrf},
                    follow_redirects=False)
    assert "err=" in r.headers["location"] and "seller_region" in r.headers["location"]
    assert client.post("/data/generate", data={"seed": 3}).status_code == 400
    good = (ROOT / "data" / "samples" / "sample_with_quality_issues.csv").read_bytes()
    client.post("/data/import", files={"file": ("q.csv", good, "text/csv")}, data={"mode": "new", "csrf": csrf})
    reg = state.load_registry()
    staged = [d for d in reg["datasets"] if not d["builtin"]]
    assert len(staged) == 1 and staged[0]["qa"]["eligible_rows"] == 370
    builtin = reg["active"]
    client.post("/data/generate", data={"seed": 11, "csrf": csrf})
    gen = [d for d in state.load_registry()["datasets"] if d["source"] == "generator" and not d["builtin"]][0]
    client.post(f"/data/{gen['version']}/activate", data={"csrf": csrf})
    assert state.load_registry()["active"] == gen["version"]
    assert gen["version"] in client.get("/").text
    r = client.post(f"/data/{gen['version']}/delete", data={"csrf": csrf}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    client.post(f"/data/{builtin}/activate", data={"csrf": csrf})
    client.post(f"/data/{staged[0]['version']}/delete", data={"csrf": csrf})
    assert all(d["version"] != staged[0]["version"] for d in state.load_registry()["datasets"])
    page = client.post("/agent", data={"question": "Which segments have a recurring seasonal peak?", "mode": "quick"})
    run_id = re.search(r"RUN-\d{8}-\d{6}-[0-9A-F]{4}", page.text).group(0)
    assert client.post(f"/reports/{run_id}/review", data={"status": "Approved", "opinion": "ok"}).status_code == 400
    client.post(f"/reports/{run_id}/review", data={"status": "Approved", "opinion": "Checked peaks.", "csrf": csrf})
    assert state.load_reviews()[run_id]["status"] == "Approved"
    actions = [a["action"] for a in state.audit_tail(50)]
    assert {"auth.login", "dataset.staged", "dataset.activated", "dataset.deleted", "brief.review"} <= set(actions)


def test_logout_drops_admin(app_env):
    client, password, _ = app_env
    csrf = login(client, password)
    client.post("/logout", data={"csrf": csrf})
    assert client.get("/data").status_code == 403
