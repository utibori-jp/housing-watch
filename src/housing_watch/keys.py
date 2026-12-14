"""Keys for telling that two listings are the same room or the same building.

The same room is often listed by several agents, each with its own listing id,
and on more than one site. The room key ignores the agent and the building
name, which sites and agents write differently or hide, and hashes the
address down to the chome, the floor, the layout and the area. List pages on
both sites stop at the chome, so that is as close as the address gets.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

_SPACE = re.compile(r"\s+")
_SEP = "\x1f"
_PREF = re.compile(r"^(東京都|北海道|(?:京都|大阪)府|.{2,3}県)")
_KANJI_CHOME = re.compile(r"([一二三四五六七八九十]+)丁目")
_UPTO_NUMBER = re.compile(r"^(\D*?\d+)")
_KANJI_DIGITS = {c: i for i, c in enumerate("〇一二三四五六七八九")}


def _norm(value: object) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    return _SPACE.sub("", text).lower()


def _hash(parts: list[str]) -> str:
    return hashlib.sha1(_SEP.join(parts).encode("utf-8")).hexdigest()[:16]


def _kanji_number(text: str) -> int:
    """一 .. 九十九. 十二 is 12, 二十 is 20."""
    if "十" not in text:
        return _KANJI_DIGITS[text]
    tens, _, ones = text.partition("十")
    return (_KANJI_DIGITS[tens] if tens else 1) * 10 + (_KANJI_DIGITS[ones] if ones else 0)


def chome_address(address: str | None) -> str:
    """"神奈川県横浜市神奈川区羽沢南２" and "横浜市神奈川区羽沢南２丁目" -> "横浜市神奈川区羽沢南2".

    Drops the prefecture (at home leaves it out) and anything after the chome.
    """
    if not address:
        return ""
    text = _SPACE.sub("", unicodedata.normalize("NFKC", address))
    text = _PREF.sub("", text)
    text = _KANJI_CHOME.sub(lambda m: f"{_kanji_number(m.group(1))}丁目", text)
    m = _UPTO_NUMBER.match(text)
    return m.group(1) if m else text


def building_key(name: str | None, address: str | None) -> str:
    return _hash([_norm(name), _norm(address)])


def room_key(
    address: str | None,
    floor: int | None,
    layout: str | None,
    area_sqm: float | None,
) -> str:
    area = "" if area_sqm is None else f"{area_sqm:.2f}"
    return _hash([chome_address(address), _norm(floor), _norm(layout), area])
