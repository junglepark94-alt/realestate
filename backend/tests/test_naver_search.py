import json
import threading
from pathlib import Path

import pytest

from services import naver_land

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "complex_search.json").read_text(encoding="utf-8"))


def test_parse_keeps_apartments_only():
    names = [r["name"] for r in naver_land.parse_complex_list(FIXTURE)]
    assert names == ["힐스테이트녹번", "녹번역e편한세상캐슬"]


def test_parse_fields():
    first = naver_land.parse_complex_list(FIXTURE)[0]
    assert first == {
        "complexNo": "111964",
        "name": "힐스테이트녹번",
        "address": "서울시 은평구 녹번동 1-1",
        "gu": "은평구",
        "dong": "녹번동",
        "lawdCd": "11380",
        "moveinYm": "2019.05",
        "households": 952,
        "builder": "현대엔지니어링(주)",
        "sizeRange": "66~156",
        "photoUrl": "https://landthumb.example/111964.jpg",
    }
    assert naver_land.parse_complex_list(FIXTURE)[1]["households"] == 2569  # "2,569"


def test_parse_empty_and_bad_household():
    assert naver_land.parse_complex_list({}) == []
    raw = json.loads(json.dumps(FIXTURE))
    raw["complexInfo"]["complexList"][0]["houseHoldNumber"] = ""
    assert naver_land.parse_complex_list(raw)[0]["households"] == 0


def test_parse_caps_at_10():
    one = FIXTURE["complexInfo"]["complexList"][0]
    raw = {"complexInfo": {"complexList": [dict(one, complexCode=str(i)) for i in range(15)]}}
    assert len(naver_land.parse_complex_list(raw)) == 10


def test_search_short_query():
    with pytest.raises(ValueError):
        naver_land.search_complexes("녹")
    with pytest.raises(ValueError):
        naver_land.search_complexes("  녹 ")


class FakeResp:
    def __init__(self, data=None, exc=None):
        self._data, self._exc = data, exc

    def raise_for_status(self):
        pass

    def json(self):
        if self._exc:
            raise self._exc
        return self._data


@pytest.fixture
def http_calls(monkeypatch):
    """Record plain-HTTP complexSearch calls; returns FIXTURE by default."""
    calls = {"posts": [], "browser": [], "http": lambda: FakeResp(FIXTURE)}

    def post(url, data=None, **kw):
        calls["posts"].append((url, data))
        r = calls["http"]()
        if isinstance(r, Exception):
            raise r
        return r

    def browser(query):
        calls["browser"].append((threading.current_thread().name, query))
        return FIXTURE

    monkeypatch.setattr(naver_land.requests, "post", post)
    monkeypatch.setattr(naver_land, "_scrape_complex_search", browser)
    return calls


def test_search_uses_plain_http_first(http_calls):
    results = naver_land.search_complexes(" 녹번 ")
    assert len(results) == 2
    url, data = http_calls["posts"][0]
    assert url == "https://land.naver.com/search/complexSearch.naver"
    # 페이지의 키워드 판단을 거치지 않고 검색어로 직접 조회 (부분 이름도 찾힘)
    assert data["query"] == "녹번" and data["complexQuery"] == "녹번" and data["page"] == "1"
    assert http_calls["browser"] == []


def test_search_http_empty_is_a_real_empty_result(http_calls):
    http_calls["http"] = lambda: FakeResp({"complexInfo": {"complexList": []}})
    assert naver_land.search_complexes("아무단지") == []
    assert http_calls["browser"] == []


def test_search_falls_back_to_browser_when_http_fails(http_calls):
    http_calls["http"] = lambda: ConnectionError("blocked")
    assert len(naver_land.search_complexes("녹번")) == 2
    assert http_calls["browser"][0][0].startswith("playwright")
    assert http_calls["browser"][0][1] == "녹번"


def test_search_falls_back_when_http_returns_non_json(http_calls):
    http_calls["http"] = lambda: FakeResp(exc=ValueError("html error page"))
    assert len(naver_land.search_complexes("녹번")) == 2
    assert len(http_calls["browser"]) == 1


def test_search_both_fail_returns_empty(http_calls, monkeypatch):
    http_calls["http"] = lambda: ConnectionError("blocked")
    monkeypatch.setattr(naver_land, "_scrape_complex_search", lambda q: None)
    assert naver_land.search_complexes("녹번") == []
