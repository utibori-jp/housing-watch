"""SUUMO rental detail pages (/chintai/jnc_.../).

One listing per page. This reads what the list page does not have: the
building's structure, facing, month of completion, equipment, and the costs
written in free text, and works out an effective monthly cost over 24 months.
"""

from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from ..costs import guarantor_fees, initial_total_yen, insurance_yen, other_costs_yen, renewal_months
from ..fetch import UnexpectedPage
from ..normalize import nfkc, parse_floor, parse_floors_total, parse_yen

MONTHS = 24
# The agent's fee is not on the page. Most charge one month of rent plus tax.
BROKERAGE_MONTHS = 1.1
_LISTING_ID = re.compile(r"/((?:jnc|bc)_\d+)/?")


def _text(node: Node | None) -> str | None:
    if node is None:
        return None
    t = nfkc(node.text(separator=" ", strip=True))
    t = re.sub(r"\s+", " ", t)
    return t or None


def _fields(tree: HTMLParser) -> dict[str, str]:
    """Every th -> the td right after it, keyed without spaces or line breaks."""
    out: dict[str, str] = {}
    for th in tree.css("table th"):
        key = re.sub(r"\s+", "", nfkc(th.text(separator="", strip=True)))
        td = th.next
        while td is not None and td.tag != "td":
            td = td.next
        if key and td is not None and key not in out:
            out[key] = _text(td) or ""
    return out


def _note(tree: HTMLParser) -> dict[str, str]:
    out: dict[str, str] = {}
    rent = _text(tree.css_first(".property_view_note-emphasis"))
    if rent:
        out["賃料"] = rent
    for span in tree.css(".property_view_note-list span"):
        t = _text(span) or ""
        if ":" in t:
            k, v = t.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _ym(text: str | None) -> date | None:
    m = re.search(r"(\d{4})年(\d{1,2})月", nfkc(text))
    return date(int(m.group(1)), int(m.group(2)), 1) if m else None


def _ymd(text: str | None) -> date | None:
    m = re.search(r"(\d{4})/(\d{1,2})/(\d{1,2})", nfkc(text))
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _int(text: str | None) -> int | None:
    m = re.search(r"(\d+)", nfkc(text))
    return int(m.group(1)) if m else None


def _blank(text: str | None) -> str | None:
    t = (text or "").strip()
    return None if t in ("", "-") else t


def parse_detail(html: str, url: str) -> dict:
    tree = HTMLParser(html)
    if tree.css_first("table.table_gaiyou") is None:
        title = _text(tree.css_first("title")) or "(no title)"
        raise UnexpectedPage(f"not a SUUMO detail page: {title[:80]}")
    f = _fields(tree)
    note = _note(tree)
    m = _LISTING_ID.search(urlsplit(url).path)

    features = [x.strip() for x in (_text(tree.css_first("#bkdt-option li")) or "").split("、") if x.strip()]
    gas = "都市ガス" if "都市ガス" in features else ("プロパンガス" if any("プロパン" in x for x in features) else None)

    floor_part, _, total_part = (f.get("階建") or "").partition("/")
    rent = parse_yen(note.get("賃料"), None)
    admin = parse_yen(note.get("管理費・共益費"), 0) or 0
    key_money = parse_yen(note.get("礼金"), 0)
    monthly_total = rent + admin if rent is not None else None

    other_initial = initial_total_yen(f.get("ほか初期費用"), rent)
    other_monthly, other_once, other_ok = other_costs_yen(f.get("ほか諸費用"))
    g_initial, g_monthly, g_ok = guarantor_fees(f.get("保証会社"), monthly_total or 0)
    insurance = insurance_yen(f.get("損保"))
    renewal = renewal_months(f.get("備考")) or renewal_months(f.get("ほか諸費用"))

    effective = with_brokerage = None
    if rent is not None:
        once = (key_money or 0) + (other_initial or 0) + (other_once or 0) + (g_initial or 0) + (insurance or 0) + (renewal or 0) * rent
        effective = round(monthly_total + (g_monthly or 0) + (other_monthly or 0) + once / MONTHS)
        with_brokerage = effective + round(rent * BROKERAGE_MONTHS / MONTHS)

    return {
        "listing_id": m.group(1) if m else None,
        "url": url,
        "structure": _blank(f.get("構造")),
        "direction": _blank(f.get("向き")),
        "built_ym": _ym(f.get("築年月")),
        "floor": parse_floor(floor_part),
        "floors_total": parse_floors_total(total_part or floor_part),
        "total_units": _int(f.get("総戸数")),
        "move_in": _blank(f.get("入居")),
        "conditions": _blank(f.get("条件")),
        "info_updated": _ymd(f.get("情報更新日")),
        "features": features,
        "gas": gas,
        "rent_yen": rent,
        "admin_fee_yen": admin,
        "deposit_yen": parse_yen(note.get("敷金"), 0),
        "key_money_yen": key_money,
        "guarantor_raw": _blank(f.get("保証会社")),
        "guarantor_initial_yen": g_initial,
        "guarantor_monthly_yen": g_monthly,
        "other_initial_raw": _blank(f.get("ほか初期費用")),
        "other_initial_yen": other_initial,
        "other_costs_raw": _blank(f.get("ほか諸費用")),
        "other_monthly_yen": other_monthly,
        "other_one_time_yen": other_once,
        "insurance_raw": _blank(f.get("損保")),
        "insurance_yen": insurance,
        "renewal_months": renewal,
        "notes_raw": _blank(f.get("備考")),
        "cost_complete": bool(other_initial is not None and other_ok and g_ok and insurance is not None),
        "effective_monthly_yen": effective,
        "effective_monthly_with_brokerage_yen": with_brokerage,
    }
