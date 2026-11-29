import os
import hmac
import logging
import threading
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from config import APARTMENTS
from services.public_data import get_transactions, get_monthly_summary
from services.naver_land import (
    get_complex_info, get_listings_with_meta, save_listings_cache, search_complexes,
)
from services.public_data import find_name_candidates, TransactionsUnavailable
import apartments as apartments_store
import time
import cache

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

# Upper bound for the user-supplied `months` query param so a crafted request
# (e.g. ?months=1000000) can't fan out into a huge range / external-API storm.
MAX_MONTHS = 36

STATIC_DIR = Path(__file__).parent / "static"

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")
# Same-origin in prod (Flask serves the built frontend) and in dev (Vite proxies
# /api), so CORS is only needed for explicit cross-origin use. Restrict via
# ALLOWED_ORIGINS (comma-separated) in production; defaults to "*".
_allowed_origins = os.environ.get("ALLOWED_ORIGINS", "*").strip()
_origins = "*" if _allowed_origins in ("", "*") else [o.strip() for o in _allowed_origins.split(",")]
CORS(app, resources={r"/api/*": {"origins": _origins}})


def _recent_deal_price(apt_id):
    """Latest 매매 실거래가 (만원) from cache only — no live fetch.

    Returns the most recent transaction's price across all area types, or None
    if no transaction cache yet. Used to flag budget-friendly apartments in the
    selector tabs.
    """
    for months in (24, 12):
        c = cache.read_json(f"transactions_{apt_id}_{months}")
        data = c.get("data") if c else None
        if data:
            return data[-1].get("price")  # data is sorted ascending by date
    return None


def _apartment_payload(apt_id, apt):
    try:
        info = get_complex_info(apt_id)
    except Exception as e:
        logging.error(f"get_complex_info({apt_id}) failed: {e}")
        info = None
    return {
        "id": apt_id,
        "name": apt["name"],
        "dong": apt["dong"],
        "gu": apt["gu"],
        "complexNo": apt.get("complex_no"),
        "hiddenAreaTypes": apt.get("hidden_area_types", []),
        "recentPrice": _recent_deal_price(apt_id),
        "naverInfo": info,
        "custom": bool(apt.get("custom")),
        "photoUrl": apt.get("photo_url"),
    }


@app.route("/api/apartments")
def apartments():
    return jsonify([_apartment_payload(i, a) for i, a in list(APARTMENTS.items())])


# --- 화면에서 단지 추가 ---
# 검색 결과를 잠시 보관해 두고 candidates/추가 때 다시 쓴다. 단지 정보는 클라이언트가
# 보낸 값이 아니라 서버가 네이버에서 받은 값만 쓴다 (임의 lawd_cd 등 방지).
SEARCH_TTL = 600  # seconds
_recent_search: dict[str, tuple[float, dict]] = {}
_search_lock = threading.Lock()


def _remember_search(results):
    expires = time.time() + SEARCH_TTL
    with _search_lock:
        for r in results:
            _recent_search[r["complexNo"]] = (expires, r)


class _SearchFailed(Exception):
    pass


def _lookup_complex(complex_no, query):
    """Search item by complexNo: recent search first, else search `query` again.

    Raises _SearchFailed when that re-search itself fails (Naver down)."""
    with _search_lock:
        hit = _recent_search.get(str(complex_no))
    if hit and hit[0] > time.time():
        return hit[1]
    if not query or len(query.strip()) < 2:
        return None
    try:
        results = search_complexes(query)
    except Exception as e:
        logging.error(f"re-search for {complex_no} failed: {e}")
        raise _SearchFailed() from e
    _remember_search(results)
    return next((r for r in results if r["complexNo"] == str(complex_no)), None)


@app.route("/api/apartments/search")
def search_apartments():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify({"error": "검색어를 2자 이상 입력해 주세요"}), 400
    try:
        results = search_complexes(q)
    except Exception as e:
        logging.error(f"search_complexes({q}) failed: {e}")
        return jsonify({"error": "잠시 뒤 다시 시도해 주세요"}), 503
    _remember_search(results)
    return jsonify({"results": [
        {**r, "existingId": apartments_store.find_by_complex_no(r["complexNo"])} for r in results
    ]})


@app.route("/api/apartments/limits")
def apartment_limits():
    """화면에서 추가한 단지 수와 상한 (하루 한도는 없음, 전체 개수만 제한)."""
    return jsonify({"custom": apartments_store.custom_count(), "max": apartments_store.MAX_CUSTOM})


