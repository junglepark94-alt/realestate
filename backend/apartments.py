"""Apartments added from the app (단지 추가 기능).

They are stored in the cache (Redis in production) and merged into the very
same `config.APARTMENTS` dict object the rest of the backend imports, so every
module sees them without code changes. Code that iterates APARTMENTS must
iterate a snapshot (`list(APARTMENTS.items())`), since entries can be added or
removed while it runs.
"""

import logging
import threading
from datetime import datetime

import cache
from config import APARTMENTS

logger = logging.getLogger(__name__)

CUSTOM_KEY = "custom_apartments"
MAX_CUSTOM = 20  # 매일 갱신 시간·네이버 차단 위험 제한
_TX_MONTHS = (12, 24, 36)  # transactions_<id>_<months> 캐시 키 후보

_lock = threading.Lock()


class LimitReached(Exception):
    pass


class NotCustom(Exception):
    pass


def _read_store() -> dict:
    data = cache.read_json(CUSTOM_KEY) or {}
    return {"ids": list(data.get("ids", [])), "items": dict(data.get("items", {}))}


def _write_store(store: dict) -> None:
    cache.write_json(CUSTOM_KEY, store)


def load_custom() -> None:
    """Put stored apartments into APARTMENTS (config entries always win)."""
    store = _read_store()
    with _lock:
        for apt_id in store["ids"]:
            cfg = store["items"].get(apt_id)
            if cfg and apt_id not in APARTMENTS:
                APARTMENTS[apt_id] = cfg
    logger.info(f"[apartments] Loaded {len(store['ids'])} custom apartments")


def custom_count() -> int:
    return len(_read_store()["ids"])


def is_custom(apt_id: str) -> bool:
    return bool(APARTMENTS.get(apt_id, {}).get("custom"))


def find_by_complex_no(complex_no: str) -> str | None:
    for apt_id, apt in list(APARTMENTS.items()):
        if str(apt.get("complex_no")) == str(complex_no):
            return apt_id
    return None


def add_custom(apt_id: str, cfg: dict) -> str:
    """Save a new apartment. Returns its id, or the existing id for a duplicate."""
    with _lock:
        existing = find_by_complex_no(cfg["complex_no"])
        if existing:
            return existing
        store = _read_store()
        if len(store["ids"]) >= MAX_CUSTOM:
            raise LimitReached()
        store["ids"].append(apt_id)
        store["items"][apt_id] = cfg
        _write_store(store)
        APARTMENTS[apt_id] = cfg
    logger.info(f"[apartments] Added {apt_id} ({cfg.get('name')})")
    return apt_id


def make_config(complex: dict, search_names: list[str] | None,
                build_year: str | None) -> tuple[str, dict]:
    """Naver search item (naver_land.parse_complex_list) → (id, APARTMENTS entry)."""
    cfg = {
        "name": complex["name"],
        "dong": complex["dong"],
        "gu": complex["gu"],
        "lawd_cd": complex["lawdCd"],
        "complex_no": complex["complexNo"],
        "search_names": list(search_names) if search_names else [complex["name"]],
        "search_dong": complex["dong"],
        "info": {
            "address": complex["address"],
            "totalHouseholdCount": complex["households"],
            "useApproveYmd": complex["moveinYm"],
            "builder": complex["builder"],
            # 네이버 범위는 공급면적. config의 areas(전용 기준, 화면에서 공급으로 환산)와 구분한다
            "areas": "",
            "areasSupply": complex.get("sizeRange", ""),
        },
        "custom": True,
        "photo_url": complex.get("photoUrl"),
        "added_at": datetime.now().astimezone().isoformat(),
    }
    if build_year:
        cfg["search_build_year"] = build_year
    return f"naver-{complex['complexNo']}", cfg


def remove_custom(apt_id: str) -> None:
    """Delete an app-added apartment and its cached data."""
    with _lock:
        if apt_id not in APARTMENTS:
            raise KeyError(apt_id)
        if not is_custom(apt_id):
            raise NotCustom(apt_id)
        store = _read_store()
        store["ids"] = [i for i in store["ids"] if i != apt_id]
        store["items"].pop(apt_id, None)
        _write_store(store)
        del APARTMENTS[apt_id]
    purge_cache(apt_id)
    import alerts
    alerts.disable(apt_id)
    logger.info(f"[apartments] Removed {apt_id}")


def purge_cache(apt_id: str) -> None:
    """Delete an apartment's listings/transactions caches."""
    cache.delete_json(f"listings_{apt_id}")
    for months in _TX_MONTHS:
        cache.delete_json(f"transactions_{apt_id}_{months}")
