import httpx
import pytest

from housing_watch.fetch import (
    USER_AGENT,
    BudgetExceeded,
    Fetcher,
    Forbidden,
    RobotsDisallowed,
    iter_pages,
)
from housing_watch.sources.suumo import ParsedPage

URL = "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030"


def make(handler, budget=300):
    sleeps: list[float] = []
    client = httpx.Client(transport=httpx.MockTransport(handler))
    f = Fetcher(client, budget=budget, sleep=sleeps.append, rand=lambda a, b: (a + b) / 2)
    return f, sleeps


def test_user_agent_header():
    seen = []

    def h(req):
        seen.append(req.headers["user-agent"])
        return httpx.Response(200, text="ok")

    f, _ = make(h)
    f.get(URL)
    assert seen == [USER_AGENT]
    assert "housing-watch" in USER_AGENT and "github.com/utibori-jp/housing-watch" in USER_AGENT


def test_waits_between_requests():
    f, sleeps = make(lambda req: httpx.Response(200, text="ok"))
    f.get(URL)
    assert sleeps == []
    f.get(URL)
    assert len(sleeps) == 1 and 3 <= sleeps[0] <= 6


def test_real_rand_range_is_3_to_6():
    got = []
    f = Fetcher(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))), sleep=lambda s: None,
                rand=lambda a, b: got.append((a, b)) or a)
    f.get(URL)
    f.get(URL)
    assert got == [(3.0, 6.0)]


def test_retries_503_then_ok():
    codes = iter([503, 503, 200])
    f, sleeps = make(lambda req: httpx.Response(next(codes), text="ok"))
    assert f.get(URL) == "ok"
    assert f.http_errors == 2
    assert f.requests_made == 3
    assert sleeps[:2] == [10, 20]


def test_gives_up_after_three_retries():
    f, _ = make(lambda req: httpx.Response(429))
    with pytest.raises(httpx.HTTPStatusError):
        f.get(URL)
    assert f.requests_made == 4


def test_404_is_not_retried():
    f, _ = make(lambda req: httpx.Response(404))
    with pytest.raises(httpx.HTTPStatusError):
        f.get(URL)
    assert f.requests_made == 1


def test_403_raises_forbidden():
    f, _ = make(lambda req: httpx.Response(403))
    with pytest.raises(Forbidden):
        f.get(URL)


def test_budget():
    f, _ = make(lambda req: httpx.Response(200, text="ok"), budget=2)
    f.get(URL)
    f.get(URL)
    with pytest.raises(BudgetExceeded):
        f.get(URL)


def test_budget_counts_retries():
    codes = iter([503, 503, 200])
    f, _ = make(lambda req: httpx.Response(next(codes)), budget=2)
    with pytest.raises(BudgetExceeded):
        f.get(URL)


def robots(body):
    def h(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text=body)
        return httpx.Response(200, text="ok")
    return h


def test_robots_disallowed():
    f, _ = make(robots("User-agent: *\nDisallow: /jj/chintai/\n"))
    with pytest.raises(RobotsDisallowed):
        f.check_robots(URL)


def test_robots_sort_rule():
    f, _ = make(robots("User-agent: *\nDisallow: /*?*sort=\n"))
    f.check_robots(URL)
    with pytest.raises(RobotsDisallowed):
        f.check_robots(URL + "&sort=2")


def test_robots_longest_allow_wins():
    f, _ = make(robots("User-agent: *\nDisallow: /jj/\nAllow: /jj/chintai/\n"))
    f.check_robots(URL)


def test_robots_other_agent_group_ignored():
    f, _ = make(robots("User-agent: bingbot\nDisallow: /\n\nUser-agent: *\nDisallow: /mb/\n"))
    f.check_robots(URL)


def test_robots_fetched_once_per_host():
    calls = []

    def h(req):
        calls.append(req.url.path)
        return httpx.Response(200, text="User-agent: *\nDisallow: /mb/\n")

    f, _ = make(h)
    f.check_robots(URL)
    f.check_robots(URL)
    assert calls == ["/robots.txt"]


def fake_parse(pages):
    def parse(html, url):
        n = int(html)
        nxt = f"{URL}&page={n + 1}" if n < pages else None
        return ParsedPage(rows=[{"n": n}], next_url=nxt)
    return parse


def page_handler(req):
    return httpx.Response(200, text=req.url.params.get("page", "1"))


def test_iter_pages_stops_without_next():
    f, _ = make(page_handler)
    got = [no for no, _, _ in iter_pages(f, URL, 20, fake_parse(1))]
    assert got == [1]


def test_iter_pages_stops_at_max_pages():
    f, _ = make(page_handler)
    got = [no for no, _, _ in iter_pages(f, URL, 2, fake_parse(1000))]
    assert got == [1, 2]
    assert f.requests_made == 3  # robots.txt counts against the budget too
