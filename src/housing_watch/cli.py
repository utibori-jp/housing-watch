"""housing-watch command line."""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import yaml

from . import store
from .catalog import init_catalog
from .config import ConfigError, Search, load_searches, parse_searches
from .fetch import BudgetExceeded, Fetcher, Forbidden, RobotsDisallowed, UnexpectedPage, iter_pages
from .quality import QualityError, check_quality
from .sources import suumo

JST = ZoneInfo("Asia/Tokyo")
REQUEST_BUDGET = 300
PARSERS: dict[str, Callable] = {"suumo": suumo.parse_page}
# Fatal for the whole run: the site is telling us to stop, or we hit our own cap.
# A page that is not a result list may be a bot check, so it stops the run too.
STOP = (Forbidden, RobotsDisallowed, UnexpectedPage)


def now_jst() -> datetime:
    return datetime.now(JST).replace(tzinfo=None)


def build_fetcher() -> Fetcher:
    return Fetcher(httpx.Client(timeout=30))


def _annotate(rows: list[dict], dt: date, scraped_at: datetime, search_id: str, source: str, page_no: int) -> None:
    for r in rows:
        r.update(snapshot_date=dt, scraped_at=scraped_at, search_id=search_id, source=source, page_no=page_no)


def _write_meta(data_dir: Path, dt: date, s: Search, pages: dict[int, str], scraped_at: datetime) -> None:
    """What reparse needs that the HTML does not carry: the source and each page's URL."""
    d = store.raw_dir(data_dir, dt, s.id)
    d.mkdir(parents=True, exist_ok=True)
    meta = {"source": s.source, "scraped_at": scraped_at.isoformat(), "pages": {str(k): v for k, v in pages.items()}}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def _run_row(run_id, started, search_id, pages, rows, errors, status, message) -> dict:
    return {
        "run_id": run_id, "started_at": started, "finished_at": now_jst(), "search_id": search_id,
        "pages_fetched": pages, "rows_parsed": rows, "http_errors": errors, "status": status, "message": message,
    }


def _finish(data_dir: Path, dt: date, search_id: str, rows: list[dict], pages: int) -> None:
    rows = store.dedupe_listings(rows)
    check_quality(rows, pages)
    store.write_snapshot(data_dir, dt, search_id, rows)


def scrape(searches: list[Search], data_dir: Path, dt: date, fetcher: Fetcher) -> int:
    run_id = uuid.uuid4().hex
    runs: list[dict] = []
    stopped: str | None = None
    for s in searches:
        started = now_jst()
        if stopped:
            runs.append(_run_row(run_id, started, s.id, 0, 0, 0, "failed", f"skipped: {stopped}"))
            continue
        store.clear_raw(data_dir, dt, s.id)
        errors_before = fetcher.http_errors
        rows: list[dict] = []
        pages: dict[int, str] = {}
        url = s.url
        status, message = "ok", None
        try:
            for page_no, html, parsed in iter_pages(fetcher, s.url, s.max_pages, PARSERS[s.source]):
                pages[page_no] = url
                url = parsed.next_url
                store.write_raw(data_dir, dt, s.id, page_no, html)
                _annotate(parsed.rows, dt, started, s.id, s.source, page_no)
                rows.extend(parsed.rows)
        except BudgetExceeded as e:
            stopped = str(e)
            status, message = ("partial" if rows else "failed"), stopped
        except STOP as e:
            stopped = f"{type(e).__name__}: {e}"
            status, message = "failed", stopped
        except httpx.HTTPError as e:
            status, message = "failed", f"{type(e).__name__}: {e}"
        if pages:
            _write_meta(data_dir, dt, s, pages, started)
        if status != "failed":
            try:
                _finish(data_dir, dt, s.id, rows, len(pages))
            except QualityError as e:
                status, message = "failed", f"QualityError: {e}"
        runs.append(_run_row(run_id, started, s.id, len(pages), len(store.dedupe_listings(rows)),
                             fetcher.http_errors - errors_before, status, message))
    if not searches:
        runs.append(_run_row(run_id, now_jst(), None, 0, 0, 0, "ok", "no enabled searches"))
    store.write_runs(data_dir, dt, runs)
    store.prune_raw(data_dir, dt)
    return 0 if all(r["status"] == "ok" for r in runs) else 1


