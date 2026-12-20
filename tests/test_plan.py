import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from advanced_ac_configurator.planner.naming import owned_name
from advanced_ac_configurator.planner.plan import NOOP, REUSE, UPDATE, build_plan
from advanced_ac_configurator.spreadsheet.parser import parse_spreadsheet
from fake_client import FakeVerkada, csv_text, person_rows, sandbox_doors


def parsed_from_rows(rows):
    return parse_spreadsheet(text=csv_text(rows))


def snapshot(fake: FakeVerkada, site_id=None):
    return {
        "access_users": fake.list_access_users(),
        "access_groups": fake.access_groups_with_members(),
        "access_levels": fake.list_access_levels(),
        "doors": fake.list_doors(),
        "site_id": site_id,
    }


def test_empty_org_plans_full_creation():
    fake = FakeVerkada(doors=sandbox_doors())
    parsed = parsed_from_rows(person_rows())
    plan = build_plan(parsed, **snapshot(fake))
    summary = plan.summary()
    assert summary["create"] == 20 + 20 + 20 + 40  # groups + member-adds + levels + users
    assert not plan.warnings


def test_all_users_existing_reuses():
    fake = FakeVerkada(doors=sandbox_doors())
    rows = person_rows()
    for row in rows:
        fake.create_user(first_name=row["first_name"], last_name=row["last_name"], email=row["email"])
    parsed = parsed_from_rows(rows)
    plan = build_plan(parsed, **snapshot(fake))
    user_actions = [a for a in plan.actions if a.op == "ensure_user"]
    assert all(a.disposition == REUSE for a in user_actions)
    assert len(user_actions) == 40


def test_noop_plan_after_full_apply():
    from advanced_ac_configurator.planner.apply import apply_plan

    fake = FakeVerkada(doors=sandbox_doors())
    parsed = parsed_from_rows(person_rows())
    plan1 = build_plan(parsed, **snapshot(fake))
    report = apply_plan(plan1, fake)
    assert not report.failed
    plan2 = build_plan(parsed, **snapshot(fake))
    summary = plan2.summary()
    assert summary["create"] == 0
    assert summary["update"] == 0
    assert summary["noop"] == 20 + 20  # member-set noops + level noops
    for action in plan2.actions:
        assert action.disposition in (NOOP, REUSE), action


def test_idempotency_through_repeated_apply():
    from advanced_ac_configurator.planner.apply import apply_plan

    fake = FakeVerkada(doors=sandbox_doors())
    parsed = parsed_from_rows(person_rows())
    for run in range(3):
        plan = build_plan(parsed, **snapshot(fake))
        report = apply_plan(plan, fake)
        assert not report.failed
        if run == 0:
            assert report.counts()["created"] == 100
            assert report.counts()["updated"] == 0
        else:
            assert report.counts() == {"created": 0, "reused": 60, "updated": 0,
                                       "failed": 0, "noop": 40}, (run, report.counts())


def test_partial_state_converges_without_duplicates():
    """Existing users and one group/level from a prior run are reused, not duplicated."""
    from advanced_ac_configurator.planner.apply import apply_plan

    fake = FakeVerkada(doors=sandbox_doors())
    rows = person_rows()
    # pre-existing: one user, one group with that user, one level for classroom 1
    user = fake.create_user(first_name="Pre", last_name="Existing", email=rows[0]["email"])
    group = fake.create_access_group(owned_name("Classroom 1"))
    fake.add_users_to_access_group(group["group_id"], [user["user_id"]])
    door = fake.list_doors()[0]
    fake.create_access_level(
        name=owned_name("Classroom 1"), group_ids=[group["group_id"]],
        site_ids=[door["site_id"]], door_ids=[door["door_id"]],
        schedule_events=[{"start_time": "07:00", "end_time": "18:00",
                          "recurrence_rule": {"frequency": "WEEKLY", "interval": 1,
                                              "by_day": ["Monday"]}}],
    )
    parsed = parsed_from_rows(rows)
    plan = build_plan(parsed, **snapshot(fake))
    report = apply_plan(plan, fake)
    assert not report.failed
    assert len(fake.groups) == 20
    assert len(fake.levels) == 20
    assert len(fake.users) == 40
    names = [g["name"] for g in fake.access_groups_with_members()]
    assert len(names) == len(set(names))