@app.route("/api/apartments/candidates", methods=["POST"])
def apartment_candidates():
    body = request.get_json(silent=True) or {}
    complex_no = str(body.get("complexNo", ""))
    existing = apartments_store.find_by_complex_no(complex_no)
    if existing:
        return jsonify({"existingId": existing})
    try:
        item = _lookup_complex(complex_no, body.get("query"))
    except _SearchFailed:
        return jsonify({"error": "잠시 뒤 다시 시도해 주세요"}), 503
    if not item:
        return jsonify({"error": "단지를 찾을 수 없어요. 다시 검색해 주세요"}), 400
    try:
        r = find_name_candidates(item["lawdCd"], item["dong"], item["moveinYm"][:4], item["name"])
    except TransactionsUnavailable:
        return jsonify({"error": "잠시 뒤 다시 시도해 주세요"}), 503
    return jsonify({"complex": item, **r})


@app.route("/api/apartments", methods=["POST"])
def add_apartment():
    body = request.get_json(silent=True) or {}
    complex_no = str(body.get("complexNo", ""))
    existing = apartments_store.find_by_complex_no(complex_no)
    if existing:
        return jsonify({"apartment": _apartment_payload(existing, APARTMENTS[existing]),
                        "refresh": None, "note": None})
    try:
        item = _lookup_complex(complex_no, body.get("query"))
    except _SearchFailed:
        return jsonify({"error": "잠시 뒤 다시 시도해 주세요"}), 503
    if not item:
        return jsonify({"error": "단지를 찾을 수 없어요. 다시 검색해 주세요"}), 400
    search_names = [n for n in (body.get("searchNames") or []) if isinstance(n, str) and n.strip()]
    # 필터 값은 문자열로만 저장 (숫자가 들어가면 RTMS 문자열과 비교가 항상 틀려 거래가 0건이 됨)
    build_year = body.get("buildYear")
    build_year = str(build_year).strip() if build_year not in (None, "") else None
    search_names = [n.strip() for n in search_names]
    apt_id, cfg = apartments_store.make_config(item, search_names or None, build_year or None)
    try:
        apt_id = apartments_store.add_custom(apt_id, cfg)
    except apartments_store.LimitReached:
        return jsonify({"error": "추가할 수 있는 단지는 최대 20개예요"}), 409

    import scheduler
    refresh = scheduler.start_manual_refresh(apt_id)
    note = None
    if not search_names:
        note = "실거래가 이름을 못 찾았어요 — 거래가 생기면 표시돼요"
    elif refresh not in ("started", "running"):
        note = "06:00 갱신 때 채워져요"
    return jsonify({"apartment": _apartment_payload(apt_id, APARTMENTS[apt_id]),
                    "refresh": refresh, "note": note}), 201


@app.route("/api/apartments/<apt_id>", methods=["DELETE"])
def delete_apartment(apt_id):
    try:
        apartments_store.remove_custom(apt_id)
    except KeyError:
        return jsonify({"error": "아파트를 찾을 수 없습니다"}), 404
    except apartments_store.NotCustom:
        return jsonify({"error": "기본 단지는 삭제할 수 없어요"}), 403
    return jsonify({"ok": True})


@app.route("/api/transactions/<apt_id>")
def transactions(apt_id):
    apt = APARTMENTS.get(apt_id)
    if not apt:
        return jsonify({"error": "아파트를 찾을 수 없습니다"}), 404

    months = request.args.get("months", 12, type=int)
    months = max(1, min(months or 12, MAX_MONTHS))
    try:
        data = get_transactions(apt, months, apt_id=apt_id)
        summary = get_monthly_summary(data)
    except Exception as e:
        # Don't echo the exception: request errors carry the API URL + key.
        logging.error(f"get_transactions({apt_id}) failed: {type(e).__name__}")
        return jsonify({"error": "실거래가를 불러오지 못했습니다", "transactions": [], "summary": []})
    return jsonify({"transactions": data, "summary": summary})


@app.route("/api/listings/<apt_id>")
def listings(apt_id):
    if apt_id not in APARTMENTS:
        return jsonify({"error": "아파트를 찾을 수 없습니다"}), 404

    try:
        data = get_listings_with_meta(apt_id)
    except Exception as e:
        logging.error(f"get_listings_with_meta({apt_id}) failed: {e}")
        data = {"listings": [], "updatedAt": None}
    return jsonify(data)


