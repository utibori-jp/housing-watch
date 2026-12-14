import pytest

from housing_watch.config import ConfigError, Search, load_searches, validate_url

GOOD_URL = "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?ar=030&bs=040"


def write(tmp_path, body):
    p = tmp_path / "searches.yaml"
    p.write_text(body, encoding="utf-8")
    return p


def test_load_searches_skips_disabled(tmp_path):
    p = write(tmp_path, f"""
searches:
  - {{id: a, name: A, url: "{GOOD_URL}"}}
  - {{id: b, name: B, url: "{GOOD_URL}", enabled: false}}
""")
    assert load_searches(p) == [Search(id="a", name="A", url=GOOD_URL)]


def test_load_searches_rejects_bad_id(tmp_path):
    p = write(tmp_path, f'searches:\n  - {{id: Shin_Yokohama, name: A, url: "{GOOD_URL}"}}\n')
    with pytest.raises(ConfigError):
        load_searches(p)


def test_load_searches_rejects_duplicate_id(tmp_path):
    p = write(tmp_path, f"""
searches:
  - {{id: a, name: A, url: "{GOOD_URL}"}}
  - {{id: a, name: B, url: "{GOOD_URL}"}}
""")
    with pytest.raises(ConfigError):
        load_searches(p)


def test_load_searches_rejects_bad_url(tmp_path):
    p = write(tmp_path, 'searches:\n  - {id: a, name: A, url: "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?sort=1"}\n')
    with pytest.raises(ConfigError):
        load_searches(p)


def test_validate_url_accepts_chintai_list():
    validate_url("suumo", GOOD_URL)


def test_validate_url_rejects_sort():
    with pytest.raises(ValueError):
        validate_url("suumo", "https://suumo.jp/jj/chintai/ichiran/FR301FC001/?sort=1")


def test_validate_url_rejects_other_host():
    with pytest.raises(ValueError):
        validate_url("suumo", "https://example.com/jj/chintai/ichiran/FR301FC001/")


def test_validate_url_rejects_non_list_path():
    with pytest.raises(ValueError):
        validate_url("suumo", "https://suumo.jp/chintai/jnc_000000000001/")


def test_validate_url_rejects_unknown_source():
    with pytest.raises(ValueError):
        validate_url("athome", GOOD_URL)


@pytest.mark.parametrize("url", [
    "https://suumo.jp/chintai/kanagawa/sc_yokohamashihodogaya/",
    "https://suumo.jp/chintai/kanagawa/sc_yokohamashihodogaya/?page=2",
    "https://suumo.jp/chintai/tokyo/ek_12345/",
])
def test_validate_url_accepts_area_list_pages(url):
    validate_url("suumo", url)


@pytest.mark.parametrize("url", [
    "https://suumo.jp/chintai/jnc_000108912104/",
    "https://suumo.jp/chintai/kanagawa/",
    "https://suumo.jp/chintai/kanagawa/city/",
])
def test_validate_url_rejects_detail_and_index_pages(url):
    with pytest.raises(ValueError):
        validate_url("suumo", url)
