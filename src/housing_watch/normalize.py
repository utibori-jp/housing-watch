"""Turning the strings on a listing page into numbers.

Everything goes through NFKC first, so full-width digits and letters behave
like their ASCII forms.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation

DASHES = {"-", "－", "—", "ー", "―"}


def nfkc(text: str | None) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def _is_dash(text: str) -> bool:
    return text in DASHES


def parse_yen(text: str | None, dash: int | None) -> int | None:
    """"10.2万円" -> 102000. A dash returns `dash`: 0 for fees, None for rent."""
    t = nfkc(text).replace(",", "")
    if not t:
        return None
    if _is_dash(t):
        return dash
    m = re.fullmatch(r"([\d.]+)(万)?円?", t)
    if not m:
        return None
    try:
        value = Decimal(m.group(1))
    except InvalidOperation:
        return None
    if m.group(2):
        value *= 10000
    return int(value)


def to_months(yen: int | None, rent_yen: int | None) -> float | None:
    if yen is None or not rent_yen:
        return None
    return round(yen / rent_yen, 2)


def parse_area(text: str | None) -> float | None:
    m = re.match(r"([\d.]+)\s*m", nfkc(text))
    return float(m.group(1)) if m else None


def parse_floor(text: str | None) -> int | None:
    """"3階" -> 3, "B1階" -> -1, "3-4階" -> 3 (the lowest floor of a maisonette)."""
    t = nfkc(text)
    m = re.match(r"B(\d+)", t)
    if m:
        return -int(m.group(1))
    m = re.match(r"(\d+)", t)
    return int(m.group(1)) if m else None


def parse_floors_total(text: str | None) -> int | None:
    t = nfkc(text)
    if "平屋" in t:
        return 1
    m = re.search(r"(?:地上)?(\d+)階建", t)
    return int(m.group(1)) if m else None


def parse_age_years(text: str | None) -> int | None:
    t = nfkc(text)
    if "新築" in t:
        return 0
    m = re.search(r"築(\d+)年", t)
    return int(m.group(1)) if m else None


@dataclass
class Station:
    line: str | None
    station: str | None
    walk_min: int | None
    raw: str

    def as_struct(self) -> dict:
        d = asdict(self)
        d.pop("raw")
        return d


def parse_station(text: str | None) -> Station:
    """"JR横浜線/新横浜駅 歩5分". Bus and car access leave walk_min empty."""
    raw = nfkc(text)
    line = station = None
    rest = raw
    if "/" in raw:
        line, rest = raw.split("/", 1)
        line = line.strip() or None
    m = re.match(r"\s*(.+?)駅", rest)
    if m:
        station = m.group(1).strip()
    walk = None
    if "バス" not in rest and "車" not in rest:
        w = re.search(r"歩(\d+)分", rest)
        walk = int(w.group(1)) if w else None
    return Station(line=line, station=station, walk_min=walk, raw=raw)
