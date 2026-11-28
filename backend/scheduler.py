"""Daily scheduled data refresh.

Refreshes all listing and transaction data once a day at 06:00 KST, and
sends Telegram deal alerts once a day at 10:30 KST.
Also runs a full refresh on server startup if caches are cold.
"""

import logging
import threading
import time
from datetime import datetime, timezone, timedelta

from config import APARTMENTS
import cache

logger = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
REFRESH_HOUR = 6  # 06:00 KST
ALERT_HOUR, ALERT_MINUTE = 10, 30  # 실거래 텔레그램 알림은 매일 10:30 KST에만 보낸다
_ALERTS_LAST_RUN_KEY = "alerts_last_run"

# In-process guard against overlapping refreshes within a single worker.
# Cross-process coordination (when running >1 gunicorn worker) is handled by the
# Redis-backed cache.acquire_lock("refresh") below.
_refresh_lock = threading.Lock()
_is_refreshing = False
_REFRESH_LOCK_TTL = 3600  # seconds; auto-releases if a worker dies mid-refresh
_STARTUP_RETRY_INTERVAL = 300  # seconds between startup-refresh retries while the lock is held


def _seconds_until_next(hour: int, minute: int = 0) -> float:
    now = datetime.now(KST)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def refresh_all() -> bool:
    """Refresh listings + transactions for every apartment.

    Returns False only when skipped because another process holds the
    cross-process refresh lock (so the caller may retry later).
    """
    global _is_refreshing

    # Check the in-process flag inside the lock so two threads can't both pass
    # the guard and run the refresh back-to-back.
    with _refresh_lock:
        if _is_refreshing:
            logger.info("[scheduler] Refresh already in progress, skipping")
            return True
        _is_refreshing = True

    # Cross-process guard: with multiple workers only one runs the refresh.
    if not cache.acquire_lock("refresh", _REFRESH_LOCK_TTL):
        logger.info("[scheduler] Another process holds the refresh lock, skipping")
        with _refresh_lock:
            _is_refreshing = False
        return False

    try:
        from services.naver_land import close_browser

        logger.info("[scheduler] === Starting full data refresh ===")
        start = time.time()

        for apt_id in list(APARTMENTS):
            if apt_id not in APARTMENTS:  # 갱신 도중 화면에서 삭제됨
                continue
            # Transactions (public API) run alongside the listings scrape (Naver)
            tx_thread = threading.Thread(target=_refresh_transactions, args=(apt_id,))
            tx_thread.start()
            _refresh_listings(apt_id)
            tx_thread.join()

        elapsed = time.time() - start
        logger.info(f"[scheduler] === Refresh complete in {elapsed:.1f}s ===")
        return True
    finally:
        close_browser()
        with _refresh_lock:
            _is_refreshing = False
        cache.release_lock("refresh")


def _refresh_listings(apt_id: str) -> int:
    """Re-scrape one apartment's listings. Returns the count (0 on failure)."""
    from services.naver_land import refresh_listings
    try:
        count = refresh_listings(apt_id)
        logger.info(f"[refresh] {apt_id} listings: {count}")
        return count
    except Exception as e:
        logger.error(f"[refresh] {apt_id} listings error: {e}")
        return 0


def _refresh_transactions(apt_id: str) -> None:
    from services.public_data import get_transactions
    try:
        apt = APARTMENTS[apt_id]
        data = get_transactions(apt, months=24, force_refresh=True, apt_id=apt_id)
        logger.info(f"[refresh] {apt_id} transactions: {len(data)}")
    except Exception as e:
        logger.error(f"[refresh] {apt_id} transactions error: {e}")
        return



# --- Manual single-apartment refresh (새로고침 버튼) ---
# 네이버 차단 위험 때문에 한 번에 한 단지만, 단지별 쿨다운을 두고 실행한다.
# 상태는 프로세스 메모리에 둔다 (gunicorn --workers 1 전제).
MANUAL_COOLDOWN = 300  # seconds between manual refreshes of the same apartment

_manual_lock = threading.Lock()
_manual_running = None  # apt_id currently being refreshed
_manual_phase = None  # "listings" | "transactions" while running (화면의 진행 단계 표시용)
_manual_started = None  # epoch when the current manual refresh started
_manual_last = {}  # apt_id -> {"at": epoch, "ok": bool, "listings": int}


