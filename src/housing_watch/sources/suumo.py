"""SUUMO rental search result pages.

A page is a list of buildings, each with a table of rooms. This flattens it to
one row per room. Every string is NFKC-normalised before it is stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from ..fetch import UnexpectedPage
from ..keys import building_key, room_key
from ..normalize import (
    nfkc,
    parse_age_years,
    parse_area,
    parse_floor,
    parse_floors_total,
    parse_station,
    parse_yen,
    to_months,
)

SOURCE = "suumo"
MAX_STATIONS = 3
_FLOOR_CELL = re.compile(r"^(B?\d+(-B?\d+)?階|-)$")
_LISTING_ID = re.compile(r"/((?:jnc|bc)_\d+)/?")
_PREF = re.compile(r"^(東京都|北海道|(?:京都|大阪)府|.{2,3}県)")
_CITY = re.compile(r"^(.+?市.+?区|.+?郡.+?[町村]|.+?[市区町村])")


@dataclass
class ParsedPage:
    rows: list[dict]
    next_url: str | None


def _text(node: Node | None) -> str | None:
    if node is None:
        return None
    t = nfkc(node.text(separator="", strip=True))
    return t or None


def _split_address(address: str | None) -> tuple[str | None, str | None]:
    if not address:
        return None, None
    m = _PREF.match(address)
    if not m:
        return None, None
    rest = address[m.end():]
    c = _CITY.match(rest)
    return m.group(1), (c.group(1) if c else None)


def _listing_id(href: str | None) -> str | None:
    if not href:
        return None
    m = _LISTING_ID.search(urlsplit(href).path)
    if m:
        return m.group(1)
    bc = parse_qs(urlsplit(href).query).get("bc")
    return f"bc_{bc[0]}" if bc else None


def _clean_url(href: str | None, page_url: str) -> str | None:
    if not href:
        return None
    p = urlsplit(urljoin(page_url, href))
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def _floor_cell(tr: Node) -> str | None:
    for td in tr.css("td"):
        t = _text(td)
        if t and _FLOOR_CELL.match(t):
            return t
    return None


def _building(item: Node) -> dict:
    name = _text(item.css_first(".cassetteitem_content-title"))
    address = _text(item.css_first(".cassetteitem_detail-col1"))
    pref, city = _split_address(address)
    col3 = item.css(".cassetteitem_detail-col3 div")
    age_raw = _text(col3[0]) if len(col3) > 0 else None
    floors_raw = _text(col3[1]) if len(col3) > 1 else None
    stations = [
        parse_station(_text(n))
        for n in item.css(".cassetteitem_detail-col2 .cassetteitem_detail-text")
        if _text(n)
    ][:MAX_STATIONS]
    walks = [s.walk_min for s in stations if s.walk_min is not None]
    return {
        "building_name": name,
        "address": address,
        "prefecture": pref,
        "city": city,
        "building_type": _text(item.css_first(".ui-pct--util1")),
        "building_key": building_key(name, address),
        "floors_total": parse_floors_total(floors_raw),
        "built_ym": None,  # the list only says 築N年; the month is on the detail page
        "building_age_years": parse_age_years(age_raw),
        "stations": [s.as_struct() for s in stations],
        "nearest_walk_min": min(walks) if walks else None,
    }


def _room(tr: Node, building: dict, page_url: str) -> dict:
    rent_raw = _text(tr.css_first(".cassetteitem_price--rent"))
    admin_raw = _text(tr.css_first(".cassetteitem_price--administration"))
    deposit_raw = _text(tr.css_first(".cassetteitem_price--deposit"))
    key_raw = _text(tr.css_first(".cassetteitem_price--gratuity"))
    area_raw = _text(tr.css_first(".cassetteitem_menseki"))
    floor_raw = _floor_cell(tr)
    layout = _text(tr.css_first(".cassetteitem_madori"))
    link = tr.css_first("a.js-cassette_link_href") or tr.css_first("a")
    href = link.attributes.get("href") if link else None

    rent = parse_yen(rent_raw, None)
    admin = parse_yen(admin_raw, 0)
    floor = parse_floor(floor_raw)
    area = parse_area(area_raw)
    return {
        **building,
        "listing_id": _listing_id(href),
        "room_key": room_key(building["address"], floor, layout, area),
        "rent_yen": rent,
        "rent_raw": rent_raw,
        "admin_fee_yen": admin,
        "admin_fee_raw": admin_raw,
        "total_monthly_yen": rent + (admin or 0) if rent is not None else None,
        "deposit_months": to_months(parse_yen(deposit_raw, 0), rent),
        "deposit_raw": deposit_raw,
        "key_money_months": to_months(parse_yen(key_raw, 0), rent),
        "key_money_raw": key_raw,
        "layout": layout,
        "area_sqm": area,
        "area_raw": area_raw,
        "floor": floor,
        "floor_raw": floor_raw,
        "url": _clean_url(href, page_url),
    }


def _next_url(tree: HTMLParser, page_url: str) -> str | None:
    for a in tree.css(".pagination-parts a"):
        if _text(a) == "次へ" and a.attributes.get("href"):
            return urljoin(page_url, a.attributes["href"])
    return None


def parse_page(html: str, page_url: str) -> ParsedPage:
    tree = HTMLParser(html)
    # Every result list has this container, a "no rooms match" page too.
    if tree.css_first("#js-bukkenList") is None:
        title = _text(tree.css_first("title")) or "(no title)"
        raise UnexpectedPage(f"not a SUUMO result list: {title[:80]}")
    rows: list[dict] = []
    for item in tree.css("div.cassetteitem"):
        building = _building(item)
        for tr in item.css("table.cassetteitem_other tbody tr"):
            rows.append(_room(tr, building, page_url))
    for i, r in enumerate(rows, start=1):
        r["rank_in_page"] = i
    return ParsedPage(rows=rows, next_url=_next_url(tree, page_url))
