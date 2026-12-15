import json
from datetime import date
from pathlib import Path

import duckdb
import httpx

from housing_watch import cli
from housing_watch.trades import sync_trades

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 15)
PAYLOAD = json.loads((FIX / "reinfolib_xit001.json").read_text(encoding="utf-8"))


class Api:
    """Answers every quarter of 2026 with the fixture and 404s the rest."""

    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on

    def __call__(self, req):
        p = req.url.params
        self.calls.append((p["city"], int(p["year"]), int(p["quarter"])))
        if self.fail_on == len(self.calls):
            return httpx.Response(429)
        if p["year"] == "2026":
            return httpx.Response(200, json=PAYLOAD)
        return httpx.Response(404)


def run(data, api, **kw):
    sleeps = []
    args = dict(cities=["99101"], today=TODAY, years=1, refresh_quarters=2, sleep=sleeps.append)
    args.update(kw)
    status = sync_trades(data, httpx.Client(transport=httpx.MockTransport(api)), "k", **args)
    return status, sleeps


def files(data):
    return sorted(p.relative_to(data / "trades").as_posix() for p in (data / "trades").rglob("*.parquet"))


def test_writes_one_file_per_quarter_with_data(tmp_path):
    api = Api()
    status, sleeps = run(tmp_path, api)
    assert status == 0
    # 2025Q1..2026Q3; only 2026 answers
    assert len(api.calls) == 7
    assert files(tmp_path) == ["99101/2026q1.parquet", "99101/2026q2.parquet", "99101/2026q3.parquet"]
    assert len(sleeps) == 6
    n = duckdb.sql(f"select count(*) from '{(tmp_path / 'trades').as_posix()}/**/*.parquet'").fetchall()[0][0]
    assert n == 9


def test_second_run_fetches_only_recent_and_missing_quarters(tmp_path):
    run(tmp_path, Api())
    api = Api()
    run(tmp_path, api)
    # 2026Q1 has a file and is outside the two-quarter refresh window
    assert (("99101", 2026, 1)) not in api.calls
    assert ("99101", 2026, 3) in api.calls and ("99101", 2026, 2) in api.calls
    # quarters that had nothing are asked again
    assert ("99101", 2025, 1) in api.calls


def test_api_error_stops_and_keeps_what_was_written(tmp_path):
    api = Api(fail_on=6)
    status, _ = run(tmp_path, api)
    assert status == 1
    assert len(api.calls) == 6
    assert files(tmp_path) == ["99101/2026q1.parquet"]


def test_run_row_is_logged(tmp_path):
    run(tmp_path, Api(fail_on=6))
    got = duckdb.sql(
        f"select search_id, status, pages_fetched, rows_parsed from '{(tmp_path / 'runs').as_posix()}/**/trades.parquet'"
    ).fetchall()
    assert got == [("_trades", "failed", 6, 3)]


def test_cli_without_key_skips(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("HOUSING_REINFOLIB_KEY", raising=False)
    assert cli.main(["trades", "--data-dir", str(tmp_path), "--cities", "99101"]) == 0
    assert "skip" in capsys.readouterr().out
    assert not (tmp_path / "trades").exists()


def test_cli_needs_cities(tmp_path, monkeypatch):
    monkeypatch.setenv("HOUSING_REINFOLIB_KEY", "k")
    monkeypatch.delenv("HOUSING_TRADE_CITIES", raising=False)
    assert cli.main(["trades", "--data-dir", str(tmp_path)]) == 2
