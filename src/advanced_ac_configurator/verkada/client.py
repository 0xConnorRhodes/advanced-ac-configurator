"""Thin Verkada public API client for access control configuration.

Auth uses an org-scoped API key sent as the `x-api-key` header. Every
method returns parsed JSON. Pagination cursors are followed internally.

Endpoint shapes match the published OpenAPI spec (fetched 2026-12-19):
v2 list endpoints return `items` + `cursor`; the access user list is the
v1 endpoint returning `access_members`. The public API has no "list
sites" endpoint, so sites are derived from the `site_id` on each door.
"""

from __future__ import annotations

import json
from typing import Any

import requests

DEFAULT_BASE_URL = "https://api.verkada.com"
DEFAULT_TIMEOUT = 30.0


class VerkadaApiError(Exception):
    """A Verkada API call failed."""

    def __init__(self, message: str, status_code: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class VerkadaClient:
    """Client for the Verkada public API (access control subset)."""

    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE_URL, timeout: float = DEFAULT_TIMEOUT):
        if not api_key:
            raise VerkadaApiError("an API key is required")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"x-api-key": api_key, "accept": "application/json"})

    def _request(self, method: str, path: str, *, params: dict | None = None, json_body: dict | None = None) -> Any:
        url = f"{self.base_url}{path}"
        try:
            resp = self.session.request(method, url, params=params, json=json_body, timeout=self.timeout)
        except requests.RequestException as exc:
            raise VerkadaApiError(f"request to {url} failed: {exc}") from exc
        if resp.status_code in (200, 201):
            if not resp.content:
                return {}
            try:
                return resp.json()
            except ValueError:
                return {}
        detail = ""
        payload: Any = None
        try:
            payload = resp.json()
            detail = payload.get("message") or payload.get("error") or json.dumps(payload)
        except ValueError:
            detail = resp.text[:500]
        raise VerkadaApiError(
            f"{method} {path} returned HTTP {resp.status_code}: {detail}",
            status_code=resp.status_code,
            payload=payload,
        )

    def _paged(self, method: str, path: str, items_key: str, extra_params: dict | None = None) -> list[dict]:
        items: list[dict] = []
        cursor = None
        while True:
            params: dict[str, Any] = dict(extra_params or {})
            params.setdefault("limit", 1000)
            if cursor:
                params["cursor"] = cursor
            data = self._request(method, path, params=params)
            items.extend(data.get(items_key, []))
            cursor = data.get("cursor") or data.get("next_cursor")
            if not cursor:
                break
        return items

    # -- users ----------------------------------------------------------------

    def create_user(self, *, first_name: str, last_name: str, email: str, department: str | None = None,
                    external_id: str | None = None) -> dict:
        """Creates a user. Returns the created user object including its id."""
        body: dict[str, Any] = {"first_name": first_name, "last_name": last_name, "email": email}
        if department:
            body["department"] = department
        if external_id:
            body["external_id"] = external_id
        return self._request("POST", "/v2/core/users", json_body=body)

    def delete_user(self, user_id: str) -> None:
        self._request("DELETE", f"/v2/core/users/{user_id}")

    def list_access_users(self) -> list[dict]:
        """All access members: `access_members` entries with `user_id`, `email`, `full_name`."""
        data = self._request("GET", "/access/v1/access_users", params={"include_visitors": False})
        return data.get("access_members", [])

    # -- access groups ----------------------------------------------------------

    def list_access_groups(self) -> list[dict]:
        return self._paged("GET", "/v2/access/access_groups", "items")

    def get_access_group(self, group_id: str) -> dict:
        return self._request("GET", f"/v2/access/access_groups/{group_id}")

    def create_access_group(self, name: str) -> dict:
        return self._request("POST", "/v2/access/access_groups", json_body={"name": name})

    def add_users_to_access_group(self, group_id: str, user_ids: list[str]) -> dict:
        """Adds users to a group; already-present members are left unchanged."""
        return self._request(
            "POST", f"/v2/access/access_groups/{group_id}/users", json_body={"user_ids": user_ids}
        )

    def delete_access_group(self, group_id: str) -> None:
        self._request("DELETE", f"/v2/access/access_groups/{group_id}")

    # -- access levels ----------------------------------------------------------

    def list_access_levels(self) -> list[dict]:
        return self._paged("GET", "/v2/access/access_levels", "items")

    def get_access_level(self, level_id: str) -> dict:
        return self._request("GET", f"/v2/access/access_levels/{level_id}")

    def create_access_level(self, *, name: str, group_ids: list[str], site_ids: list[str],
                            door_ids: list[str], schedule_events: list[dict]) -> dict:
        body = {
            "name": name,
            "access_groups": group_ids,
            "sites": site_ids,
            "doors": door_ids,
            "access_schedule_events": schedule_events,
        }
        return self._request("POST", "/v2/access/access_levels", json_body=body)

    def update_access_level(self, level_id: str, *, group_ids: list[str] | None = None,
                            door_ids: list[str] | None = None) -> dict:
        body: dict[str, Any] = {}
        if group_ids is not None:
            body["access_groups"] = group_ids
        if door_ids is not None:
            body["doors"] = door_ids
        return self._request("PATCH", f"/v2/access/access_levels/{level_id}", json_body=body)

    def delete_access_level(self, level_id: str) -> None:
        self._request("DELETE", f"/v2/access/access_levels/{level_id}")

    # -- doors / org ----------------------------------------------------------

    def list_doors(self, site_ids: list[str] | None = None) -> list[dict]:
        extra = {"site_ids": ",".join(site_ids)} if site_ids else None
        return self._paged("GET", "/v2/access/doors", "items", extra_params=extra)

    def get_org_id(self) -> str:
        """The org this API key belongs to, read from one audit log entry.

        Used by the teardown org guard: the caller must pass the org id
        they intend to tear down, and it must match the live org.
        """
        data = self._request("GET", "/core/v1/audit_log", params={"page_size": 1})
        for entry in data.get("logs", data.get("audit_logs", [])):
            org_id = entry.get("organization_id")
            if org_id:
                return org_id
        raise VerkadaApiError(
            "could not determine the org id from the audit log; org guard cannot run"
        )
