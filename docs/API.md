# Web API contract

The GUI is a single-screen local web app served by the same process
(`ac-configurator serve`, default http://127.0.0.1:8901). This document
is the contract between the backend and any GUI implementation. All
endpoints return JSON. Nothing here sends the API key anywhere except
Verkada; the key is used per request and never stored server-side.

The HTML currently served at `/` is a plain functional shell kept for
end-to-end testing; the designed GUI consumes this same contract.
CamelCase field aliases (`apiKey`, `baseUrl`, `planId`) are accepted
everywhere the snake_case names are, multipart form fields merge with
the JSON body, and `/api/plan` plus `/api/apply` also return the
per-classroom GUI shape (`peopleCount`, `counts`, `classrooms`,
`applied`) alongside the raw plan/report. A spreadsheet with a single
`name` column is accepted in place of `first_name`/`last_name`.

Required API key permissions are documented in the README
("API key permissions (exact)"): Core Command Read/Write, Access
Control Read/Write, and Door Access Management for the site.

## Conventions

- Success responses carry `"ok": true`; failures carry `"ok": false`
  plus an `error` string. Validation failures also carry `errors`, a
  list of row-level objects.
- Verkada API errors are passed through verbatim (`error` holds the
  exact HTTP status and message from Verkada), so raw errors are
  visible in the GUI.
- The last valid spreadsheet upload is cached server-side in memory
  and addressed by `sheet_id`, so the user uploads once and can then
  preview, apply, and verify. Passing a file or `csv_text` again
  replaces the sheet and issues a new `sheet_id`.

## Shared payload fields

| Field       | Where        | Meaning                                             |
| ----------- | ------------ | --------------------------------------------------- |
| `api_key`   | every call   | Verkada API key (required)                          |
| `base_url`  | every call   | API base URL, default `https://api.verkada.com`; the sandbox uses `https://api.oh.verkada.com` |
| `sheet_id`  | sheet calls  | token from a prior `/api/validate`                  |
| `csv_text`  | sheet calls  | inline CSV alternative to uploading a file          |

## Endpoints

### `GET /api/meta`

App metadata and the endpoint list. No auth.

### `POST /api/test-connection`

Body: `api_key`, `base_url`.

```json
{ "ok": true, "door_count": 20,
  "sites": [{"site_id": "...", "name": "Hutto ISD Test Campus"}],
  "doors": [{"door_id": "...", "name": "Classroom 1", "site_id": "..."}] }
```

Failure: `{ "ok": false, "error": "...", "status": 401 }`. Success
also carries `doorCount`, `orgName`, and a `permissions` probe naming
which read scopes the key has (`core_command_read`,
`access_groups_read`, `access_levels_read`, each with an `_error`
string when missing).

### `POST /api/validate`

Multipart `file` (CSV or XLSX) or JSON `csv_text`.

```json
{ "ok": true, "sheet_id": "ab12cd34",
  "summary": {"people": 40, "classrooms": 20, "teachers": 20, "aides": 20,
              "classroom_names": ["Classroom 1", "..."]},
  "errors": [] }
```

Row-level error shape: `{"row": 7, "field": "email", "message": "..."}`.
`row` 0 means the whole file (e.g. missing column).

### `POST /api/plan`

Body: `api_key`, `base_url`, plus sheet via `sheet_id` / `csv_text` /
multipart file. Computes the diff against live org state without
changing anything.

```json
{ "ok": true,
  "actions": [{"op": "ensure_user", "name": "ada@x.example",
               "disposition": "reuse", "details": "...", "object_id": "..."}],
  "warnings": ["..."],
  "summary": {"create": 0, "reuse": 40, "update": 0, "noop": 40, "total": 80, "warnings": 0} }
```

Action `op` values: `ensure_user`, `ensure_group`,
`ensure_group_members`, `ensure_access_level`. `disposition` values:
`create`, `reuse`, `update`, `noop`.

### `POST /api/apply`

Same body as `/api/plan`. Plans and executes.

```json
{ "ok": true, "plan_summary": {"...": "..."},
  "apply": {"created": [{"op": "...", "name": "...", "id": "..."}],
            "reused": [{"op": "...", "name": "..."}],
            "updated": [{"op": "...", "name": "...", "details": "..."}],
            "failed": [{"op": "...", "name": "...", "error": "..."}],
            "noop": 40},
  "apply_counts": {"created": 80, "reused": 0, "updated": 0, "failed": 0, "noop": 40} }
```

`ok` is false if anything failed; failures never abort the run.

### `POST /api/verify`

Body: `api_key`, `base_url`, sheet, optional `negative_samples`
(default 2: how many other classrooms to sample per person).

```json
{ "ok": true, "passed": true, "total": 120, "failed": 0,
  "checks": [{"kind": "positive", "person": "a@x.example",
              "classroom": "Classroom 1", "ok": true, "reason": "..."}] }
```

`kind` is `positive` (own classroom chain intact) or `negative`
(sampled other-classroom membership must not exist).

### `POST /api/teardown`

Body: `api_key`, `base_url`, `confirm: "TEARDOWN"` (literal; anything
else is refused), optional `org_id` (org guard).

Deletes only `ACCFG - `-prefixed access levels and groups and users
with `@accfg.example.com` emails. Doors, controllers, sites, and the
org are unreachable from this endpoint by construction.

```json
{ "ok": true, "org_id": "9680650f-...",
  "deleted_access_levels": [{"name": "ACCFG - Classroom 1", "doors": ["door-id"]}],
  "deleted_access_groups": [{"name": "ACCFG - Classroom 1"}],
  "deleted_users": [{"email": "user01.teacher@accfg.example.com"}],
  "skipped": [{"kind": "access_group", "name": "Staff", "reason": "missing 'ACCFG - ' prefix"}],
  "errors": [], "sites_referenced": ["Hutto ISD Test Campus"],
  "counts": {"access_levels": 20, "access_groups": 20, "users": 40, "skipped": 0, "errors": 0} }
```

With a wrong `org_id` the guard aborts before deleting anything:
`{"ok": false, "error": "org guard failed: ... Nothing was deleted."}`.

## GUI implementation notes

- One screen is enough: key + base URL + org id inputs, file picker,
  the six actions, and a scrollable raw-JSON output pane.
- Show `apply_counts` and `summary` as headline numbers; keep the full
  action/check lists in the raw output.
- Teardown needs a confirm step in the UI; the API already requires
  `confirm: "TEARDOWN"`.
- Never log or render the API key.