def dry_run(searches_path: Path, search_id: str, fetcher: Fetcher) -> int:
    """One page of one search, printed as JSON. Disabled searches count too."""
    data = yaml.safe_load(searches_path.read_text(encoding="utf-8")) if searches_path.exists() else None
    matches = [s for s in parse_searches(data) if s.id == search_id]
    if not matches:
        print(f"no search with id {search_id}", file=sys.stderr)
        return 2
    s = matches[0]
    for _, _, parsed in iter_pages(fetcher, s.url, 1, PARSERS[s.source]):
        print(json.dumps(parsed.rows, ensure_ascii=False, indent=2, default=str))
    return 0


def reparse(data_dir: Path, start: date, end: date) -> int:
    """Rebuild snapshots from the raw pages kept on disk. Fetches nothing."""
    failed = 0
    dt = start
    while dt <= end:
        day = data_dir / "raw" / f"dt={dt.isoformat()}"
        for search_dir in sorted(p for p in day.glob("*") if p.is_dir()) if day.exists() else []:
            meta_path = search_dir / "meta.json"
            if not meta_path.exists():
                print(f"skip {search_dir}: no meta.json", file=sys.stderr)
                continue
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            parse = PARSERS[meta["source"]]
            scraped_at = datetime.fromisoformat(meta["scraped_at"])
            rows: list[dict] = []
            files = sorted(search_dir.glob("page-*.html.gz"))
            for f in files:
                page_no = int(f.name[5:8])
                try:
                    parsed = parse(gzip.decompress(f.read_bytes()).decode("utf-8"), meta["pages"][str(page_no)])
                except UnexpectedPage as e:
                    print(f"{dt} {search_dir.name} {f.name}: {e}", file=sys.stderr)
                    continue
                _annotate(parsed.rows, dt, scraped_at, search_dir.name, meta["source"], page_no)
                rows.extend(parsed.rows)
            try:
                _finish(data_dir, dt, search_dir.name, rows, len(files))
            except QualityError as e:
                print(f"{dt} {search_dir.name}: {e}", file=sys.stderr)
                failed += 1
        dt += timedelta(days=1)
    return 1 if failed else 0


def _parser() -> argparse.ArgumentParser:
    env_searches = os.environ.get("HOUSING_SEARCHES", "/data/searches/searches.yaml")
    env_data = os.environ.get("HOUSING_DATA_DIR", "/data")
    p = argparse.ArgumentParser(prog="housing-watch")
    sub = p.add_subparsers(dest="cmd", required=True)

    sc = sub.add_parser("scrape", help="fetch every enabled search once")
    sc.add_argument("--searches", type=Path, default=Path(env_searches))
    sc.add_argument("--data-dir", type=Path, default=Path(env_data))
    sc.add_argument("--date", type=date.fromisoformat, default=None, help="snapshot date, default today in JST")
    sc.add_argument("--dry-run", action="store_true", help="fetch one page of --search and print it")
    sc.add_argument("--search", help="search id for --dry-run")

    rp = sub.add_parser("reparse", help="rebuild snapshots from raw pages")
    rp.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    rp.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    rp.add_argument("--data-dir", type=Path, default=Path(env_data))

    ic = sub.add_parser("init-catalog", help="(re)create catalog.duckdb; views only, safe to rerun")
    ic.add_argument("--data-dir", type=Path, default=Path(env_data))

    sm = sub.add_parser("serve-mcp", help="run the MCP server over streamable HTTP at /mcp")
    sm.add_argument("--data-dir", type=Path, default=Path(env_data))
    sm.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.cmd == "scrape":
        fetcher = build_fetcher()
        fetcher.budget = REQUEST_BUDGET
        if args.dry_run:
            if not args.search:
                print("--dry-run needs --search", file=sys.stderr)
                return 2
            return dry_run(args.searches, args.search, fetcher)
        try:
            searches = load_searches(args.searches)
        except ConfigError as e:
            print(e, file=sys.stderr)
            return 2
        return scrape(searches, args.data_dir, args.date or now_jst().date(), fetcher)
    if args.cmd == "reparse":
        return reparse(args.data_dir, args.start, args.end)
    if args.cmd == "init-catalog":
        print(init_catalog(args.data_dir))
        return 0
    if args.cmd == "serve-mcp":
        from .mcp_server import serve

        serve(args.data_dir, args.port)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
