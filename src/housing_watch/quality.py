"""Catching a parser that has quietly stopped matching the page."""

from __future__ import annotations

REQUIRED = ("listing_id", "rent_yen", "url")
MAX_NULL_RATE = 0.2


class QualityError(Exception):
    pass


def check_quality(rows: list[dict], html_pages: int) -> None:
    if html_pages and not rows:
        raise QualityError(f"{html_pages} page(s) of HTML but no rows parsed")
    if not rows:
        return
    for col in REQUIRED:
        rate = sum(1 for r in rows if r.get(col) is None) / len(rows)
        if rate > MAX_NULL_RATE:
            raise QualityError(f"{col} is null in {rate:.0%} of {len(rows)} rows")
