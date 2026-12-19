# Spreadsheet format

CSV or XLSX, one row per person. The first row is the header; column
order does not matter, names are matched case-insensitively and
spaces become underscores (`First Name` == `first_name`). Blank rows
are skipped. Every other problem is reported per row with the row
number and the offending field.

Generate a valid 40-person dummy sheet:

```bash
ac-configurator make-sample --out samples   # writes dummy_staff.csv and dummy_staff.xlsx
```

## Columns

| Column           | Required | Notes                                                     |
| ---------------- | -------- | --------------------------------------------------------- |
| `first_name`     | yes      |                                                           |
| `last_name`      | yes      |                                                           |
| `email`          | yes      | unique per row; existing org users are matched by email   |
| `role`           | yes      | `teacher` or `aide` (case-insensitive)                    |
| `classroom`      | yes      | must exactly match a door name in the org, e.g. `Classroom 1` |
| `department`     | no       | stored on the created user; default `Classroom Staff`     |
| `schedule_start` | no       | `HH:MM` 24-hour, default `07:00`                          |
| `schedule_end`   | no       | `HH:MM` 24-hour, default `18:00`                          |

## Validation rules

- required columns present (error at row 0 naming the missing columns)
- every required value non-empty
- email looks like an email and appears only once
- role is `teacher` or `aide`
- schedule times are 24-hour `HH:MM` and start < end

## Schedule conflict inside one classroom

If rows for the same classroom carry different schedules, planning
warns and uses the earliest start and earliest end for that
classroom's access level. Schedules of existing access levels are
never modified: a mismatch is reported as a warning, and the change
belongs in Command.

## Example

```csv
first_name,last_name,email,role,classroom,department
Ada,Lovelace,ada@accfg.example.com,teacher,Classroom 1,Classroom Staff
Alan,Turing,alan@accfg.example.com,aide,Classroom 1,Classroom Staff
```

The dummy sheet uses the `accfg.example.com` domain; that domain is
also the teardown guard for user deletion, so keep it for sandbox
sheets.
