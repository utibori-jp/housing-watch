import gzip
from datetime import date, datetime

import duckdb
import pytest

from housing_watch import store
from housing_watch.store import dedupe_listings, prune_raw, write_raw, write_runs, write_snapshot

DT = date(2026, 12, 14)


def row(listing_id="jnc_1", **kw):
    r = {
        "snapshot_date": DT,
        "scraped_at": datetime(2026, 12, 14, 6, 0, 5),
        "source": "suumo",
        "search_id": "test-a",
        "listing_id": listing_id,
        "room_key": "r1",
        "building_key": "b1",
        "building_name": "X",
        "address": "Y",
        "prefecture": "東京都",
        "city": "架空区",
        "building_type": "賃貸マンション",
        "rent_yen": 100000,
        "rent_raw": "10万円",
        "admin_fee_yen": 5000,
        "admin_fee_raw": "5000円",
        "total_monthly_yen": 105000,
        "deposit_months": 1.0,
        "deposit_raw": "10万円",
        "key_money_months": 0.0,
        "key_money_raw": "-",
        "layout": "1LDK",
        "area_sqm": 40.1,
        "area_raw": "40.1m2",
        "floor": 3,
        "floor_raw": "3階",
        "floors_total": 5,
        "built_ym": None,
        "building_age_years": 12,
        "stations": [{"line": "L", "station": "S", "walk_min": 5}, {"line": "L2", "station": "T", "walk_min": None}],
        "nearest_walk_min": 5,
        "url": "https://suumo.jp/chintai/jnc_1/",
        "page_no": 1,
        "rank_in_page": 1,
    }
    r.update(kw)
    return r


def read(path):
    return duckdb.sql(f"select * from read_parquet('{path.as_posix()}') order by rank_in_page").fetchall()


def test_snapshot_path(tmp_path):
    p = write_snapshot(tmp_path, DT, "test-a", [row()])
    assert p == tmp_path / "snapshots" / "dt=2026-12-14" / "test-a.parquet"


def test_snapshot_roundtrip(tmp_path):
    p = write_snapshot(tmp_path, DT, "test-a", [row(), row("jnc_2", rank_in_page=2)])
    rel = duckdb.sql(f"select count(*), any_value(stations[2].station), any_value(stations[2].walk_min) "
                     f"from read_parquet('{p.as_posix()}')").fetchall()[0]
    assert rel == (2, "T", None)


def test_snapshot_types(tmp_path):
    p = write_snapshot(tmp_path, DT, "test-a", [row()])
    types = {c: t for c, t, *_ in duckdb.sql(f"describe select * from read_parquet('{p.as_posix()}')").fetchall()}
    assert types["snapshot_date"] == "DATE"
    assert types["rent_yen"] == "INTEGER"
    assert types["deposit_months"] == "DOUBLE"
    assert types["built_ym"] == "DATE"
    assert types["stations"].startswith("STRUCT(line VARCHAR, station VARCHAR, walk_min INTEGER)[]")


def test_snapshot_rewrite_same_day(tmp_path):
    write_snapshot(tmp_path, DT, "test-a", [row(), row("jnc_2", rank_in_page=2)])
    p = write_snapshot(tmp_path, DT, "test-a", [row()])
    assert len(read(p)) == 1


def test_snapshot_atomic(tmp_path, monkeypatch):
    p = write_snapshot(tmp_path, DT, "test-a", [row()])

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(store.os, "replace", boom)
    with pytest.raises(RuntimeError):
        write_snapshot(tmp_path, DT, "test-a", [row(), row("jnc_2", rank_in_page=2)])
    assert len(read(p)) == 1
    assert [x.name for x in p.parent.iterdir()] == ["test-a.parquet"]


def test_snapshot_compression(tmp_path):
    p = write_snapshot(tmp_path, DT, "test-a", [row()])
    codecs = {c for (c,) in duckdb.sql(f"select compression from parquet_metadata('{p.as_posix()}')").fetchall()}
    assert codecs == {"ZSTD"}


def test_dedupe_keeps_first():
    rows = [row("a", rank_in_page=1), row("b", rank_in_page=2), row("a", page_no=2, rank_in_page=1)]
    out = dedupe_listings(rows)
    assert [(r["listing_id"], r["page_no"]) for r in out] == [("a", 1), ("b", 1)]


def test_dedupe_keeps_rows_without_id():
    assert len(dedupe_listings([row(None), row(None)])) == 2


def test_write_raw(tmp_path):
    p = write_raw(tmp_path, DT, "test-a", 3, "<html>あ</html>")
    assert p == tmp_path / "raw" / "dt=2026-12-14" / "test-a" / "page-003.html.gz"
    assert gzip.decompress(p.read_bytes()).decode("utf-8") == "<html>あ</html>"


def test_write_runs(tmp_path):
    p = write_runs(tmp_path, DT, [{
        "run_id": "r", "started_at": datetime(2026, 12, 14, 6), "finished_at": datetime(2026, 12, 14, 6, 5),
        "search_id": "test-a", "pages_fetched": 2, "rows_parsed": 40, "http_errors": 0,
        "status": "ok", "message": None,
    }])
    assert p == tmp_path / "runs" / "dt=2026-12-14" / "run.parquet"
    assert duckdb.sql(f"select status, rows_parsed from read_parquet('{p.as_posix()}')").fetchall() == [("ok", 40)]


def test_prune_raw(tmp_path):
    old = write_raw(tmp_path, date(2026, 9, 14), "a", 1, "x")    # 91 days before DT
    keep = write_raw(tmp_path, date(2026, 9, 15), "a", 1, "x")   # 90 days before DT
    removed = prune_raw(tmp_path, DT)
    assert removed == [old.parent.parent]
    assert not old.exists() and keep.exists()
