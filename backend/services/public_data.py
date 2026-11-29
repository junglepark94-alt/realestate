import os
import json
import hashlib
import re
import logging
import requests
import urllib3
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
from config import APARTMENTS, PUBLIC_DATA_API_KEY
import cache

# TLS verification is ON by default (data.go.kr has a valid cert). Set
# PUBLIC_DATA_VERIFY_SSL=0 only for local dev behind a self-signed proxy.
_VERIFY_SSL = os.environ.get("PUBLIC_DATA_VERIFY_SSL", "1") not in ("0", "false", "False")
if not _VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
logger = logging.getLogger(__name__)

BASE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade"
# Long TTL — scheduler refreshes daily, this is just a safety net
CACHE_TTL_TRANSACTIONS = timedelta(days=7)


PAGE_SIZE = 1000
MAX_PAGES = 10  # 10,000건/구/월 — 서울 어느 구도 넘지 않는 안전 상한


def _redact(msg) -> str:
    """Strip the API key from error text (requests errors include the full URL)."""
    text = str(msg)
    return text.replace(PUBLIC_DATA_API_KEY, "***") if PUBLIC_DATA_API_KEY else text


class RtmsApiError(Exception):
    """RTMS가 HTTP 200으로 오류를 돌려줌 (한도 초과·키 문제 등). 빈 달로 저장하면 안 된다."""


# 마지막 RTMS 응답 상태 (진단용, /api/status/rtms). 키는 절대 담지 않는다.
api_status = {"lastOkAt": None, "lastError": None, "okCount": 0, "errorCount": 0}


RTMS_DOWN_KEY = "rtms_down"  # 장애가 처음 보인 시각 — 복구 알림을 보낼 때까지 남는다


def _record_error(lawd_cd: str, deal_ymd: str, code: str, msg: str) -> None:
    api_status["errorCount"] += 1
    try:
        if cache.read_json(RTMS_DOWN_KEY) is None:
            cache.write_json(RTMS_DOWN_KEY, {
                "since": datetime.now().astimezone().isoformat(timespec="seconds"), "code": code,
            })
    except Exception as e:  # 상태 기록 실패가 실거래 조회를 막으면 안 된다
        logger.warning(f"[transactions] could not record RTMS outage: {type(e).__name__}")
    api_status["lastError"] = {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "lawdCd": lawd_cd, "ym": deal_ymd, "code": code, "msg": _redact(msg)[:200],
    }


