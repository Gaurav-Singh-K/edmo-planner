import os, uuid
import psycopg
import pytest
from fastapi.testclient import TestClient
import main

M, A = {"X-Token": "demo-marketing"}, {"X-Token": "demo-advisor"}
BRIEF = dict(event_type="Webinar", program="Online MBA", title="Meet the Online MBA",
             starts_at="2027-01-14T18:00", audience="working professionals", goal=100, budget=4000)

@pytest.fixture
def api(monkeypatch):
    """Each test gets its own throwaway schema, dropped afterwards."""
    url = os.getenv("TEST_DATABASE_URL")
    if not url: pytest.fail("Set TEST_DATABASE_URL to a PostgreSQL database")
    schema = "test_" + uuid.uuid4().hex
    with psycopg.connect(url) as con: con.execute(f"create schema {schema}")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={schema}")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    yield TestClient(main.app)
    with psycopg.connect(url) as con: con.execute(f"drop schema {schema} cascade")

def drafted(api):
    url = "/api/campaigns/" + api.post("/api/campaigns", json=BRIEF, headers=M).json()["id"]
    api.post(url + "/plan", json={"budgets": {"google": 1000}}, headers=M)
    api.post(url + "/drafts", headers=M)
    return url

def approve_all(api, url):
    for a in ("google", "landing", "form"):
        assert api.post(f"{url}/assets/{a}/approve", headers=M).status_code == 200

def change(api, url, aid, **new):
    assets = api.get("/api/campaigns", headers=M).json()[0]["assets"]
    content = next(a for a in assets if a["id"] == aid)["content"] | new
    api.put(f"{url}/assets/{aid}", json={"content": content}, headers=M)
    return api.post(f"{url}/assets/{aid}/approve", headers=M).status_code

def test_advisor_and_anonymous_blocked(api):
    url = drafted(api)
    assert api.get("/api/campaigns", headers=A).status_code == 403
    assert api.get("/api/audit", headers=A).status_code == 403
    assert api.post("/api/campaigns", json=BRIEF, headers=A).status_code == 403
    assert api.post(url + "/launch", json={"confirm": True}, headers=A).status_code == 403
    assert api.get("/api/campaigns").status_code == 401

@pytest.mark.parametrize("field,limit", [("headline1", 30), ("description1", 90)])
def test_google_limits(api, field, limit):
    url = drafted(api)
    assert change(api, url, "google", **{field: "x" * (limit + 1)}) == 422
    assert change(api, url, "google", **{field: "x" * limit}) == 200

@pytest.mark.parametrize("text", ["Guaranteed admission", "You'll get hired", "You will be admitted"])
def test_promises_blocked(api, text):
    assert change(api, drafted(api), "landing", body=text) == 422

def test_consent_required(api):
    assert change(api, drafted(api), "form", fields=[{"name": "email", "label": "Email", "type": "email"}]) == 422

def test_drafts_need_approved_plan(api):
    cid = api.post("/api/campaigns", json=BRIEF, headers=M).json()["id"]
    assert api.post(f"/api/campaigns/{cid}/drafts", headers=M).status_code == 409

def test_plan_cannot_exceed_budget(api):
    cid = api.post("/api/campaigns", json=BRIEF, headers=M).json()["id"]
    r = api.post(f"/api/campaigns/{cid}/plan", json={"budgets": {"meta": 4001}}, headers=M)
    assert r.status_code == 422

def test_launch_gate_confirm_and_audit(api):
    url = drafted(api)
    assert api.post(url + "/launch", json={"confirm": True}, headers=M).status_code == 409
    approve_all(api, url)
    assert api.post(url + "/launch", json={}, headers=M).status_code == 400
    assert api.post(url + "/launch", json={"confirm": True}, headers=M).json()["status"] == "launched"
    assert api.post(url + "/assets/google/regenerate", headers=M).status_code == 409
    log = api.get("/api/audit", headers=M).json()
    assert log[0]["user"] == "Maya" and log[0]["action"].startswith("launched") and log[0]["at"]

def test_edit_resets_approval(api):
    url = drafted(api); approve_all(api, url)
    api.post(url + "/assets/landing/regenerate", headers=M)
    assert api.post(url + "/launch", json={"confirm": True}, headers=M).status_code == 409
