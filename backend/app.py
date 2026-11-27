import os
import hmac
import logging
import threading
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
from config import APARTMENTS
from services.public_data import get_transactions, get_monthly_summary
from services.naver_land import get_complex_info, get_listings_with_meta, save_listings_cache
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


@app.route("/api/apartments")
def apartments():
    result = []
    for apt_id, apt in list(APARTMENTS.items()):
        try:
            info = get_complex_info(apt_id)
        except Exception as e:
            logging.error(f"get_complex_info({apt_id}) failed: {e}")
            info = None
        result.append({
            "id": apt_id,
            "name": apt["name"],
            "dong": apt["dong"],
            "gu": apt["gu"],
            "complexNo": apt.get("complex_no"),
            "hiddenAreaTypes": apt.get("hidden_area_types", []),
            "recentPrice": _recent_deal_price(apt_id),
            "naverInfo": info,
        })
    return jsonify(result)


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


# Start background scheduler (startup refresh + daily 06:00 KST).
# Runs at import, i.e. once per gunicorn worker — fine with the default
# --workers 1. If you scale to multiple workers, set RUN_SCHEDULER=0 on all but
# one (refresh_all also takes a cross-process lock as a safety net). See
# scheduler.py.
# 화면에서 추가한 단지를 스케줄러가 돌기 전에 목록에 합친다
import apartments as _apartments  # noqa: E402
_apartments.load_custom()

if os.environ.get("RUN_SCHEDULER", "1") not in ("0", "false", "False"):
    from scheduler import start_scheduler
    start_scheduler()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_ENV") != "production"
    app.run(debug=debug, host="0.0.0.0", port=port)
