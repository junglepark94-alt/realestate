from datetime import datetime

import cache
import scheduler
from services import public_data as pd
from test_alerts import tg  # noqa: F401  (tg fixture)
from test_public_data import FakeAPI, _months_ago, _xml

NOW = datetime(2026, 11, 29, 14, 30, tzinfo=scheduler.KST)
ERROR = _xml([], code="04")


def _down(monkeypatch):
    monkeypatch.setattr(pd.requests, "get", FakeAPI(pages={(_months_ago(0)[0], 1): ERROR}))
    try:
        pd._fetch_month("11380", _months_ago(0)[0])
    except pd.RtmsApiError:
        pass
    assert cache.read_json(pd.RTMS_DOWN_KEY)["code"] == "04"


def test_no_outage_no_probe(tg, monkeypatch):
    api = FakeAPI()
    monkeypatch.setattr(pd.requests, "get", api)
    assert scheduler.check_rtms_recovery(NOW) is False
    assert api.calls == [] and tg["sent"] == []


def test_still_down_stays_quiet(tg, monkeypatch):
    _down(monkeypatch)
    monkeypatch.setattr(pd.requests, "get", lambda url, **kw: type("R", (), {
        "status_code": 200, "content": ERROR.encode()})())
    assert scheduler.check_rtms_recovery(NOW) is False
    assert tg["sent"] == [] and cache.read_json(pd.RTMS_DOWN_KEY)


def test_recovery_sends_once(tg, monkeypatch):
    _down(monkeypatch)
    monkeypatch.setattr(pd.requests, "get", lambda url, **kw: type("R", (), {
        "status_code": 200, "content": _xml([]).encode()})())
    assert scheduler.check_rtms_recovery(NOW) is True
    assert tg["sent"][-1].startswith("✅ 국토부 실거래 API가 복구됐어요")
    assert "복구 11/29 14:30" in tg["sent"][-1]
    assert cache.read_json(pd.RTMS_DOWN_KEY) is None
    assert scheduler.check_rtms_recovery(NOW) is False and len(tg["sent"]) == 1


def test_send_failure_retries_later(tg, monkeypatch):
    _down(monkeypatch)
    monkeypatch.setattr(pd.requests, "get", lambda url, **kw: type("R", (), {
        "status_code": 200, "content": _xml([]).encode()})())
    tg["fail"] = True
    assert scheduler.check_rtms_recovery(NOW) is False
    assert cache.read_json(pd.RTMS_DOWN_KEY)  # 장애 기록 유지 → 다음에 다시 시도
