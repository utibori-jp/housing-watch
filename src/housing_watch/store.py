"""Files on the data volume: raw HTML, daily snapshots and run logs.

Every write goes to a temporary name first and is renamed into place, so a
reader (the MCP server) never sees half a file, and a rerun of the same day
replaces that day's files instead of adding to them.
"""

from __future__ import annotations

import gzip
import os
import shutil
from datetime import date, timedelta
from pathlib import Path

import duckdb

SNAPSHOT_COLUMNS: list[tuple[str, str]] = [
    ("snapshot_date", "DATE"),
    ("scraped_at", "TIMESTAMP"),
    ("source", "VARCHAR"),
    ("search_id", "VARCHAR"),
    ("listing_id", "VARCHAR"),
    ("room_key", "VARCHAR"),
    ("building_key", "VARCHAR"),
    ("building_name", "VARCHAR"),
    ("address", "VARCHAR"),
    ("prefecture", "VARCHAR"),
    ("city", "VARCHAR"),
    ("building_type", "VARCHAR"),
    ("rent_yen", "INTEGER"),
    ("rent_raw", "VARCHAR"),
    ("admin_fee_yen", "INTEGER"),
    ("admin_fee_raw", "VARCHAR"),
    ("total_monthly_yen", "INTEGER"),
    ("deposit_months", "DOUBLE"),
    ("deposit_raw", "VARCHAR"),
    ("key_money_months", "DOUBLE"),
    ("key_money_raw", "VARCHAR"),
    ("layout", "VARCHAR"),
    ("area_sqm", "DOUBLE"),
    ("area_raw", "VARCHAR"),
    ("floor", "INTEGER"),
    ("floor_raw", "VARCHAR"),
    ("floors_total", "INTEGER"),
    ("built_ym", "DATE"),
    ("building_age_years", "INTEGER"),
    ("stations", "STRUCT(line VARCHAR, station VARCHAR, walk_min INTEGER)[]"),
    ("nearest_walk_min", "INTEGER"),
    ("url", "VARCHAR"),
    ("page_no", "INTEGER"),
    ("rank_in_page", "INTEGER"),
]

RUN_COLUMNS: list[tuple[str, str]] = [
    ("run_id", "VARCHAR"),
    ("started_at", "TIMESTAMP"),
    ("finished_at", "TIMESTAMP"),
    ("search_id", "VARCHAR"),
    ("pages_fetched", "INTEGER"),
    ("rows_parsed", "INTEGER"),
    ("http_errors", "INTEGER"),
    ("status", "VARCHAR"),
    ("message", "VARCHAR"),
]


# One row per sale from 不動産情報ライブラリ. Files are trades/<city>/<year>q<q>.parquet,
# replaced whole when the quarter is fetched again.
TRADE_COLUMNS: list[tuple[str, str]] = [
    ("fetched_at", "TIMESTAMP"),
    ("period_year", "INTEGER"),
    ("period_quarter", "INTEGER"),
    ("price_category", "VARCHAR"),
    ("price_kind", "VARCHAR"),
    ("type", "VARCHAR"),
    ("municipality_code", "VARCHAR"),
    ("prefecture", "VARCHAR"),
    ("municipality", "VARCHAR"),
    ("district_name", "VARCHAR"),
    ("district_code", "VARCHAR"),
    ("trade_price_yen", "BIGINT"),
    ("floor_plan", "VARCHAR"),
    ("area_sqm", "DOUBLE"),
    ("area_raw", "VARCHAR"),
    ("price_per_sqm_yen", "INTEGER"),
    ("building_year", "INTEGER"),
    ("building_year_raw", "VARCHAR"),
    ("structure", "VARCHAR"),
    ("purpose", "VARCHAR"),
    ("renovation", "VARCHAR"),
    ("city_planning", "VARCHAR"),
    ("remarks", "VARCHAR"),
    ("period_raw", "VARCHAR"),
]

DETAIL_COLUMNS: list[tuple[str, str]] = [
    ("fetched_date", "DATE"),
    ("fetched_at", "TIMESTAMP"),
    ("listing_id", "VARCHAR"),
    ("url", "VARCHAR"),
    ("structure", "VARCHAR"),
    ("direction", "VARCHAR"),
    ("built_ym", "DATE"),
    ("floor", "INTEGER"),
    ("floors_total", "INTEGER"),
    ("total_units", "INTEGER"),
    ("move_in", "VARCHAR"),
    ("conditions", "VARCHAR"),
    ("info_updated", "DATE"),
    ("features", "VARCHAR[]"),
    ("gas", "VARCHAR"),
    ("rent_yen", "INTEGER"),
    ("admin_fee_yen", "INTEGER"),
    ("deposit_yen", "INTEGER"),
    ("key_money_yen", "INTEGER"),
    ("guarantor_raw", "VARCHAR"),
    ("guarantor_initial_yen", "INTEGER"),
    ("guarantor_monthly_yen", "INTEGER"),
    ("other_initial_raw", "VARCHAR"),
    ("other_initial_yen", "INTEGER"),
    ("other_costs_raw", "VARCHAR"),
    ("other_monthly_yen", "INTEGER"),
    ("other_one_time_yen", "INTEGER"),
    ("insurance_raw", "VARCHAR"),
    ("insurance_yen", "INTEGER"),
    ("renewal_months", "DOUBLE"),
    ("notes_raw", "VARCHAR"),
    ("cost_complete", "BOOLEAN"),
    ("effective_monthly_yen", "INTEGER"),
    ("effective_monthly_with_brokerage_yen", "INTEGER"),
]

