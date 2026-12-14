import asyncio
from datetime import date
from pathlib import Path

import httpx
import pytest

from housing_watch.catalog import init_catalog
from housing_watch.fetch import Fetcher
from housing_watch.mcp_server import PREVIEW_LIMIT, Tools, build_server

FIX = Path(__file__).parent / "fixtures"
URL = "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030&bs=040"


def handler(req):
    if req.url.path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow: /mb/\n")
    return httpx.Response(200, text=(FIX / "suumo_list.html").read_text(encoding="utf-8"))


@pytest.fixture
def tools(tmp_path):
    data = tmp_path / "data"
    init_catalog(data)
    calls = {"n": 0}

    def fetcher():
        calls["n"] += 1
        return Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)

    t = Tools(data_dir=data, searches_dir=data / "searches", fetcher_factory=fetcher, today=lambda: date(2026, 12, 14))
    t.calls = calls
    return t


def test_query(tools):
    assert tools.query("select 1 as x")["rows"] == [[1]]


def test_query_error_is_returned_not_raised(tools):
    out = tools.query("drop view latest")
    assert "error" in out


def test_add_and_list(tools):
    out = tools.add_search("a", "A", URL)
    assert out["id"] == "a"
    assert [s["id"] for s in tools.list_searches()] == ["a"]


def test_add_bad_url_returns_error(tools):
    assert "error" in tools.add_search("a", "A", URL + "&sort=1")


def test_disable_enable(tools):
    tools.add_search("a", "A", URL)
    assert tools.disable_search("a")["enabled"] is False
    assert tools.enable_search("a")["enabled"] is True


def test_preview(tools):
    out = tools.preview_search(URL)
    assert out["rows_on_page"] == 3
    assert out["has_next_page"] is True
    assert len(out["sample"]) == 3 and out["sample"][0]["rent_yen"] == 102000


def test_preview_rejects_bad_url_without_fetching(tools):
    assert "error" in tools.preview_search(URL + "&sort=1")
    assert tools.calls["n"] == 0


def test_preview_daily_limit(tools):
    for _ in range(PREVIEW_LIMIT):
        assert "error" not in tools.preview_search(URL)
    assert "error" in tools.preview_search(URL)


def test_server_lists_tools(tools):
    server = build_server(tools)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"query", "describe", "list_searches", "add_search", "preview_search",
                     "disable_search", "enable_search"}
