import json
from pathlib import Path

import duckdb
import httpx
import pytest

from housing_watch import cli
from housing_watch.fetch import Fetcher

FIX = Path(__file__).parent / "fixtures"
URL_A = "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030&bs=040"
URL_B = "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030&bs=041"
DT = "2026-12-14"


def page(name):
    return (FIX / name).read_text(encoding="utf-8")


def default_handler(req: httpx.Request) -> httpx.Response:
    if req.url.path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow: /mb/\n")
    if req.url.params.get("bs") == "041":
        return httpx.Response(500)
    if req.url.params.get("page") == "2":
        return httpx.Response(200, text=page("suumo_list_last.html"))
    if req.url.path.startswith("/chintai/"):
        return httpx.Response(200, text=page("suumo_detail.html"))
    return httpx.Response(200, text=page("suumo_list.html"))


@pytest.fixture
def env(tmp_path, monkeypatch):
    handler = {"fn": default_handler}
    monkeypatch.setattr(
        cli,
        "build_fetcher",
        lambda: Fetcher(httpx.Client(transport=httpx.MockTransport(lambda r: handler["fn"](r))), sleep=lambda s: None),
    )
    data = tmp_path / "data"
    searches = tmp_path / "searches.yaml"

    def set_searches(*entries):
        lines = ["searches:"] + [f'  - {{id: {i}, name: {i}, url: "{u}"}}' for i, u in entries]
        searches.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def run(*extra):
        return cli.main(["scrape", "--searches", str(searches), "--data-dir", str(data), "--date", DT, *extra])

    return {"data": data, "searches": searches, "set": set_searches, "run": run, "handler": handler}


def q(sql):
    return duckdb.sql(sql).fetchall()


def test_scrape_writes_partition(env):
    env["set"](("test-a", URL_A))
    assert env["run"]() == 0
    p = env["data"] / "snapshots" / f"dt={DT}" / "test-a.parquet"
    rows = q(f"select snapshot_date::varchar, search_id, page_no, source from '{p.as_posix()}' order by page_no")
    assert len(rows) == 4  # 3 rooms on page 1, 1 on the last page
    assert {r[0] for r in rows} == {DT}
    assert {r[1] for r in rows} == {"test-a"} and {r[3] for r in rows} == {"suumo"}
    assert [r[2] for r in rows] == [1, 1, 1, 2]
    assert (env["data"] / "raw" / f"dt={DT}" / "test-a" / "page-002.html.gz").exists()


def test_scrape_twice_same_day_no_duplicates(env):
    env["set"](("test-a", URL_A))
    env["run"]()
    env["run"]()
    glob = (env["data"] / "snapshots" / "**" / "*.parquet").as_posix()
    assert q(f"select count(*), count(distinct listing_id) from read_parquet('{glob}')") == [(4, 4)]


def test_one_search_fails_other_continues(env):
    env["set"](("test-b", URL_B), ("test-a", URL_A))
    assert env["run"]() == 1
    assert (env["data"] / "snapshots" / f"dt={DT}" / "test-a.parquet").exists()
    assert not (env["data"] / "snapshots" / f"dt={DT}" / "test-b.parquet").exists()
    runs = env["data"] / "runs" / f"dt={DT}" / "run.parquet"
    assert dict(q(f"select search_id, status from '{runs.as_posix()}'")) == {"test-a": "ok", "test-b": "failed", "_details": "ok"}


def test_forbidden_stops_run(env):
    env["set"](("test-a", URL_A), ("test-c", URL_A + "&x=1"))
    env["handler"]["fn"] = lambda r: (
        httpx.Response(200, text="") if r.url.path == "/robots.txt" else httpx.Response(403)
    )
    assert env["run"]() == 1
    runs = env["data"] / "runs" / f"dt={DT}" / "run.parquet"
    got = dict(q(f"select search_id, status from '{runs.as_posix()}'"))
    assert got == {"test-a": "failed", "test-c": "failed"}
    assert "403" in q(f"select message from '{runs.as_posix()}' where search_id = 'test-a'")[0][0]


def test_page_that_is_not_a_result_list_stops_run(env):
    # A bot check or error page comes back as 200. It must not pass as "0 rooms"
    # and must not be followed by more requests.
    env["set"](("test-a", URL_A), ("test-c", URL_A + "&x=1"))
    env["handler"]["fn"] = lambda r: (
        httpx.Response(200, text="") if r.url.path == "/robots.txt"
        else httpx.Response(200, text="<html><head><title>認証中</title></head><body></body></html>")
    )
    assert env["run"]() == 1
    runs = env["data"] / "runs" / f"dt={DT}" / "run.parquet"
    got = dict(q(f"select search_id, message from '{runs.as_posix()}'"))
    assert got["test-a"].startswith("UnexpectedPage")
    assert got["test-c"].startswith("skipped")


