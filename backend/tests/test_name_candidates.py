import pytest

from services import public_data as pd
from test_public_data import FakeAPI


def _tx(name, dong, year, n=1, cancelled=False):
    return [{"aptNm": name, "umdNm": dong, "buildYear": year,
             "cdealType": "O" if cancelled else ""} for _ in range(n)]


def test_multi_name_complex_auto():
    items = (_tx("관악드림(동아)", "봉천동", "2003", 31) + _tx("관악드림(삼성)", "봉천동", "2003", 18)
             + _tx("관악푸르지오", "봉천동", "2004", 22))
    r = pd.rank_name_candidates(items, "봉천동", "2003", "관악드림타운")
    assert r["auto"] is True
    assert r["selected"] == ["관악드림(동아)", "관악드림(삼성)"]
    assert r["candidates"][0] == {"name": "관악드림(동아)", "buildYear": "2003", "count": 31, "similar": True}
    assert {c["name"] for c in r["candidates"]} == {"관악드림(동아)", "관악드림(삼성)", "관악푸르지오"}


def test_suffix_difference_auto():
    r = pd.rank_name_candidates(_tx("동아3차", "염창동", "1995", 5), "염창동", "1995", "염창동아3차")
    assert r["auto"] is True and r["selected"] == ["동아3차"]


def test_exact_name_auto():
    r = pd.rank_name_candidates(_tx("DMC우방", "증산동", "1998", 3), "증산동", "1998", "DMC우방")
    assert r["auto"] is True and r["selected"] == ["DMC우방"]


def test_same_year_dissimilar_asks():
    r = pd.rank_name_candidates(_tx("푸른마을", "녹번동", "2019", 4), "녹번동", "2019", "힐스테이트녹번")
    assert r["auto"] is False
    assert r["selected"] == []
    assert [c["name"] for c in r["candidates"]] == ["푸른마을"]


def test_other_same_year_complexes_do_not_block_auto():
    # 실제 데이터(2026-11): 같은 동·같은 년도에 다른 단지가 흔하다
    items = (_tx("관악드림(동아)", "봉천동", "2003", 98) + _tx("관악드림(삼성)", "봉천동", "2003", 60)
             + _tx("벽산타운II", "봉천동", "2003", 7) + _tx("봉천두솔", "봉천동", "2003", 2))
    r = pd.rank_name_candidates(items, "봉천동", "2003", "관악드림타운")
    assert r["auto"] is True
    assert r["selected"] == ["관악드림(동아)", "관악드림(삼성)"]
    items = _tx("래미안베라힐즈", "녹번동", "2019", 59) + _tx("힐스테이트녹번", "녹번동", "2019", 43)
    r = pd.rank_name_candidates(items, "녹번동", "2019", "힐스테이트녹번")
    assert r["auto"] is True and r["selected"] == ["힐스테이트녹번"]
    assert r["candidates"][0]["name"] == "힐스테이트녹번"  # 유사한 이름이 먼저


def test_similar_but_other_year_not_auto():
    # 이름은 비슷하지만 건축년도가 다르면 자동으로 정하지 않고 미리 체크도 안 함
    r = pd.rank_name_candidates(_tx("힐스테이트녹번", "녹번동", "2018", 4), "녹번동", "2019", "힐스테이트녹번")
    assert r["auto"] is False and r["selected"] == []
    assert r["candidates"][0]["similar"] is True


def test_other_dong_excluded_and_cancelled_ignored():
    items = (_tx("힐스테이트녹번", "녹번동", "2019", 2) + _tx("응암푸르지오", "응암동", "2019", 9)
             + _tx("취소만", "녹번동", "2019", 3, cancelled=True))
    r = pd.rank_name_candidates(items, "녹번동", "2019", "힐스테이트녹번")
    assert [c["name"] for c in r["candidates"]] == ["힐스테이트녹번"]


def test_candidates_capped_at_8():
    items = sum((_tx(f"단지{i}", "녹번동", "2000", i + 1) for i in range(12)), [])
    assert len(pd.rank_name_candidates(items, "녹번동", "2019", "힐스테이트녹번")["candidates"]) == 8


def test_no_candidates():
    assert pd.rank_name_candidates([], "녹번동", "2019", "힐스테이트녹번") == {
        "auto": False, "selected": [], "candidates": []}


def test_find_raises_when_api_down(monkeypatch):
    monkeypatch.setattr(pd.requests, "get", FakeAPI(fail=True))
    with pytest.raises(pd.TransactionsUnavailable):
        pd.find_name_candidates("11380", "녹번동", "2019", "힐스테이트녹번")


def test_find_uses_12_months(monkeypatch):
    api = FakeAPI()
    monkeypatch.setattr(pd.requests, "get", api)
    r = pd.find_name_candidates("11380", "녹번동", "2019", "힐스테이트녹번")
    assert len(api.calls) == 12 and r["candidates"] == []