@app.route("/api/refresh/<apt_id>", methods=["GET", "POST"])
def refresh(apt_id):
    """새로고침 버튼: POST로 해당 단지 재수집 시작, GET으로 진행 상태 조회."""
    if apt_id not in APARTMENTS:
        return jsonify({"error": "아파트를 찾을 수 없습니다"}), 404
    import scheduler

    result = None
    if request.method == "POST":
        result = scheduler.start_manual_refresh(apt_id)
    status = scheduler.manual_refresh_status(apt_id)
    status["result"] = result
    code = 429 if result in ("busy", "cooldown") else 200
    return jsonify(status), code


SYNC_KEY = os.environ.get("SYNC_KEY", "")


@app.route("/api/sync-listings", methods=["POST"])
def sync_listings():
    """Receive listing data pushed from a local scraper (Korean IP)."""
    key = request.headers.get("X-Sync-Key", "")
    if not SYNC_KEY or not hmac.compare_digest(key, SYNC_KEY):
        return jsonify({"error": "unauthorized"}), 401

    data = request.get_json(silent=True)
    if not data or "apt_id" not in data or "listings" not in data:
        return jsonify({"error": "invalid payload"}), 400

    apt_id = data["apt_id"]
    if apt_id not in APARTMENTS:
        return jsonify({"error": "unknown apartment"}), 404

    save_listings_cache(apt_id, data["listings"])
    logging.info(f"[sync] Received {len(data['listings'])} listings for {apt_id}")
    return jsonify({"ok": True, "count": len(data["listings"])})


@app.route("/api/status/rtms")
def rtms_status():
    """실거래(RTMS) API 마지막 성공 시각과 마지막 오류 (키는 담지 않음)."""
    from services import public_data
    st = public_data.api_status
    return jsonify({"lastOkAt": st["lastOkAt"], "lastError": st["lastError"]})


PROBE_COOLDOWN = 30  # seconds — 로그인이 없으니 API 호출량 보호
_last_probe = [0.0]


@app.route("/api/status/rtms/probe", methods=["POST"])
def rtms_probe():
    """실거래 API를 진짜 키로 작게 불러본다: 예전에 되던 달(기본 2025-08)과 지난달을 10건씩,
    지난달은 평소처럼 1000건으로도, 페이지 파라미터 없이 명세 그대로, 상세 자료 서비스로도.
    응답 코드만 돌려주고 키·캐시는 건드리지 않는다."""
    from datetime import datetime as _dt
    from dateutil.relativedelta import relativedelta
    from services import public_data

    if time.time() - _last_probe[0] < PROBE_COOLDOWN:
        return jsonify({"error": "잠시 뒤 다시 시도해 주세요"}), 429
    _last_probe[0] = time.time()
    lawd = request.args.get("lawd", "11380")
    if not (lawd.isdigit() and len(lawd) == 5):
        return jsonify({"error": "lawd는 5자리 숫자여야 해요"}), 400
    last_month = (_dt.now() - relativedelta(months=1)).strftime("%Y%m")
    ym = request.args.get("ym", "202508")
    # (계약월, 건수, 서비스) — 건수 None은 페이지 파라미터 없이 명세 그대로
    checks = [(ym, 10, "basic"), (last_month, 10, "basic"), (last_month, public_data.PAGE_SIZE, "basic"),
              (ym, None, "basic"), (ym, 10, "dev")]
    if not all(m.isdigit() and len(m) == 6 for m, _, _ in checks):
        return jsonify({"error": "ym은 YYYYMM 형식이어야 해요"}), 400
    results = [public_data.probe(lawd, m, rows, svc) for m, rows, svc in checks]
    return jsonify({"allOk": all(r["ok"] for r in results), "results": results})


# --- 실거래 텔레그램 알림 (🔔) ---
import alerts  # noqa: E402


def _alert_ids():
    return [i for i in alerts.enabled_ids() if i in APARTMENTS]


@app.route("/api/alerts")
def get_alerts():
    return jsonify({"configured": alerts.is_configured(), "ids": _alert_ids()})