def manual_refresh_status(apt_id: str) -> dict:
    with _manual_lock:
        last = _manual_last.get(apt_id)
        retry_after = 0
        if last:
            retry_after = max(0, int(MANUAL_COOLDOWN - (time.time() - last["at"])))
        return {
            "running": _manual_running == apt_id,
            "busyWith": _manual_running,
            "phase": _manual_phase if _manual_running == apt_id else None,
            "elapsed": (int(time.time() - _manual_started)
                        if _manual_running == apt_id and _manual_started else None),
            "retryAfter": retry_after,
            "last": {"ok": last["ok"], "listings": last["listings"]} if last else None,
        }


def _set_phase(phase, started=False):
    """Record the manual refresh step (start/end are called with _manual_lock held)."""
    global _manual_phase, _manual_started
    _manual_phase = phase
    if started:
        _manual_started = time.time()
    elif phase is None:
        _manual_started = None


def start_manual_refresh(apt_id: str) -> str:
    """Kick off a background refresh of one apartment.

    Returns "started", "running" (this apartment is already refreshing),
    "busy" (another apartment is refreshing) or "cooldown".
    """
    global _manual_running
    with _manual_lock:
        if _manual_running == apt_id:
            return "running"
        if _manual_running is not None:
            return "busy"
        last = _manual_last.get(apt_id)
        if last and time.time() - last["at"] < MANUAL_COOLDOWN:
            return "cooldown"
        _manual_running = apt_id
        _set_phase("listings", started=True)

    def _run():
        global _manual_running
        from services.naver_land import close_browser

        count = 0
        try:
            logger.info(f"[manual] Refreshing {apt_id}")
            # Scrapes queue on the single Playwright thread, so this waits its
            # turn if the daily refresh is mid-scrape.
            count = _refresh_listings(apt_id)
            _set_phase("transactions")
            _refresh_transactions(apt_id)
            logger.info(f"[manual] {apt_id} done: {count} listings")
        finally:
            if not _is_refreshing:  # the full refresh closes it when it finishes
                close_browser()
            if apt_id not in APARTMENTS:
                # 수집 도중 화면에서 삭제됨: 방금 저장된 캐시를 치운다
                import apartments
                apartments.purge_cache(apt_id)
            with _manual_lock:
                _manual_last[apt_id] = {"at": time.time(), "ok": count > 0, "listings": count}
                _manual_running = None
                _set_phase(None)

    threading.Thread(target=_run, daemon=True).start()
    return "started"


# --- 실거래 알림 (매일 10:30 KST) ---

def _alerts_last_run() -> str | None:
    return (cache.read_json(_ALERTS_LAST_RUN_KEY) or {}).get("date")


def alerts_due(now: datetime, last_run: str | None) -> bool:
    """오늘 10:30이 지났는데 오늘 아직 안 보냈으면 True (재시작으로 놓친 날 보충)."""
    at = now.replace(hour=ALERT_HOUR, minute=ALERT_MINUTE, second=0, microsecond=0)
    return now >= at and last_run != now.date().isoformat()


def run_alerts(now: datetime | None = None) -> int:
    """🔔 켠 단지마다 최신 실거래를 다시 받아 새 거래·정정·해제를 보낸다. 확인한 단지 수 반환.

    보낼 게 하나도 없으면 "오늘은 없었어요"를, 실거래 API가 전부 실패했으면
    "받아오지 못했어요"를 한 번 보낸다 (API가 죽어 있을 때 '없었다'고 하지 않도록)."""
    import alerts
    from services import public_data
    from services.public_data import get_transactions

    now = now or datetime.now(KST)
    ok_before = public_data.api_status["okCount"]
    err_before = public_data.api_status["errorCount"]
    checked, sent_any, names = 0, False, []
    for apt_id in alerts.enabled_ids():
        apt = APARTMENTS.get(apt_id)
        if not apt:
            continue
        try:
            # 최근 몇 달만 다시 받으므로 빠르다 (지난 달은 구·월 캐시 사용)
            data = get_transactions(apt, months=24, force_refresh=True, apt_id=apt_id)
            r = alerts.check(apt_id, apt["name"], data, filters=alerts.filters_of(apt))
            logger.info(
                f"[alerts] {apt_id}: {len(r['new'])} new, {len(r['corrected'])} corrected, "
                f"{len(r['cancelled'])} cancelled"
            )
            checked += 1
            sent_any = sent_any or r["sent"]
            names.append(apt["name"])
        except Exception as e:
            logger.error(f"[alerts] {apt_id} error: {e}")

    if not sent_any:
        api_failed = (public_data.api_status["errorCount"] > err_before
                      and public_data.api_status["okCount"] == ok_before)
        alerts.send_daily_summary(names, api_failed)
    cache.write_json(_ALERTS_LAST_RUN_KEY, {"date": now.date().isoformat()})
    return checked


