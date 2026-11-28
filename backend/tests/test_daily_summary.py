from datetime import datetime

import pytest

import alerts
import scheduler
from services import public_data
from test_alerts import TOKEN, _tx, tg  # noqa: F401  (tg fixture)

APT = {"name": "테스트단지", "search_names": ["테스트"], "lawd_cd": "99999"}
DEALS = [_tx("2026-10-01"), _tx("2026-11-01", 130000, "9")]


@pytest.fixture
def one_apt(tg, monkeypatch):
    monkeypatch.setitem(scheduler.APARTMENTS, "t", APT)
    alerts.enable("t", "테스트단지", DEALS)
    state = {"deals": list(DEALS), "api": "ok"}

    def fake_get(apt, months=24, force_refresh=False, apt_id=""):
        key = "okCount" if state["api"] == "ok" else "errorCount"
        public_data.api_status[key] += 1
        return state["deals"]

    monkeypatch.setattr(public_data, "get_transactions", fake_get)
    return state


NOW = datetime(2026, 11, 28, 10, 30, tzinfo=scheduler.KST)


def test_nothing_new_says_so(tg, one_apt):
    scheduler.run_alerts(NOW)
    assert tg["sent"][-1] == "📭 오늘은 새 실거래가 없었어요\n확인한 단지: 테스트단지"


def test_new_deal_sends_only_the_deal(tg, one_apt):
    one_apt["deals"] = DEALS + [_tx("2026-11-20", 140000, "12")]
    scheduler.run_alerts(NOW)
    assert tg["sent"][-1].startswith("🏠 테스트단지 새 실거래")
    assert not any(m.startswith("📭") for m in tg["sent"])


def test_api_down_says_not_fetched(tg, one_apt):
    one_apt["api"] = "error"
    scheduler.run_alerts(NOW)
    assert tg["sent"][-1].startswith("⚠️ 오늘은 실거래 정보를 받아오지 못했어요")
    assert "테스트단지" in tg["sent"][-1]
