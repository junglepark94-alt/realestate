import pytest

import apartments
import app as app_module
import config
import scheduler
from services import public_data

NOTE_NO_NAME = "실거래가 이름을 못 찾았어요 — 거래가 생기면 표시돼요"
NOTE_BUSY = "06:00 갱신 때 채워져요"


def _complex(no="90001", name="새단지푸르지오"):
    return {"complexNo": no, "name": name, "address": "서울시 테스트구 새동 1-1", "gu": "테스트구",
            "dong": "새동", "lawdCd": "99999", "moveinYm": "2010.03", "households": 500,
            "builder": "대우건설", "sizeRange": "80~110", "photoUrl": "https://img.example/1.jpg"}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    app_module._recent_search.clear()
    searches = []

    def fake_search(q):
        searches.append(q)
        return [_complex(), _complex("111964", "힐스테이트녹번"), _complex("90002", "다른단지")]

    monkeypatch.setattr(app_module, "search_complexes", fake_search)
    monkeypatch.setattr(app_module, "find_name_candidates", lambda *a: {
        "auto": True, "selected": ["새단지푸르지오"],
        "candidates": [{"name": "새단지푸르지오", "buildYear": "2010", "count": 3, "similar": True}]})
    refreshed = []
    monkeypatch.setattr(scheduler, "start_manual_refresh", lambda apt_id: refreshed.append(apt_id) or "started")
    yield {"searches": searches, "refreshed": refreshed}
    for k in [k for k in config.APARTMENTS if k.startswith("naver-")]:
        del config.APARTMENTS[k]


@pytest.fixture
def client():
    return app_module.app.test_client()


def _add(client, searchNames=("새단지푸르지오",), buildYear="2010", no="90001"):
    return client.post("/api/apartments", json={
        "complexNo": no, "query": "새단지", "buildYear": buildYear,
        "searchNames": list(searchNames) if searchNames is not None else None})


def test_search_marks_existing(client):
    r = client.get("/api/apartments/search?q=새단지")
    assert r.status_code == 200
    by_no = {x["complexNo"]: x for x in r.get_json()["results"]}
    assert by_no["111964"]["existingId"] == "hillstate-nokbun"
    assert by_no["90001"]["existingId"] is None
    assert client.get("/api/apartments/search?q=새").status_code == 400


def test_candidates(client):
    client.get("/api/apartments/search?q=새단지")
    r = client.post("/api/apartments/candidates", json={"complexNo": "90001", "query": "새단지"})
    body = r.get_json()
    assert r.status_code == 200 and body["auto"] is True and body["selected"] == ["새단지푸르지오"]
    assert body["complex"]["name"] == "새단지푸르지오"
    r = client.post("/api/apartments/candidates", json={"complexNo": "111964", "query": "새단지"})
    assert r.get_json() == {"existingId": "hillstate-nokbun"}


def test_add_flow(client, setup):
    client.get("/api/apartments/search?q=새단지")
    r = _add(client)
    assert r.status_code == 201
    apt = r.get_json()["apartment"]
    assert apt["id"] == "naver-90001" and apt["custom"] is True
    assert apt["photoUrl"] == "https://img.example/1.jpg"
    assert apt["gu"] == "테스트구" and apt["naverInfo"]["totalHouseholdCount"] == 500
    assert r.get_json()["note"] is None and r.get_json()["refresh"] == "started"
    assert setup["refreshed"] == ["naver-90001"]
    cfg = config.APARTMENTS["naver-90001"]
    assert cfg["lawd_cd"] == "99999" and cfg["search_dong"] == "새동"
    assert cfg["search_names"] == ["새단지푸르지오"] and cfg["search_build_year"] == "2010"
    # 네이버 범위는 공급면적이라 전용 기준 areas가 아닌 areasSupply로 둔다
    assert cfg["info"]["areasSupply"] == "80~110" and cfg["info"]["areas"] == ""
    assert cfg["info"]["useApproveYmd"] == "2010.03"
    assert apt["naverInfo"]["areasSupply"] == "80~110"
    listed = {a["id"]: a for a in client.get("/api/apartments").get_json()}
    assert listed["naver-90001"]["custom"] is True
    assert listed["hillstate-nokbun"]["custom"] is False and listed["hillstate-nokbun"]["photoUrl"] is None


