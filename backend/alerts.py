"""Telegram alerts for new 실거래 on apartments the family turned 🔔 on for.

Setup: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID env vars (see docs/telegram-alerts.md).
The bot token is a secret: it never appears in logs, responses or exception text.

RTMS deals have no id, so a deal is identified by date|price|floor|area. Seen
deals are kept as a list (a multiset) so two identical deals still count as two.

A seen deal that disappears while a new deal shows up differing in exactly one
of those four fields is reported as a correction (정정), not as 해제 + 새 거래.
"""

import logging
import os
import threading
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from dateutil.relativedelta import relativedelta
import requests

import cache
from config import APARTMENTS

logger = logging.getLogger(__name__)

ALERTS_KEY = "alerts"
# 지난달 1일 이후 계약된 거래만 알린다 (새 거래·정정·해제 모두). 그보다 오래된 거래는
# 조용히 '본 것'만 갱신한다 — 늦게 다시 잡힌 옛 거래나 24개월 창에서 빠진 거래 포함.
_KST = timezone(timedelta(hours=9))

_lock = threading.Lock()

# 전용면적 → 공급면적(㎡) 대표값 (프론트 utils/areaType.js와 같은 표)
_TYPES = [(42, 52), (52, 66), (65, 80), (78, 99), (92, 113), (120, 151), (145, 178)]
_LARGEST_SUPPLY = 198


class AlertSendError(Exception):
    pass


def _token() -> str:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def _chat_id() -> str:
    return os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def is_configured() -> bool:
    return bool(_token() and _chat_id())


def _redact(text) -> str:
    text = str(text)
    token = _token()
    return text.replace(token, "***") if token else text


def send_telegram(text: str) -> None:
    token = _token()
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": _chat_id(), "text": text},
            timeout=10,
        )
        resp.raise_for_status()
    except Exception as e:
        msg = _redact(f"{type(e).__name__}: {e}")
        logger.warning(f"[alerts] Telegram send failed: {msg}")
        raise AlertSendError(msg) from None


def deal_key(tx: dict) -> str:
    return f"{tx.get('date')}|{tx.get('price')}|{tx.get('floor')}|{tx.get('area')}"


def area_label(area) -> str:
    try:
        a = float(area)
    except (TypeError, ValueError):
        return ""
    if a <= 0:
        return ""
    supply = next((s for limit, s in _TYPES if a <= limit), _LARGEST_SUPPLY)
    return f"{supply}㎡({round(supply / 3.3058)}평)"


def deal_line(tx: dict) -> str:
    d = str(tx.get("date", ""))[2:].replace("-", ".")
    line = f"{d} · {area_label(tx.get('area'))} · {tx.get('floor')}층 · {tx.get('price', 0) / 10000:.1f}억"
    return f"{line} · 직거래" if tx.get("dealType") == "직거래" else line


def alert_cutoff(today: date | None = None) -> str:
    """알림 대상 첫날: 지난달 1일 (KST), 'YYYY-MM-DD'."""
    today = today or datetime.now(_KST).date()
    return (today.replace(day=1) - relativedelta(months=1)).isoformat()


def _is_correction(old_key: str, new_key: str) -> bool:
    """True when two deal keys differ in exactly one of date/price/floor/area."""
    a, b = old_key.split("|"), new_key.split("|")
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def filters_of(apt: dict | None) -> str:
    """How an apartment's deals are picked — a change means dropped deals aren't 해제."""
    if not apt:
        return ""
    return f"{sorted(apt.get('search_names', []))}|{apt.get('search_dong')}|{apt.get('search_build_year')}"


def _read_ids() -> list[str]:
    data = cache.read_json(ALERTS_KEY) or {}
    return list(data.get("ids", []))


def _seen_key(apt_id: str) -> str:
    return f"alert_seen_{apt_id}"


def enabled_ids() -> list[str]:
    return _read_ids()


