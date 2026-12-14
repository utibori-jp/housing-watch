"""Keys for telling that two listings are the same room or the same building.

The same room is often listed by several agents, each with its own listing id.
These keys ignore the agent and hash what the room itself looks like.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

_SPACE = re.compile(r"\s+")
_SEP = "\x1f"


def _norm(value: object) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    return _SPACE.sub("", text).lower()


def _hash(parts: list[str]) -> str:
    return hashlib.sha1(_SEP.join(parts).encode("utf-8")).hexdigest()[:16]


def building_key(name: str | None, address: str | None) -> str:
    return _hash([_norm(name), _norm(address)])


def room_key(
    name: str | None,
    address: str | None,
    floor: int | None,
    layout: str | None,
    area_sqm: float | None,
) -> str:
    area = "" if area_sqm is None else f"{area_sqm:.2f}"
    return _hash([_norm(name), _norm(address), _norm(floor), _norm(layout), area])
