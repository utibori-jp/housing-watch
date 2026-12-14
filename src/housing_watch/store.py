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
