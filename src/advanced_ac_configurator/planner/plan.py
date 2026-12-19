"""Declarative, idempotent setup planning.

`build_plan` compares the desired state (the spreadsheet) against the
current state (fetched from Verkada) and returns a list of actions.
Applying the same plan twice converges: every action is either a
no-op, a reuse of an existing object, or a minimal update. Running the
planner again after a full apply yields an all-noop plan.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..spreadsheet.parser import ParsedSpreadsheet, Person
from .naming import owned_name

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]

# Action kinds.
OP_ENSURE_USER = "ensure_user"
OP_ENSURE_GROUP = "ensure_group"
OP_ENSURE_GROUP_MEMBERS = "ensure_group_members"
OP_ENSURE_ACCESS_LEVEL = "ensure_access_level"

# Dispositions.
CREATE = "create"
REUSE = "reuse"
UPDATE = "update"
NOOP = "noop"
FAILED = "failed"

_OPS = (OP_ENSURE_USER, OP_ENSURE_GROUP, OP_ENSURE_GROUP_MEMBERS, OP_ENSURE_ACCESS_LEVEL)
_DISPOSITIONS = (CREATE, REUSE, UPDATE, NOOP, FAILED)


@dataclass
class Action:
    op: str
    name: str  # human identifier: person email, group/level name, etc.
    disposition: str
    details: str = ""
    # For ensure_user / ensure_group / ensure_access_level: the Verkada
    # id of the object involved (target id for creates, resolved id for
    # reuses/updates).
    object_id: str | None = None
    # Payload for apply.
    payload: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "op": self.op,
            "name": self.name,
            "disposition": self.disposition,
            "details": self.details,
            "object_id": self.object_id,
        }


@dataclass
class Plan:
    actions: list[Action] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add(self, *args, **kwargs) -> Action:
        action = Action(*args, **kwargs)
        self.actions.append(action)
        return action

    def summary(self) -> dict:
        counts = {d: 0 for d in (CREATE, REUSE, UPDATE, NOOP)}
        for action in self.actions:
            if action.disposition in counts:
                counts[action.disposition] += 1
        counts["total"] = len(self.actions)
        counts["warnings"] = len(self.warnings)
        return counts

    def to_dict(self) -> dict:
        return {
            "actions": [a.to_dict() for a in self.actions],
            "warnings": self.warnings,
            "summary": self.summary(),
        }


def _grouped_by_classroom(parsed: ParsedSpreadsheet) -> dict[str, list[Person]]:
    groups: dict[str, list[Person]] = {}
    for person in parsed.people:
        groups.setdefault(person.classroom, []).append(person)
    return groups


def _schedule_for_classroom(classroom: str, people: list[Person], warnings: list[str]) -> list[dict]:
    starts = {p.schedule_start for p in people}
    ends = {p.schedule_end for p in people}
    start = min(starts)
    end = min(ends)
    if len(starts) > 1 or len(ends) > 1:
        warnings.append(
            f"classroom '{classroom}' has rows with different schedules; using {start}-{end} "
            "(earliest start, earliest end)"
        )
    return [
        {
            "start_time": start,
            "end_time": end,
            "door_status": "access_granted",
            "recurrence_rule": {"frequency": "WEEKLY", "interval": 1, "by_day": [day]},
        }
        for day in WEEKDAYS
    ]


def _normalize_events(events: list[dict]) -> set[tuple]:
    """Reduce schedule events to a comparable set of (day, start, end)."""
    out: set[tuple] = set()
    for event in events or []:
        by_day = (event.get("recurrence_rule") or {}).get("by_day") or []
        for day in by_day:
            out.add((day, event.get("start_time"), event.get("end_time")))
    return out


def build_plan(
    parsed: ParsedSpreadsheet,
    *,
    access_users: list[dict],
    access_groups: list[dict],
    access_levels: list[dict],
    doors: list[dict],
    site_id: str | None = None,
) -> Plan:
    """Compute the actions needed to converge the org onto the spreadsheet.

    `access_users` is the v1 access_members list (entries with `user_id`
    and `email`). `doors` entries need `door_id`, `name`, and `site_id`.
    """
    plan = Plan()

    # -- door/site resolution ------------------------------------------------
    site_doors: dict[str, dict] = {}
    for door in doors:
        if site_id is not None and door.get("site_id") != site_id:
            continue
        site_doors[door.get("name", "")] = door

    # -- desired state -------------------------------------------------------
    by_classroom = _grouped_by_classroom(parsed)

    # -- users ----------------------------------------------------------------
    users_by_email = {}
    for user in access_users:
        email = (user.get("email") or "").lower()
        if email:
            users_by_email.setdefault(email, user)

    for person in parsed.people:
        existing = users_by_email.get(person.email.lower())
        if existing:
            plan.add(
                OP_ENSURE_USER,
                person.email,
                REUSE,
                details=f"existing user '{existing.get('full_name') or existing.get('email')}'",
                object_id=existing.get("user_id"),
            )
        else:
            plan.add(
                OP_ENSURE_USER,
                person.email,
                CREATE,
                details=f"create user {person.full_name}",
                payload={
                    "first_name": person.first_name,
                    "last_name": person.last_name,
                    "email": person.email,
                    "department": person.department or "Classroom Staff",
                },
            )

    # -- groups and access levels per classroom --------------------------------
    groups_by_name = {g.get("name"): g for g in access_groups}
    levels_by_name = {lv.get("name"): lv for lv in access_levels}

    for classroom, people in by_classroom.items():
        name = owned_name(classroom)
        door = site_doors.get(classroom)
        if door is None:
            plan.warnings.append(
                f"classroom '{classroom}' does not match any door name in the org; "
                "its group will be created but the access level is skipped"
            )

        # group
        group = groups_by_name.get(name)
        if group:
            plan.add(OP_ENSURE_GROUP, name, REUSE, details="existing access group", object_id=group.get("group_id"))
        else:
            plan.add(OP_ENSURE_GROUP, name, CREATE, details="create access group", payload={"name": name})

        # group members: always plan the full wanted member set by email;
        # apply resolves emails to ids and diffs against live membership,
        # so users created during the same run are included. Removals are
        # left to teardown, never done implicitly.
        wanted_emails = [p.email for p in people]
        if group is not None:
            current = set(group.get("user_ids") or [])
            known_missing = [
                users_by_email[e.lower()].get("user_id")
                for e in wanted_emails
                if e.lower() in users_by_email and users_by_email[e.lower()].get("user_id") not in current
            ]
            unknown = [e for e in wanted_emails if e.lower() not in users_by_email]
            if known_missing or unknown:
                pending = len(known_missing) + len(unknown)
                plan.add(
                    OP_ENSURE_GROUP_MEMBERS,
                    name,
                    UPDATE,
                    details=f"add {pending} missing member(s)",
                    object_id=group.get("group_id"),
                    payload={"emails": wanted_emails},
                )
            else:
                plan.add(OP_ENSURE_GROUP_MEMBERS, name, NOOP, details="all known members already in group",
                        object_id=group.get("group_id"), payload={"emails": wanted_emails})
        else:
            plan.add(
                OP_ENSURE_GROUP_MEMBERS,
                name,
                CREATE,
                details=f"add {len(wanted_emails)} member(s) to new group",
                payload={"emails": wanted_emails},
            )

        # access level
        level = levels_by_name.get(name)
        if door is None:
            continue
        schedule = _schedule_for_classroom(classroom, people, plan.warnings)
        if level is None:
            plan.add(
                OP_ENSURE_ACCESS_LEVEL,
                name,
                CREATE,
                details=f"create access level for door '{classroom}'",
                payload={
                    "classroom": classroom,
                    "door_id": door.get("door_id"),
                    "site_id": door.get("site_id"),
                    "schedule_events": schedule,
                },
            )
        else:
            want_groups = {group.get("group_id")}
            have_groups = set(level.get("access_groups") or [])
            want_doors = {door.get("door_id")}
            have_doors = set(level.get("doors") or [])
            diffs = []
            if want_groups != have_groups:
                diffs.append("groups")
            if want_doors != have_doors:
                diffs.append("doors")
            if diffs:
                plan.add(
                    OP_ENSURE_ACCESS_LEVEL,
                    name,
                    UPDATE,
                    details=f"update {' and '.join(diffs)}",
                    object_id=level.get("access_level_id"),
                    payload={"classroom": classroom, "door_id": door.get("door_id")},
                )
            else:
                want_schedule = {(e["recurrence_rule"]["by_day"][0], e["start_time"], e["end_time"]) for e in schedule}
                have_schedule = _normalize_events(level.get("access_schedule_events"))
                if want_schedule != have_schedule:
                    plan.warnings.append(
                        f"access level '{name}' has a different weekly schedule than the spreadsheet; "
                        "schedules are managed in Command and were left untouched"
                    )
                plan.add(OP_ENSURE_ACCESS_LEVEL, name, NOOP, details="access level already matches",
                        object_id=level.get("access_level_id"))

    # stable ordering: users, groups, members, levels
    order = {op: i for i, op in enumerate(_OPS)}
    plan.actions.sort(key=lambda a: (order.get(a.op, 99), a.name))
    return plan
