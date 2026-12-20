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
from ..planner.teardown import TeardownGuardError, teardown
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


def _payload() -> dict:
    """JSON body merged with multipart form fields (GUI posts form data)."""
    merged = dict(request.form)
    merged.update(request.get_json(silent=True) or {})
    return merged


def _client_from_payload(payload: dict) -> VerkadaClient:
    api_key = payload.get("api_key") or payload.get("apiKey") or ""
    if not api_key:
        raise ValueError("api_key is required")
    base_url = payload.get("base_url") or payload.get("baseUrl") or payload.get("baseURL") or DEFAULT_BASE_URL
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
    payload = _payload()
    text = payload.get("csv_text") or payload.get("csvText")
    if text:
        return parse_spreadsheet(text=text)
    sheet = _get_sheet(payload.get("sheet_id") or payload.get("planId") or payload.get("plan_id"))
    if sheet is not None:
        return sheet
    raise ValueError("no spreadsheet: upload a file, pass csv_text, or pass a valid sheet_id")


def _gui_plan_shape(parsed, plan_result, doors) -> dict:
    """Per-classroom shape the GUI consumes, alongside the raw plan."""
    door_names = {d.get("name") for d in doors}
    by_classroom: dict[str, list] = {}
    for person in parsed.people:
        by_classroom.setdefault(person.classroom, []).append(person)
    changes: dict[str, list[str]] = {name: [] for name in by_classroom}
    counts = {"peopleCreate": 0, "peopleReuse": 0, "groupsCreate": 0,
              "groupsReuse": 0, "levelsCreate": 0, "levelsReuse": 0,
              "levelsUpdate": 0, "doorsMatched": 0}
    email_classroom = {p.email: p.classroom for p in parsed.people}
    for action in plan_result.actions:
        if action.op == "ensure_user":
            counts["peopleCreate" if action.disposition == "create" else "peopleReuse"] += 1
            if action.disposition == "create":
                changes[email_classroom[action.name]].append(f"Create user {action.name}")
        elif action.op == "ensure_group":
            counts["groupsCreate" if action.disposition == "create" else "groupsReuse"] += 1
        elif action.op == "ensure_access_level":
            key = {"create": "levelsCreate", "reuse": "levelsReuse",
                   "update": "levelsUpdate", "noop": "levelsReuse"}.get(action.disposition)
            if key:
                counts[key] += 1
    from ..planner.naming import owned_name
    for name, people in by_classroom.items():
        if name in door_names:
            counts["doorsMatched"] += 1
        for action in plan_result.actions:
            if action.name != owned_name(name):
                continue
            if action.op == "ensure_group" and action.disposition == "create":
                changes[name].append("Create group")
            elif action.op == "ensure_group_members" and action.disposition in ("create", "update"):
                changes[name].append(f"Add {len(people)} people")
            elif action.op == "ensure_access_level" and action.disposition == "create":
                changes[name].append("Create access level")
            elif action.op == "ensure_access_level" and action.disposition == "update":
                changes[name].append("Update access level")
    classrooms = [{
        "name": name,
        "door": name if name in door_names else None,
        "people": [{"name": p.full_name, "role": p.role} for p in people],
        "changes": changes[name],
    } for name, people in sorted(by_classroom.items())]
    return {"peopleCount": len(parsed.people), "counts": counts,
            "classrooms": classrooms, "errors": []}


def _gui_apply_shape(parsed, report, doors) -> dict:
    door_names = {d.get("name") for d in doors}
    by_classroom: dict[str, list] = {}
    for person in parsed.people:
        by_classroom.setdefault(person.classroom, []).append(person)
    from ..planner.naming import owned_name
    classrooms = []
    applied = 0
    for name, people in sorted(by_classroom.items()):
        errors = [f["error"] for f in report.failed
                  if f["name"] == owned_name(name)
                  or f["name"] in {p.email for p in people}]
        if not errors:
            applied += 1
        classrooms.append({
            "name": name,
            "door": name if name in door_names else None,
            "peopleCount": len(people),
            "error": "; ".join(errors) if errors else None,
        })
    return {"applied": applied, "classrooms": classrooms}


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
        payload = _payload()
        try:
            client = _client_from_payload(payload)
            doors = client.list_doors()
            # Permission probe: name exactly which product scope is
            # missing instead of failing later mid-apply. Read checks
            # only; write scope cannot be probed without mutating.
            permissions = {"access_control_read": True}
            for label, probe in (
                ("core_command_read", client.list_access_users),
                ("access_groups_read", client.list_access_groups),
                ("access_levels_read", client.list_access_levels),
            ):
                try:
                    probe()
                    permissions[label] = True
                except VerkadaApiError as exc:
                    permissions[label] = False
                    permissions[label + "_error"] = str(exc)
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
                "doorCount": len(doors),
                "orgName": next((s["name"] for s in sites.values() if s.get("name")), None),
                "permissions": permissions,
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
            client = _client_from_payload(_payload())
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
                access_groups=client.access_groups_with_members(),
                access_levels=client.list_access_levels(),
                doors=doors,
            )
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        sheet_id = _store_sheet(parsed)
        return jsonify({"ok": True, "sheet_id": sheet_id, "planId": sheet_id,
                        **_gui_plan_shape(parsed, plan_result, doors),
                        **plan_result.to_dict()})

    @app.post("/api/apply")
    def apply():
        try:
            client = _client_from_payload(_payload())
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
                access_groups=client.access_groups_with_members(),
                access_levels=client.list_access_levels(),
                doors=doors,
            )
            report = apply_plan(plan_result, client)
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        return jsonify({"ok": not report.failed, "plan_summary": plan_result.summary(),
                        **_gui_apply_shape(parsed, report, doors),
                        "apply": report.to_dict(), "apply_counts": report.counts()})

    @app.post("/api/verify")
    def verify_endpoint():
        try:
            client = _client_from_payload(_payload())
            parsed = _parsed_from_request()
        except ValueError as exc:
            return _error(str(exc))
        payload = _payload()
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
        payload = _payload()
        if payload.get("confirm") != "TEARDOWN":
            return _error('teardown requires confirm: "TEARDOWN"')
        try:
            client = _client_from_payload(payload)
        except ValueError as exc:
            return _error(str(exc))
        org_id_arg = payload.get("org_id") or None
        site_arg = payload.get("site_name") or None
        try:
            doors = client.list_doors()
            report = teardown(client, doors=doors, expected_site=site_arg,
                              expected_org_id=org_id_arg)
        except TeardownGuardError as exc:
            return jsonify({"ok": False, "error": str(exc)})
        except VerkadaApiError as exc:
            return jsonify({"ok": False, "error": str(exc), "status": exc.status_code})
        return jsonify({"ok": not report.errors,
                        **report.to_dict(), "counts": report.counts()})

    return app
