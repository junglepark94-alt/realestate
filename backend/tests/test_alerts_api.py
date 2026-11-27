import pytest

import alerts
import apartments
import app as app_module
import config
import scheduler
from services import public_data
from test_alerts import TOKEN

APT = "eph-susaek-ecoforet"
BASE = [{"date": "2026-09-01", "price": 120000, "floor": "5", "area": 84.9}]


@pytest.fixture
def client():
    return app_module.app.test_client()


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    out = {"texts": [], "fail": False}

    def post(url, json=None, timeout=None):
        if out["fail"]:
            raise ConnectionError("nope")
        out["texts"].append(json["text"])

        class R:
            def raise_for_status(self):
                pass
        return R()

    monkeypatch.setattr(alerts.requests, "post", post)
    monkeypatch.setattr(app_module, "get_transactions", lambda apt, months, apt_id: list(BASE))
    return out


def test_alerts_get_reports_configured(client, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert client.get("/api/alerts").get_json() == {"configured": False, "ids": []}
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    assert client.get("/api/alerts").get_json()["configured"] is True


def test_put_requires_config_400(client, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    r = client.put(f"/api/alerts/{APT}")
    assert r.status_code == 400 and r.get_json()["error"] == "텔레그램 설정이 필요해요"


def test_put_send_failure_502(client, sent):
    sent["fail"] = True
    r = client.put(f"/api/alerts/{APT}")
    assert r.status_code == 502 and r.get_json()["error"] == "텔레그램 설정을 확인해 주세요"
    assert TOKEN not in r.get_data(as_text=True)
    assert client.get("/api/alerts").get_json()["ids"] == []


def test_put_and_delete(client, sent):
    r = client.put(f"/api/alerts/{APT}")
    assert r.status_code == 200 and r.get_json()["ids"] == [APT]
    assert sent["texts"] == ["🔔 e편한세상수색에코포레 실거래 알림을 켰어요"]
    assert client.get("/api/alerts").get_json()["ids"] == [APT]
    assert client.delete(f"/api/alerts/{APT}").get_json()["ids"] == []


def test_put_unknown_404(client, sent):
    assert client.put("/api/alerts/nope").status_code == 404


def test_refresh_triggers_check(client, sent, monkeypatch):
    client.put(f"/api/alerts/{APT}")
    new = {"date": "2026-11-13", "price": 134000, "floor": "12", "area": 84.9}
    monkeypatch.setattr(public_data, "get_transactions", lambda *a, **k: BASE + [new])
    scheduler._refresh_transactions(APT)
    assert sent["texts"][-1] == "🏠 e편한세상수색에코포레 새 실거래\n26.11.13 · 113㎡(34평) · 12층 · 13.4억"


def test_removing_custom_apartment_disables_alert(client, sent):
    cfg = {"name": "테스트단지", "dong": "동", "gu": "구", "lawd_cd": "99999", "complex_no": "777",
           "search_names": ["테스트단지"], "search_dong": "동", "info": {}, "custom": True}
    apartments.add_custom("naver-777", cfg)
    try:
        assert client.put("/api/alerts/naver-777").status_code == 200
        apartments.remove_custom("naver-777")
        assert "naver-777" not in alerts.enabled_ids()
    finally:
        config.APARTMENTS.pop("naver-777", None)


def test_test_alert_sends_latest_deal(client, sent, monkeypatch):
    monkeypatch.setattr(app_module, "_last_test_alert", {})
    deals = BASE + [{"date": "2026-11-13", "price": 134000, "floor": "12", "area": 84.9}]
    monkeypatch.setattr(app_module, "get_transactions", lambda apt, months, apt_id: deals)
    client.put(f"/api/alerts/{APT}")
    r = client.post(f"/api/alerts/{APT}/test")
    assert r.status_code == 200
    assert sent["texts"][-1] == (
        "🧪 테스트 알림 (실제 새 거래 아님)\n"
        "🏠 e편한세상수색에코포레 새 실거래\n"
        "26.11.13 · 113㎡(34평) · 12층 · 13.4억"
    )
    # 1분 안에 다시 누르면 거절 (텔레그램 도배 방지)
    r = client.post(f"/api/alerts/{APT}/test")
    assert r.status_code == 429 and len(sent["texts"]) == 2


def test_test_alert_requires_alert_on(client, sent, monkeypatch):
    monkeypatch.setattr(app_module, "_last_test_alert", {})
    r = client.post(f"/api/alerts/{APT}/test")
    assert r.status_code == 400 and sent["texts"] == []


def test_test_alert_no_deals(client, sent, monkeypatch):
    monkeypatch.setattr(app_module, "_last_test_alert", {})
    client.put(f"/api/alerts/{APT}")
    monkeypatch.setattr(app_module, "get_transactions", lambda apt, months, apt_id: [])
    r = client.post(f"/api/alerts/{APT}/test")
    assert r.status_code == 404 and len(sent["texts"]) == 1