def test_missing_door_warns_and_skips_level():
    fake = FakeVerkada(doors=sandbox_doors(classrooms=5))
    rows = person_rows(classrooms=5)
    rows.append({**rows[0], "first_name": "Ghost", "last_name": "Room",
                 "email": "ghost@accfg.example.com", "role": "teacher",
                 "classroom": "Classroom 99"})
    parsed = parsed_from_rows(rows)
    plan = build_plan(parsed, **snapshot(fake))
    assert any("Classroom 99" in w for w in plan.warnings)
    assert not any(a.op == "ensure_access_level" and "Classroom 99" in a.name for a in plan.actions)


def test_level_update_when_doors_differ():
    fake = FakeVerkada(doors=sandbox_doors(classrooms=2))
    rows = person_rows(classrooms=2)
    for row in rows:
        fake.create_user(first_name=row["first_name"], last_name=row["last_name"], email=row["email"])
    group = fake.create_access_group(owned_name("Classroom 1"))
    fake.create_access_level(
        name=owned_name("Classroom 1"), group_ids=[group["group_id"]],
        site_ids=["site-1"], door_ids=["door-99"],  # wrong door
        schedule_events=[],
    )
    parsed = parsed_from_rows(rows)
    plan = build_plan(parsed, **snapshot(fake))
    updates = [a for a in plan.actions if a.op == "ensure_access_level" and a.disposition == UPDATE]
    assert len(updates) == 1
    assert "doors" in updates[0].details


def test_schedule_mismatch_warns_not_updates():
    fake = FakeVerkada(doors=sandbox_doors(classrooms=1))
    rows = person_rows(classrooms=1)
    for row in rows:
        fake.create_user(first_name=row["first_name"], last_name=row["last_name"], email=row["email"])
    group = fake.create_access_group(owned_name("Classroom 1"))
    fake.create_access_level(
        name=owned_name("Classroom 1"), group_ids=[group["group_id"]],
        site_ids=["site-1"], door_ids=["door-01"],
        schedule_events=[{"start_time": "08:00", "end_time": "15:00",
                          "recurrence_rule": {"frequency": "WEEKLY", "interval": 1,
                                              "by_day": ["Monday"]}}],
    )
    parsed = parsed_from_rows(rows)
    plan = build_plan(parsed, **snapshot(fake))
    assert any("schedule" in w for w in plan.warnings)
    assert not [a for a in plan.actions if a.op == "ensure_access_level" and a.disposition == UPDATE]


def test_ownership_prefix_in_names():
    assert owned_name("Classroom 3") == "ACCFG - Classroom 3"
    assert owned_name("Classroom <3") == "ACCFG - Classroom -3"


def test_group_list_summaries_have_no_membership_live_shape():
    # Regression: the live GET /v2/access/access_groups response carries
    # only group_id and name. Planning from summaries alone re-planned
    # every membership as an update; hydrated groups plan as noop.
    fake = FakeVerkada(doors=sandbox_doors(classrooms=1))
    rows = person_rows(classrooms=1)
    ids = [fake.create_user(first_name=r["first_name"], last_name=r["last_name"],
                            email=r["email"])["user_id"] for r in rows]
    group = fake.create_access_group(owned_name("Classroom 1"))
    fake.add_users_to_access_group(group["group_id"], ids)
    summaries = fake.list_access_groups()
    assert summaries and all("user_ids" not in g for g in summaries)
    parsed = parsed_from_rows(rows)
    plan = build_plan(parsed, **snapshot(fake))
    members = [a for a in plan.actions if a.op == "ensure_group_members"]
    assert members and all(a.disposition == NOOP for a in members)
