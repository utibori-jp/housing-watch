"""Search definitions: what to fetch each day."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import yaml

ID_PATTERN = re.compile(r"^[a-z0-9-]+$")

# Per source: the hosts and the paths a search result page can have. SUUMO
# has two: the search form's /jj/chintai/ichiran/..., and area pages such as
# /chintai/kanagawa/sc_yokohamashihodogaya/ (a two-letter kind, an underscore,
# a code). Detail pages (/chintai/jnc_.../) and index pages are neither.
ALLOWED = {
    "suumo": ({"suumo.jp"}, re.compile(r"^(/jj/chintai/ichiran/|/chintai/[a-z]+/[a-z]{2}_[a-z0-9_]+/$)")),
}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Search:
    id: str
    name: str
    url: str
    source: str = "suumo"
    max_pages: int = 20
    enabled: bool = True


def validate_url(source: str, url: str) -> None:
    if source not in ALLOWED:
        raise ValueError(f"unknown source: {source}")
    hosts, path_pattern = ALLOWED[source]
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in hosts:
        raise ValueError(f"{source} URLs must be https on {sorted(hosts)}: {url}")
    if not path_pattern.match(parts.path):
        raise ValueError(f"not a {source} search result page: {url}")
    # robots.txt has Disallow: /*?*sort=
    if any(k == "sort" for k, _ in parse_qsl(parts.query, keep_blank_values=True)):
        raise ValueError(f"sort= is disallowed by robots.txt, use po1= instead: {url}")


def validate_id(search_id: str) -> None:
    if not ID_PATTERN.match(search_id or ""):
        raise ValueError(f"search id must match {ID_PATTERN.pattern}: {search_id!r}")


def parse_searches(data: dict | None) -> list[Search]:
    """All searches in a searches.yaml document, enabled or not."""
    out: list[Search] = []
    seen: set[str] = set()
    for entry in (data or {}).get("searches") or []:
        try:
            s = Search(
                id=str(entry["id"]),
                name=str(entry["name"]),
                url=str(entry["url"]),
                source=str(entry.get("source", "suumo")),
                max_pages=int(entry.get("max_pages", 20)),
                enabled=bool(entry.get("enabled", True)),
            )
            validate_id(s.id)
            validate_url(s.source, s.url)
        except (KeyError, TypeError, ValueError) as e:
            raise ConfigError(f"bad search entry {entry!r}: {e}") from e
        if s.id in seen:
            raise ConfigError(f"duplicate search id: {s.id}")
        seen.add(s.id)
        out.append(s)
    return out


def load_searches(path: Path) -> list[Search]:
    """Enabled searches from a file. A missing file means no searches."""
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [s for s in parse_searches(data) if s.enabled]
