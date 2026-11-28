from datetime import datetime

import pytest

from dateutil.relativedelta import relativedelta

import cache
from conftest import API_KEY
from services import public_data as pd

APT = {
    "lawd_cd": "99999",  # config에 없는 구 → 이 단지만으로 필터가 정해짐
    "search_names": ["테스트힐", "테스트 힐"],
}


def _item(name="테스트힐", ym=(2026, 1), day=5, price="100,000", area="84.9", **extra):
    fields = dict(aptNm=name, dealAmount=price, dealYear=str(ym[0]), dealMonth=str(ym[1]),
                  dealDay=str(day), excluUseAr=area, floor="7", umdNm="테스트동", buildYear="2010")
    fields.update(extra)
    return "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in fields.items()) + "</item>"


def _xml(items, total=None, code="000"):
    total = len(items) if total is None else total
    return (f"<response><header><resultCode>{code}</resultCode><resultMsg>MSG</resultMsg></header>"
            f"<body><items>{''.join(items)}</items><totalCount>{total}</totalCount></body></response>")


class FakeAPI:
    """Stands in for requests.get. pages: {(ymd, pageNo): xml}; default = empty month."""

    def __init__(self, pages=None, fail=False):
        self.pages = pages or {}
        self.fail = fail
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append(url)
        if self.fail:
            raise ConnectionError(f"boom {url}")
        ymd = url.split("DEAL_YMD=")[1].split("&")[0]
        page = int(url.split("pageNo=")[1].split("&")[0])
        body = self.pages.get((ymd, page), _xml([]))

        class Resp:
            content = body.encode()

            def raise_for_status(self):
                pass
        return Resp()


def _months_ago(i):
    d = datetime.now() - relativedelta(months=i)
    return d.strftime("%Y%m"), (d.year, d.month)


def _month_str(ym):
    return f"{ym[0]}-{ym[1]:02d}"


def test_pagination_follows_total_count(monkeypatch):
    ymd, ym = _months_ago(0)
    api = FakeAPI({
        (ymd, 1): _xml([_item(ym=ym)] * 1000, total=1500),
        (ymd, 2): _xml([_item(ym=ym)] * 500, total=1500),
    })
    monkeypatch.setattr(pd.requests, "get", api)
    assert len(pd._fetch_month("99999", ymd)) == 1500
    assert len(api.calls) == 2


def test_name_matching_and_cancelled_deals(monkeypatch):
    ymd, ym = _months_ago(0)
    api = FakeAPI({(ymd, 1): _xml([
        _item("테스트힐", ym=ym),
        _item("테스트 힐 2단지", ym=ym),
        _item("다른아파트", ym=ym),
        _item("테스트힐", ym=ym, cdealType="O"),  # 해제(취소)된 거래
    ])})
    monkeypatch.setattr(pd.requests, "get", api)
    txs = pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")
    assert [t["aptName"] for t in txs] == ["테스트힐", "테스트 힐 2단지"]
    assert txs[0]["price"] == 100000 and txs[0]["area"] == 84.9
    assert txs[0]["date"] == f"{_month_str(ym)}-05"


def test_dong_and_build_year_filters(monkeypatch):
    ymd, ym = _months_ago(0)
    api = FakeAPI({(ymd, 1): _xml([
        _item(ym=ym, umdNm="테스트동", buildYear="2010"),
        _item(ym=ym, umdNm="옆동", buildYear="2010"),
        _item(ym=ym, umdNm="테스트동", buildYear="1999"),
    ])})
    monkeypatch.setattr(pd.requests, "get", api)
    apt = {**APT, "search_dong": "테스트동", "search_build_year": "2010"}
    assert len(pd.get_transactions(apt, months=1, force_refresh=True, apt_id="t")) == 1


def test_bad_area_does_not_break(monkeypatch):
    ymd, ym = _months_ago(0)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml([_item(ym=ym, area="")])}))
    assert pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")[0]["area"] == 0.0


