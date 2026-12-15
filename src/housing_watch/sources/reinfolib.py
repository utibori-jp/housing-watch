"""Past sale prices from MLIT's 不動産情報ライブラリ (XIT001).

A sale is not a rent, but the count of family-sized condo sales in a district
says how many such units exist there, and those are the ones that turn up
as 分譲賃貸. One request is one city and one quarter.

The API needs a key (Ocp-Apim-Subscription-Key). It has no published rate
limit, only a request to space calls out, so the caller waits between them.
"""

from __future__ import annotations

import gzip
import json
import re
import unicodedata
from datetime import date

import httpx

API_URL = "https://www.reinfolib.mlit.go.jp/ex-api/external/XIT001"
HEADERS = {"User-Agent": "housing-watch/0.1 (+https://github.com/utibori-jp/housing-watch; personal, non-commercial)"}
WAIT_SECONDS = 2.0

_LEADING_NUMBER = re.compile(r"^\d+(?:\.\d+)?")
_YEAR = re.compile(r"^(\d{4})年$")


class ApiError(Exception):
    pass


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", str(value)).strip()
    return text or None


def _raw(value: object) -> str | None:
    """As the API wrote it, for the *_raw columns."""
    return str(value).strip() or None if value is not None else None


def _int(value: object) -> int | None:
    text = _text(value)
    return int(text) if text and text.isdigit() else None


def _area(value: object) -> float | None:
    """'60' -> 60.0; '2000㎡以上' -> 2000.0 (the raw text says it is a floor)."""
    text = _text(value)
    m = _LEADING_NUMBER.match(text or "")
    return float(m.group()) if m else None


def parse_trades(payload: dict | list, year: int, quarter: int) -> list[dict]:
    records = payload.get("data", []) if isinstance(payload, dict) else payload
    rows = []
    for rec in records:
        price = _int(rec.get("TradePrice"))
        area = _area(rec.get("Area"))
        built = _YEAR.match(_text(rec.get("BuildingYear")) or "")
        category = _text(rec.get("PriceCategory"))
        rows.append(
            {
                "period_year": year,
                "period_quarter": quarter,
                "price_category": category,
                "price_kind": "contract" if category and "成約" in category else "trade",
                "type": _text(rec.get("Type")),
                "municipality_code": _text(rec.get("MunicipalityCode")),
                "prefecture": _text(rec.get("Prefecture")),
                "municipality": _text(rec.get("Municipality")),
                "district_name": _text(rec.get("DistrictName")),
                "district_code": _text(rec.get("DistrictCode")),
                "trade_price_yen": price,
                "floor_plan": _text(rec.get("FloorPlan")),
                "area_sqm": area,
                "area_raw": _raw(rec.get("Area")),
                "price_per_sqm_yen": round(price / area) if price and area else None,
                "building_year": int(built.group(1)) if built else None,
                "building_year_raw": _raw(rec.get("BuildingYear")),
                "structure": _text(rec.get("Structure")),
                "purpose": _text(rec.get("Purpose")),
                "renovation": _text(rec.get("Renovation")),
                "city_planning": _text(rec.get("CityPlanning")),
                "remarks": _text(rec.get("Remarks")),
                "period_raw": _raw(rec.get("Period")),
            }
        )
    return rows


def fetch_quarter(client: httpx.Client, key: str, city: str, year: int, quarter: int) -> list[dict] | None:
    """Rows for one city and quarter, or None when the API has nothing (404),
    which is also what a quarter that is not published yet returns."""
    resp = client.get(
        API_URL,
        params={"year": str(year), "quarter": str(quarter), "city": city},
        headers={**HEADERS, "Ocp-Apim-Subscription-Key": key},
        timeout=60,
    )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise ApiError(f"XIT001 city={city} {year}Q{quarter}: HTTP {resp.status_code}")
    body = resp.content
    # The manual says gzip; httpx undoes it when the header says so, this
    # covers a body that is gzip without saying.
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    return parse_trades(json.loads(body), year, quarter)


def quarters_to_fetch(today: date, years: int) -> list[tuple[int, int]]:
    """Every quarter from Q1 `years` years back to the last one that has ended."""
    last_year, last_q = today.year, (today.month - 1) // 3
    if last_q == 0:
        last_year, last_q = last_year - 1, 4
    out = []
    y, q = today.year - years, 1
    while (y, q) <= (last_year, last_q):
        out.append((y, q))
        y, q = (y, q + 1) if q < 4 else (y + 1, 1)
    return out
