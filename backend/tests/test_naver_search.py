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


def test_search_runs_on_playwright_thread(monkeypatch):
    seen = []

    def fake(query):
        seen.append((threading.current_thread().name, query))
        return FIXTURE

    monkeypatch.setattr(naver_land, "_scrape_complex_search", fake)
    results = naver_land.search_complexes(" 녹번 ")
    assert len(results) == 2
    assert seen[0][0].startswith("playwright") and seen[0][1] == "녹번"


def test_search_no_response(monkeypatch):
    monkeypatch.setattr(naver_land, "_scrape_complex_search", lambda q: None)
    assert naver_land.search_complexes("녹번") == []
