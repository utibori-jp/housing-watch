import pytest

from housing_watch.normalize import (
    parse_age_years,
    parse_area,
    parse_floor,
    parse_floors_total,
    parse_station,
    parse_yen,
    to_months,
)


@pytest.mark.parametrize(
    "text,dash,expected",
    [
        ("10.2万円", None, 102000),
        ("10.25万円", None, 102500),
        ("6000円", 0, 6000),
        ("-", 0, 0),
        ("-", None, None),
        ("１０万円", None, 100000),
        ("", None, None),
        (None, None, None),
        ("8,000円", 0, 8000),
    ],
)
def test_parse_yen(text, dash, expected):
    assert parse_yen(text, dash) == expected


def test_to_months():
    assert to_months(204000, 102000) == 2.0


def test_to_months_rounds():
    assert to_months(100000, 30000) == 3.33


def test_to_months_no_rent():
    assert to_months(204000, None) is None


def test_parse_area():
    assert parse_area("25.5m2") == 25.5


def test_parse_floor():
    assert parse_floor("3階") == 3


def test_parse_floor_basement():
    assert parse_floor("B1階") == -1


def test_parse_floor_range():
    assert parse_floor("3-4階") == 3


def test_parse_floor_garbage():
    assert parse_floor("-") is None


def test_parse_floors_total_with_basement():
    assert parse_floors_total("地下1地上5階建") == 5


def test_parse_floors_total():
    assert parse_floors_total("5階建") == 5


def test_parse_floors_total_hiraya():
    assert parse_floors_total("平屋") == 1


def test_parse_age_new():
    assert parse_age_years("新築") == 0


def test_parse_age():
    assert parse_age_years("築5年") == 5


def test_parse_station_walk():
    s = parse_station("ＪＲ横浜線/新横浜駅 歩5分")
    assert (s.line, s.station, s.walk_min) == ("JR横浜線", "新横浜", 5)


def test_parse_station_bus():
    s = parse_station("相鉄本線/二俣川駅 バス10分 (バス停)停歩2分")
    assert s.station == "二俣川" and s.walk_min is None and s.raw.startswith("相鉄本線")


def test_parse_station_car():
    s = parse_station("相鉄本線/二俣川駅 車5.2km")
    assert s.walk_min is None