def test_settled_months_are_not_refetched(monkeypatch):
    api = FakeAPI()
    monkeypatch.setattr(pd.requests, "get", api)
    pd.get_transactions(APT, months=6, force_refresh=True, apt_id="t")
    assert len(api.calls) == 6
    api.calls.clear()
    # 1시간 안에 다시 갱신하면 최근 달도 캐시 사용
    pd.get_transactions(APT, months=6, force_refresh=True, apt_id="t")
    assert api.calls == []
    # 최근 달 캐시가 오래되면 최근 RECENT_MONTHS개월만 다시 받음
    monkeypatch.setattr(pd, "MONTH_REFRESH_TTL", pd.timedelta(0))
    pd.get_transactions(APT, months=6, force_refresh=True, apt_id="t")
    assert len(api.calls) == pd.RECENT_MONTHS


def test_apartments_in_same_district_share_month_cache(monkeypatch):
    api = FakeAPI()
    monkeypatch.setattr(pd.requests, "get", api)
    other = {"lawd_cd": "99999", "search_names": ["옆단지"]}
    monkeypatch.setattr(pd, "APARTMENTS", {"t": APT, "o": other})
    pd.get_transactions(APT, months=3, force_refresh=True, apt_id="t")
    pd.get_transactions(other, months=3, force_refresh=True, apt_id="o")
    assert len(api.calls) == 3  # 두 번째 단지는 API를 다시 부르지 않음


def test_total_outage_keeps_old_cache(monkeypatch):
    ymd, ym = _months_ago(0)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml([_item(ym=ym)])}))
    assert len(pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")) == 1
    for f in cache.CACHE_DIR.glob("rtms_*"):  # 구·월 캐시도 없다고 가정
        f.unlink()
    monkeypatch.setattr(pd.requests, "get", FakeAPI(fail=True))
    assert len(pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")) == 1
    assert len(cache.read_json("transactions_t_1")["data"]) == 1


def test_failed_month_falls_back_to_stale_month_cache(monkeypatch):
    ymd, ym = _months_ago(0)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml([_item(ym=ym)])}))
    pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")
    monkeypatch.setattr(pd, "MONTH_REFRESH_TTL", pd.timedelta(0))
    monkeypatch.setattr(pd.requests, "get", FakeAPI(fail=True))
    assert len(pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")) == 1


def test_partial_failure_fills_month_from_old_cache(monkeypatch):
    (ymd0, ym0), (ymd1, ym1) = _months_ago(0), _months_ago(1)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({
        (ymd0, 1): _xml([_item(ym=ym0)]), (ymd1, 1): _xml([_item(ym=ym1)]),
    }))
    pd.get_transactions(APT, months=2, force_refresh=True, apt_id="t")
    for f in cache.CACHE_DIR.glob(f"rtms_*_{ymd1}_*"):  # 이 달은 구·월 캐시도 없음
        f.unlink()

    class Partial(FakeAPI):
        def __call__(self, url, **kw):
            if f"DEAL_YMD={ymd1}" in url:
                raise ConnectionError("down")
            return super().__call__(url, **kw)

    monkeypatch.setattr(pd, "MONTH_REFRESH_TTL", pd.timedelta(0))
    monkeypatch.setattr(pd.requests, "get", Partial({(ymd0, 1): _xml([_item(ym=ym0), _item(ym=ym0, day=9)])}))
    txs = pd.get_transactions(APT, months=2, force_refresh=True, apt_id="t")
    assert sorted(t["dealMonth"] for t in txs) == [_month_str(ym1)] + [_month_str(ym0)] * 2


def test_api_error_code_raises(monkeypatch):
    ymd, _ = _months_ago(0)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml([], code="22")}))
    with pytest.raises(pd.RtmsApiError):
        pd._fetch_month("99999", ymd)
    assert pd.api_status["lastError"]["code"] == "22"


GATEWAY_ERROR = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"
                 "</errMsg><returnAuthMsg>한도 초과</returnAuthMsg><returnReasonCode>22</returnReasonCode>"
                 "</cmmMsgHeader></OpenAPI_ServiceResponse>")


