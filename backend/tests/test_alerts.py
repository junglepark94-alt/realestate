import logging
from datetime import date

import pytest

import alerts

TOKEN = "123456:SECRET-TOKEN"


def _tx(d, price=120000, floor="5", area=84.9):
    return {"date": d, "price": price, "floor": floor, "area": area}


BASE = [_tx("2026-09-01"), _tx("2026-10-01", 125000, "8"), _tx("2025-01-01", 100000, "3", 59.5)]


@pytest.fixture
def tg(monkeypatch):
    """Configure Telegram and capture sent texts. tg['fail'] = True makes sends fail."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    state = {"sent": [], "fail": False}

    def post(url, json=None, timeout=None):
        if state["fail"]:
            raise ConnectionError(f"failed to reach {url}")
        assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
        assert json["chat_id"] == "999"
        state["sent"].append(json["text"])

        class R:
            def raise_for_status(self):
                pass
        return R()

    monkeypatch.setattr(alerts.requests, "post", post)
    return state


def test_not_configured(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert alerts.is_configured() is False
    assert alerts.check("t", "테스트단지", BASE)["sent"] is False


def test_area_label():
    assert alerts.area_label(84.9) == "113㎡(34평)"
    assert alerts.area_label(59.5) == "80㎡(24평)"
    assert alerts.area_label(0) == ""


def test_enable_baselines_and_confirms(tg):
    alerts.enable("t", "테스트단지", BASE)
    assert tg["sent"] == ["🔔 테스트단지 실거래 알림을 켰어요"]
    assert alerts.enabled_ids() == ["t"]
    r = alerts.check("t", "테스트단지", BASE)
    assert r["new"] == [] and len(tg["sent"]) == 1


def test_new_deal_message(tg):
    alerts.enable("t", "테스트단지", BASE)
    new = _tx("2026-11-13", 134000, "12", 84.9)
    r = alerts.check("t", "테스트단지", BASE + [new])
    assert r["new"] == [new] and r["sent"] is True
    assert tg["sent"][-1] == "🏠 테스트단지 새 실거래\n26.11.13 · 113㎡(34평) · 12층 · 13.4억"
    alerts.check("t", "테스트단지", BASE + [new])
    assert len(tg["sent"]) == 2  # 같은 거래는 다시 안 보냄


def test_identical_twin_deals(tg):
    alerts.enable("t", "테스트단지", BASE)
    twin = _tx("2026-11-20", 130000, "7")
    r = alerts.check("t", "테스트단지", BASE + [twin, dict(twin)])
    assert len(r["new"]) == 2
    assert tg["sent"][-1].count("26.11.20") == 2


def test_cancelled_recent_only(tg):
    alerts.enable("t", "테스트단지", BASE)
    remaining = [BASE[0]]  # 2026-10-01(최근)과 2025-01-01(오래됨)이 사라짐
    r = alerts.check("t", "테스트단지", remaining, today=date(2026, 11, 27))
    assert r["cancelled"] == [BASE[1]]
    assert tg["sent"][-1] == "❌ 테스트단지 해제된 거래\n26.10.01 · 113㎡(34평) · 8층 · 12.5억"
    assert alerts.check("t", "테스트단지", remaining, today=date(2026, 11, 27))["cancelled"] == []


def test_empty_list_skips(tg):
    alerts.enable("t", "테스트단지", BASE)
    r = alerts.check("t", "테스트단지", [])
    assert r["cancelled"] == [] and len(tg["sent"]) == 1
    assert alerts.check("t", "테스트단지", BASE)["new"] == []  # 본 것 유지


def test_send_failure_retries_next_time(tg):
    alerts.enable("t", "테스트단지", BASE)
    new = _tx("2026-11-13", 134000, "12")
    tg["fail"] = True
    assert alerts.check("t", "테스트단지", BASE + [new])["sent"] is False
    tg["fail"] = False
    r = alerts.check("t", "테스트단지", BASE + [new])
    assert r["new"] == [new] and r["sent"] is True


def test_enable_send_failure_does_not_enable(tg):
    tg["fail"] = True
    with pytest.raises(alerts.AlertSendError):
        alerts.enable("t", "테스트단지", BASE)
    assert alerts.enabled_ids() == []


def test_disable(tg):
    alerts.enable("t", "테스트단지", BASE)
    alerts.disable("t")
    assert alerts.enabled_ids() == []
    assert alerts.check("t", "테스트단지", BASE + [_tx("2026-11-13")])["sent"] is False


def test_token_redacted(tg, caplog):
    tg["fail"] = True
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(alerts.AlertSendError) as e:
            alerts.send_telegram("hi")
    assert TOKEN not in str(e.value)
    assert TOKEN not in caplog.text


def test_direct_deal_marked_and_key_unchanged(tg):
    alerts.enable("t", "테스트단지", BASE)
    direct = dict(_tx("2026-11-20", 90000, "3"), dealType="직거래")
    alerts.check("t", "테스트단지", BASE + [direct])
    assert tg["sent"][-1].endswith("26.11.20 · 113㎡(34평) · 3층 · 9.0억 · 직거래")
    # 거래 구분이 생겨도 같은 거래로 본다 (업그레이드 후 중복 알림 없음)
    upgraded = [dict(t, dealType="중개거래") for t in BASE] + [direct]
    assert alerts.check("t", "테스트단지", upgraded)["new"] == []


def test_price_correction(tg):
    alerts.enable("t", "테스트단지", BASE)
    fixed = _tx("2026-10-01", 128000, "8")  # BASE[1]의 가격만 정정
    r = alerts.check("t", "테스트단지", [BASE[0], fixed, BASE[2]], today=date(2026, 11, 27))
    assert r["new"] == [] and r["cancelled"] == []
    assert r["corrected"] == [{"before": BASE[1], "after": fixed}]
    assert tg["sent"][-1] == (
        "✏️ 테스트단지 정정된 거래\n"
        "26.10.01 · 113㎡(34평) · 8층 · 12.5억\n"
        "→ 26.10.01 · 113㎡(34평) · 8층 · 12.8억"
    )
    assert len(tg["sent"]) == 2  # 해제·새 거래 메시지는 따로 안 옴


def test_old_month_deals_are_silent(tg):
    # 지난달 이전에 계약된 거래는 새 거래·정정·해제 모두 알리지 않는다
    alerts.enable("t", "테스트단지", BASE)
    fixed = _tx("2025-01-01", 100000, "4", 59.5)  # 옛 거래의 층 정정
    late = _tx("2026-09-15", 110000, "2")  # 늦게 잡힌 9월 거래 (오늘 11월 기준 지난달 이전)
    r = alerts.check("t", "테스트단지", [BASE[1], fixed, late], today=date(2026, 11, 27))
    assert r == {"new": [], "corrected": [], "cancelled": [], "sent": False}
    assert len(tg["sent"]) == 1
    # 다음에 같은 거래가 그대로면 아무 일 없음 (본 것으로 갱신됨)
    assert alerts.check("t", "테스트단지", [BASE[1], fixed, late], today=date(2026, 11, 27))["sent"] is False


def test_alert_cutoff_is_first_of_last_month():
    assert alerts.alert_cutoff(date(2026, 11, 30)) == "2026-10-01"
    assert alerts.alert_cutoff(date(2027, 1, 5)) == "2026-12-01"


def test_two_fields_changed_is_cancel_plus_new(tg):
    alerts.enable("t", "테스트단지", BASE)
    other = _tx("2026-10-01", 140000, "15")  # 가격·층 둘 다 다름 → 다른 거래
    r = alerts.check("t", "테스트단지", [BASE[0], other, BASE[2]], today=date(2026, 11, 27))
    assert r["corrected"] == []
    assert r["cancelled"] == [BASE[1]] and r["new"] == [other]
    assert tg["sent"][-2].startswith("🏠") and tg["sent"][-1].startswith("❌")


def test_correction_and_new_deal_together(tg):
    alerts.enable("t", "테스트단지", BASE)
    fixed = _tx("2026-10-01", 125000, "9")  # BASE[1] 층 정정
    fresh = _tx("2026-11-20", 131000, "11")
    r = alerts.check("t", "테스트단지", [BASE[0], fixed, BASE[2], fresh], today=date(2026, 11, 27))
    assert r["corrected"] == [{"before": BASE[1], "after": fixed}]
    assert r["new"] == [fresh] and r["cancelled"] == []
    assert tg["sent"][-2].startswith("🏠") and tg["sent"][-1].startswith("✏️")


def test_filter_change_drops_deals_silently(tg):
    # 단지 필터가 바뀌어 빠진 거래(예: 이름이 비슷한 다른 단지)는 해제로 알리지 않는다
    alerts.enable("t", "테스트단지", BASE)
    r = alerts.check("t", "테스트단지", [BASE[0], BASE[2]], today=date(2026, 11, 27), filters="new")
    assert r["cancelled"] == [] and r["corrected"] == [] and len(tg["sent"]) == 1
    # 그다음부터는 평소처럼 해제를 알린다
    alerts.check("t", "테스트단지", [BASE[0], BASE[1], BASE[2]], today=date(2026, 11, 27), filters="new")
    r = alerts.check("t", "테스트단지", [BASE[0], BASE[2]], today=date(2026, 11, 27), filters="new")
    assert r["cancelled"] == [BASE[1]]
