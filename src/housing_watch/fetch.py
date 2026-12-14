"""The only code that talks to the listing sites.

One connection, a 3 to 6 second pause before every request after the first,
a hard cap on requests per run, and robots.txt checked before anything else.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Iterator
from urllib.parse import urlsplit

import httpx

USER_AGENT = "housing-watch/0.1 (+https://github.com/utibori-jp/housing-watch; personal, non-commercial)"
WAIT_RANGE = (3.0, 6.0)
RETRY_STATUSES = {429, 503}
MAX_RETRIES = 3
BACKOFF_BASE = 5


class Forbidden(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class RobotsDisallowed(Exception):
    pass


class UnexpectedPage(Exception):
    """A 200 response that is not a search result list: a bot check, an error
    page, maintenance. Treated like a 403: stop, do not retry, do not work around."""


def _rule_regex(path: str) -> re.Pattern:
    """robots.txt path pattern: * is any run of characters, a trailing $ anchors."""
    anchored = path.endswith("$")
    if anchored:
        path = path[:-1]
    body = ".*".join(re.escape(part) for part in path.split("*"))
    return re.compile(body + ("$" if anchored else ""))


def parse_robots(text: str) -> list[tuple[bool, str]]:
    """(allow, path) rules of the `User-agent: *` group."""
    rules: list[tuple[bool, str]] = []
    agents: list[str] = []
    in_rules = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if in_rules:
                agents = []
                in_rules = False
            agents.append(value)
        elif key in ("allow", "disallow"):
            in_rules = True
            if "*" in agents and value:
                rules.append((key == "allow", value))
    return rules


def robots_allows(rules: list[tuple[bool, str]], path_and_query: str) -> bool:
    """Longest matching rule wins; Allow wins a tie. No match means allowed."""
    best: tuple[int, bool] | None = None
    for allow, pattern in rules:
        if _rule_regex(pattern).match(path_and_query):
            cand = (len(pattern), allow)
            if best is None or cand > best:
                best = cand
    return True if best is None else best[1]


class Fetcher:
    def __init__(
        self,
        client: httpx.Client,
        budget: int = 300,
        sleep: Callable[[float], None] = time.sleep,
        rand: Callable[[float, float], float] = random.uniform,
    ):
        self.client = client
        self.budget = budget
        self.sleep = sleep
        self.rand = rand
        self.requests_made = 0
        self.http_errors = 0
        self._robots: dict[str, list[tuple[bool, str]]] = {}

    def _request(self, url: str, pause: float | None) -> httpx.Response:
        if self.requests_made >= self.budget:
            raise BudgetExceeded(f"request budget of {self.budget} used up")
        if pause is not None:
            self.sleep(pause)
        elif self.requests_made > 0:
            self.sleep(self.rand(*WAIT_RANGE))
        self.requests_made += 1
        return self.client.get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True)

    def get(self, url: str) -> str:
        resp = self._request(url, None)
        for attempt in range(1, MAX_RETRIES + 1):
            if resp.status_code not in RETRY_STATUSES:
                break
            self.http_errors += 1
            resp = self._request(url, BACKOFF_BASE * 2**attempt)
        if resp.status_code == 403:
            self.http_errors += 1
            raise Forbidden(f"403 from {url}")
        if resp.status_code >= 400:
            self.http_errors += 1
            resp.raise_for_status()
        return resp.text

    def check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            try:
                self._robots[origin] = parse_robots(self.get(origin + "/robots.txt"))
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:
                    self._robots[origin] = []
                else:
                    raise
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        if not robots_allows(self._robots[origin], target):
            raise RobotsDisallowed(f"robots.txt disallows {target}")


def iter_pages(
    fetcher: Fetcher,
    first_url: str,
    max_pages: int,
    parse: Callable[[str, str], object],
) -> Iterator[tuple[int, str, object]]:
    url: str | None = first_url
    page_no = 0
    while url and page_no < max_pages:
        page_no += 1
        fetcher.check_robots(url)
        html = fetcher.get(url)
        parsed = parse(html, url)
        yield page_no, html, parsed
        url = parsed.next_url
