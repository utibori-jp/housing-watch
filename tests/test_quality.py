import pytest

from housing_watch.quality import QualityError, check_quality


def row(**kw):
    base = {"listing_id": "x", "rent_yen": 1, "url": "u"}
    base.update(kw)
    return base


def test_empty_rows_with_html_fails():
    with pytest.raises(QualityError):
        check_quality([], html_pages=1)


def test_empty_rows_without_html_passes():
    check_quality([], html_pages=0)


def test_null_rate_over_threshold_fails():
    rows = [row() for _ in range(7)] + [row(rent_yen=None) for _ in range(3)]
    with pytest.raises(QualityError, match="rent_yen"):
        check_quality(rows, html_pages=1)


def test_null_rate_at_threshold_passes():
    rows = [row() for _ in range(8)] + [row(url=None) for _ in range(2)]
    check_quality(rows, html_pages=1)
