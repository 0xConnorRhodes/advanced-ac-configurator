# Advanced AC Configurator

Declarative, idempotent Verkada Access Control setup from a spreadsheet.

Give it one sheet of people and classrooms (one row per teacher or
aide), and it converges the org onto that state: one access group and
one access level per classroom, so each person can open only their own
classroom door. Re-running is safe — existing users, groups, and access
levels are reused, never duplicated. Every run can be previewed as a
diff before anything is applied, and a guarded teardown removes only
what this tool created.

## Install uv (Windows PowerShell)

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Close and reopen the terminal so `uv` is on `PATH`.

## Run from a git URL (no clone needed)

`uvx` (the `uv tool run` alias) can run the tool straight from this
repository:

```powershell
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator --help
```

Start the local web GUI:

```powershell
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator serve
```

Then open http://127.0.0.1:8901 in a browser. Pin a ref with
`@main` or a tag if you want reproducibility:

```powershell
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator@main" ac-configurator serve
```

## API key permissions (exact)

Create the key in Command as an organization admin: **Admin > Org
Settings > API & Integrations > API Keys > Add**. Verkada API key
permissions are chosen per product at creation and **cannot be edited
afterward**; a key missing a scope must be replaced with a new key.
This tool needs exactly these three endpoint permissions:

| Endpoint permission       | Level      | Used for |
| ------------------------- | ---------- | -------- |
| Core Command              | Read/Write | Create, read, and delete users (`/v2/core/users`); audit log org check |
| Access Control            | Read/Write | Access users, groups, group membership, access levels, doors |
| Door Access Management    | your site  | Door access for the site whose classroom doors are managed; select that site in the picker |

Read-only is not enough: every create, update, and delete call
requires Read/Write on its product. A key with only Access Control
Read/Write can manage groups and access levels but **cannot create
users**; user creation fails with HTTP 401/403 until Core Command
Read/Write is added on a new key. The GUI **Test connection** button
probes the read scopes and names any that are missing before you
apply. Set an expiration you will notice, and treat the key like a
password: anyone holding it can create and delete access users in
the org.

Regional orgs use a regional base URL (shown on the API Keys page,
for example `https://api.oh.verkada.com` for US East Ohio). The tool
exchanges the key for a short-lived token automatically on those
hosts.

## Generate the dummy spreadsheet

```powershell
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator make-sample --out samples
```

Writes `samples/dummy_staff.csv` and `samples/dummy_staff.xlsx`: 40
people (20 classrooms, a teacher and an aide each), invented names and
`@accfg.example.com` emails.

## Web GUI

One screen: paste the API key, set the base URL (defaults to
`https://api.oh.verkada.com`), upload the spreadsheet, then:

1. **Test connection** — verifies the key and lists doors/sites.
2. **Validate** — parses the sheet and reports row-level errors.
3. **Preview plan** — the full diff: what will be created, reused,
   updated, or left alone. Nothing is changed yet.
4. **Apply** — executes the plan and reports created / reused /
   updated / failed.
5. **Verify** — positive and negative checks: each person is a member
   of exactly their own classroom group and that group's access level
   grants exactly their classroom door; sampled other-classroom
   memberships must not exist.
6. **Teardown** — deletes only `ACCFG - `-prefixed access levels and
   groups plus test-domain users. See the warning below.

Raw API and validation errors are shown verbatim in the output pane.

## CLI

The same flows work headless:

```powershell
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator validate samples/dummy_staff.csv
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator plan samples/dummy_staff.csv --api-key $env:ACC_API_KEY
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator apply samples/dummy_staff.csv --api-key $env:ACC_API_KEY
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator verify samples/dummy_staff.csv --api-key $env:ACC_API_KEY
```

API key resolution order: `--api-key` flag, `ACC_API_KEY`
environment variable, then `--key-file` / `~/.cache/acc-sandbox-api-key`.

`apply --dry-run` prints the plan without changing anything.

## Spreadsheet format

CSV or XLSX, one row per person. First row is the header (column
order does not matter):

| Column           | Required | Notes                                                     |
| ---------------- | -------- | --------------------------------------------------------- |
| `first_name`     | yes      |                                                           |
| `last_name`      | yes      |                                                           |
| `email`          | yes      | unique per row; existing org users are matched by email   |
| `role`           | yes      | `teacher` or `aide`                                       |
| `classroom`      | yes      | must exactly match a door name in the org, e.g. `Classroom 1` |
| `department`     | no       | stored on the user; default `Classroom Staff`             |
| `schedule_start` | no       | `HH:MM` 24-hour, default `07:00`                          |
| `schedule_end`   | no       | `HH:MM` 24-hour, default `18:00`                          |

Validation errors are reported per row with the row number and field.

## What apply does

For each classroom (in the sandbox: 20 classrooms, 40 people):

- creates one access group named `ACCFG - Classroom N`, reusing an
  existing group with that name
- adds the classroom's teacher and aide to the group (never removes
  anyone; removals are a teardown job)
- creates one access level named `ACCFG - Classroom N` granting that
  group that one door, weekday schedule `07:00`–`18:00` by default
- users that don't exist are created; existing users are matched by
  email and reused

Re-running a completed apply is a no-op. Partial runs converge: the
next run creates only what is missing and patches only what differs.

## Safety

- Preview before apply: the plan shows every action first.
- Only additions and minimal updates during apply; nothing is deleted.
- Teardown deletes **only** objects whose name carries the
  `ACCFG - ` prefix and users whose email ends in
  `@accfg.example.com`. Everything else is reported as skipped.
- Doors, controllers, sites, and the org are never touched — teardown
  has no code path that could delete them.
- Teardown additionally requires an explicit `--confirm TEARDOWN` and
  checks the org id of the API key against the org you name.

## Teardown warning

Teardown is destructive to state this tool created: access levels,
access groups, and test users go away. It is for the sandbox org
between test cycles. Double-check the org id before confirming:

```powershell
uvx --from "git+https://github.com/0xConnorRhodes/advanced-ac-configurator" ac-configurator teardown --api-key $env:ACC_API_KEY --org-id <org-id> --confirm TEARDOWN
```

## Development

```bash
git clone https://github.com/0xConnorRhodes/advanced-ac-configurator
cd advanced-ac-configurator
uv sync
uv run pytest
uv run ruff check .
```

Windows is a first-class target: dependencies are pure Python and the
CI matrix runs the test suite on Linux, macOS, and Windows.

## License

MIT — see [LICENSE](LICENSE).