def _fetch_page(lawd_cd: str, deal_ymd: str, page_no: int) -> tuple[list[dict], int]:
    """One page of RTMS results → (items, totalCount). Raises on any API error."""
    # serviceKey stays in the URL as-is: data.go.kr keys are often pre-encoded
    # and `params=` would double-encode them.
    url = (
        f"{BASE_URL}?serviceKey={PUBLIC_DATA_API_KEY}"
        f"&LAWD_CD={lawd_cd}&DEAL_YMD={deal_ymd}&pageNo={page_no}&numOfRows={PAGE_SIZE}"
    )
    try:
        resp = requests.get(url, timeout=10, verify=_VERIFY_SSL)
        resp.raise_for_status()
    except Exception as e:
        _record_error(lawd_cd, deal_ymd, "HTTP", f"{type(e).__name__}: {e}")
        raise
    soup = BeautifulSoup(resp.content, "xml")

    # 정상 응답: <header><resultCode>000</resultCode>. 게이트웨이 오류(한도 초과·키 만료 등)는
    # HTTP 200이어도 <cmmMsgHeader><returnReasonCode>로 오고 resultCode가 없다.
    result_code = soup.select_one("resultCode")
    code = result_code.text.strip() if result_code else ""
    if code not in ("00", "000"):
        reason = soup.select_one("returnReasonCode")
        msg = soup.select_one("returnAuthMsg") or soup.select_one("errMsg") or soup.select_one("resultMsg")
        code = code or (reason.text.strip() if reason else "unknown")
        text = msg.text.strip() if msg else resp.content[:120].decode("utf-8", "replace")
        # e.g. 22 = LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS (daily quota)
        logger.warning(f"[transactions] {lawd_cd} {deal_ymd} API error {code}: {_redact(text)}")
        _record_error(lawd_cd, deal_ymd, code, text)
        raise RtmsApiError(f"{code}: {_redact(text)}")

    items = [{tag.name: tag.text.strip() for tag in item.find_all()} for item in soup.select("item")]
    total = soup.select_one("totalCount")
    try:
        total_count = int(total.text) if total else len(items)
    except ValueError:
        total_count = len(items)
    api_status["okCount"] += 1
    api_status["lastOkAt"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return items, total_count


DEV_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"


def probe(lawd_cd: str, deal_ymd: str, rows: int | None, service: str = "basic") -> dict:
    """진단용 1회 호출: 캐시·상태 기록 없이 API 응답을 그대로 요약한다 (키는 담지 않음).

    rows=None이면 명세에 있는 파라미터(LAWD_CD, DEAL_YMD, serviceKey)만 보낸다.
    service="dev"면 상세 자료 서비스(RTMSDataSvcAptTradeDev)를 부른다."""
    base = DEV_URL if service == "dev" else BASE_URL
    url = f"{base}?serviceKey={PUBLIC_DATA_API_KEY}&LAWD_CD={lawd_cd}&DEAL_YMD={deal_ymd}"
    if rows is not None:
        url += f"&pageNo=1&numOfRows={rows}"
    out = {"service": service, "lawdCd": lawd_cd, "ym": deal_ymd, "rows": rows}
    started = datetime.now()
    try:
        resp = requests.get(url, timeout=15, verify=_VERIFY_SSL)
    except Exception as e:
        out.update(ok=False, error=_redact(f"{type(e).__name__}: {e}")[:200])
        return out
    out["ms"] = int((datetime.now() - started).total_seconds() * 1000)
    out["httpStatus"] = resp.status_code
    soup = BeautifulSoup(resp.content, "xml")

    def _text(*tags):
        for t in tags:
            el = soup.select_one(t)
            if el:
                return el.text.strip()
        return None

    out["code"] = _text("resultCode", "returnReasonCode")
    out["msg"] = _text("resultMsg", "returnAuthMsg", "errMsg")
    total = _text("totalCount")
    out["totalCount"] = int(total) if total and total.isdigit() else None
    out["items"] = len(soup.select("item"))
    out["ok"] = resp.status_code == 200 and out["code"] in ("00", "000")
    if out["code"] is None:
        out["body"] = _redact(resp.content[:300].decode("utf-8", "replace"))
    return out


def _fetch_month(lawd_cd: str, deal_ymd: str) -> list[dict]:
    """All trades in a 구 for one month, following pagination."""
    items, total = _fetch_page(lawd_cd, deal_ymd, 1)
    page_no = 1
    while len(items) < total and page_no < MAX_PAGES:
        page_no += 1
        more, _ = _fetch_page(lawd_cd, deal_ymd, page_no)
        if not more:
            break
        items.extend(more)
    return items


def _to_float(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


# --- 구·월 단위 원천 캐시 ---
# 여러 단지가 같은 구(lawd_cd)를 공유하므로 API 응답은 (구, 월) 단위로 캐시한다.
# 신고기한(30일)이 지난 달은 거의 바뀌지 않으므로 최근 RECENT_MONTHS개월만 다시 받는다.
RECENT_MONTHS = 3
MONTH_REFRESH_TTL = timedelta(hours=1)  # 같은 갱신 회차에서 같은 구를 다시 받지 않도록
_SLIM_FIELDS = (
    "aptNm", "umdNm", "buildYear", "dealAmount", "dealYear", "dealMonth",
    "dealDay", "excluUseAr", "floor", "cdealType", "dealingGbn",
)
# 캐시 형식이 바뀌면 올린다 (v2: 직거래/중개거래 구분 추가 → 지난 달도 한 번 다시 받음,
# v3: API 오류가 빈 달로 저장돼 있던 캐시를 버리고 한 번 다시 받음)
_MONTH_CACHE_VERSION = "v3"


def _matches(item: dict, cfg: dict) -> bool:
    if item.get("cdealType", "").strip() == "O":  # 해제(취소)된 거래
        return False
    if cfg.get("search_dong") and item.get("umdNm", "").strip() != cfg["search_dong"]:
        return False
    if cfg.get("search_build_year") and item.get("buildYear", "").strip() != cfg["search_build_year"]:
        return False
    apt_name = item.get("aptNm", "")
    return any(name in apt_name for name in cfg["search_names"])


def _district_configs(apt_config: dict) -> list[dict]:
    """All tracked apartments in the same 구 (so one cached month serves them all)."""
    lawd_cd = apt_config["lawd_cd"]
    cfgs = [a for a in list(APARTMENTS.values()) if a.get("lawd_cd") == lawd_cd]
    if apt_config not in cfgs:
        cfgs.append(apt_config)
    return cfgs


def _filters_signature(cfgs: list[dict]) -> str:
    """Changes when a 구's apartment filters change → stale month caches are ignored."""
    spec = sorted(
        json.dumps([sorted(c["search_names"]), c.get("search_dong"), c.get("search_build_year")],
                   ensure_ascii=False)
        for c in cfgs
    )
    return hashlib.sha1("|".join(spec).encode("utf-8")).hexdigest()[:8]


def _age(cached: dict) -> timedelta:
    try:
        at = datetime.fromisoformat(cached.get("_cached_at", "2000-01-01"))
        if at.tzinfo is None:
            at = at.astimezone()
        return datetime.now().astimezone() - at
    except (TypeError, ValueError):
        return timedelta.max


def _district_month(apt_config: dict, ymd: str, recent: bool) -> list[dict] | None:
    """Trades in this 구·월 for any tracked apartment (slim dicts), or None if unavailable."""
    cfgs = _district_configs(apt_config)
    lawd_cd = apt_config["lawd_cd"]
    key = f"rtms_{_MONTH_CACHE_VERSION}_{lawd_cd}_{ymd}_{_filters_signature(cfgs)}"
    cached = cache.read_json(key)
    if cached is not None and (not recent or _age(cached) < MONTH_REFRESH_TTL):
        return cached["items"]

    try:
        raw = _fetch_month(lawd_cd, ymd)
    except Exception as e:
        logger.warning(f"[transactions] {lawd_cd} {ymd} fetch failed: {_redact(e)}")
        return cached["items"] if cached is not None else None  # 실패 시 이전 값 사용

    if not raw and cached is not None and cached.get("raw", 0) > 0:
        # 구 전체 거래가 한 달 사이 0건이 될 수는 없다 — 이상한 응답으로 보고 이전 값을 지킨다
        logger.warning(f"[transactions] {lawd_cd} {ymd} came back empty — keeping cached month")
        return cached["items"]

    items = [
        {f: it.get(f, "") for f in _SLIM_FIELDS}
        for it in raw
        if any(_matches(it, c) for c in cfgs)
    ]
    cache.write_json(key, {
        "_cached_at": datetime.now().astimezone().isoformat(), "raw": len(raw), "items": items,
    })
    return items


def _old_tx_matches(tx: dict, cfg: dict) -> bool:
    """저장해 둔 거래가 지금 필터에도 맞는지 (동 정보는 저장하지 않아 이름·준공년도만 본다)."""
    if cfg.get("search_build_year") and tx.get("buildYear", "") != cfg["search_build_year"]:
        return False
    return any(name in tx.get("aptName", "") for name in cfg["search_names"])


def _to_transaction(item: dict) -> dict:
    deal_amount = item.get("dealAmount", "0").replace(",", "").strip()
    try:
        price = int(deal_amount)
    except ValueError:
        price = 0
    year = item.get("dealYear", "")
    month = item.get("dealMonth", "").zfill(2)
    return {
        "date": f"{year}-{month}-{item.get('dealDay', '').zfill(2)}",
        "price": price,
        "area": _to_float(item.get("excluUseAr")),
        "floor": item.get("floor", ""),
        "buildYear": item.get("buildYear", ""),
        "aptName": item.get("aptNm", ""),
        "dealMonth": f"{year}-{month}",
        "dealType": item.get("dealingGbn", "").strip(),  # "중개거래" | "직거래" | ""
    }


def get_transactions(apt_config: dict, months: int = 12, force_refresh: bool = False, apt_id: str = "") -> list[dict]:
    apt_name_key = apt_id or apt_config["search_names"][0].replace(" ", "")
    cache_key = f"transactions_{apt_name_key}_{months}"
    old = cache.read_json(cache_key)

    # Return cache unless forced
    if not force_refresh and old and _age(old) < CACHE_TTL_TRANSACTIONS:
        logger.info(f"[transactions] Cache hit for {apt_name_key} ({len(old['data'])} items)")
        # 필터가 바뀐 뒤에도(예: 준공년도 추가) 저장된 목록에 남은 다른 단지 거래는 뺀다
        return [t for t in old["data"] if _old_tx_matches(t, apt_config)]

    now = datetime.now()
    ymds = [(now - relativedelta(months=i)).strftime("%Y%m") for i in range(months)]

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(
            lambda i: _district_month(apt_config, ymds[i], recent=i < RECENT_MONTHS),
            range(months),
        ))

    old_data = [t for t in (old.get("data", []) if old else []) if _old_tx_matches(t, apt_config)]
    if all(r is None for r in results):
        # API 전체 장애(네트워크·SSL·키 만료 등): 빈 목록으로 기존 캐시를 덮어쓰지 않는다.
        logger.error(f"[transactions] All {months} months failed for {apt_name_key} — keeping old cache")
        return old_data

    all_items = []
    for ymd, items in zip(ymds, results):
        if items is None:
            # 이 달만 실패: 이전 결과에서 같은 달 거래를 가져와 빈 구멍을 막는다
            deal_month = f"{ymd[:4]}-{ymd[4:]}"
            all_items.extend(t for t in old_data if t.get("dealMonth") == deal_month)
            continue
        all_items.extend(_to_transaction(it) for it in items if _matches(it, apt_config))

    all_items.sort(key=lambda x: x["date"])

    cache.write_json(cache_key, {
        "_cached_at": datetime.now().astimezone().isoformat(),
        "data": all_items,
    })
    logger.info(f"[transactions] Refreshed & cached {len(all_items)} items for {apt_name_key}")
    return all_items


# --- 단지 추가: 실거래가 단지명 후보 ---
CANDIDATE_MONTHS = 12
MAX_CANDIDATES = 8


class TransactionsUnavailable(Exception):
    """RTMS API가 전부 실패해서 후보를 만들 수 없음."""


def _normalize_name(name: str) -> str:
    s = re.sub(r"\(.*?\)", "", name or "")
    s = re.sub(r"\s+", "", s).replace("아파트", "").lower()
    for suffix in ("단지", "차"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    return s


def _similar_names(a: str, b: str) -> bool:
    na, nb = _normalize_name(a), _normalize_name(b)
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    common = len(set(na) & set(nb))
    return common / min(len(set(na)), len(set(nb))) >= 0.6


def rank_name_candidates(items: list[dict], dong: str, build_year: str, naver_name: str) -> dict:
    """RTMS 원본 거래 → 같은 동의 단지명 후보와 자동 결정 여부."""
    groups: dict[tuple[str, str], int] = {}
    for it in items:
        if it.get("cdealType", "").strip() == "O" or it.get("umdNm", "").strip() != dong:
            continue
        key = (it.get("aptNm", "").strip(), it.get("buildYear", "").strip())
        groups[key] = groups.get(key, 0) + 1

    candidates = [
        {"name": name, "buildYear": year, "count": count, "similar": _similar_names(name, naver_name)}
        for (name, year), count in groups.items()
    ]
    candidates.sort(key=lambda c: (c["buildYear"] == build_year, c["similar"], c["count"]), reverse=True)
    candidates = candidates[:MAX_CANDIDATES]

    # 같은 동·같은 년도에 다른 단지가 흔하므로(재개발 단지 등), 이름이 비슷한 같은
    # 년도 후보가 하나라도 있으면 그것들로 자동 결정한다. 비슷하지 않은 이름은 다른 단지.
    selected = [c["name"] for c in candidates if c["buildYear"] == build_year and c["similar"]]
    return {"auto": bool(selected), "selected": selected, "candidates": candidates}


def find_name_candidates(lawd_cd: str, dong: str, build_year: str, naver_name: str) -> dict:
    """최근 12개월 RTMS 원본으로 후보 계산. 전부 실패하면 TransactionsUnavailable."""
    now = datetime.now()
    ymds = [(now - relativedelta(months=i)).strftime("%Y%m") for i in range(CANDIDATE_MONTHS)]

    def _safe(ymd):
        try:
            return _fetch_month(lawd_cd, ymd)
        except Exception as e:
            logger.warning(f"[candidates] {lawd_cd} {ymd} fetch failed: {_redact(e)}")
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_safe, ymds))
    if all(r is None for r in results):
        raise TransactionsUnavailable(lawd_cd)
    items = [it for r in results if r for it in r]
    return rank_name_candidates(items, dong, build_year, naver_name)


def get_monthly_summary(transactions: list[dict]) -> list[dict]:
    monthly: dict[str, list[int]] = {}
    for t in transactions:
        key = t["dealMonth"]
        monthly.setdefault(key, []).append(t["price"])

    summary = []
    for month, prices in sorted(monthly.items()):
        summary.append({
            "month": month,
            "avg": round(sum(prices) / len(prices)),
            "min": min(prices),
            "max": max(prices),
            "count": len(prices),
        })
    return summary
