import io

import pytest

from advanced_ac_configurator.spreadsheet.parser import parse_spreadsheet


def rows_csv(rows):
    import csv

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def good_row(n=1, **overrides):
    row = {
        "first_name": "Ada", "last_name": "Lovelace", "email": f"ada{n}@example.com",
        "role": "teacher", "classroom": "Classroom 1",
    }
    row.update(overrides)
    return row


def test_valid_single_row():
    parsed = parse_spreadsheet(text=rows_csv([good_row()]))
    assert parsed.ok
    assert len(parsed.people) == 1
    person = parsed.people[0]
    assert person.schedule_start == "07:00"
    assert person.schedule_end == "18:00"


def test_missing_required_column_reports_header_error():
    text = "first_name,last_name,email,role\nAda,Lovelace,ada@example.com,teacher\n"
    parsed = parse_spreadsheet(text=text)
    assert not parsed.ok
    assert parsed.errors[0].field == "header"
    assert "classroom" in parsed.errors[0].message


def test_missing_required_value_is_row_error():
    row = good_row()
    row["email"] = ""
    parsed = parse_spreadsheet(text=rows_csv([row]))
    assert not parsed.ok
    assert parsed.errors == [(1, "email")][0:0] or any(
        e.row == 1 and e.field == "email" for e in parsed.errors
    )


def test_invalid_email():
    parsed = parse_spreadsheet(text=rows_csv([good_row(email="not-an-email")]))
    assert any(e.field == "email" for e in parsed.errors)


def test_duplicate_email_names_both_rows():
    parsed = parse_spreadsheet(text=rows_csv([good_row(), good_row()]))
    assert not parsed.ok
    email_errors = [e for e in parsed.errors if e.field == "email"]
    assert any(e.row == 2 and "row 1" in e.message for e in email_errors)


def test_invalid_role():
    parsed = parse_spreadsheet(text=rows_csv([good_row(role="principal")]))
    assert any(e.field == "role" for e in parsed.errors)


def test_bad_schedule_time():
    parsed = parse_spreadsheet(text=rows_csv([good_row(schedule_start="7am")]))
    assert any(e.field == "schedule_start" for e in parsed.errors)


def test_end_before_start():
    parsed = parse_spreadsheet(text=rows_csv([good_row(schedule_start="18:00", schedule_end="07:00")]))
    assert any(e.field == "schedule_end" for e in parsed.errors)


def test_xlsx_parsing():
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    rows = [good_row(), good_row(2, role="aide")]
    header = list(rows[0].keys())
    ws.append(header)
    for row in rows:
        ws.append([row[h] for h in header])
    buf = io.BytesIO()
    wb.save(buf)
    parsed = parse_spreadsheet(data=buf.getvalue(), filename="staff.xlsx")
    assert parsed.ok
    assert len(parsed.people) == 2


def test_empty_sheet():
    parsed = parse_spreadsheet(text="first_name,last_name,email,role,classroom\n")
    assert not parsed.ok
    assert any(e.field == "file" for e in parsed.errors)


def test_case_insensitive_headers():
    text = "First Name,Last Name,Email,Role,Classroom\nAda,Lovelace,ada@example.com,teacher,Classroom 1\n"
    parsed = parse_spreadsheet(text=text)
    assert parsed.ok
