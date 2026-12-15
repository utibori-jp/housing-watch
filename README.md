# housing-watch

Daily snapshots of rental listings for my own flat hunt, queried from Claude Code over MCP.

Once a day a job fetches each saved search's result pages, flattens them to one row per room, and writes a parquet file per search. New listings, removed listings and price changes are derived from the difference between days. The MCP server answers read-only SQL against views over those files, and is also where searches get added.

Only SUUMO rentals for now. Site-specific code lives under `src/housing_watch/sources/`.

Deployment manifests are in [homelab-services](https://github.com/utibori-jp/homelab-services) (`charts/housing-pipeline`, `charts/housing-mcp`).

## Fetching politely

- One connection, 3 to 6 seconds between requests, at most 300 requests per run (`HOUSING_REQUEST_BUDGET` changes it)
- robots.txt is checked before the first request to a host; `sort=` URLs are refused because robots.txt disallows them
- 429 and 503 back off and retry up to three times; a 403 stops the run
- a 200 response that is not a result list (a bot check, an error page) stops the run too. It is never worked around
- Each listing's detail page is fetched once, after the list pages, cheapest listing of each room first. What the budget does not reach waits for the next run

The data is for personal use and is not republished.

## Commands

```
housing-watch scrape                        # every enabled search, today's date in JST
housing-watch scrape --dry-run --search ID  # one page, printed as JSON, nothing written
housing-watch reparse --from 2026-12-01 --to 2026-12-14
housing-watch trades --cities 14106,13111    # past sale prices from 不動産情報ライブラリ
housing-watch init-catalog                  # catalog.duckdb, views only
housing-watch serve-mcp                     # streamable HTTP on :8000/mcp
```

`trades` needs an API key from MLIT's 不動産情報ライブラリ in `HOUSING_REINFOLIB_KEY` and does nothing without one. It fetches every quarter of the last `--years` (5) years for each city, skips quarters already on disk except the latest four, and waits 2 seconds between requests. The API returns districts, not stations; the `district_stations` view maps them to stations through the addresses of listings seen on SUUMO, so a district no listing has come from has no station.

Paths default to `/data` and `/data/searches/searches.yaml`; override with `--data-dir`, `--searches`, or `HOUSING_DATA_DIR` / `HOUSING_SEARCHES`.

Locally:

```
uv sync
cp searches.example.yaml searches.local.yaml   # gitignored; real search URLs say where I'm looking
uv run housing-watch scrape --searches searches.local.yaml --data-dir ./data
uv run pytest
```

## Data layout

```
/data
  searches/searches.yaml    written by the MCP server only
  searches/changes.jsonl    append-only log of search changes
  raw/dt=YYYY-MM-DD/<search>/page-NNN.html.gz   kept 90 days, for reparse
  snapshots/dt=YYYY-MM-DD/<search>.parquet
  runs/dt=YYYY-MM-DD/run.parquet
  runs/dt=YYYY-MM-DD/trades.parquet
  details/dt=YYYY-MM-DD/run-<id>.parquet
  trades/<city code>/<year>q<quarter>.parquet
  catalog.duckdb            views and comments, no data
```

The daily job never opens `catalog.duckdb`, so it doesn't fight the MCP server's read-only connection for the lock.

## Tests

`tests/fixtures/suumo_list.html` is hand-written with made-up names. Real pages go in `tests/fixtures/real/`, which is gitignored; `test_real_fixture_smoke` runs against whatever is there.

## Releasing

Tag `vX.Y.Z` on main. CI publishes `ghcr.io/utibori-jp/housing-watch:vX.Y.Z`, then bump the tag in homelab-services.
