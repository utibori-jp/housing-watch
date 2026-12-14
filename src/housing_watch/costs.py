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
# "2.2万" without 円 is still yen.
_YEN = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)(?:(万)円?|円)")
_GLUED = re.compile(r"[A-Za-zァ-ヶー]\d+円")
_PCT = re.compile(r"(\d+(?:\.\d+)?)(?:%|パーセント)")
_MONTHS = re.compile(r"(\d+(?:\.\d+)?)\s*[ヶヵか箇カケ]月")
_YEARS_AFTER = re.compile(r"^\s*/?\s*(\d+)\s*年")
_PER_MONTH_AFTER = re.compile(r"^\s*/\s*月")
_PER_YEAR_AFTER = re.compile(r"^\s*/\s*年")
# 月額 in front of what the percentage is taken of is the base, not a period:
# "初回保証料 月額賃料等の100%" is paid once.
_BASE_WORDS = re.compile(r"(?<=請求)月額|(?:月額|月次)(?=(?:総?賃料|総支払|総額|家賃|お支払|請求額|費用|の))")
_EMPTY = {"", "-", "－", "なし", "無"}
# Fire insurance said to be required, with no amount. A typical two-year policy.
ASSUMED_INSURANCE_YEN = 20000


def _norm(text: str | None) -> str:
    t = unicodedata.normalize("NFKC", text or "").strip()
    # "33,000" and "10 000" are one number; "サポート24 1980円" is not.
    t = re.sub(r"(?<=\d)[, ](?=\d{3}(?!\d))", "", t)
    return t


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
        return round(_yen(m))
    if _MONTHS.search(t):
        return None
    amounts = [_yen(m) for m in _YEN.finditer(t)]
    return round(sum(amounts)) if amounts else None


def other_costs_yen(text: str | None) -> tuple[int | None, int | None, bool]:
    """"ほか諸費用": (per month, paid once, understood).

    An amount with a period (月額 / 毎月 / 年額 before it, /月, /年, /2年 after
    it) is spread per month. One without is paid once, at move-in or move-out.
    A renewal fee in months is left to renewal_months. Digits glued to a
    product name make the field unreadable.
    """
    t = _norm(text)
    if _empty(t):
        return 0, 0, True
    monthly = once = 0.0
    found = False
    for m in _YEN.finditer(t):
        found = True
        before, after = t[max(0, m.start() - 6):m.start()], t[m.end():]
        if "月額" in before or "毎月" in before or _PER_MONTH_AFTER.match(after):
            monthly += _yen(m)
        elif "年額" in before or _PER_YEAR_AFTER.match(after):
            monthly += _yen(m) / 12
        elif y := _YEARS_AFTER.match(after):
            monthly += _yen(m) / (int(y.group(1)) * 12)
        elif _GLUED.match(t[m.start() - 1:m.end()] if m.start() else ""):
            # "サポート241320円" with no period: a name ending in digits, or not. Unreadable.
            return None, None, False
        else:
            once += _yen(m)
    if not found:
        return (0, 0, True) if "更新料" in t else (None, None, False)
    return round(monthly), round(once), True


_INITIAL_WORDS = ("初回", "新規契約時", "契約時", "初期")
_MONTHLY_WORDS = ("毎月", "月額", "月々", "月次")
_YEARLY_WORDS = ("年間", "年額", "2年目以降", "継続", "更新保証料", "更新/年", "更新")


def _segment(t: str, starts: tuple[str, ...], stops: tuple[str, ...]) -> str | None:
    found = [(t.find(w), w) for w in starts if w in t]
    if not found:
        return None
    s, w = min(found)
    rest = t[s + len(w):]
    ends = [rest.find(x) for x in stops if x in rest]
    return t[s:s + len(w) + min(ends)] if ends else t[s:]


def _amount(seg: str, base: int) -> float | None:
    """A percentage or months of rent + admin, else yen. Checked in that order
    because a floor ("最低保証料2万円") often follows the real figure."""
    if m := _PCT.search(seg):
        return base * float(m.group(1)) / 100
    if m := _MONTHS.search(seg):
        return base * float(m.group(1))
    if m := _YEN.search(seg):
        return _yen(m)
    return None


def guarantor_fees(text: str | None, monthly_total_yen: int) -> tuple[int | None, int | None, bool]:
    """"保証会社": (first payment, monthly payment, understood).

    Percentages and months are of rent plus admin fee, which is what 総賃料 /
    賃料等 mean. A yearly fee is spread over twelve months. Without a word for
    the first payment, a figure at the start is taken as it.
    """
    t = _norm(text)
    if _empty(t):
        return 0, 0, True
    t = _BASE_WORDS.sub("", t)
    other = _MONTHLY_WORDS + _YEARLY_WORDS
    first = _segment(t, _INITIAL_WORDS, other)
    initial = _amount(first, monthly_total_yen) if first else None
    if initial is None:
        # "賃料等の50%(初回保証料)": the figure comes before the words, or there are no words.
        cut = [t.find(w) for w in other + _INITIAL_WORDS if w in t]
        initial = _amount(t[:min(cut)] if cut else t, monthly_total_yen)
    monthly_seg = _segment(t, _MONTHLY_WORDS, _INITIAL_WORDS + _YEARLY_WORDS)
    yearly_seg = _segment(t, _YEARLY_WORDS, _INITIAL_WORDS + _MONTHLY_WORDS)

    understood = initial is not None
    monthly = 0.0
    if monthly_seg:
        v = _amount(monthly_seg, monthly_total_yen)
        if v is None:
            understood = False
        else:
            monthly += v
    if yearly_seg and not re.search(r"更新料?(?:無|なし)", yearly_seg):
        if m := _YEN.search(yearly_seg):
            monthly += _yen(m) / 12
    return (
        None if initial is None else round(initial),
        round(monthly) if understood else None,
        understood,
    )


def insurance_yen(text: str | None) -> int | None:
    """"損保" as the cost of two years: "3.08万円2年" -> 30800, "1.5万円1年" -> 30000."""
    t = _norm(text)
    if _empty(t):
        return 0
    m = _YEN.search(t)
    if not m:
        return ASSUMED_INSURANCE_YEN if t.startswith("要") else None
    y = _YEARS_AFTER.match(t[m.end():])
    years = int(y.group(1)) if y else 2
    return round(_yen(m) * 2 / years)


def renewal_months(text: str | None) -> float | None:
    """Renewal fee in months of rent, when the text says so."""
    t = _norm(text)
    m = re.search(r"更新料[^0-9。※]{0,12}?" + _MONTHS.pattern, t)
    return float(m.group(1)) if m else None