def test_budget_marks_partial(env, monkeypatch):
    env["set"](("test-a", URL_A))
    monkeypatch.setattr(cli, "REQUEST_BUDGET", 2)  # robots.txt + page 1
    assert env["run"]() == 1
    runs = env["data"] / "runs" / f"dt={DT}" / "run.parquet"
    assert q(f"select status, pages_fetched from '{runs.as_posix()}'") == [("partial", 1)]
    p = env["data"] / "snapshots" / f"dt={DT}" / "test-a.parquet"
    assert q(f"select count(*) from '{p.as_posix()}'") == [(3,)]


def details(env):
    glob = (env["data"] / "details" / "**" / "*.parquet").as_posix()
    return sorted(r[0] for r in q(f"select listing_id from read_parquet('{glob}')"))


def detail_run(env):
    runs = env["data"] / "runs" / f"dt={DT}" / "run.parquet"
    return q(f"select status, pages_fetched, rows_parsed, message from '{runs.as_posix()}' where search_id = '_details'")


ALL4 = ["bc_100000000003", "jnc_000000000001", "jnc_000000000002", "jnc_000000000009"]


def test_scrape_fetches_details(env):
    env["set"](("test-a", URL_A))
    assert env["run"]() == 0
    assert details(env) == ALL4
    assert detail_run(env)[0][:3] == ("ok", 4, 4)
    assert (env["data"] / "raw" / f"dt={DT}" / "_details" / "jnc_000000000001.html.gz").exists()


def test_details_are_fetched_once(env):
    env["set"](("test-a", URL_A))
    env["run"]()
    seen = []
    base = env["handler"]["fn"]
    env["handler"]["fn"] = lambda r: (seen.append(r.url.path), base(r))[1]
    assert env["run"]() == 0
    assert not [p for p in seen if p.startswith("/chintai/")]
    assert details(env) == ALL4


def test_detail_budget_leaves_the_rest_for_tomorrow(env, monkeypatch):
    env["set"](("test-a", URL_A))
    monkeypatch.setattr(cli, "REQUEST_BUDGET", 5)  # robots.txt + 2 list pages + 2 details
    assert env["run"]() == 0
    assert len(details(env)) == 2
    status, fetched, parsed, message = detail_run(env)[0]
    assert (status, fetched, parsed) == ("ok", 2, 2) and "2 left" in message


def test_missing_detail_page_is_skipped(env):
    env["set"](("test-a", URL_A))
    base = env["handler"]["fn"]
    env["handler"]["fn"] = lambda r: httpx.Response(404) if "jnc_000000000002" in r.url.path else base(r)
    assert env["run"]() == 0
    assert "jnc_000000000002" not in details(env) and len(details(env)) == 3


def test_reparse_rebuilds_details(env):
    env["set"](("test-a", URL_A))
    env["run"]()
    for f in (env["data"] / "details" / f"dt={DT}").glob("*.parquet"):
        f.unlink()
    assert cli.main(["reparse", "--from", DT, "--to", DT, "--data-dir", str(env["data"])]) == 0
    assert details(env) == ALL4


def test_dry_run_prints_json_and_writes_nothing(env, capsys):
    env["set"](("test-a", URL_A))
    assert env["run"]("--dry-run", "--search", "test-a") == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 3 and out[0]["listing_id"] == "jnc_000000000001"
    assert not env["data"].exists()


def test_no_searches_is_ok(env):
    assert env["run"]() == 0
    runs = env["data"] / "runs" / f"dt={DT}" / "run.parquet"
    assert q(f"select status, message from '{runs.as_posix()}'") == [("ok", "no enabled searches")]


def test_reparse_rebuilds_from_raw(env):
    env["set"](("test-a", URL_A))
    env["run"]()
    snap = env["data"] / "snapshots" / f"dt={DT}" / "test-a.parquet"
    snap.unlink()
    assert cli.main(["reparse", "--from", DT, "--to", DT, "--data-dir", str(env["data"])]) == 0
    assert q(f"select count(*) from '{snap.as_posix()}'") == [(4,)]


def test_init_catalog_command(tmp_path):
    assert cli.main(["init-catalog", "--data-dir", str(tmp_path / "d")]) == 0
    assert (tmp_path / "d" / "catalog.duckdb").exists()