# --- 실거래 API 복구 알림 ---
RTMS_WATCH_INTERVAL = 1800  # 장애 중일 때만 30분마다 10건짜리로 확인


def _fmt_kst(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).astimezone(KST).strftime("%m/%d %H:%M")
    except (TypeError, ValueError):
        return "?"


def check_rtms_recovery(now: datetime | None = None) -> bool:
    """장애로 기록돼 있으면 API를 한 번 불러보고, 되면 텔레그램으로 복구를 알린다.

    알림을 보냈으면 True. 보내지 못하면 장애 기록을 남겨 다음 확인 때 다시 보낸다."""
    import alerts
    from dateutil.relativedelta import relativedelta
    from services import public_data

    down = cache.read_json(public_data.RTMS_DOWN_KEY)
    if not down:
        return False
    now = now or datetime.now(KST)
    lawd = next((a["lawd_cd"] for a in APARTMENTS.values() if a.get("lawd_cd")), "11380")
    ym = (now - relativedelta(months=1)).strftime("%Y%m")
    r = public_data.probe(lawd, ym, 10)
    if not r.get("ok"):
        logger.info(f"[rtms] still down: {r.get('code') or r.get('error')}")
        return False
    if alerts.is_configured():
        try:
            alerts.send_telegram(
                "✅ 국토부 실거래 API가 복구됐어요\n"
                f"장애 {_fmt_kst(down.get('since'))} ~ 복구 {now.astimezone(KST).strftime('%m/%d %H:%M')}\n"
                "빠졌던 거래는 다음 10:30 알림에 함께 보내드려요"
            )
        except alerts.AlertSendError:
            return False
    cache.delete_json(public_data.RTMS_DOWN_KEY)
    logger.info("[rtms] recovered")
    return alerts.is_configured()


def start_scheduler():
    """Start the background scheduler.

    1. Immediate refresh on startup (if caches are cold).
    2. Daily refresh at REFRESH_HOUR KST.
    """
    def _startup_refresh():
        time.sleep(3)  # let gunicorn finish booting
        logger.info("[scheduler] Running startup refresh")
        # 새로고침 도중 재배포되면 죽은 컨테이너가 Redis 락을 못 풀고 TTL까지 남아
        # 새 컨테이너의 startup refresh가 건너뛰어진다 → 락이 풀릴 때까지 재시도.
        deadline = time.time() + _REFRESH_LOCK_TTL + _STARTUP_RETRY_INTERVAL
        while not refresh_all():
            if time.time() >= deadline:
                logger.warning("[scheduler] Startup refresh gave up waiting for the refresh lock")
                break
            logger.info(f"[scheduler] Refresh lock held — retrying in {_STARTUP_RETRY_INTERVAL}s")
            time.sleep(_STARTUP_RETRY_INTERVAL)

    def _daily_loop():
        while True:
            wait = _seconds_until_next(REFRESH_HOUR)
            next_time = datetime.now(KST) + timedelta(seconds=wait)
            logger.info(f"[scheduler] Next refresh at {next_time.strftime('%Y-%m-%d %H:%M KST')} (in {wait/3600:.1f}h)")
            time.sleep(wait)
            logger.info("[scheduler] Daily refresh triggered")
            refresh_all()

    # Startup refresh (background)
    threading.Thread(target=_startup_refresh, daemon=True).start()

    def _alert_loop():
        time.sleep(10)  # let the startup refresh get going first
        # 오늘 10:30을 재시작 때문에 놓쳤으면 지금 보낸다
        if alerts_due(datetime.now(KST), _alerts_last_run()):
            logger.info("[alerts] Missed today's 10:30 run — running now")
            run_alerts()
        while True:
            wait = _seconds_until_next(ALERT_HOUR, ALERT_MINUTE)
            logger.info(f"[alerts] Next alert check in {wait/3600:.1f}h")
            time.sleep(wait)
            if alerts_due(datetime.now(KST), _alerts_last_run()):
                run_alerts()

    def _rtms_watch_loop():
        while True:
            time.sleep(RTMS_WATCH_INTERVAL)
            try:
                check_rtms_recovery()
            except Exception as e:
                logger.error(f"[rtms] recovery check failed: {type(e).__name__}")

    # Daily scheduler (background)
    threading.Thread(target=_daily_loop, daemon=True).start()
    threading.Thread(target=_rtms_watch_loop, daemon=True).start()
    threading.Thread(target=_alert_loop, daemon=True).start()

    logger.info("[scheduler] Scheduler started")