def test_gateway_error_keeps_cached_deals(monkeypatch):
    # HTTP 200 + cmmMsgHeader 오류(한도 초과 등)가 와도 최근 달 거래를 0건으로 덮어쓰지 않는다
    ymd, ym = _months_ago(0)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml([_item(ym=ym), _item(ym=ym, day=9)])}))
    assert len(pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")) == 2

    monkeypatch.setattr(pd, "MONTH_REFRESH_TTL", pd.timedelta(0))
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): GATEWAY_ERROR}))
    assert len(pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")) == 2
    assert pd.api_status["lastError"]["code"] == "22"
    assert API_KEY not in str(pd.api_status)


def test_empty_district_month_keeps_cached(monkeypatch):
    # 정상 코드인데 구 전체가 0건으로 오면 이상한 응답 — 이전 값을 지킨다
    ymd, ym = _months_ago(0)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml([_item(ym=ym)])}))
    pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")
    monkeypatch.setattr(pd, "MONTH_REFRESH_TTL", pd.timedelta(0))
    monkeypatch.setattr(pd.requests, "get", FakeAPI({}))  # 모든 달 빈 정상 응답
    assert len(pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")) == 1


def test_build_year_filter_excludes_similar_name():
    cfg = {"lawd_cd": "99999", "search_names": ["힐스테이트녹번"], "search_build_year": "2019"}
    assert pd._matches({"aptNm": "힐스테이트녹번", "buildYear": "2019"}, cfg)
    assert not pd._matches({"aptNm": "힐스테이트녹번역", "buildYear": "2022"}, cfg)


def test_api_key_redacted():
    assert API_KEY not in pd._redact(f"https://x?serviceKey={API_KEY}&a=1")


def test_monthly_summary():
    txs = [{"dealMonth": "2025-02", "price": 100}, {"dealMonth": "2025-01", "price": 90},
           {"dealMonth": "2025-02", "price": 121}]
    assert pd.get_monthly_summary(txs) == [
        {"month": "2025-01", "avg": 90, "min": 90, "max": 90, "count": 1},
        {"month": "2025-02", "avg": 110, "min": 100, "max": 121, "count": 2},
    ]


def test_deal_type_carried(monkeypatch):
    ymd, ym = _months_ago(0)
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml([
        _item(ym=ym, dealingGbn="직거래"), _item(ym=ym, day=9, dealingGbn="중개거래")])}))
    txs = pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")
    assert sorted(t["dealType"] for t in txs) == ["중개거래", "직거래"]


def test_old_month_cache_without_deal_type_is_refetched(monkeypatch):
    # 직거래 표시 이전 형식의 구·월 캐시(dealingGbn 없음)는 지난 달이어도 다시 받는다
    ymd, ym = _months_ago(5)
    sig = pd._filters_signature(pd._district_configs(APT))
    cache.write_json(f"rtms_99999_{ymd}_{sig}", {"_cached_at": "2099-01-01T00:00:00+09:00",
                                                 "items": [{"aptNm": "테스트힐"}]})
    api = FakeAPI({(ymd, 1): _xml([_item(ym=ym, dealingGbn="직거래")])})
    monkeypatch.setattr(pd.requests, "get", api)
    txs = pd.get_transactions(APT, months=6, force_refresh=True, apt_id="t")
    assert any(f"DEAL_YMD={ymd}" in u for u in api.calls)
    assert [t["dealType"] for t in txs] == ["직거래"]


def test_filter_applies_to_cached_and_fallback_lists(monkeypatch):
    # 저장된 목록에 지금 필터와 안 맞는 거래가 있으면, API가 실패해도 화면에는 빼고 보여준다
    ymd, ym = _months_ago(0)
    mixed = [_item(ym=ym), _item(name="테스트힐역", ym=ym, day=9, buildYear="2022")]
    monkeypatch.setattr(pd.requests, "get", FakeAPI({(ymd, 1): _xml(mixed)}))
    assert len(pd.get_transactions(APT, months=1, force_refresh=True, apt_id="t")) == 2

    strict = dict(APT, search_build_year="2010")
    monkeypatch.setattr(pd.requests, "get", FakeAPI(fail=True))
    assert [t["aptName"] for t in pd.get_transactions(strict, months=1, apt_id="t")] == ["테스트힐"]
    assert [t["aptName"] for t in pd.get_transactions(strict, months=1, force_refresh=True, apt_id="t")] == ["테스트힐"]
