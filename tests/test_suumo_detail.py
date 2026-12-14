from datetime import date
from pathlib import Path

import pytest

from housing_watch.costs import (
    ASSUMED_INSURANCE_YEN,
    guarantor_fees,
    initial_total_yen,
    insurance_yen,
    other_costs_yen,
    renewal_months,
)
from housing_watch.fetch import UnexpectedPage
from housing_watch.sources.suumo_detail import parse_detail

FIX = Path(__file__).parent / "fixtures"
URL = "https://suumo.jp/chintai/jnc_000000000001/"


@pytest.fixture
def d():
    return parse_detail((FIX / "suumo_detail.html").read_text(encoding="utf-8"), URL)


def test_identity(d):
    assert d["listing_id"] == "jnc_000000000001"
    assert d["url"] == URL


def test_building_facts(d):
    assert d["structure"] == "鉄筋コン"
    assert d["direction"] == "南東"
    assert d["built_ym"] == date(2019, 4, 1)
    assert d["floor"] == 3 and d["floors_total"] == 5
    assert d["total_units"] == 20
    assert d["move_in"] == "即"
    assert d["conditions"] == "二人入居可/ペット相談"
    assert d["info_updated"] == date(2026, 12, 13)


def test_features_and_gas(d):
    assert "洗面所独立" in d["features"] and "角住戸" in d["features"]
    assert d["gas"] == "都市ガス"


def test_money_from_the_note(d):
    assert d["rent_yen"] == 150000 and d["admin_fee_yen"] == 10000
    assert d["key_money_yen"] == 150000 and d["deposit_yen"] == 0


def test_costs(d):
    assert d["guarantor_initial_yen"] == 33000
    assert d["guarantor_monthly_yen"] == 3200  # 2% of rent + admin
    assert d["other_initial_yen"] == 66000
    assert d["insurance_yen"] == 20000
    assert d["renewal_months"] == 1.0
    # "安心サポート２４１３２０円": the 24 and the 1320 run together. Not guessed.
    assert d["other_monthly_yen"] is None and d["other_one_time_yen"] is None
    assert d["cost_complete"] is False


def test_effective_monthly(d):
    # 160000 + 3200 + (key 150000 + other 66000 + guarantor 33000 + insurance 20000 + renewal 150000) / 24
    assert d["effective_monthly_yen"] == 180658
    # plus one month of rent and tax as the agent's fee, over 24 months
    assert d["effective_monthly_with_brokerage_yen"] == 180658 + 6875


def test_not_a_detail_page_raises():
    with pytest.raises(UnexpectedPage):
        parse_detail("<html><head><title>認証中</title></head></html>", URL)


@pytest.mark.parametrize("text, want", [
    ("合計11.95万円（内訳：ハウスクリーニング費用８．８４４万円／スマートロック設定費用１．６５万円）", 119500),
    ("室内清掃費 33,000円", 33000),
    ("鍵交換 22000円／室内清掃 44000円", 66000),
    ("-", 0),
    (None, 0),
    ("清掃費 賃料の1ヶ月分", None),
])
def test_initial_total(text, want):
    assert initial_total_yen(text, rent_yen=100000) == want


@pytest.mark.parametrize("text, want", [
    ("24時間サポート 1,650円/月", (1650, 0, True)),
    ("町内会費 月額300円、安心入居サポート 16,500円/2年", (300 + round(16500 / 24), 0, True)),
    ("自治会費 年額2,400円", (200, 0, True)),
    ("Nサポート(毎月)1210円", (1210, 0, True)),
    # No period: paid once, at move-in or move-out.
    ("消毒料 15,400円", (0, 15400, True)),
    ("退室料111980円/すまいサポート1100円/月", (1100, 111980, True)),
    ("更新料 新賃料1.00ヶ月分 室内清掃費用 66000円 自治会費 月額200円", (200, 66000, True)),
    # Only the renewal fee, which renewal_months reads.
    ("更新料新賃料(ヶ月):1.00ヶ月", (0, 0, True)),
    ("SUPPORT241320円", (None, None, False)),
    # The space ends a product name, it is not a thousands separator.
    ("サポート24 1980円/月、町会費 250円/月", (2230, 0, True)),
    ("-", (0, 0, True)),
    (None, (0, 0, True)),
])
def test_other_costs(text, want):
    assert other_costs_yen(text) == want


@pytest.mark.parametrize("text, want", [
    ("保証会社利用必 初回保証料３３，０００円 毎月賃料等請求金額の合計２％", (33000, 3200, True)),
    ("保証会社利用必 初回保証料 総賃料の50％ 年間保証料10,000円", (80000, 833, True)),
    # 月額 here names the base, not a monthly payment.
    ("初回保証料月額賃料等の100% 更新料無", (160000, 0, True)),
    ("初回:月額賃料等総額の50%、月額:月額総支払額の2%", (80000, 3200, True)),
    ("【契約時】月額総支払額の60%【月額】月額総支払額の0.7%【更新保証料】10000円(1年毎)", (96000, 1120 + 833, True)),
    ("賃料等の50%、月次保証料:総賃料の1.5%", (80000, 2400, True)),
    ("総賃料の60%~", (96000, 0, True)),
    ("賃料等の0.5ヶ月分(最低保証料2万円)/月額保証料 賃料等の1.2%", (80000, 1920, True)),
    ("新規契約時に保証事務手数料が33000円 と 毎月、月額保証料が家賃と共益費等合計の2%かかります。", (33000, 3200, True)),
    ("初回:月額費用等の50%(最低2万円)、毎月:800円", (80000, 800, True)),
    ("月額賃料等の50%(初回保証料)、2年目以降は1万円/年", (80000, 833, True)),
    ("初回保証料:請求月額の1ヶ月分(最低保証料2万円)継続保証料1万円/年", (160000, 833, True)),
    ("初回保証料:月次賃料等総額の60% 以降月次保証料:月次賃料等総額の1.5%", (96000, 2400, True)),
    ("賃料・管理費総額の50パーセント 2年目以降利用料10 000円", (80000, 833, True)),
    ("保証会社利用可", (None, None, False)),
    ("保証会社利用必 担当者にお尋ねください。", (None, None, False)),
    (None, (0, 0, True)),
])
def test_guarantor(text, want):
    assert guarantor_fees(text, monthly_total_yen=160000) == want


def test_renewal_is_also_read_from_other_costs():
    html = (FIX / "suumo_detail.html").read_text(encoding="utf-8")
    html = html.replace("※更新料：新賃料の１ヶ月分", "").replace("安心サポート２４１３２０円", "更新料 新賃料1.5ヶ月分")
    d = parse_detail(html, URL)
    assert d["renewal_months"] == 1.5 and d["other_monthly_yen"] == 0 and d["cost_complete"] is True


def test_insurance_and_renewal():
    assert insurance_yen("3.08万円2年") == 30800
    assert insurance_yen("1.5万円1年") == 30000  # two years of it
    assert insurance_yen("-") == 0
    assert insurance_yen("要") == ASSUMED_INSURANCE_YEN
    assert renewal_months("※更新料：新賃料の１ヶ月分") == 1.0
    assert renewal_months("更新料0.5ヶ月") == 0.5
    assert renewal_months("※解約1ヶ月前予告") is None
