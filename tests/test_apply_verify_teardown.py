import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from advanced_ac_configurator.planner.apply import apply_plan
from advanced_ac_configurator.planner.plan import build_plan
from advanced_ac_configurator.planner.teardown import teardown
from advanced_ac_configurator.planner.verify import verify
from advanced_ac_configurator.spreadsheet.parser import parse_spreadsheet
from fake_client import FakeVerkada, csv_text, person_rows, sandbox_doors


def parsed_from_rows(rows):
    return parse_spreadsheet(text=csv_text(rows))


def snapshot(fake):
    return {
        "access_users": fake.list_access_users(),
        "access_groups": fake.access_groups_with_members(),
        "access_levels": fake.list_access_levels(),
        "doors": fake.list_doors(),
    }


def setup_full(fake, rows):
    parsed = parsed_from_rows(rows)
    plan = build_plan(parsed, **snapshot(fake))
    report = apply_plan(plan, fake)
    assert not report.failed
    return parsed


def test_verify_passes_after_apply():
    fake = FakeVerkada(doors=sandbox_doors())
    rows = person_rows()
    parsed = setup_full(fake, rows)
    report = verify(parsed, fake)
    assert report.passed, [c.to_dict() for c in report.checks if not c.ok]
    positives = [c for c in report.checks if c.kind == "positive"]
    negatives = [c for c in report.checks if c.kind == "negative"]
    assert len(positives) == 40
    assert len(negatives) == 80  # 2 negative samples per person


def test_verify_fails_when_user_missing():
    fake = FakeVerkada(doors=sandbox_doors())
    rows = person_rows(classrooms=2)
    parsed = setup_full(fake, rows)
    # remove one user: verification must flag the row
    victim = next(uid for uid, u in fake.users.items() if u["email"] == rows[0]["email"])
    fake.users.pop(victim)
    report = verify(parsed, fake)
    assert not report.passed
    assert any(c.person == rows[0]["email"] and "not an access user" in c.reason
               for c in report.checks)


def test_verify_fails_on_cross_group_membership():
    fake = FakeVerkada(doors=sandbox_doors(classrooms=3))
    rows = person_rows(classrooms=3)
    parsed = setup_full(fake, rows)
    # put classroom 1's teacher into classroom 2's group
    users = {u["email"]: uid for uid, u in fake.users.items()}
    groups = {g["name"]: g["group_id"] for g in fake.list_access_groups()}
    intruder = users["user01.teacher@accfg.example.com"]
    fake.add_users_to_access_group(groups["ACCFG - Classroom 2"], [intruder])
    report = verify(parsed, fake, negative_samples=5)
    assert not report.passed
    assert any(c.kind == "negative" and c.classroom == "Classroom 2"
               and c.person == "user01.teacher@accfg.example.com" and not c.ok
               for c in report.checks)


def test_teardown_removes_only_owned():
    fake = FakeVerkada(doors=sandbox_doors(classrooms=3))
    rows = person_rows(classrooms=3)
    setup_full(fake, rows)
    # a foreign group and level, and a real-person user, must survive
    foreign_group = fake.create_access_group("Staff (existing)")
    outsider = fake.create_user(first_name="Real", last_name="Person",
                                email="real.person@huttoisd.net")
    fake.add_users_to_access_group(foreign_group["group_id"], [outsider["user_id"]])

    report = teardown(fake, doors=fake.list_doors())
    assert report.counts() == {"access_levels": 3, "access_groups": 3, "users": 6,
                               "skipped": 2, "errors": 0}
    assert len(fake.groups) == 1  # the foreign group
    assert len(fake.users) == 1  # the real person
    assert len(fake.levels) == 0
    assert len(fake.doors) == 3  # doors untouched
    skipped_names = {s["name"] for s in report.skipped}
    assert "Staff (existing)" in skipped_names
    assert "real.person@huttoisd.net" in skipped_names


def test_teardown_email_domain_guard():
    fake = FakeVerkada(doors=sandbox_doors(classrooms=1))
    rows = person_rows(classrooms=1)
    # a stray ACCFG-prefixed user whose email is not a test email must be kept
    setup_full(fake, rows)
    stray = fake.create_user(first_name="Stray", last_name="Keeper",
                             email="stray@district.example")
    fake.create_access_group("ACCFG - Office")
    report = teardown(fake, doors=fake.list_doors())
    assert stray["user_id"] in fake.users
    assert any(s["name"] == "stray@district.example" for s in report.skipped)


def test_teardown_custom_domain():
    fake = FakeVerkada(doors=sandbox_doors(classrooms=1))
    rows = person_rows(classrooms=1, domain="test.k12.tx.us")
    setup_full(fake, rows)
    report = teardown(fake, test_email_domain="@test.k12.tx.us", doors=fake.list_doors())
    assert report.counts()["users"] == 2
    assert not fake.users


def test_org_guard_mismatch():
    fake = FakeVerkada(doors=sandbox_doors())
    assert fake.get_org_id() == fake.org_id
    assert fake.get_org_id() != "some-other-org"


def test_apply_records_failures_and_continues():
    fake = FakeVerkada(doors=sandbox_doors(), fail_requests={"create_user"})
    parsed = parsed_from_rows(person_rows(classrooms=2))
    plan = build_plan(parsed, **snapshot(fake))
    report = apply_plan(plan, fake)
    assert report.counts()["failed"] == 6  # 4 users + 2 member-adds that cannot resolve
    assert report.counts()["created"] == 4  # 2 groups + 2 levels
    assert {f["op"] for f in report.failed} <= {"ensure_user", "ensure_group_members"}