@app.route("/api/alerts/<apt_id>", methods=["PUT", "DELETE"])
def update_alert(apt_id):
    apt = APARTMENTS.get(apt_id)
    if not apt:
        return jsonify({"error": "아파트를 찾을 수 없습니다"}), 404
    if request.method == "DELETE":
        alerts.disable(apt_id)
        return jsonify({"ids": _alert_ids()})
    if not alerts.is_configured():
        return jsonify({"error": "텔레그램 설정이 필요해요"}), 400
    try:
        baseline = get_transactions(apt, months=24, apt_id=apt_id)
    except Exception as e:
        logging.error(f"alert baseline for {apt_id} failed: {type(e).__name__}")
        return jsonify({"error": "잠시 뒤 다시 시도해 주세요"}), 503
    try:
        alerts.enable(apt_id, apt["name"], baseline)
    except alerts.AlertSendError:
        return jsonify({"error": "텔레그램 설정을 확인해 주세요"}), 502
    return jsonify({"ids": _alert_ids()})


TEST_ALERT_COOLDOWN = 60  # seconds — 로그인이 없으니 텔레그램 도배 방지
_last_test_alert: dict[str, float] = {}


@app.route("/api/alerts/<apt_id>/test", methods=["POST"])
def test_alert(apt_id):
    """가장 최근 실거래로 실제 알림과 같은 모양의 테스트 메시지를 보낸다."""
    apt = APARTMENTS.get(apt_id)
    if not apt:
        return jsonify({"error": "아파트를 찾을 수 없습니다"}), 404
    if not alerts.is_configured() or apt_id not in alerts.enabled_ids():
        return jsonify({"error": "먼저 🔔 알림을 켜 주세요"}), 400
    if time.time() - _last_test_alert.get(apt_id, 0) < TEST_ALERT_COOLDOWN:
        return jsonify({"error": "잠시 뒤 다시 시도해 주세요"}), 429
    deals = get_transactions(apt, months=24, apt_id=apt_id)
    if not deals:
        return jsonify({"error": "보낼 실거래가 없어요"}), 404
    latest = deals[-1]  # 날짜 오름차순
    try:
        alerts.send_telegram(
            "🧪 테스트 알림 (실제 새 거래 아님)\n"
            f"🏠 {apt['name']} 새 실거래\n{alerts.deal_line(latest)}"
        )
    except alerts.AlertSendError:
        return jsonify({"error": "텔레그램 설정을 확인해 주세요"}), 502
    _last_test_alert[apt_id] = time.time()
    return jsonify({"ok": True, "deal": latest})


# 가족 공용 즐겨찾기: 로그인 없이 모두가 하나의 목록을 공유한다.
# 동시 편집 시 서로의 변경을 덮어쓰지 않도록 목록 통째가 아닌 단지 단위로 추가/삭제.
_FAVORITES_KEY = "favorites"
_favorites_lock = threading.Lock()


def _read_favorites():
    c = cache.read_json(_FAVORITES_KEY)
    ids = c.get("ids", []) if c else []
    return [i for i in ids if i in APARTMENTS]  # 목록에서 빠진 단지는 제외


@app.route("/api/favorites")
def favorites():
    return jsonify({"favorites": _read_favorites()})


@app.route("/api/favorites/<apt_id>", methods=["PUT", "DELETE"])
def update_favorite(apt_id):
    if apt_id not in APARTMENTS:
        return jsonify({"error": "unknown apartment"}), 404
    with _favorites_lock:
        ids = _read_favorites()
        if request.method == "PUT":
            if apt_id not in ids:
                ids.append(apt_id)
        else:
            ids = [i for i in ids if i != apt_id]
        cache.write_json(_FAVORITES_KEY, {"ids": ids})
    return jsonify({"favorites": ids})


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_frontend(path):
    file = STATIC_DIR / path
    if path and file.exists():
        return send_from_directory(STATIC_DIR, path)
    return send_from_directory(STATIC_DIR, "index.html")


# Start background scheduler (startup refresh + daily 06:00 KST refresh + 10:30 KST alerts).
# Runs at import, i.e. once per gunicorn worker — fine with the default
# --workers 1. If you scale to multiple workers, set RUN_SCHEDULER=0 on all but
# one (refresh_all also takes a cross-process lock as a safety net). See
# scheduler.py.
# 화면에서 추가한 단지를 스케줄러가 돌기 전에 목록에 합친다
apartments_store.load_custom()

if os.environ.get("RUN_SCHEDULER", "1") not in ("0", "false", "False"):
    from scheduler import start_scheduler
    start_scheduler()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_ENV") != "production"
    app.run(debug=debug, host="0.0.0.0", port=port)
