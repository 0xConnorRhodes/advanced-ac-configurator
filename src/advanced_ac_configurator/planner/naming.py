"""Naming and ownership markers for objects this tool creates.

Everything the configurator owns carries the `ACCFG - ` prefix, so the
teardown can prove an object belongs to this tool before deleting it.
Verkada access level names may not contain `<>{}[]`, which is why the
prefix uses a dash, not brackets.
"""

from __future__ import annotations

import re

PREFIX = "ACCFG - "

# Characters Verkada rejects in access level names.
FORBIDDEN_CHARS = set("<>{}[]")

_FORBIDDEN_RE = re.compile(r"[<>{}\[\]]")


def owned_name(classroom: str) -> str:
    """The access group and access level name for one classroom."""
    name = f"{PREFIX}{classroom.strip()}"
    cleaned = _FORBIDDEN_RE.sub("-", name)
    return cleaned[:100]


def is_owned(name: str | None) -> bool:
    return bool(name) and str(name).startswith(PREFIX)


def classroom_from_owned(name: str) -> str:
    if not is_owned(name):
        raise ValueError(f"'{name}' does not carry the {PREFIX!r} prefix")
    return name[len(PREFIX):]
