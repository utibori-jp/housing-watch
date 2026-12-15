"""MCP server: query the data, and manage which searches the daily job runs."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .catalog import QueryRejected, describe, run_query
from .config import validate_url
from .fetch import Fetcher, iter_pages
from .searches_store import SearchStore
from .sources import suumo

PREVIEW_LIMIT = 20
SAMPLE_FIELDS = ("building_name", "layout", "area_sqm", "rent_yen", "total_monthly_yen", "nearest_walk_min",
                 "building_age_years", "url")

INSTRUCTIONS = """\
Rental listings collected once a day from saved searches.
Call describe first: every view and column has a comment saying what it means.
Start from `latest` for what is listed now, `events` for what changed, `room_history` for how long a room has been up.
For how much stock a station has beyond what is listed today, `station_supply` and `trade_districts`
(past condo sales from MLIT, refreshed monthly; sale prices, not rents).
To watch a new search, get a search result URL from the user (they narrow it down on the site themselves),
check it with preview_search, then save it with add_search. The daily job picks it up the next morning.
"""


class Tools:
    def __init__(
        self,
        data_dir: Path,
        searches_dir: Path,
        fetcher_factory: Callable[[], Fetcher],
        today: Callable[[], date] = date.today,
    ):
        self.db = Path(data_dir) / "catalog.duckdb"
        self.store = SearchStore(searches_dir)
        self.counter = Path(searches_dir) / "preview-count.json"
        self.fetcher_factory = fetcher_factory
        self.today = today

    def query(self, sql: str) -> dict:
        try:
            return run_query(self.db, sql)
        except QueryRejected as e:
            return {"error": str(e)}

    def describe(self) -> str:
        return describe(self.db)

    def list_searches(self) -> list[dict]:
        return [asdict(s) for s in self.store.list()]

    def add_search(self, id: str, name: str, url: str, max_pages: int = 20) -> dict:
        try:
            return asdict(self.store.add(id, name, url, max_pages))
        except ValueError as e:
            return {"error": str(e)}

    def _set(self, id: str, enabled: bool) -> dict:
        try:
            return asdict(self.store.set_enabled(id, enabled))
        except KeyError:
            return {"error": f"no search with id {id}"}

    def disable_search(self, id: str) -> dict:
        return self._set(id, False)

    def enable_search(self, id: str) -> dict:
        return self._set(id, True)

    def _take_preview_slot(self) -> bool:
        today = self.today().isoformat()
        state = {"date": today, "count": 0}
        if self.counter.exists():
            saved = json.loads(self.counter.read_text(encoding="utf-8"))
            if saved.get("date") == today:
                state = saved
        if state["count"] >= PREVIEW_LIMIT:
            return False
        state["count"] += 1
        self.counter.parent.mkdir(parents=True, exist_ok=True)
        self.counter.write_text(json.dumps(state), encoding="utf-8")
        return True

    def preview_search(self, url: str) -> dict:
        try:
            validate_url("suumo", url)
        except ValueError as e:
            return {"error": str(e)}
        if not self._take_preview_slot():
            return {"error": f"preview limit of {PREVIEW_LIMIT} per day reached"}
        try:
            for _, _, parsed in iter_pages(self.fetcher_factory(), url, 1, suumo.parse_page):
                return {
                    "rows_on_page": len(parsed.rows),
                    "has_next_page": parsed.next_url is not None,
                    "sample": [{k: r.get(k) for k in SAMPLE_FIELDS} for r in parsed.rows[:5]],
                }
        except Exception as e:  # report anything back to the caller rather than kill the session
            return {"error": f"{type(e).__name__}: {e}"}
        return {"error": "nothing fetched"}


def build_server(tools: Tools) -> MCPServer:
    server = MCPServer(name="housing-watch", instructions=INSTRUCTIONS)

    @server.tool()
    def query(sql: str) -> dict:
        """Run one read-only SELECT against the listing views. Returns columns, rows (max 500) and truncated."""
        return tools.query(sql)

    @server.tool()
    def describe() -> str:
        """List the views and their columns, with what each one means. Read this before writing SQL."""
        return tools.describe()

    @server.tool()
    def list_searches() -> list[dict]:
        """The saved searches the daily job runs, including disabled ones."""
        return tools.list_searches()

    @server.tool()
    def add_search(id: str, name: str, url: str, max_pages: int = 20) -> dict:
        """Save a search for the daily job. id: lowercase letters, digits and hyphens. url: a search result
        page the user narrowed down on the site. Run preview_search on the URL first."""
        return tools.add_search(id, name, url, max_pages)

    @server.tool()
    def preview_search(url: str) -> dict:
        """Fetch the first page of a search result URL once and show what it parses to. Limited per day."""
        return tools.preview_search(url)

    @server.tool()
    def disable_search(id: str) -> dict:
        """Stop running a saved search. Its past data stays."""
        return tools.disable_search(id)

    @server.tool()
    def enable_search(id: str) -> dict:
        """Start running a disabled search again."""
        return tools.enable_search(id)

    return server


def serve(data_dir: Path, port: int = 8000) -> None:
    import anyio
    import httpx

    tools = Tools(
        data_dir=data_dir,
        searches_dir=Path(data_dir) / "searches",
        fetcher_factory=lambda: Fetcher(httpx.Client(timeout=30)),
    )
    server = build_server(tools)
    # 0.0.0.0 inside the pod. The only way in is the Tailscale Ingress.
    anyio.run(lambda: server.run_streamable_http_async(host="0.0.0.0", port=port, stateless_http=True))

