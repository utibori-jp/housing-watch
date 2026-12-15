"""Monthly sync of 不動産情報ライブラリ sale prices for a fixed list of cities.

Quarters already on disk are left alone, except the most recent few, which
MLIT keeps adding to after first publishing them. A quarter that returns 404
(not published yet, or no sales) writes nothing and is asked again next time.
"""

from __future__ import annotations

import sys
import time
import uuid
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

import httpx

from .sources.reinfolib import WAIT_SECONDS, ApiError, fetch_quarter, quarters_to_fetch
from .store import RUN_COLUMNS, _partition, _write_parquet, trades_path, write_trades


def sync_trades(
    data_dir: Path,
    client: httpx.Client,
    key: str,
    cities: list[str],
    today: date,
    years: int = 5,
    refresh_quarters: int = 4,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    data_dir = Path(data_dir)
    quarters = quarters_to_fetch(today, years)
    recent = set(quarters[-refresh_quarters:]) if refresh_quarters else set()
    started = datetime.now()
    requests = rows_total = 0
    status, message = "ok", None
    try:
        for city in cities:
            for year, quarter in quarters:
                if (year, quarter) not in recent and trades_path(data_dir, city, year, quarter).exists():
                    continue
                if requests:
                    sleep(WAIT_SECONDS)
                requests += 1
                rows = fetch_quarter(client, key, city, year, quarter)
                if rows is None:
                    continue
                fetched_at = datetime.now()
                for r in rows:
                    r["fetched_at"] = fetched_at
                write_trades(data_dir, city, year, quarter, rows)
                rows_total += len(rows)
    except (ApiError, httpx.HTTPError) as e:
        status, message = "failed", str(e)
        print(message, file=sys.stderr)
    run = {
        "run_id": uuid.uuid4().hex[:12],
        "started_at": started,
        "finished_at": datetime.now(),
        "search_id": "_trades",
        "pages_fetched": requests,
        "rows_parsed": rows_total,
        "http_errors": 1 if status == "failed" else 0,
        "status": status,
        "message": message,
    }
    _write_parquet(_partition(data_dir, "runs", today) / "trades.parquet", RUN_COLUMNS, [run])
    print(f"trades: {requests} requests, {rows_total} rows, {status}")
    return 0 if status == "ok" else 1