def enable(apt_id: str, name: str, transactions: list[dict]) -> None:
    """Turn alerts on: current deals become 'seen', then send a confirmation.

    If the confirmation can't be sent, alerts stay off (AlertSendError)."""
    with _lock:
        send_telegram(f"🔔 {name} 실거래 알림을 켰어요")
        cache.write_json(_seen_key(apt_id), {
            "keys": [deal_key(t) for t in transactions], "filters": filters_of(APARTMENTS.get(apt_id)),
        })
        ids = _read_ids()
        if apt_id not in ids:
            ids.append(apt_id)
        cache.write_json(ALERTS_KEY, {"ids": ids})


def disable(apt_id: str) -> None:
    with _lock:
        cache.write_json(ALERTS_KEY, {"ids": [i for i in _read_ids() if i != apt_id]})
        cache.delete_json(_seen_key(apt_id))


def check(apt_id: str, name: str, transactions: list[dict], today: date | None = None,
          filters: str = "") -> dict:
    """Compare freshly fetched deals with what was seen; send new/corrected/cancelled ones.

    `filters` describes how the apartment's deals are picked (names, dong, build year).
    When it changed since last time, deals that dropped out are the filter's doing,
    not 해제, so they are forgotten silently."""
    result = {"new": [], "corrected": [], "cancelled": [], "sent": False}
    if not is_configured() or apt_id not in _read_ids():
        return result
    with _lock:
        record = cache.read_json(_seen_key(apt_id)) or {}
        seen = Counter(record.get("keys", []))
        filters_changed = record.get("filters") != filters
        if not transactions and seen:
            return result  # 실거래 조회 실패로 보이는 빈 목록 — 해제로 오인하지 않음

        current = Counter(deal_key(t) for t in transactions)
        added = current - seen
        new = []
        for t in transactions:
            k = deal_key(t)
            if added[k] > 0:
                added[k] -= 1
                new.append(t)

        cutoff = alert_cutoff(today)
        cancelled, corrected = [], []
        for k in sorted((seen - current).elements()) if not filters_changed else []:
            d, price, floor, area = (k.split("|") + ["", "", "", ""])[:4]
            tx = {"date": d, "price": _num(price), "floor": floor, "area": _num(area)}
            after = next((t for t in new if _is_correction(k, deal_key(t))), None)
            if after is not None:
                new.remove(after)
                corrected.append({"before": tx, "after": after})
            elif d >= cutoff:
                cancelled.append(tx)
        new = [t for t in new if str(t.get("date", "")) >= cutoff]
        corrected = [c for c in corrected
                     if max(str(c["before"]["date"]), str(c["after"].get("date", ""))) >= cutoff]

        messages = []
        if new:
            messages.append("\n".join([f"🏠 {name} 새 실거래"] + [deal_line(t) for t in new]))
        if corrected:
            lines = [f"✏️ {name} 정정된 거래"]
            for c in corrected:
                lines += [deal_line(c["before"]), f"→ {deal_line(c['after'])}"]
            messages.append("\n".join(lines))
        if cancelled:
            messages.append("\n".join([f"❌ {name} 해제된 거래"] + [deal_line(t) for t in cancelled]))
        try:
            for m in messages:
                send_telegram(m)
        except AlertSendError:
            return result  # 본 것을 갱신하지 않음 → 다음 갱신 때 다시 시도

        cache.write_json(_seen_key(apt_id), {"keys": list(current.elements()), "filters": filters})
        result.update(new=new, corrected=corrected, cancelled=cancelled, sent=bool(messages))
        if messages:
            logger.info(
                f"[alerts] {apt_id}: sent {len(new)} new, {len(corrected)} corrected, "
                f"{len(cancelled)} cancelled"
            )
        return result


def send_daily_summary(names: list[str], api_failed: bool) -> bool:
    """10:30 확인에서 보낼 알림이 하나도 없었을 때 보내는 한 줄. 보냈으면 True."""
    if not is_configured() or not names:
        return False
    listed = ", ".join(names)
    if api_failed:
        text = f"⚠️ 오늘은 실거래 정보를 받아오지 못했어요 (국토부 API 오류)\n확인 못 한 단지: {listed}"
    else:
        text = f"📭 오늘은 새 실거래가 없었어요\n확인한 단지: {listed}"
    try:
        send_telegram(text)
    except AlertSendError:
        return False
    return True


def _num(s):
    try:
        f = float(s)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return s
