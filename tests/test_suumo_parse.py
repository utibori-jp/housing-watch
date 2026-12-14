from pathlib import Path

import pytest

from housing_watch.keys import room_key
from housing_watch.quality import REQUIRED
from housing_watch.sources.suumo import UnexpectedPage, parse_page

FIX = Path(__file__).parent / "fixtures"
BASE = "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030&bs=040"


def read(name):
    return (FIX / name).read_text(encoding="utf-8")


@pytest.fixture
def rows():
    return parse_page(read("suumo_list.html"), BASE).rows


def test_flattens_rooms(rows):
    assert len(rows) == 3
    assert [r["rank_in_page"] for r in rows] == [1, 2, 3]
    assert rows[0]["building_name"] == rows[1]["building_name"] == "テストハイツ A棟"


def test_listing_id_and_absolute_url(rows):
    assert rows[0]["listing_id"] == "jnc_000000000001"
    assert rows[0]["url"] == "https://suumo.jp/chintai/jnc_000000000001/"


def test_listing_id_from_bc_path(rows):
    assert rows[2]["listing_id"] == "bc_100000000003"


def test_money_fields(rows):
    r = rows[0]
    assert r["rent_yen"] == 102000
    assert r["admin_fee_yen"] == 8000
    assert r["total_monthly_yen"] == 110000
    assert r["deposit_months"] == 1.0
    assert r["key_money_months"] == 2.0
    assert r["deposit_raw"] == "10.2万円"


def test_decimal_rent(rows):
    assert rows[2]["rent_yen"] == 122500


def test_dash_means_zero(rows):
    r = rows[1]
    assert r["admin_fee_yen"] == 0
    assert r["deposit_months"] == 0.0
    assert r["deposit_raw"] == "-"
    assert r["total_monthly_yen"] == 85000


def test_building_fields(rows):
    r = rows[0]
    assert r["building_type"] == "賃貸マンション"
    assert r["address"] == "架空県みどり市ひかり区さくら町1"
    assert r["prefecture"] == "架空県"
    assert r["city"] == "みどり市ひかり区"
    assert r["floors_total"] == 5
    assert r["building_age_years"] == 12
    assert r["built_ym"] is None
    assert rows[2]["prefecture"] == "東京都" and rows[2]["city"] == "架空区"
    assert rows[2]["building_age_years"] == 0


def test_room_fields(rows):
    assert (rows[0]["floor"], rows[0]["layout"], rows[0]["area_sqm"]) == (3, "1LDK", 40.1)
    assert rows[1]["floor"] == -1
    assert rows[2]["floor"] == 1
    assert rows[0]["room_key"] == room_key("架空県みどり市ひかり区さくら町1", 3, "1LDK", 40.1)


def test_stations(rows):
    st = rows[0]["stations"]
    assert [s["station"] for s in st] == ["さくら", "もみじ", "かえで"]
    assert st[2]["walk_min"] is None
    assert rows[0]["nearest_walk_min"] == 5


def test_next_url():
    nxt = parse_page(read("suumo_list.html"), BASE).next_url
    assert nxt == "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030&bs=040&page=2"


def test_last_page_has_no_next():
    p = parse_page(read("suumo_list_last.html"), BASE)
    assert p.next_url is None
    assert len(p.rows) == 1 and p.rows[0]["rent_yen"] == 70000


REAL = sorted(p for p in (FIX / "real").glob("*.html") if not p.name.startswith("athome-")) if (FIX / "real").exists() else []


@pytest.mark.skipif(not REAL, reason="no real pages in tests/fixtures/real (not committed)")
@pytest.mark.parametrize("path", REAL, ids=lambda p: p.name)
def test_real_fixture_smoke(path):
    rows = parse_page(path.read_text(encoding="utf-8"), BASE).rows
    assert rows
    for col in REQUIRED:
        assert all(r[col] is not None for r in rows), col


def test_zero_result_page_is_empty_not_an_error():
    html = '<html><body><div id="js-bukkenList"></div><p>条件にあう物件がありません。</p></body></html>'
    parsed = parse_page(html, BASE)
    assert parsed.rows == [] and parsed.next_url is None


def test_page_without_result_list_raises():
    with pytest.raises(UnexpectedPage, match="認証中"):
        parse_page("<html><head><title>認証中</title></head><body></body></html>", BASE)
