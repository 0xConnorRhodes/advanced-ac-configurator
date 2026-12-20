"""An in-memory fake of the VerkadaClient for unit and integration tests.

Mirrors the real client's method surface and return shapes (matched to
the published OpenAPI spec shapes) without any HTTP.
"""

from __future__ import annotations

import itertools
import uuid

from advanced_ac_configurator.verkada.client import VerkadaApiError


class FakeVerkada:
    def __init__(self, *, doors: list[dict] | None = None, users: list[dict] | None = None,
                 fail_requests: set[str] | None = None, org_id: str | None = None):
        self.doors = doors if doors is not None else []
        self.users = {u["user_id"]: dict(u) for u in (users or [])}
        self.groups: dict[str, dict] = {}
        self.levels: dict[str, dict] = {}
        self.calls: list[tuple] = []
        self.fail_requests = fail_requests or set()
        self.org_id = org_id or str(uuid.uuid4())
        self._ids = itertools.count(1)

    def _id(self, prefix: str) -> str:
        return f"{prefix}-{next(self._ids):04d}"

    def _maybe_fail(self, op: str) -> None:
        if op in self.fail_requests:
            raise VerkadaApiError(f"forced failure of {op}", status_code=500)

    # users
    def create_user(self, *, first_name, last_name, email, department=None, external_id=None):
        self._maybe_fail("create_user")
        for user in self.users.values():
            if (user.get("email") or "").lower() == email.lower():
                raise VerkadaApiError("a user with this email already exists", status_code=409)
        user_id = self._id("usr")
        user = {"user_id": user_id, "email": email, "full_name": f"{first_name} {last_name}",
                "department": department}
        self.users[user_id] = user
        self.calls.append(("create_user", email))
        return dict(user)

    def delete_user(self, user_id):
        self._maybe_fail("delete_user")
        self.calls.append(("delete_user", user_id))
        self.users.pop(user_id, None)

    def list_access_users(self):
        self.calls.append(("list_access_users",))
        return [{"user_id": u["user_id"], "email": u.get("email"), "full_name": u.get("full_name")}
                for u in self.users.values()]

    # groups
    def list_access_groups(self):
        # Live API shape: summaries only, no membership.
        self.calls.append(("list_access_groups",))
        return [{"group_id": g["group_id"], "name": g["name"]}
                for g in self.groups.values()]

    def access_groups_with_members(self, names=None):
        groups = self.list_access_groups()
        for group in groups:
            if names is not None and group["name"] not in names:
                continue
            group["user_ids"] = self.get_access_group(group["group_id"])["user_ids"]
        return groups

    def get_access_group(self, group_id):
        self.calls.append(("get_access_group", group_id))
        if group_id not in self.groups:
            raise VerkadaApiError("group not found", status_code=404)
        group = self.groups[group_id]
        return {"group_id": group_id, "name": group["name"], "user_ids": list(group["user_ids"])}

    def create_access_group(self, name):
        self._maybe_fail("create_access_group")
        for group in self.groups.values():
            if group["name"] == name:
                raise VerkadaApiError("name collision", status_code=409)
        group_id = self._id("grp")
        self.groups[group_id] = {"group_id": group_id, "name": name, "user_ids": []}
        self.calls.append(("create_access_group", name))
        return {"group_id": group_id, "name": name, "user_ids": []}

    def add_users_to_access_group(self, group_id, user_ids):
        self._maybe_fail("add_users_to_access_group")
        self.calls.append(("add_users_to_access_group", group_id, tuple(user_ids)))
        self.groups[group_id]["user_ids"] = list(dict.fromkeys(self.groups[group_id]["user_ids"] + list(user_ids)))
        return self.get_access_group(group_id)

    def delete_access_group(self, group_id):
        self._maybe_fail("delete_access_group")
        self.calls.append(("delete_access_group", group_id))
        self.groups.pop(group_id, None)

    # levels
    def list_access_levels(self):
        self.calls.append(("list_access_levels",))
        return [dict(lv) for lv in self.levels.values()]

    def get_access_level(self, level_id):
        self.calls.append(("get_access_level", level_id))
        if level_id not in self.levels:
            raise VerkadaApiError("level not found", status_code=404)
        return dict(self.levels[level_id])

    def create_access_level(self, *, name, group_ids, site_ids, door_ids, schedule_events):
        self._maybe_fail("create_access_level")
        for level in self.levels.values():
            if level["name"] == name:
                raise VerkadaApiError("name collision", status_code=409)
        level_id = self._id("lvl")
        level = {"access_level_id": level_id, "name": name, "access_groups": list(group_ids),
                 "sites": list(site_ids), "doors": list(door_ids),
                 "access_schedule_events": [dict(e) for e in schedule_events]}
        self.levels[level_id] = level
        self.calls.append(("create_access_level", name))
        return dict(level)

    def update_access_level(self, level_id, *, group_ids=None, door_ids=None):
        self._maybe_fail("update_access_level")
        self.calls.append(("update_access_level", level_id))
        level = self.levels[level_id]
        if group_ids is not None:
            level["access_groups"] = list(group_ids)
        if door_ids is not None:
            level["doors"] = list(door_ids)
        return dict(level)

    def delete_access_level(self, level_id):
        self._maybe_fail("delete_access_level")
        self.calls.append(("delete_access_level", level_id))
        self.levels.pop(level_id, None)

    # doors / org
    def list_doors(self, site_ids=None):
        self.calls.append(("list_doors", tuple(site_ids or [])))
        if site_ids:
            return [dict(d) for d in self.doors if d.get("site_id") in site_ids]
        return [dict(d) for d in self.doors]

    def get_org_id(self):
        self.calls.append(("get_org_id",))
        return self.org_id


def sandbox_doors(classrooms: int = 20, site_id: str = "site-1", site_name: str = "Hutto ISD Test Campus"):
    doors = []
    for room in range(1, classrooms + 1):
        doors.append({
            "door_id": f"door-{room:02d}",
            "name": f"Classroom {room}",
            "site_id": site_id,
            "site": {"site_id": site_id, "name": site_name},
        })
    return doors


def person_rows(classrooms: int = 20, domain: str = "accfg.example.com"):
    rows = []
    for room in range(1, classrooms + 1):
        for role in ("teacher", "aide"):
            rows.append({
                "first_name": f"First{room:02d}{role[0].upper()}",
                "last_name": f"Last{room:02d}",
                "email": f"user{room:02d}.{role}@{domain}",
                "role": role,
                "classroom": f"Classroom {room}",
            })
    return rows


def csv_text(rows: list[dict]) -> str:
    import csv
    import io

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()
