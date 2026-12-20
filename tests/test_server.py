import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from advanced_ac_configurator.web.server import create_app
from fake_client import FakeVerkada, csv_text, person_rows, sandbox_doors


@pytest.fixture()
def app(monkeypatch):
    """Flask app with VerkadaClient patched to return FakeVerkada instances."""
    from advanced_ac_configurator.web import server as web_server

    holder = {}

    def make_fake(api_key, base_url="https://api.verkada.com", timeout=30.0):
        fake = holder.get("fake")
        if fake is None:
            fake = FakeVerkada(doors=sandbox_doors())
            holder["fake"] = fake
        fake.calls.append(("constructed", api_key, base_url))
        return fake

    monkeypatch.setattr(web_server, "VerkadaClient", make_fake)
    web_server.SHEETS.clear()
    return create_app()


@pytest.fixture()
def client(app):
    return app.test_client()


def csv_file(rows):
    data = csv_text(rows).encode()
    return {"file": (io.BytesIO(data), "staff.csv")}


def test_meta(client):
    resp = client.get("/api/meta")
    body = resp.get_json()
    assert body["ok"] is True
    assert "POST /api/teardown" in body["endpoints"]


def test_index_serves_shell(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Advanced AC Configurator" in resp.data


def test_validate_and_store_sheet_id(client):
    resp = client.post("/api/validate", data=csv_file(person_rows()), content_type="multipart/form-data")
    body = resp.get_json()
    assert body["ok"] is True
    assert body["summary"]["people"] == 40
    assert body["sheet_id"]


def test_validate_row_errors(client):
    rows = person_rows(classrooms=1)
    rows[0]["email"] = "broken"
    resp = client.post("/api/validate", data=csv_file(rows), content_type="multipart/form-data")
    body = resp.get_json()
    assert body["ok"] is False
    assert any(e["field"] == "email" for e in body["errors"])


def test_missing_api_key(client):
    resp = client.post("/api/test-connection", json={})
    body = resp.get_json()
    assert body["ok"] is False
    assert "api_key" in body["error"]


def test_plan_uses_sheet_id(client):
    validate = client.post("/api/validate", data=csv_file(person_rows()), content_type="multipart/form-data").get_json()
    resp = client.post("/api/plan", json={"api_key": "k", "sheet_id": validate["sheet_id"]})
    body = resp.get_json()
    assert body["ok"] is True
    assert body["summary"]["create"] == 100


def test_apply_then_verify(client):
    validate = client.post("/api/validate", data=csv_file(person_rows()), content_type="multipart/form-data").get_json()
    sheet_id = validate["sheet_id"]
    applied = client.post("/api/apply", json={"api_key": "k", "sheet_id": sheet_id}).get_json()
    assert applied["ok"] is True
    assert applied["apply_counts"]["created"] == 100
    verified = client.post("/api/verify", json={"api_key": "k", "sheet_id": sheet_id}).get_json()
    assert verified["passed"] is True
    assert verified["failed"] == 0


def test_teardown_requires_confirm(client):
    resp = client.post("/api/teardown", json={"api_key": "k"})
    body = resp.get_json()
    assert body["ok"] is False
    assert "TEARDOWN" in body["error"]


def test_teardown_org_guard(client):
    applied = client.post("/api/apply", json={"api_key": "k", "csv_text": csv_text(person_rows())}).get_json()
    assert applied["ok"] is True
    # wrong org id must abort with nothing deleted
    resp = client.post("/api/teardown", json={"api_key": "k", "org_id": "not-the-org", "confirm": "TEARDOWN"})
    body = resp.get_json()
    assert body["ok"] is False
    assert "org guard failed" in body["error"]
    # a wrong site name must also abort
    resp = client.post("/api/teardown", json={"api_key": "k", "site_name": "Other Campus", "confirm": "TEARDOWN"})
    body = resp.get_json()
    assert body["ok"] is False
    assert "site guard failed" in body["error"]


def test_full_cycle_apply_verify_teardown(client):
    rows = person_rows(classrooms=3)
    applied = client.post("/api/apply", json={"api_key": "k", "csv_text": csv_text(rows)}).get_json()
    assert applied["ok"] is True
    verified = client.post("/api/verify", json={"api_key": "k", "csv_text": csv_text(rows)}).get_json()
    assert verified["passed"] is True
    torn = client.post("/api/teardown", json={"api_key": "k", "confirm": "TEARDOWN"}).get_json()
    assert torn["ok"] is True
    assert torn["counts"]["access_levels"] == 3
    assert torn["counts"]["users"] == 6
    # second teardown is a clean no-op
    torn2 = client.post("/api/teardown", json={"api_key": "k", "confirm": "TEARDOWN"}).get_json()
    assert torn2["counts"] == {"access_levels": 0, "access_groups": 0, "users": 0,
                               "skipped": 0, "errors": 0}


def test_gui_contract_camel_case_and_classrooms(client):
    # GUI posts multipart file + apiKey/baseUrl to /api/plan, then
    # {apiKey, baseUrl, planId} JSON to /api/apply.
    data = csv_file(person_rows())
    data["apiKey"] = "test-key"
    data["baseUrl"] = "https://api.oh.verkada.com"
    resp = client.post("/api/plan", data=data, content_type="multipart/form-data")
    body = resp.get_json()
    assert body["ok"] is True
    assert body["planId"]
    assert body["peopleCount"] == 40
    assert body["counts"]["doorsMatched"] == 20
    assert body["counts"]["peopleCreate"] == 40
    assert len(body["classrooms"]) == 20
    assert body["classrooms"][0]["door"] == body["classrooms"][0]["name"]
    assert body["classrooms"][0]["changes"]

    resp = client.post("/api/apply", json={
        "apiKey": "test-key", "baseUrl": "https://api.oh.verkada.com",
        "planId": body["planId"],
    })
    applied = resp.get_json()
    assert applied["ok"] is True
    assert applied["applied"] == 20
    assert all(c["error"] is None for c in applied["classrooms"])


def test_gui_name_column_sheet(client):
    rows = ["name,email,classroom,role"]
    for row in person_rows(classrooms=1):
        rows.append(f"{row['first_name']} {row['last_name']},{row['email']},"
                    f"{row['classroom']},{row['role']}")
    resp = client.post("/api/validate", json={"csv_text": "\n".join(rows)})
    body = resp.get_json()
    assert body["ok"] is True, body
    assert body["summary"]["people"] == 2
