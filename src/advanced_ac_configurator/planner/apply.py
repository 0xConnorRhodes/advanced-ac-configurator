"""Applies a plan to the Verkada org and reports what happened."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..verkada.client import VerkadaApiError, VerkadaClient
from .plan import CREATE, NOOP, REUSE, UPDATE, Plan


@dataclass
class ApplyReport:
    created: list[dict] = field(default_factory=list)
    reused: list[dict] = field(default_factory=list)
    updated: list[dict] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)
    noop: int = 0

    def to_dict(self) -> dict:
        return {
            "created": self.created,
            "reused": self.reused,
            "updated": self.updated,
            "failed": self.failed,
            "noop": self.noop,
        }

    def counts(self) -> dict:
        return {
            "created": len(self.created),
            "reused": len(self.reused),
            "updated": len(self.updated),
            "failed": len(self.failed),
            "noop": self.noop,
        }


def apply_plan(plan: Plan, client: VerkadaClient, *, max_retries: int = 3) -> ApplyReport:
    """Execute every action. Reuses and no-ops do nothing. A failed action
    does not stop the run; it is recorded and later actions that depend on
    its id are also marked failed."""
    report = ApplyReport()
    # Resolutions gathered during the run: user email -> user id,
    # owned group name -> group id.
    user_ids: dict[str, str] = {}
    group_ids: dict[str, str] = {}
    level_ids: dict[str, str] = {}

    # Pre-populate with ids already known from planning (reuse actions).
    for action in plan.actions:
        if action.disposition == REUSE and action.object_id:
            if action.op == "ensure_user":
                user_ids[action.name.lower()] = action.object_id
            elif action.op == "ensure_group":
                group_ids[action.name] = action.object_id
            elif action.op == "ensure_access_level":
                level_ids[action.name] = action.object_id

    for action in plan.actions:
        try:
            if action.disposition == REUSE:
                if action.op == "ensure_user" or action.op == "ensure_group" or action.op == "ensure_access_level":
                    report.reused.append({"op": action.op, "name": action.name})
                continue
            if action.disposition == NOOP:
                report.noop += 1
                continue

            if action.op == "ensure_user" and action.disposition == CREATE:
                user = client.create_user(**action.payload)
                new_id = user.get("id") or user.get("user_id")
                user_ids[action.payload["email"].lower()] = new_id
                report.created.append({"op": action.op, "name": action.name, "id": new_id})

            elif action.op == "ensure_group" and action.disposition == CREATE:
                group = client.create_access_group(action.payload["name"])
                new_id = group.get("group_id")
                group_ids[action.payload["name"]] = new_id
                report.created.append({"op": action.op, "name": action.name, "id": new_id})

            elif action.op == "ensure_group_members":
                emails = action.payload["emails"]
                group_id = action.object_id or group_ids.get(action.name) or _resolve_group(client, action.name)
                live_users = client.list_access_users()
                id_by_email = {}
                for user in live_users:
                    mail = (user.get("email") or "").lower()
                    if mail:
                        id_by_email.setdefault(mail, user.get("user_id"))
                id_by_email.update(user_ids)  # ids from this run's creations take precedence
                resolved = [id_by_email[e.lower()] for e in emails if e.lower() in id_by_email]
                unresolved = [e for e in emails if e.lower() not in id_by_email]
                if unresolved:
                    raise VerkadaApiError(
                        f"cannot resolve user id(s) for {', '.join(unresolved)}; they may have "
                        "failed to create"
                    )
                current = set(client.get_access_group(group_id).get("user_ids") or [])
                missing = [uid for uid in resolved if uid not in current]
                if missing:
                    client.add_users_to_access_group(group_id, missing)
                entry = {"op": action.op, "name": action.name,
                         "details": f"added {len(missing)} of {len(resolved)} member(s)"}
                if action.disposition == CREATE:
                    report.created.append(entry)
                else:
                    report.updated.append(entry)

            elif action.op == "ensure_access_level":
                payload = action.payload
                if action.disposition == CREATE:
                    group_id = group_ids.get(action.name)
                    if group_id is None:
                        # The group action may have failed; resolve by listing.
                        groups = [g for g in client.list_access_groups() if g.get("name") == action.name]
                        group_id = groups[0].get("group_id") if groups else None
                    if group_id is None:
                        raise VerkadaApiError(f"group '{action.name}' is missing; cannot create access level")
                    level = client.create_access_level(
                        name=action.name,
                        group_ids=[group_id],
                        site_ids=[payload["site_id"]],
                        door_ids=[payload["door_id"]],
                        schedule_events=payload["schedule_events"],
                    )
                    level_ids[action.name] = level.get("access_level_id")
                    report.created.append({"op": action.op, "name": action.name,
                                           "id": level.get("access_level_id")})
                elif action.disposition == UPDATE:
                    client.update_access_level(
                        action.object_id,
                        group_ids=[group_ids.get(action.name) or _resolve_group(client, action.name)],
                        door_ids=[payload["door_id"]],
                    )
                    report.updated.append({"op": action.op, "name": action.name,
                                           "details": action.details})
            else:
                # Unknown combination; treat as failure rather than silence.
                raise VerkadaApiError(f"unhandled action {action.op}/{action.disposition}")

        except VerkadaApiError as exc:
            report.failed.append({"op": action.op, "name": action.name, "error": str(exc)})

    return report


def _resolve_group(client: VerkadaClient, name: str) -> str:
    for group in client.list_access_groups():
        if group.get("name") == name:
            return group["group_id"]
    raise VerkadaApiError(f"group '{name}' not found")
