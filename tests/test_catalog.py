from datetime import date

import pytest

from housing_watch.catalog import QueryRejected, describe, init_catalog, run_query
from housing_watch.store import write_details, write_runs, write_snapshot
from test_store import row

D1, D2, D3 = date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)


def snap(data, dt, *rows):
    write_snapshot(data, dt, "test-a", [dict(r, snapshot_date=dt) for r in rows])


def r(listing_id, room, total, **kw):
    return row(listing_id, room_key=room, total_monthly_yen=total, rent_yen=total - 5000, **kw)


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    # day 1: rooms A (two agents) and B
    snap(d, D1, r("a1", "A", 110000), r("a2", "A", 108000), r("b1", "B", 90000))
    # day 2: A gets cheaper, B is gone, C appears
    snap(d, D2, r("a1", "A", 105000), r("a2", "A", 108000), r("c1", "C", 70000))
    return d


def rows(db, sql):
    return run_query(db, sql)["rows"]


def test_init_catalog_creates_file(data):
    db = init_catalog(data)
    assert db == data / "catalog.duckdb" and db.exists()


def test_snapshots_view(data):
    db = init_catalog(data)
    assert rows(db, "select count(*) from snapshots") == [[6]]


def test_new_file_visible_without_reinit(data):
    db = init_catalog(data)
    snap(data, D3, r("c1", "C", 70000))
    assert rows(db, "select max(snapshot_date)::varchar from snapshots") == [["2026-12-16"]]


def test_latest_dedupes_room_to_cheapest(data):
    db = init_catalog(data)
    got = rows(db, "select room_key, listing_id, total_monthly_yen, listing_count from latest order by room_key")
    assert got == [["A", "a1", 105000, 2], ["C", "c1", 70000, 1]]


def test_room_history(data):
    db = init_catalog(data)
    got = rows(db, "select room_key, first_seen::varchar, last_seen::varchar, gone_date::varchar, days_listed "
                   "from room_history order by room_key")
    assert got == [
        ["A", "2026-12-14", "2026-12-15", None, 2],
        ["B", "2026-12-14", "2026-12-14", "2026-12-15", 1],
        ["C", "2026-12-15", "2026-12-15", None, 1],
    ]


def test_events(data):
    db = init_catalog(data)
    got = rows(db, "select event_date::varchar, event_type, room_key, old_total_monthly_yen, new_total_monthly_yen "
                   "from events order by event_type, room_key")
    assert got == [
        ["2026-12-15", "gone", "B", 90000, None],
        ["2026-12-15", "new", "C", None, 70000],
        ["2026-12-15", "price_down", "A", 108000, 105000],
    ]


def test_empty_data_dir_still_queryable(tmp_path):
    db = init_catalog(tmp_path / "empty")
    assert rows(db, "select count(*) from latest") == [[0]]
    assert rows(db, "select count(*) from runs") == [[0]]


def test_runs_view(data):
    write_runs(data, D1, [{"run_id": "x", "search_id": "test-a", "status": "ok", "pages_fetched": 1,
                           "rows_parsed": 3, "http_errors": 0}])
    db = init_catalog(data)
    assert rows(db, "select status from runs where run_id = 'x'") == [["ok"]]


def test_comments_present(data):
    db = init_catalog(data)
    text = describe(db)
    assert "latest" in text and "events" in text
    assert "成約とは限らない" in text
    assert "total_monthly_yen" in text


@pytest.mark.parametrize("sql", [
    "create table x (a int)",
    "insert into x values (1)",
    "copy (select 1) to 'x.csv'",
    "attach 'other.duckdb'",
    "select 1; drop view latest",
])
def test_query_rejects_writes(data, sql):
    db = init_catalog(data)
    with pytest.raises(QueryRejected):
        run_query(db, sql)


