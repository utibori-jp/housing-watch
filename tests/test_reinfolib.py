import gzip
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from housing_watch.sources import reinfolib
from housing_watch.sources.reinfolib import ApiError, fetch_quarter, parse_trades, quarters_to_fetch

FIX = Path(__file__).parent / "fixtures"


def payload():
    return json.loads((FIX / "reinfolib_xit001.json").read_text(encoding="utf-8"))


def test_parse_condo_row():
    rows = parse_trades(payload(), 2025, 2)
    r = rows[0]
    assert r["period_year"] == 2025 and r["period_quarter"] == 2
    assert r["price_kind"] == "trade"
    assert r["type"] == "中古マンション等"
    assert r["municipality_code"] == "99101" and r["municipality"] == "架空市北区"
    assert r["district_name"] == "みどり町"
    assert r["trade_price_yen"] == 38000000
    assert r["floor_plan"] == "2LDK"
    assert r["area_sqm"] == 60.0
    assert r["price_per_sqm_yen"] == 633333
    assert r["building_year"] == 2008
    assert r["structure"] == "RC"


def test_parse_contract_price_and_unknown_year():
    r = parse_trades(payload(), 2025, 2)[1]
    assert r["price_kind"] == "contract"
    assert r["building_year"] is None and r["building_year_raw"] == "戦前"


def test_parse_area_with_suffix_keeps_raw():
    r = parse_trades(payload(), 2025, 2)[2]
    assert r["area_sqm"] == 2000.0 and r["area_raw"] == "2000㎡以上"
    assert r["floor_plan"] is None


def test_parse_accepts_a_bare_list():
    assert len(parse_trades(payload()["data"], 2025, 2)) == 3


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_sends_key_and_params():
    seen = {}

    def handler(req):
        seen["key"] = req.headers.get("Ocp-Apim-Subscription-Key")
        seen["params"] = dict(req.url.params)
        return httpx.Response(200, json=payload())

    rows = fetch_quarter(client(handler), "k", "99101", 2025, 2)
    assert seen["key"] == "k"
    assert seen["params"] == {"year": "2025", "quarter": "2", "city": "99101"}
    assert len(rows) == 3


def test_fetch_reads_a_gzip_body_without_content_encoding():
    body = gzip.compress(json.dumps(payload()).encode())
    rows = fetch_quarter(client(lambda r: httpx.Response(200, content=body)), "k", "99101", 2025, 2)
    assert len(rows) == 3


def test_fetch_404_means_no_data():
    assert fetch_quarter(client(lambda r: httpx.Response(404)), "k", "99101", 2025, 2) is None


@pytest.mark.parametrize("status", [401, 429, 500])
def test_fetch_other_errors_raise(status):
    with pytest.raises(ApiError):
        fetch_quarter(client(lambda r: httpx.Response(status)), "k", "99101", 2025, 2)


def test_quarters_to_fetch_stops_at_the_last_finished_quarter():
    qs = quarters_to_fetch(date(2026, 12, 15), years=2)
    assert qs[0] == (2024, 1)
    assert qs[-1] == (2026, 3)
    assert len(qs) == 11


def test_quarters_in_january_end_with_the_previous_year():
    assert quarters_to_fetch(date(2027, 1, 10), years=1)[-1] == (2026, 4)


def test_user_agent_is_set():
    assert "housing-watch" in reinfolib.HEADERS["User-Agent"]
