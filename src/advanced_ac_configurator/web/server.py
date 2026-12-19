"""Local web GUI and JSON API.

The API contract is documented in docs/API.md; the Muse GUI session
builds the real interface against it. The HTML served here is a
deliberately plain functional shell, kept only so the API can be
exercised end to end without another client.

State is in-memory and single-user by design: this tool runs on the
operator's machine. The last valid upload is cached under a sheet_id so
the GUI can upload once and then preview, apply, and verify.
"""

from __future__ import annotations

import secrets

from flask import Flask, jsonify, request

from ..planner.apply import apply_plan
from ..planner.plan import build_plan
from ..planner.teardown import teardown
from ..planner.verify import verify
from ..spreadsheet.parser import parse_spreadsheet
from ..verkada.client import DEFAULT_BASE_URL, VerkadaApiError, VerkadaClient

SHEETS: dict[str, object] = {}
MAX_SHEETS = 8


def _store_sheet(parsed) -> str:
    sheet_id = secrets.token_urlsafe(8)
    SHEETS[sheet_id] = parsed
    while len(SHEETS) > MAX_SHEETS:
        SHEETS.pop(next(iter(SHEETS)))
    return sheet_id


def _get_sheet(sheet_id: str | None):
    if not sheet_id:
        return None
    return SHEETS.get(sheet_id)


def _error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


def _client_from_payload(payload: dict) -> VerkadaClient:
    api_key = payload.get("api_key") or ""
    if not api_key:
        raise ValueError("api_key is required")
    base_url = payload.get("base_url") or payload.get("baseURL") or DEFAULT_BASE_URL
    return VerkadaClient(api_key, base_url=base_url)


def _parsed_from_request():
    """Spreadsheet from an uploaded file, csv_text in JSON, or sheet_id."""
    if request.files:
        upload = next(iter(request.files.values()))
        filename = upload.filename or ""
        data = upload.read()
        if filename.lower().endswith((".xlsx", ".xlsm")):
            return parse_spreadsheet(data=data, filename=filename)
        text = data.decode("utf-8-sig", errors="replace")
        return parse_spreadsheet(text=text)
    payload = request.get_json(silent=True) or {}
    text = payload.get("csv_text")
    if text:
        return parse_spreadsheet(text=text)
    sheet = _get_sheet(payload.get("sheet_id"))
    if sheet is not None:
        return sheet
    raise ValueError("no spreadsheet: upload a file, pass csv_text, or pass a valid sheet_id")


def create_app() -> Flask:
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/meta")
    def meta():
        return jsonify({
            "ok": True,
            "name": "Advanced AC Configurator",
            "default_base_url": DEFAULT_BASE_URL,
            "endpoints": [
                "GET /api/meta",
                "POST /api/test-connection",
                "POST /api/validate",
                "POST /api/plan",
                "POST /api/apply",
                "POST /api/verify",
                "POST /api/teardown",
            ],
            "docs": "docs/API.md",
        })

    @app.post("/api/test-connection")
    def test_connection():
        payload = request.get_json(silent=True) or {}
        try:
            client = _client_from_payload(payload)
            doors = client.list_doors()
            sites: dict[str, dict] = {}
            for door in doors:
                site = door.get("site") or {}
                sid = door.get("site_id")
                name = site.get("name") if isinstance(site, dict) else None
                if sid and sid not in sites:
                    sites[sid] = {"site_id": sid, "name": name}
            return jsonify({
                "ok": True,
                "door_count": len(doors),
                "sites": list(sites.values()),
                "doors": [{"door_id": d.get("door_id"), "name": d.get("name"),
                           "site_id": d.get("site_id")} for d in doors],
            })
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        except ValueError as exc:
            return _error(str(exc))

    @app.post("/api/validate")
    def validate():
        try:
            parsed = _parsed_from_request()
        except ValueError as exc:
            return _error(str(exc))
        result = {
            "ok": parsed.ok,
            "summary": parsed.summary(),
            "errors": [e.to_dict() for e in parsed.errors],
        }
        if parsed.ok:
            result["sheet_id"] = _store_sheet(parsed)
        return jsonify(result)

    @app.post("/api/plan")
    def plan():
        try:
            client = _client_from_payload(request.get_json(silent=True) or {})
            parsed = _parsed_from_request()
        except ValueError as exc:
            return _error(str(exc))
        if not parsed.ok:
            return jsonify({"ok": False, "error": "spreadsheet has validation errors",
                            "errors": [e.to_dict() for e in parsed.errors]})
        try:
            doors = client.list_doors()
            plan_result = build_plan(
                parsed,
                access_users=client.list_access_users(),
                access_groups=client.list_access_groups(),
                access_levels=client.list_access_levels(),
                doors=doors,
            )
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        return jsonify({"ok": True, **plan_result.to_dict()})

    @app.post("/api/apply")
    def apply():
        try:
            client = _client_from_payload(request.get_json(silent=True) or {})
            parsed = _parsed_from_request()
        except ValueError as exc:
            return _error(str(exc))
        if not parsed.ok:
            return jsonify({"ok": False, "error": "spreadsheet has validation errors",
                            "errors": [e.to_dict() for e in parsed.errors]})
        try:
            doors = client.list_doors()
            plan_result = build_plan(
                parsed,
                access_users=client.list_access_users(),
                access_groups=client.list_access_groups(),
                access_levels=client.list_access_levels(),
                doors=doors,
            )
            report = apply_plan(plan_result, client)
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        return jsonify({"ok": not report.failed, "plan_summary": plan_result.summary(),
                        "apply": report.to_dict(), "apply_counts": report.counts()})

    @app.post("/api/verify")
    def verify_endpoint():
        try:
            client = _client_from_payload(request.get_json(silent=True) or {})
            parsed = _parsed_from_request()
        except ValueError as exc:
            return _error(str(exc))
        payload = request.get_json(silent=True) or {}
        if not parsed.ok:
            return jsonify({"ok": False, "error": "spreadsheet has validation errors"})
        try:
            report = verify(parsed, client,
                            negative_samples=int(payload.get("negative_samples", 2)))
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        result = report.to_dict()
        result["ok"] = report.passed
        return jsonify(result)

    @app.post("/api/teardown")
    def teardown_endpoint():
        payload = request.get_json(silent=True) or {}
        if payload.get("confirm") != "TEARDOWN":
            return _error('teardown requires confirm: "TEARDOWN"')
        try:
            client = _client_from_payload(payload)
        except ValueError as exc:
            return _error(str(exc))
        org_id_arg = payload.get("org_id")
        try:
            org_id = client.get_org_id()
            if org_id_arg and org_id != org_id_arg:
                return jsonify({
                    "ok": False,
                    "error": (f"org guard failed: the API key belongs to org {org_id}, "
                              f"you asked to tear down org {org_id_arg}. Nothing was deleted."),
                })
            doors = client.list_doors()
            report = teardown(client, doors=doors)
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        return jsonify({"ok": not report.errors, "org_id": org_id,
                        **report.to_dict(), "counts": report.counts()})

    return app
