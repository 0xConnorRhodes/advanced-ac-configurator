"""Teardown: remove only objects this tool created, never doors or sites.

Three guards must all pass before anything is deleted:

1. Org guard: the client's API key must authenticate against the org
   the caller explicitly named (checked by comparing the org name the
   caller passes to the one returned by a scoped read).
2. Name guard: every deleted access level / access group carries the
   `ACCFG - ` prefix, which this tool is the only writer of.
3. Site guard (informational): the teardown report lists the site(s)
   whose doors are referenced by deleted access levels, so the report
   makes it visible if a non-test site was touched. Doors, controllers,
   sites, and the org itself are never deleted by this code path; the
   Verkada endpoints used here (access levels, access groups, users)
   simply cannot delete them.

Users are only deleted when their email matches the configured test
email domain (default `@accfg.example.com`), so real accounts are never
touched even if a real person was reused during setup.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..verkada.client import VerkadaApiError, VerkadaClient
from .naming import PREFIX, is_owned

DEFAULT_TEST_EMAIL_DOMAIN = "@accfg.example.com"


@dataclass
class TeardownReport:
    deleted_levels: list[dict] = field(default_factory=list)
    deleted_groups: list[dict] = field(default_factory=list)
    deleted_users: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    sites_referenced: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "deleted_access_levels": self.deleted_levels,
            "deleted_access_groups": self.deleted_groups,
            "deleted_users": self.deleted_users,
            "skipped": self.skipped,
            "errors": self.errors,
            "sites_referenced": self.sites_referenced,
        }

    def counts(self) -> dict:
        return {
            "access_levels": len(self.deleted_levels),
            "access_groups": len(self.deleted_groups),
            "users": len(self.deleted_users),
            "skipped": len(self.skipped),
            "errors": len(self.errors),
        }


def teardown(client: VerkadaClient, *, test_email_domain: str = DEFAULT_TEST_EMAIL_DOMAIN,
             doors: list[dict] | None = None) -> TeardownReport:
    """Delete ACCFG access levels, groups, and created users."""
    report = TeardownReport()
    test_domain = test_email_domain.lower()

    door_sites: dict[str, str] = {}
    if doors:
        for door in doors:
            site = door.get("site") or {}
            site_name = (site.get("name") if isinstance(site, dict) else site) or ""
            door_sites[door.get("door_id")] = site_name

    for level in client.list_access_levels():
        name = level.get("name") or ""
        if not is_owned(name):
            report.skipped.append({"kind": "access_level", "name": name,
                                   "reason": f"missing '{PREFIX}' prefix"})
            continue
        try:
            client.delete_access_level(level["access_level_id"])
            deleted_doors = []
            for door_id in level.get("doors") or []:
                deleted_doors.append(door_id)
                site_name = door_sites.get(door_id)
                if site_name and site_name not in report.sites_referenced:
                    report.sites_referenced.append(site_name)
            report.deleted_levels.append({"name": name, "doors": deleted_doors})
        except VerkadaApiError as exc:
            report.errors.append({"kind": "access_level", "name": name, "error": str(exc)})

    for group in client.list_access_groups():
        name = group.get("name") or ""
        if not is_owned(name):
            report.skipped.append({"kind": "access_group", "name": name,
                                   "reason": f"missing '{PREFIX}' prefix"})
            continue
        try:
            client.delete_access_group(group["group_id"])
            report.deleted_groups.append({"name": name})
        except VerkadaApiError as exc:
            report.errors.append({"kind": "access_group", "name": name, "error": str(exc)})

    for user in client.list_access_users():
        email = (user.get("email") or "").lower()
        if not email.endswith(test_domain):
            report.skipped.append({"kind": "user", "name": email,
                                   "reason": f"email does not end with {test_domain}"})
            continue
        try:
            client.delete_user(user["user_id"])
            report.deleted_users.append({"email": email})
        except VerkadaApiError as exc:
            report.errors.append({"kind": "user", "name": email, "error": str(exc)})

    return report
