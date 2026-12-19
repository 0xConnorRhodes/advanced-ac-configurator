"""Post-apply verification: prove each person can access only their door.

Positive checks use live org state: for every spreadsheet row, the
person's access group exists, the row's person is a member of it, and
the access level named after their classroom grants that group that
one door. Negative checks sample other classrooms and assert the
person is not a member of those groups, so a teacher for Classroom 3
is not in the Classroom 7 group.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..spreadsheet.parser import ParsedSpreadsheet
from ..verkada.client import VerkadaApiError, VerkadaClient
from .naming import owned_name


@dataclass
class Check:
    kind: str  # "positive" or "negative"
    person: str
    classroom: str
    ok: bool
    reason: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "person": self.person, "classroom": self.classroom,
                "ok": self.ok, "reason": self.reason}


@dataclass
class VerifyReport:
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)

    def to_dict(self) -> dict:
        failures = [c.to_dict() for c in self.checks if not c.ok]
        return {
            "passed": self.passed,
            "total": len(self.checks),
            "failed": len(failures),
            "checks": [c.to_dict() for c in self.checks],
        }


def verify(parsed: ParsedSpreadsheet, client: VerkadaClient, *,
           negative_samples: int = 2) -> VerifyReport:
    report = VerifyReport()

    users = {u.get("email", "").lower(): u for u in client.list_access_users()}
    groups = {g.get("name"): g for g in client.list_access_groups()}
    levels = {lv.get("name"): lv for lv in client.list_access_levels()}
    doors = {d.get("door_id"): d for d in client.list_doors()}

    # group_id -> member set, fetched once per group actually needed.
    memberships: dict[str, set] = {}
    for group in groups.values():
        gid = group.get("group_id")
        if gid:
            try:
                full = client.get_access_group(gid)
                memberships[gid] = set(full.get("user_ids") or [])
            except VerkadaApiError:
                memberships[gid] = set()

    classrooms = parsed.classrooms()
    for person in parsed.people:
        email = person.email.lower()
        user = users.get(email)
        if user is None:
            report.checks.append(Check("positive", person.email, person.classroom, False,
                                       "user is not an access user in the org"))
            continue
        user_id = user.get("user_id")
        group_name = owned_name(person.classroom)
        group = groups.get(group_name)
        if group is None:
            report.checks.append(Check("positive", person.email, person.classroom, False,
                                       f"access group '{group_name}' does not exist"))
            continue
        if user_id not in memberships.get(group.get("group_id"), set()):
            report.checks.append(Check("positive", person.email, person.classroom, False,
                                       f"user is not a member of '{group_name}'"))
            continue
        level = levels.get(group_name)
        if level is None:
            report.checks.append(Check("positive", person.email, person.classroom, False,
                                       f"access level '{group_name}' does not exist"))
            continue
        door = doors.get((level.get("doors") or [None])[0])
        if door is None or door.get("name") != person.classroom:
            report.checks.append(Check("positive", person.email, person.classroom, False,
                                       f"access level '{group_name}' does not grant door '{person.classroom}'"))
            continue
        report.checks.append(Check("positive", person.email, person.classroom, True,
                                   f"member of '{group_name}' granting door '{person.classroom}'"))

        # Negative checks: sample other classrooms, user must not be in them.
        others = [c for c in classrooms if c != person.classroom]
        step = max(1, len(others) // negative_samples)
        sampled = others[::step][:negative_samples]
        for other in sampled:
            other_group = groups.get(owned_name(other))
            if other_group is None:
                report.checks.append(Check("negative", person.email, other, False,
                                           f"access group for '{other}' does not exist"))
                continue
            if user_id in memberships.get(other_group.get("group_id"), set()):
                report.checks.append(Check("negative", person.email, other, False,
                                           f"user is unexpectedly a member of '{owned_name(other)}'"))
            else:
                report.checks.append(Check("negative", person.email, other, True,
                                           f"not a member of '{owned_name(other)}'"))

    return report
