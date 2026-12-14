import json

import pytest

from housing_watch.config import load_searches
from housing_watch.searches_store import SearchStore

URL = "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030&bs=040"


def test_add_then_list(tmp_path):
    st = SearchStore(tmp_path)
    s = st.add("shin-yokohama-1ldk", "新横浜 1LDK", URL)
    assert s.enabled and s.source == "suumo" and s.max_pages == 20
    assert [x.id for x in st.list()] == ["shin-yokohama-1ldk"]


def test_file_is_what_the_job_reads(tmp_path):
    st = SearchStore(tmp_path)
    st.add("a", "A", URL)
    assert [s.id for s in load_searches(tmp_path / "searches.yaml")] == ["a"]


def test_disable_keeps_entry(tmp_path):
    st = SearchStore(tmp_path)
    st.add("a", "A", URL)
    st.set_enabled("a", False)
    assert [(s.id, s.enabled) for s in st.list()] == [("a", False)]
    assert load_searches(tmp_path / "searches.yaml") == []


@pytest.mark.parametrize("sid,url", [
    ("Bad_Id", URL),
    ("a", URL + "&sort=1"),
    ("a", "https://example.com/jj/chintai/ichiran/"),
])
def test_add_rejects(tmp_path, sid, url):
    with pytest.raises(ValueError):
        SearchStore(tmp_path).add(sid, "x", url)


def test_add_rejects_duplicate(tmp_path):
    st = SearchStore(tmp_path)
    st.add("a", "A", URL)
    with pytest.raises(ValueError):
        st.add("a", "B", URL)


def test_add_rejects_silly_max_pages(tmp_path):
    with pytest.raises(ValueError):
        SearchStore(tmp_path).add("a", "A", URL, max_pages=500)


def test_set_enabled_unknown(tmp_path):
    with pytest.raises(KeyError):
        SearchStore(tmp_path).set_enabled("nope", False)


def test_change_log(tmp_path):
    st = SearchStore(tmp_path)
    st.add("a", "A", URL)
    st.set_enabled("a", False)
    lines = [json.loads(x) for x in (tmp_path / "changes.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(x["action"], x["id"]) for x in lines] == [("add", "a"), ("disable", "a")]
    assert lines[0]["url"] == URL and "at" in lines[0]


def test_no_tmp_left(tmp_path):
    SearchStore(tmp_path).add("a", "A", URL)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["changes.jsonl", "searches.yaml"]
