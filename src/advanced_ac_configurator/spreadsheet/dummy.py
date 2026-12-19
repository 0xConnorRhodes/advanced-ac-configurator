"""Generate the dummy 40-person, 20-classroom spreadsheet.

Names and emails are invented; nothing here describes a real customer.
Emails use the @accfg.example.com domain, which is also the teardown
guard for user deletion.
"""

from __future__ import annotations

import csv
from pathlib import Path

FIRST_NAMES = [
    "Avery", "Bailey", "Casey", "Dana", "Ellis", "Frankie", "Gray", "Harper",
    "Indigo", "Jordan", "Kendall", "Lane", "Morgan", "Noel", "Oakley", "Parker",
    "Quinn", "Reese", "Sawyer", "Taylor", "Aubrey", "Blake", "Cameron", "Devon",
    "Emerson", "Finley", "Harley", "Hayden", "Jules", "Kai", "Logan", "Marley",
    "Micah", "Nico", "Phoenix", "Riley", "Rowan", "Sage", "Skyler", "Tatum",
]
LAST_NAMES = [
    "Alvarez", "Brooks", "Chen", "Dawson", "Edwards", "Fisher", "Grant", "Huang",
    "Ivers", "Jensen", "Keller", "Lambert", "Marsh", "Novak", "Okafor", "Pearce",
    "Quintero", "Reyes", "Soto", "Tran", "Underwood", "Vargas", "Walsh", "Xu",
    "Young", "Zimmerman", "Barnes", "Cortez", "Delgado", "Everett", "Flores",
    "Gibson", "Hobbs", "Ingram", "Jimenez", "Kim", "Larsen", "Mcgee", "Nash",
    "Olsen",
]

EMAIL_DOMAIN = "accfg.example.com"


def make_rows(classrooms: int = 20) -> list[dict]:
    rows = []
    index = 0
    for room in range(1, classrooms + 1):
        for role in ("teacher", "aide"):
            first = FIRST_NAMES[index % len(FIRST_NAMES)]
            last = LAST_NAMES[index % len(LAST_NAMES)]
            index += 1
            rows.append({
                "first_name": first,
                "last_name": f"{last} {room:02d}{role[0].upper()}",
                "email": f"{first.lower()}.{last.lower()}{room:02d}@{EMAIL_DOMAIN}",
                "role": role,
                "classroom": f"Classroom {room}",
                "department": "Classroom Staff",
            })
    return rows


HEADERS = ["first_name", "last_name", "email", "role", "classroom", "department"]


def write_csv(path: str | Path, classrooms: int = 20) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = make_rows(classrooms)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_xlsx(path: str | Path, classrooms: int = 20) -> Path:
    from openpyxl import Workbook

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = make_rows(classrooms)
    wb = Workbook()
    ws = wb.active
    ws.title = "Staff"
    ws.append(HEADERS)
    for row in rows:
        ws.append([row[h] for h in HEADERS])
    wb.save(path)
    return path
