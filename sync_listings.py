"""
로컬(한국 IP)에서 네이버 부동산 매물을 스크래핑하고 Railway 서버로 전송하는 스크립트.

서버의 스케줄러와 똑같은 스크래퍼(backend/services/naver_land.py)를 쓰므로
전송되는 매물 필드(areaSupply 등)가 서버에서 직접 수집한 것과 같다.

사용법:
  python sync_listings.py                 # 전체 단지
  python sync_listings.py hillstate-nokbun # 특정 단지만 (여러 개 가능)

환경변수:
  RAILWAY_URL  - Railway 앱 URL (예: https://your-app.up.railway.app)
  SYNC_KEY     - Railway 환경변수에 설정한 동기화 키
  SYNC_VERIFY_SSL=0 - (선택) 사내 프록시 등 자체서명 인증서 환경에서만 TLS 검증 끄기
"""

import os
import sys
import time

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
from config import APARTMENTS  # noqa: E402
import apartments  # noqa: E402
from services.naver_land import close_browser, fetch_listings  # noqa: E402

RAILWAY_URL = os.environ.get("RAILWAY_URL", "").rstrip("/")
SYNC_KEY = os.environ.get("SYNC_KEY", "")
VERIFY_SSL = os.environ.get("SYNC_VERIFY_SSL", "1") not in ("0", "false", "False")
REQUEST_INTERVAL = 2  # seconds between apartments (네이버 차단 방지)


def push_to_railway(apt_id: str, listings: list[dict]) -> tuple[int, str]:
    resp = requests.post(
        f"{RAILWAY_URL}/api/sync-listings",
        json={"apt_id": apt_id, "listings": listings},
        headers={"X-Sync-Key": SYNC_KEY},
        timeout=30,
        verify=VERIFY_SSL,
    )
    return resp.status_code, resp.text[:200]


def main(argv: list[str]) -> int:
    if not RAILWAY_URL or not SYNC_KEY:
        print("RAILWAY_URL, SYNC_KEY 환경변수를 설정하세요.")
        print("  set RAILWAY_URL=https://your-app.up.railway.app")
        print("  set SYNC_KEY=your-secret-key")
        return 1

    apartments.load_custom()  # 화면에서 추가한 단지도 포함 (서버와 같은 Redis를 쓸 때)
    unknown = [a for a in argv if a not in APARTMENTS]
    if unknown:
        print(f"모르는 단지 id: {', '.join(unknown)}")
        return 1
    targets = argv or list(APARTMENTS)

    print(f"Railway: {RAILWAY_URL}")
    print(f"아파트 {len(targets)}개 스크래핑 시작\n")
    failed = []
    try:
        for i, apt_id in enumerate(targets):
            apt = APARTMENTS[apt_id]
            print(f"[{apt['name']}] 스크래핑 중...")
            listings = fetch_listings(apt["name"], apt["complex_no"], query=apt.get("naver_query"))
            print(f"  매물 {len(listings)}건 수집")

            if listings:
                try:
                    status, body = push_to_railway(apt_id, listings)
                    print(f"  Railway 전송: {status} {body}")
                    if status != 200:
                        failed.append(apt_id)
                except requests.RequestException as e:
                    print(f"  Railway 전송 실패: {e}")
                    failed.append(apt_id)
            else:
                print("  매물 없음, 전송 스킵")

            if i < len(targets) - 1:
                time.sleep(REQUEST_INTERVAL)
    finally:
        close_browser()

    print(f"\n완료! (전송 실패 {len(failed)}건{': ' + ', '.join(failed) if failed else ''})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