def test_query_cannot_read_outside_data(data, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    db = init_catalog(data)
    with pytest.raises(QueryRejected):
        run_query(db, f"select * from read_csv('{secret.as_posix()}')")


def test_query_truncates(data):
    db = init_catalog(data)
    out = run_query(db, "select * from range(1000)", max_rows=10)
    assert len(out["rows"]) == 10 and out["truncated"] is True
    assert out["columns"] == ["range"]


def test_init_catalog_creates_searches_dir(tmp_path):
    # The MCP pod mounts searches/ by subPath; if kubelet had to create it, it would be root-owned.
    init_catalog(tmp_path / "d")
    assert (tmp_path / "d" / "searches").is_dir()


def snap_as(data, dt, search_id, *rows):
    write_snapshot(data, dt, search_id, [dict(r, snapshot_date=dt, search_id=search_id) for r in rows])


def test_events_are_judged_per_search(tmp_path):
    d = tmp_path / "data"
    # day 1: only search a runs
    snap_as(d, D1, "a", r("a1", "A", 100000))
    # day 2: search b is added; search a fails (writes nothing)
    snap_as(d, D2, "b", r("b1", "B", 90000))
    # day 3: both run; a still has A, b still has B
    snap_as(d, D3, "a", r("a1", "A", 100000))
    snap_as(d, D3, "b", r("b1", "B", 90000))
    db = init_catalog(d)
    # B is not "new": day 2 is the first day search b ran at all.
    # A is not "gone" on day 2: search a did not run that day.
    assert rows(db, "select event_type, room_key from events") == []
    assert rows(db, "select room_key, gone_date from room_history order by room_key") == [["A", None], ["B", None]]


def test_disabled_search_does_not_produce_gone(tmp_path):
    d = tmp_path / "data"
    snap_as(d, D1, "a", r("a1", "A", 100000))
    snap_as(d, D1, "b", r("b1", "B", 90000))
    snap_as(d, D2, "b", r("b1", "B", 90000))  # a was disabled
    db = init_catalog(d)
    assert rows(db, "select event_type from events where room_key = 'A'") == []


def detail(listing_id, effective, **kw):
    return {"fetched_date": D2, "fetched_at": None, "listing_id": listing_id, "structure": "鉄筋コン",
            "gas": "都市ガス", "built_ym": date(2019, 4, 1), "cost_complete": True,
            "effective_monthly_yen": effective, "effective_monthly_with_brokerage_yen": effective + 5000, **kw}


def test_latest_carries_details_and_the_cheapest_agent(data):
    # a1 is the cheaper listing per month, but a2's agent asks less up front.
    write_details(data, D2, "run-1", [detail("a1", 130000), detail("a2", 120000, structure="鉄骨")])
    db = init_catalog(data)
    got = rows(db, "select room_key, listing_id, structure, gas, built_ym::varchar, effective_monthly_yen, "
                   "best_effective_monthly_yen, best_effective_listing_id from latest order by room_key")
    assert got[0] == ["A", "a1", "鉄筋コン", "都市ガス", "2019-04-01", 130000, 120000, "a2"]
    assert got[1][2:] == [None, None, None, None, None, None]


def test_details_view_keeps_the_latest_fetch(data):
    write_details(data, D1, "run-1", [detail("a1", 130000, fetched_date=D1)])
    write_details(data, D2, "run-1", [detail("a1", 125000, fetched_date=D2)])
    db = init_catalog(data)
    assert rows(db, "select listing_id, effective_monthly_yen from details") == [["a1", 125000]]


def test_catalog_binds_before_any_details(tmp_path):
    db = init_catalog(tmp_path / "empty")
    assert rows(db, "select count(*) from details") == [[0]]
    assert rows(db, "select count(*) from latest") == [[0]]


def test_new_columns_bind_before_any_file_has_them(tmp_path):
    # An upgrade adds a column; the empty file from the old version and the
    # data from before the upgrade both lack it. The views must still bind.
    from housing_watch.store import DETAIL_COLUMNS, _write_parquet
    data = tmp_path / "data"
    old = [c for c in DETAIL_COLUMNS if c[0] != "other_one_time_yen"]
    _write_parquet(data / "details" / "dt=1970-01-01" / "_empty.parquet", old, [])
    _write_parquet(data / "details" / f"dt={D1}" / "run-1.parquet", old, [{"listing_id": "a1", "fetched_date": D1}])
    db = init_catalog(data)
    assert rows(db, "select listing_id, other_one_time_yen from details") == [["a1", None]]


def test_latest_lists_every_search_a_room_is_on(data):
    # Room A also comes up in a second search, under the same listing and another one.
    write_snapshot(data, D2, "test-b", [dict(r("a1", "A", 105000), snapshot_date=D2, search_id="test-b"),
                                        dict(r("a3", "A", 109000), snapshot_date=D2, search_id="test-b")])
    db = init_catalog(data)
    got = rows(db, "select room_key, search_ids, listing_count from latest order by room_key")
    assert got == [["A", ["test-a", "test-b"], 3], ["C", ["test-a"], 1]]


def _place(listing_id, room, total, district, stations, **kw):
    return r(listing_id, room, total, address=f"架空県架空市北区{district}", prefecture="架空県", city="架空市北区",
             stations=[{"line": "架空線", "station": s, "walk_min": w} for s, w in stations], **kw)


def _trade(kind, district, plan, area, price, year=2026, quarter=1, type_="中古マンション等"):
    return {"period_year": year, "period_quarter": quarter, "price_kind": kind, "type": type_,
            "municipality": "架空市北区", "district_name": district, "floor_plan": plan,
            "area_sqm": area, "trade_price_yen": price, "price_per_sqm_yen": round(price / area)}


@pytest.fixture
def market(tmp_path):
    from housing_watch.store import write_trades
    d = tmp_path / "data"
    write_snapshot(d, D1, "test-a", [dict(x, snapshot_date=D1) for x in [
        _place("m1", "M1", 150000, "みどり町3", [("北駅", 5), ("南駅", 14)]),
        _place("m2", "M2", 160000, "みどり町1", [("北駅", 8)]),
        _place("a1", "A1", 140000, "あおば台2丁目", [("南駅", 9)]),
        _place("x1", "X1", 130000, "とおい町4", [("北駅", 25)]),
    ]])
    write_trades(d, "99101", 2026, 1, [
        _trade("trade", "みどり町", "2LDK", 60, 40000000),
        _trade("trade", "みどり町", "3LDK", 70, 50000000),
        _trade("trade", "みどり町", "1K", 25, 20000000),
        _trade("contract", "みどり町", "2LDK", 55, 42000000),
        _trade("trade", "あおば台", "2LDK", 50, 30000000),
        _trade("trade", "あおば台", None, 120, 60000000, type_="宅地(土地と建物)"),
    ])
    write_trades(d, "99101", 2024, 1, [_trade("trade", "あおば台", "2LDK", 50, 28000000, year=2024)])
    return d


def test_district_stations_from_listing_addresses(market):
    db = init_catalog(market)
    got = rows(db, "select district_name, station, rooms_seen from district_stations order by 1, 2")
    # chome numbers and 丁目 are cut off; walks over 15 minutes are not a station of that district
    assert got == [["あおば台", "南駅", 1], ["みどり町", "北駅", 2], ["みどり町", "南駅", 1]]


def test_trade_districts_counts_family_condos(market):
    db = init_catalog(market)
    got = rows(db, """select district_name, condo_trades, family_trades, family_contracts, family_median_price_yen, stations
                      from trade_districts order by 1""")
    assert got == [
        ["あおば台", 2, 2, 0, 29000000.0, ["南駅"]],
        ["みどり町", 3, 2, 1, 42000000.0, ["北駅", "南駅"]],
    ]


def test_station_supply_joins_trades_and_listings(market):
    db = init_catalog(market)
    got = rows(db, """select station, family_trades, family_trades_last_4q, rooms_listed_now, rooms_seen
                      from station_supply order by station""")
    # 南駅 covers both districts; the 2024 sale is outside the last four quarters
    assert got == [["北駅", 2, 2, 2, 2], ["南駅", 4, 3, 1, 1]]


def test_trade_views_bind_with_no_trades(data):
    db = init_catalog(data)
    assert rows(db, "select count(*) from trades") == [[0]]
    assert rows(db, "select count(*) from trade_districts") == [[0]]


def test_small_ke_in_listing_addresses_matches_trades(tmp_path):
    from housing_watch.store import write_trades
    d = tmp_path / "data"
    write_snapshot(d, D1, "test-a", [dict(
        r("h1", "H1", 150000, address="架空県架空市保土ヶ谷区月ヶ丘2", prefecture="架空県", city="架空市保土ヶ谷区",
          stations=[{"line": "架空線", "station": "北駅", "walk_min": 5}]), snapshot_date=D1)])
    write_trades(d, "99106", 2026, 1, [dict(_trade("trade", "月ケ丘", "2LDK", 60, 40000000), municipality="架空市保土ケ谷区")])
    db = init_catalog(d)
    assert rows(db, "select station, family_trades from station_supply") == [["北駅", 1]]
