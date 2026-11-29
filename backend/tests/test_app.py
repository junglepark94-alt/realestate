import threading
import time

import pytest

import app as app_module
import scheduler
from config import APARTMENTS
from services import naver_land


@pytest.fixture
def client():
    return app_module.app.test_client()


@pytest.fixture
def fake_scrape(monkeypatch):
    """Replace the real Naver scrape; records which thread each scrape ran on."""
    threads = []

    def scrape(name, complex_no, query=None):
        threads.append(threading.current_thread().name)
        return [{"articleNo": "1", "tradeType": "매매", "area": 84.9, "price": "10억"}]

    monkeypatch.setattr(naver_land, "_scrape_listings", scrape)
    monkeypatch.setattr(scheduler, "_refresh_transactions", lambda apt_id: None)
    return threads


def test_unknown_apartment_404(client):
    assert client.get("/api/transactions/nope").status_code == 404
    assert client.get("/api/listings/nope").status_code == 404
    assert client.post("/api/refresh/nope").status_code == 404


def test_months_param_is_clamped(client, monkeypatch):
    seen = []
    monkeypatch.setattr(app_module, "get_transactions",
                        lambda apt, months, apt_id: seen.append(months) or [])
    client.get("/api/transactions/hillstate-nokbun?months=100000")
    client.get("/api/transactions/hillstate-nokbun?months=-5")
    assert seen == [app_module.MAX_MONTHS, 1]


def test_transactions_error_does_not_leak(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("https://x?serviceKey=SECRET")

    monkeypatch.setattr(app_module, "get_transactions", boom)
    assert "SECRET" not in client.get("/api/transactions/hillstate-nokbun").get_data(as_text=True)


def test_sync_listings_requires_key(client, monkeypatch):
    monkeypatch.setattr(app_module, "SYNC_KEY", "k")
    body = {"apt_id": "hillstate-nokbun", "listings": [{"articleNo": "1"}]}
    assert client.post("/api/sync-listings", json=body).status_code == 401
    assert client.post("/api/sync-listings", json=body, headers={"X-Sync-Key": "x"}).status_code == 401
    r = client.post("/api/sync-listings", json=body, headers={"X-Sync-Key": "k"})
    assert r.status_code == 200
    assert client.get("/api/listings/hillstate-nokbun").get_json()["listings"] == [{"articleNo": "1"}]


def test_favorites_add_remove(client):
    assert client.put("/api/favorites/hillstate-nokbun").get_json()["favorites"] == ["hillstate-nokbun"]
    assert client.put("/api/favorites/hillstate-nokbun").get_json()["favorites"] == ["hillstate-nokbun"]
    assert client.delete("/api/favorites/hillstate-nokbun").get_json()["favorites"] == []
    assert client.put("/api/favorites/nope").status_code == 404


def test_scrapes_run_on_one_thread(fake_scrape):
    ts = [threading.Thread(target=naver_land.refresh_listings, args=("hillstate-nokbun",))
          for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(fake_scrape) == 3
    assert len(set(fake_scrape)) == 1 and fake_scrape[0].startswith("playwright")


def test_empty_scrape_keeps_old_listings(monkeypatch):
    naver_land.save_listings_cache("hillstate-nokbun", [{"articleNo": "old"}])
    monkeypatch.setattr(naver_land, "_scrape_listings", lambda *a, **k: [])
    assert naver_land.refresh_listings("hillstate-nokbun") == 0
    assert naver_land.get_listings_with_meta("hillstate-nokbun")["listings"] == [{"articleNo": "old"}]


def test_manual_refresh_and_cooldown(client, fake_scrape, monkeypatch):
    monkeypatch.setattr(scheduler, "_manual_last", {})
    assert client.post("/api/refresh/hillstate-nokbun").get_json()["result"] == "started"
    for _ in range(100):
        if not client.get("/api/refresh/hillstate-nokbun").get_json()["running"]:
            break
        time.sleep(0.05)
    status = client.get("/api/refresh/hillstate-nokbun").get_json()
    assert status["last"] == {"ok": True, "listings": 1}
    r = client.post("/api/refresh/hillstate-nokbun")
    assert r.status_code == 429 and r.get_json()["result"] == "cooldown"


def test_refresh_all(fake_scrape, monkeypatch):
    monkeypatch.setattr(scheduler, "APARTMENTS", dict(list(APARTMENTS.items())[:2]))
    assert scheduler.refresh_all() is True
    assert len(fake_scrape) == 2


def test_manual_refresh_reports_phase(client, monkeypatch):
    monkeypatch.setattr(scheduler, "_manual_last", {})
    seen = {}

    def scrape(name, complex_no, query=None):
        seen["listings"] = client.get("/api/refresh/hillstate-nokbun").get_json()
        return [{"articleNo": "1"}]

    def tx(apt_id):
        seen["transactions"] = client.get("/api/refresh/hillstate-nokbun").get_json()

    monkeypatch.setattr(naver_land, "_scrape_listings", scrape)
    monkeypatch.setattr(scheduler, "_refresh_transactions", tx)
    client.post("/api/refresh/hillstate-nokbun")
    for _ in range(100):
        if not client.get("/api/refresh/hillstate-nokbun").get_json()["running"]:
            break
        time.sleep(0.05)
    assert seen["listings"]["phase"] == "listings"
    assert seen["transactions"]["phase"] == "transactions"
    assert seen["transactions"]["elapsed"] >= 0
    done = client.get("/api/refresh/hillstate-nokbun").get_json()
    assert done["phase"] is None and done["elapsed"] is None


def test_rtms_status_has_no_key(client):
    from conftest import API_KEY
    r = client.get("/api/status/rtms")
    assert r.status_code == 200
    assert set(r.get_json()) == {"lastOkAt", "lastError"}
    assert API_KEY not in r.get_data(as_text=True)


def test_rtms_probe(client, monkeypatch):
    from conftest import API_KEY
    from services import public_data
    calls = []

    def fake_get(url, **kw):
        calls.append(url)

        class R:
            status_code = 200
            content = (b"<response><header><resultCode>04</resultCode><resultMsg>HTTP ERROR</resultMsg>"
                       b"</header></response>")
        return R()

    monkeypatch.setattr(public_data.requests, "get", fake_get)
    monkeypatch.setattr(app_module, "_last_probe", [0.0])
    errors_before = public_data.api_status["errorCount"]
    r = client.post("/api/status/rtms/probe")
    body = r.get_json()
    assert r.status_code == 200 and body["allOk"] is False
    assert [x["code"] for x in body["results"]] == ["04"] * 5
    assert "DEAL_YMD=202508" in calls[0] and calls[0].endswith("numOfRows=10")
    assert calls[2].endswith("numOfRows=1000")
    assert calls[3].endswith("DEAL_YMD=202508") and "pageNo" not in calls[3]  # 명세 그대로
    assert "RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev" in calls[4]
    assert public_data.api_status["errorCount"] == errors_before  # 진단 호출은 상태·캐시에 안 남음
    assert API_KEY not in r.get_data(as_text=True)
    assert client.post("/api/status/rtms/probe").status_code == 429  # 30초 제한
    monkeypatch.setattr(app_module, "_last_probe", [0.0])
    assert client.post("/api/status/rtms/probe?ym=2025-8").status_code == 400
