import pytest

import apartments
import cache
import config
import scheduler
from services import naver_land


def _cfg(complex_no, name="테스트단지"):
    return {
        "name": name, "dong": "테스트동", "gu": "테스트구", "lawd_cd": "99999",
        "complex_no": complex_no, "search_names": [name], "search_dong": "테스트동",
        "info": {}, "custom": True, "photo_url": None, "added_at": "2026-11-27T00:00:00+09:00",
    }


@pytest.fixture(autouse=True)
def clean_custom():
    yield
    for k in [k for k in config.APARTMENTS if k.startswith("naver-")]:
        del config.APARTMENTS[k]


def test_add_persists_and_loads():
    assert apartments.add_custom("naver-1", _cfg("1")) == "naver-1"
    assert "naver-1" in config.APARTMENTS
    assert apartments.is_custom("naver-1") and not apartments.is_custom("hillstate-nokbun")
    del config.APARTMENTS["naver-1"]
    apartments.load_custom()
    assert config.APARTMENTS["naver-1"]["complex_no"] == "1"


def test_load_does_not_override_config_ids():
    cache.write_json(apartments.CUSTOM_KEY, {"ids": ["hillstate-nokbun"],
                                            "items": {"hillstate-nokbun": _cfg("x", "가짜")}})
    apartments.load_custom()
    assert config.APARTMENTS["hillstate-nokbun"]["name"] == "힐스테이트녹번"


def test_duplicate_complex_returns_existing():
    assert apartments.add_custom("naver-1", _cfg("1")) == "naver-1"
    assert apartments.add_custom("naver-1", _cfg("1")) == "naver-1"
    assert apartments.add_custom("naver-other", _cfg("1")) == "naver-1"
    assert cache.read_json(apartments.CUSTOM_KEY)["ids"] == ["naver-1"]
    assert apartments.add_custom("naver-111964", _cfg("111964")) == "hillstate-nokbun"
    assert apartments.find_by_complex_no("111964") == "hillstate-nokbun"
    assert apartments.find_by_complex_no("nope") is None


def test_limit():
    for i in range(apartments.MAX_CUSTOM):
        apartments.add_custom(f"naver-{i}", _cfg(str(i)))
    with pytest.raises(apartments.LimitReached):
        apartments.add_custom("naver-x", _cfg("x"))
    assert "naver-x" not in config.APARTMENTS


def test_remove():
    apartments.add_custom("naver-1", _cfg("1"))
    cache.write_json("listings_naver-1", {"listings": []})
    cache.write_json("transactions_naver-1_24", {"data": []})
    apartments.remove_custom("naver-1")
    assert "naver-1" not in config.APARTMENTS
    assert cache.read_json(apartments.CUSTOM_KEY)["ids"] == []
    assert cache.read_json("listings_naver-1") is None
    assert cache.read_json("transactions_naver-1_24") is None
    with pytest.raises(apartments.NotCustom):
        apartments.remove_custom("hillstate-nokbun")
    with pytest.raises(KeyError):
        apartments.remove_custom("naver-nope")


def test_refresh_all_survives_concurrent_add_remove(monkeypatch):
    apartments.add_custom("naver-gone", _cfg("gone"))
    first = list(config.APARTMENTS)[:2]
    monkeypatch.setattr(scheduler, "APARTMENTS", config.APARTMENTS)
    calls = []

    def scrape(name, complex_no, query=None):
        if not calls:  # 갱신 도중 추가·삭제
            apartments.add_custom("naver-new", _cfg("new"))
            apartments.remove_custom("naver-gone")
        calls.append(complex_no)
        return []

    monkeypatch.setattr(naver_land, "_scrape_listings", scrape)
    monkeypatch.setattr(scheduler, "_refresh_transactions", lambda apt_id: None)
    # 전체 42개를 돌지 않도록 앞 두 단지 + 추가 단지만 남긴다
    keep = set(first) | {"naver-gone"}
    saved = {k: v for k, v in config.APARTMENTS.items() if k not in keep}
    for k in saved:
        del config.APARTMENTS[k]
    try:
        assert scheduler.refresh_all() is True
    finally:
        config.APARTMENTS.update(saved)
    assert "gone" not in calls


def test_cache_delete_json():
    cache.write_json("k", {"a": 1})
    cache.delete_json("k")
    assert cache.read_json("k") is None
    cache.delete_json("k")  # 없는 키도 예외 없음


def test_delete_during_first_collection_leaves_no_cache(monkeypatch):
    apartments.add_custom("naver-1", _cfg("1"))
    monkeypatch.setattr(scheduler, "_manual_last", {})

    def scrape(name, complex_no, query=None):
        apartments.remove_custom("naver-1")  # 수집 도중 삭제
        return [{"articleNo": "1"}]

    monkeypatch.setattr(naver_land, "_scrape_listings", scrape)
    monkeypatch.setattr(scheduler, "_refresh_transactions", lambda apt_id: None)
    assert scheduler.start_manual_refresh("naver-1") == "started"
    import time
    for _ in range(100):
        if not scheduler.manual_refresh_status("naver-1")["running"]:
            break
        time.sleep(0.05)
    assert cache.read_json("listings_naver-1") is None
