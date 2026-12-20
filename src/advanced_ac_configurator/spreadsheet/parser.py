"""Spreadsheet import and validation (CSV and XLSX).

The workbook describes the desired state: one row per person. Columns
are documented in README.md and docs/SPREADSHEET.md. Validation errors
are reported per row so a user can fix the sheet and re-upload.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

ROLE_TEACHER = "teacher"
ROLE_AIDE = "aide"
VALID_ROLES = (ROLE_TEACHER, ROLE_AIDE)

REQUIRED_COLUMNS = ("first_name", "last_name", "email", "role", "classroom")
OPTIONAL_COLUMNS = ("department", "schedule_start", "schedule_end")
ALL_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

DEFAULT_SCHEDULE_START = "07:00"
DEFAULT_SCHEDULE_END = "18:00"


@dataclass
class RowError:
    row: int  # 1-based data row (header excluded)
    field: str
    message: str

    def to_dict(self) -> dict:
        return {"row": self.row, "field": self.field, "message": self.message}


@dataclass
class Person:
    first_name: str
    last_name: str
    email: str
    role: str
    classroom: str
    department: str = ""
    schedule_start: str = DEFAULT_SCHEDULE_START
    schedule_end: str = DEFAULT_SCHEDULE_END

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


@dataclass
class ParsedSpreadsheet:
    people: list[Person] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.people)

    def classrooms(self) -> list[str]:
        """Classrooms in first-seen order."""
        seen: list[str] = []
        for person in self.people:
            if person.classroom not in seen:
                seen.append(person.classroom)
        return seen

    def summary(self) -> dict:
        classrooms = self.classrooms()
        return {
            "people": len(self.people),
            "classrooms": len(classrooms),
            "teachers": sum(1 for p in self.people if p.role == ROLE_TEACHER),
            "aides": sum(1 for p in self.people if p.role == ROLE_AIDE),
            "classroom_names": classrooms,
        }


def _normalize_key(key: str) -> str:
    return (key or "").strip().lower().replace(" ", "_")


def _read_rows_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    return [
        {_normalize_key(k): (v or "") for k, v in row.items() if k is not None}
        for row in reader
    ]


def _read_rows_xlsx(data: bytes) -> list[dict]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    header = [_normalize_key(str(c or "")) for c in rows[0]]
    out = []
    for values in rows[1:]:
        if all(v is None or str(v).strip() == "" for v in values):
            continue  # skip blank rows entirely
        row = {}
        for i, key in enumerate(header):
            if key:
                value = values[i] if i < len(values) else None
                row[key] = "" if value is None else str(value).strip()
        out.append(row)
    wb.close()
    return out


def parse_spreadsheet(*, text: str | None = None, data: bytes | None = None,
                      filename: str | None = None) -> ParsedSpreadsheet:
    """Parse a CSV (text) or XLSX (bytes) workbook into people + row errors."""
    if filename and filename.lower().endswith((".xlsx", ".xlsm")):
        if data is None:
            raise ValueError("xlsx upload requires file data")
        rows = _read_rows_xlsx(data)
    elif data is not None and filename is None:
        rows = _read_rows_xlsx(data)
    else:
        if text is None:
            raise ValueError("provide either csv text or file data")
        rows = _read_rows_csv(text)

    result = ParsedSpreadsheet()
    seen_emails: dict[str, int] = {}

    if not rows:
        result.errors.append(RowError(0, "file", "the spreadsheet has no data rows"))
        return result

    # A single `name` column is accepted in place of first/last name
    # (the GUI example sheet uses it); it splits on the last space.
    if "name" in rows[0]:
        for row in rows:
            full = (row.get("name") or "").strip()
            first, _, last = full.rpartition(" ")
            row.setdefault("first_name", first or full)
            row.setdefault("last_name", last)
            if not row["first_name"]:
                row["first_name"] = full
            if not row["last_name"]:
                row["last_name"] = full
    missing_columns = [c for c in REQUIRED_COLUMNS if c not in rows[0]]
    if missing_columns:
        result.errors.append(
            RowError(0, "header", f"missing required column(s): {', '.join(missing_columns)}")
        )
        return result

    for index, row in enumerate(rows, start=1):
        row_errors: list[RowError] = []
        values = {c: (row.get(c) or "").strip() for c in ALL_COLUMNS}

        for column in REQUIRED_COLUMNS:
            if not values[column]:
                row_errors.append(RowError(index, column, "required value is missing"))
        if values["email"] and not EMAIL_RE.match(values["email"]):
            row_errors.append(RowError(index, "email", f"'{values['email']}' is not a valid email address"))
        if values["email"]:
            key = values["email"].lower()
            if key in seen_emails:
                row_errors.append(RowError(index, "email", f"duplicate email, first seen on row {seen_emails[key]}"))
            else:
                seen_emails[key] = index
        if values["role"] and values["role"].lower() not in VALID_ROLES:
            row_errors.append(
                RowError(index, "role", f"'{values['role']}' is not one of: {', '.join(VALID_ROLES)}")
            )
        for column, default in (("schedule_start", DEFAULT_SCHEDULE_START), ("schedule_end", DEFAULT_SCHEDULE_END)):
            if values[column] and not TIME_RE.match(values[column]):
                row_errors.append(RowError(index, column, f"'{values[column]}' is not a 24-hour HH:MM time"))

        if row_errors:
            result.errors.extend(row_errors)
            continue

        role = values["role"].lower()
        start = values["schedule_start"] or DEFAULT_SCHEDULE_START
        end = values["schedule_end"] or DEFAULT_SCHEDULE_END
        if start >= end:
            result.errors.append(
                RowError(index, "schedule_end", f"end time {end} must be after start time {start}")
            )
            continue

        result.people.append(
            Person(
                first_name=values["first_name"],
                last_name=values["last_name"],
                email=values["email"],
                role=role,
                classroom=values["classroom"],
                department=values["department"],
                schedule_start=start,
                schedule_end=end,
            )
        )
    return result


def load_spreadsheet(path: str | Path) -> ParsedSpreadsheet:
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        return parse_spreadsheet(data=path.read_bytes(), filename=path.name)
    return parse_spreadsheet(text=path.read_text(encoding="utf-8-sig"))