DETAILS_RAW = "_details"  # not a valid search id, so it cannot clash with one


def _ddl(columns: list[tuple[str, str]]) -> str:
    return "CREATE TABLE t (" + ", ".join(f'"{c}" {t}' for c, t in columns) + ")"


SNAPSHOT_DDL = _ddl(SNAPSHOT_COLUMNS)


def _partition(data_dir: Path, kind: str, dt: date) -> Path:
    return data_dir / kind / f"dt={dt.isoformat()}"


def _write_parquet(path: Path, columns: list[tuple[str, str]], rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    names = [c for c, _ in columns]
    con = duckdb.connect()
    try:
        con.execute(_ddl(columns))
        if rows:
            placeholders = ", ".join("?" for _ in names)
            con.executemany(f"INSERT INTO t VALUES ({placeholders})", [[r.get(n) for n in names] for r in rows])
        con.execute(f"COPY t TO '{tmp.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
        os.replace(tmp, path)
    finally:
        con.close()
        tmp.unlink(missing_ok=True)
    return path


def write_snapshot(data_dir: Path, dt: date, search_id: str, rows: list[dict]) -> Path:
    return _write_parquet(_partition(data_dir, "snapshots", dt) / f"{search_id}.parquet", SNAPSHOT_COLUMNS, rows)


def write_runs(data_dir: Path, dt: date, runs: list[dict]) -> Path:
    return _write_parquet(_partition(data_dir, "runs", dt) / "run.parquet", RUN_COLUMNS, runs)


def write_details(data_dir: Path, dt: date, name: str, rows: list[dict]) -> Path:
    return _write_parquet(_partition(data_dir, "details", dt) / f"{name}.parquet", DETAIL_COLUMNS, rows)


def clear_details(data_dir: Path, dt: date) -> None:
    for f in _partition(data_dir, "details", dt).glob("*.parquet"):
        f.unlink()


def known_detail_ids(data_dir: Path) -> set[str]:
    root = data_dir / "details"
    if not any(root.glob("dt=*/*.parquet")):
        return set()
    glob = (root / "**" / "*.parquet").as_posix().replace("'", "''")
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"SELECT DISTINCT listing_id FROM read_parquet('{glob}', union_by_name = true) WHERE listing_id IS NOT NULL"
        ).fetchall()
    finally:
        con.close()
    return {r[0] for r in rows}


def write_detail_raw(data_dir: Path, dt: date, listing_id: str, html: str) -> Path:
    path = _partition(data_dir, "raw", dt) / DETAILS_RAW / f"{listing_id}.html.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(gzip.compress(html.encode("utf-8")))
    os.replace(tmp, path)
    return path


def raw_dir(data_dir: Path, dt: date, search_id: str) -> Path:
    return _partition(data_dir, "raw", dt) / search_id


def write_raw(data_dir: Path, dt: date, search_id: str, page_no: int, html: str) -> Path:
    path = raw_dir(data_dir, dt, search_id) / f"page-{page_no:03d}.html.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(gzip.compress(html.encode("utf-8")))
    os.replace(tmp, path)
    return path


def clear_raw(data_dir: Path, dt: date, search_id: str) -> None:
    """Drop a search's raw pages for a day before refetching it."""
    shutil.rmtree(raw_dir(data_dir, dt, search_id), ignore_errors=True)


def prune_raw(data_dir: Path, today: date, keep_days: int = 90) -> list[Path]:
    cutoff = today - timedelta(days=keep_days)
    removed = []
    root = data_dir / "raw"
    if not root.exists():
        return removed
    for part in sorted(root.glob("dt=*")):
        try:
            dt = date.fromisoformat(part.name[3:])
        except ValueError:
            continue
        if dt < cutoff:
            shutil.rmtree(part)
            removed.append(part)
    return removed


def dedupe_listings(rows: list[dict]) -> list[dict]:
    """A listing can show up on two pages when the order shifts between
    requests. Keep the first sighting."""
    seen: set[str] = set()
    out = []
    for r in rows:
        lid = r.get("listing_id")
        if lid is not None:
            if lid in seen:
                continue
            seen.add(lid)
        out.append(r)
    return out


def trades_path(data_dir: Path, city: str, year: int, quarter: int) -> Path:
    return Path(data_dir) / "trades" / city / f"{year}q{quarter}.parquet"


def write_trades(data_dir: Path, city: str, year: int, quarter: int, rows: list[dict]) -> Path:
    return _write_parquet(trades_path(data_dir, city, year, quarter), TRADE_COLUMNS, rows)