def test_add_double_submit(client):
    client.get("/api/apartments/search?q=새단지")
    assert _add(client).status_code == 201
    r = _add(client)
    assert r.status_code == 200 and r.get_json()["apartment"]["id"] == "naver-90001"
    assert [a["id"] for a in client.get("/api/apartments").get_json()].count("naver-90001") == 1


def test_add_after_search_expired(client, setup):
    client.get("/api/apartments/search?q=새단지")
    app_module._recent_search.clear()
    assert _add(client).status_code == 201
    assert setup["searches"] == ["새단지", "새단지"]


def test_add_none_found_note(client):
    client.get("/api/apartments/search?q=새단지")
    r = _add(client, searchNames=None, buildYear=None)
    assert r.status_code == 201 and r.get_json()["note"] == NOTE_NO_NAME
    cfg = config.APARTMENTS["naver-90001"]
    assert cfg["search_names"] == ["새단지푸르지오"] and "search_build_year" not in cfg


def test_add_refresh_busy_note(client, monkeypatch):
    monkeypatch.setattr(scheduler, "start_manual_refresh", lambda apt_id: "busy")
    client.get("/api/apartments/search?q=새단지")
    r = _add(client)
    assert r.status_code == 201 and r.get_json()["note"] == NOTE_BUSY


def test_candidates_api_down(client, monkeypatch):
    def down(*a):
        raise public_data.TransactionsUnavailable("x")
    monkeypatch.setattr(app_module, "find_name_candidates", down)
    client.get("/api/apartments/search?q=새단지")
    r = client.post("/api/apartments/candidates", json={"complexNo": "90001", "query": "새단지"})
    assert r.status_code == 503 and r.get_json()["error"] == "잠시 뒤 다시 시도해 주세요"


def test_limit_409(client, monkeypatch):
    monkeypatch.setattr(apartments, "MAX_CUSTOM", 0)
    client.get("/api/apartments/search?q=새단지")
    r = _add(client)
    assert r.status_code == 409 and r.get_json()["error"] == "추가할 수 있는 단지는 최대 20개예요"


def test_unknown_complex_400(client):
    assert _add(client, no="00000").status_code == 400
    r = client.post("/api/apartments/candidates", json={"complexNo": "00000", "query": "새단지"})
    assert r.status_code == 400


def test_delete(client):
    client.get("/api/apartments/search?q=새단지")
    _add(client)
    client.put("/api/favorites/naver-90001")
    assert client.delete("/api/apartments/naver-90001").status_code == 200
    assert "naver-90001" not in client.get("/api/favorites").get_json()["favorites"]
    assert "naver-90001" not in [a["id"] for a in client.get("/api/apartments").get_json()]
    assert client.delete("/api/apartments/hillstate-nokbun").status_code == 403
    assert client.delete("/api/apartments/naver-nope").status_code == 404


def test_research_failure_is_503_not_500(client, monkeypatch):
    # 검색 결과 보관(10분)이 만료된 뒤 다시 검색하다 네이버가 실패하는 경우
    def boom(q):
        raise RuntimeError("naver down")
    monkeypatch.setattr(app_module, "search_complexes", boom)
    r = client.post("/api/apartments/candidates", json={"complexNo": "90001", "query": "새단지"})
    assert r.status_code == 503 and r.get_json()["error"] == "잠시 뒤 다시 시도해 주세요"
    r = _add(client)
    assert r.status_code == 503 and r.get_json()["error"] == "잠시 뒤 다시 시도해 주세요"


def test_add_coerces_build_year_and_names_to_text(client):
    client.get("/api/apartments/search?q=새단지")
    r = client.post("/api/apartments", json={
        "complexNo": "90001", "query": "새단지", "buildYear": 2010,
        "searchNames": ["새단지푸르지오", 123, "  ", None]})
    assert r.status_code == 201
    cfg = config.APARTMENTS["naver-90001"]
    assert cfg["search_build_year"] == "2010"
    assert cfg["search_names"] == ["새단지푸르지오"]


def test_limits_endpoint(client):
    assert client.get("/api/apartments/limits").get_json() == {"custom": 0, "max": 20}
    client.get("/api/apartments/search?q=새단지")
    _add(client)
    assert client.get("/api/apartments/limits").get_json() == {"custom": 1, "max": 20}
