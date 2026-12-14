"""Reading the money in a detail page's free-text fields.

These fields are written by hand by each agent. A number is only taken when
it is plain what it is and how often it is paid; anything else returns None,
so the caller can mark the room's cost as incomplete instead of guessing.
"""

from __future__ import annotations

import re
import unicodedata

# An amount in yen. It must not be glued to letters or digits on its left:
# "SUPPORT241320円" is a product name and 1,320 yen, not 241,320 yen.
_YEN = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)(万)?円")
_PCT = re.compile(r"(\d+(?:\.\d+)?)%")
_MONTHS = re.compile(r"(\d+(?:\.\d+)?)\s*[ヶヵか箇カケ]月")
_YEARS_AFTER = re.compile(r"^\s*/?\s*(\d+)\s*年")
_PER_MONTH_AFTER = re.compile(r"^\s*/\s*月")
_PER_YEAR_AFTER = re.compile(r"^\s*/\s*年")
_EMPTY = {"", "-", "－", "なし", "無"}


def _norm(text: str | None) -> str:
    t = unicodedata.normalize("NFKC", text or "").strip()
    return re.sub(r"(?<=\d),(?=\d)", "", t)


def _yen(m: re.Match) -> float:
    v = float(m.group(1))
    return v * 10000 if m.group(2) else v


def _empty(t: str) -> bool:
    return t in _EMPTY


def initial_total_yen(text: str | None, rent_yen: int | None) -> int | None:
    """"ほか初期費用": the 合計 when given, else the sum of the amounts.

    An amount written in months of rent is not converted: None.
    """
    t = _norm(text)
    if _empty(t):
        return 0
    m = re.search(r"合計\s*" + _YEN.pattern, t)
    if m:
        return round(float(m.group(1)) * (10000 if m.group(2) else 1))
    if _MONTHS.search(t):
        return None
    amounts = [_yen(m) for m in _YEN.finditer(t)]
    return round(sum(amounts)) if amounts else None


def other_monthly_yen(text: str | None) -> tuple[int | None, bool]:
    """"ほか諸費用" per month, and whether every amount in it was understood.

    An amount counts only with its period: 月額 / 年額 before it, or /月, /年,
    /2年 after it. One amount without a period makes the whole field unknown.
    """
    t = _norm(text)
    if _empty(t):
        return 0, True
    total = 0.0
    found = False
    for m in _YEN.finditer(t):
        found = True
        before, after = t[max(0, m.start() - 4):m.start()], t[m.end():]
        if "月額" in before or _PER_MONTH_AFTER.match(after):
            total += _yen(m)
        elif "年額" in before or _PER_YEAR_AFTER.match(after):
            total += _yen(m) / 12
        elif y := _YEARS_AFTER.match(after):
            total += _yen(m) / (int(y.group(1)) * 12)
        else:
            return None, False
    if not found:
        return None, False
    return round(total), True


def _segment(t: str, start_words: tuple[str, ...], stop_words: tuple[str, ...]) -> str | None:
    starts = [t.find(w) for w in start_words if w in t]
    if not starts:
        return None
    s = min(starts)
    rest = t[s + 1:]
    ends = [rest.find(w) for w in stop_words if w in rest]
    return t[s:s + 1 + min(ends)] if ends else t[s:]


def _amount_or_pct(seg: str, base: int) -> float | None:
    if m := _YEN.search(seg):
        return _yen(m)
    if m := _PCT.search(seg):
        return base * float(m.group(1)) / 100
    return None


def guarantor_fees(text: str | None, monthly_total_yen: int) -> tuple[int | None, int | None, bool]:
    """"保証会社": (first payment, monthly payment, understood).

    Percentages are of rent plus admin fee, which is what 総賃料 / 賃料等 mean.
    A yearly fee is spread over twelve months.
    """
    t = _norm(text)
    if _empty(t):
        return 0, 0, True
    stops = ("毎月", "月額", "月々", "年間", "年額", "更新", "初回")
    first = _segment(t, ("初回",), stops)
    monthly_seg = _segment(t, ("毎月", "月額", "月々"), stops)
    yearly_seg = _segment(t, ("年間", "年額"), stops)

    initial = _amount_or_pct(first, monthly_total_yen) if first else None
    monthly = 0.0
    understood = initial is not None
    if monthly_seg:
        v = _amount_or_pct(monthly_seg, monthly_total_yen)
        if v is None:
            understood = False
        else:
            monthly += v
    if yearly_seg:
        m = _YEN.search(yearly_seg)
        if m:
            monthly += _yen(m) / 12
        else:
            understood = False
    return (
        None if initial is None else round(initial),
        round(monthly) if understood or monthly else None,
        understood,
    )


def insurance_yen(text: str | None) -> int | None:
    """"損保" as the cost of two years: "3.08万円2年" -> 30800, "1.5万円1年" -> 30000."""
    t = _norm(text)
    if _empty(t):
        return 0
    m = _YEN.search(t)
    if not m:
        return None
    y = _YEARS_AFTER.match(t[m.end():])
    years = int(y.group(1)) if y else 2
    return round(_yen(m) * 2 / years)


def renewal_months(text: str | None) -> float | None:
    """Renewal fee in months of rent, when the text says so."""
    t = _norm(text)
    m = re.search(r"更新料[^0-9。※]{0,12}?" + _MONTHS.pattern, t)
    return float(m.group(1)) if m else None
