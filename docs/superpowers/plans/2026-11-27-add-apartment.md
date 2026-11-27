# 화면에서 단지 검색·추가 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 가족이 화면에서 아파트명을 검색해 단지를 추가·삭제하고, 추가한 단지도 매물·실거래가가 매일 갱신되게 한다.

**Architecture:** 추가 단지는 cache 키 `custom_apartments`에 저장하고, 시작 시와 추가·삭제 시 `config.APARTMENTS` dict 객체를 직접 수정해 기존 코드가 그대로 새 단지를 본다. 네이버 구 도메인 단지 검색(Playwright 스레드)으로 단지 정보를 얻고, RTMS 최근 12개월 원본으로 실거래가 이름 후보를 계산해 애매할 때만 사용자에게 고르게 한다.

**Tech Stack:** Flask 3.1, Playwright(sync), requests/BeautifulSoup(RTMS), pytest · React 19, axios, vitest

**Spec:** `docs/superpowers/specs/2026-11-27-add-apartment-design.md`

## Global Constraints

- 추가 단지 id: `naver-<complexNo>`. 저장 키: `custom_apartments` → `{"ids": [...], "items": {id: cfg}}`.
- 추가 단지 상한 `MAX_CUSTOM = 20`.
- 추가 단지 cfg 키: `name, dong, gu, lawd_cd, complex_no, search_names, search_dong, search_build_year(선택), info, custom=True, photo_url, added_at`.
- 네이버 검색: `https://land.naver.com/search/complex.naver?query=<quote(q)>` 이동 후 `complexSearch.naver` 응답 가로채기. `complexTypeName == "아파트"`만, 최대 10개. 검색어 2자 이상. 타임아웃 20초.
- `lawd_cd = cortarNo[:5]`.
- 이름 후보: 최근 12개월, 같은 동(`umdNm`), 후보 최대 8개.
- 검색 결과 서버 보관 600초.
- 모든 Playwright 호출은 `naver_land._pw_executor`를 거친다.
- `APARTMENTS`를 순회하는 모든 곳은 `list(...)` 스냅샷을 순회한다.
- 사용자 문구(정확히): "실거래가 이름을 못 찾았어요 — 거래가 생기면 표시돼요", "06:00 갱신 때 채워져요", "잠시 뒤 다시 시도해 주세요", "추가할 수 있는 단지는 최대 20개예요".

## Review Focus

1. 매일 갱신이 `APARTMENTS`를 도는 중에 단지가 추가·삭제됨 → 갱신이 죽지 않고, 삭제된 단지는 건너뛴다. (Task 1 테스트)
2. [추가]를 두 번 빠르게 누름 → 단지가 하나만 생기고 두 번째는 기존 id를 돌려준다. (Task 1, Task 4 테스트)
3. 검색 결과가 오피스텔뿐이거나 0건 → "검색 결과가 없어요"를 보여준다. (Task 2 테스트 + Task 5 화면)
4. 검색 후 10분이 지나 [추가] → 서버가 `query`로 다시 검색해서 정상 추가된다. (Task 4 테스트)
5. 지금 보고 있는(또는 즐겨찾기한) 추가 단지를 삭제 → 화면이 첫 단지로 이동하고 즐겨찾기에서도 빠진다. (Task 4 테스트 + Task 5 브라우저 확인)

---

### Task 1: 추가 단지 저장소 (`backend/apartments.py`)

**Files:**
- Create: `backend/apartments.py`
- Modify: `backend/cache.py` (삭제 함수), `backend/app.py:51` 순회 + 시작 시 로드(스케줄러 시작 전), `backend/scheduler.py:66` 순회, `backend/services/public_data.py:112` 순회, `sync_listings.py` 로드 호출
- Test: `backend/tests/test_apartments.py`

**Interfaces:**
- Produces:
  - `cache.delete_json(key: str) -> None` (Redis/파일 모두, 없으면 무시)
  - `apartments.MAX_CUSTOM = 20`, `apartments.CUSTOM_KEY = "custom_apartments"`
  - `apartments.load_custom() -> None` — 저장된 단지를 `config.APARTMENTS`에 넣는다(이미 있는 id는 덮어쓰지 않음).
  - `apartments.find_by_complex_no(complex_no: str) -> str | None` — config·추가 단지 모두에서 찾는다.
  - `apartments.add_custom(apt_id: str, cfg: dict) -> str` — 저장 + dict 반영 후 id 반환. 같은 `complex_no`가 있으면 저장 없이 **기존 id 반환**. 상한 초과 시 `LimitReached` 예외.
  - `apartments.remove_custom(apt_id: str) -> None` — 없으면 `KeyError`, config 단지면 `NotCustom` 예외. 저장·dict에서 제거 + `listings_<id>`, `transactions_<id>_{12,24,36}` 캐시 삭제.
  - `apartments.is_custom(apt_id: str) -> bool`
  - 모든 수정은 모듈 `threading.Lock` 안에서.

- [ ] **Step 1: Write failing tests** (`isolated` fixture가 cache를 비움; 각 테스트는 끝에 `config.APARTMENTS`에서 `naver-*` 키를 지우는 fixture 사용)
  - `test_add_persists_and_loads`: `add_custom("naver-1", cfg)` → `"naver-1" in config.APARTMENTS`; dict에서 지운 뒤 `load_custom()` → 다시 있음.
  - `test_duplicate_complex_returns_existing`: 같은 `complex_no`로 두 번 추가 → 두 번째 반환값 == 첫 id, 저장된 ids 길이 1. config 단지의 complex_no(`"111964"`)로 추가 → `"hillstate-nokbun"` 반환.
  - `test_limit`: 20개 추가 후 21번째 → `LimitReached`.
  - `test_remove`: 추가 → `cache.write_json("listings_naver-1", {...})` → `remove_custom` → dict·저장소·캐시 모두 없음. `remove_custom("hillstate-nokbun")` → `NotCustom`. 없는 id → `KeyError`.
  - `test_refresh_all_survives_concurrent_add_remove`: `fake_scrape`가 첫 호출 때 `add_custom` 과 다른 추가 단지 `remove_custom`을 실행 → `scheduler.refresh_all()`이 `True`, 예외 없음.
  - `test_cache_delete_json`: write → delete → `read_json` is None; 없는 키 delete는 예외 없음.
- [ ] **Step 2: Run** `python -m pytest tests/test_apartments.py -q` → FAIL (`ModuleNotFoundError: apartments`)
- [ ] **Step 3: Implement** 위 Interfaces. 순회 지점 4곳을 `list(...)`로 바꾸고, `refresh_all` 루프는 `apt_id not in APARTMENTS`면 건너뛴다. `app.py`는 `start_scheduler()` 전에 `apartments.load_custom()`.
- [ ] **Step 4: Run** `python -m pytest tests -q` → 전체 PASS
- [ ] **Step 5: Commit** `feat: persistent store for apartments added from the app`

### Task 2: 네이버 단지 검색 (`naver_land.search_complexes`)

**Files:**
- Modify: `backend/services/naver_land.py`
- Test: `backend/tests/test_naver_search.py` (+ fixture `backend/tests/fixtures/complex_search.json`: 아파트 2개·오피스텔 1개, 4절 예시 필드 형태)

**Interfaces:**
- Produces:
  - `naver_land.parse_complex_list(raw: dict) -> list[dict]` (순수 함수) — 각 항목 키: `complexNo: str, name, address, gu, dong, lawdCd(cortarNo[:5]), moveinYm, households: int, builder, sizeRange, photoUrl`.
  - `naver_land.search_complexes(query: str) -> list[dict]` — Playwright 스레드에서 실행, 응답 없으면 `[]`. 질의 2자 미만이면 `ValueError`.

- [ ] **Step 1: Write failing tests**
  - `test_parse_keeps_apartments_only`: fixture → 길이 2, 오피스텔 없음.
  - `test_parse_fields`: 첫 항목 `== {"complexNo": "111964", "name": "힐스테이트녹번", ..., "lawdCd": "11380", "households": 952, ...}`.
  - `test_parse_empty_and_bad_household`: `{}` → `[]`; `houseHoldNumber: ""` → `households == 0`.
  - `test_parse_caps_at_10`: 아파트 15개 → 10개.
  - `test_search_short_query`: `search_complexes("녹")` → `ValueError`.
  - `test_search_runs_on_playwright_thread`: `_scrape_complex_search`(검색 페이지 이동+가로채기 내부 함수)를 monkeypatch해 스레드명 기록 → `"playwright"`로 시작.
- [ ] **Step 2: Run** `python -m pytest tests/test_naver_search.py -q` → FAIL
- [ ] **Step 3: Implement** `_scrape_complex_search(query) -> dict | None` (기존 `_scrape_listings`처럼 `_make_page`, `complexSearch.naver` 응답 가로채기, finally에서 context close) + 위 두 함수.
- [ ] **Step 4: Run** 전체 pytest → PASS. 그리고 수동 확인: `python -c "...search_complexes('녹번')"` 가 힐스테이트녹번(111964) 포함.
- [ ] **Step 5: Commit** `feat: Naver complex search`

### Task 3: 실거래가 이름 후보 (`public_data`)

**Files:**
- Modify: `backend/services/public_data.py`
- Test: `backend/tests/test_name_candidates.py`

**Interfaces:**
- Produces:
  - `public_data.rank_name_candidates(items: list[dict], dong: str, build_year: str, naver_name: str) -> dict` (순수) — `items`는 RTMS 원본 dict(`aptNm, umdNm, buildYear, cdealType`). 반환 `{"auto": bool, "selected": [aptNm...], "candidates": [{"name", "buildYear", "count", "similar": bool}]}` (점수순, 최대 8, 해제거래 제외).
  - `public_data.find_name_candidates(lawd_cd: str, dong: str, build_year: str, naver_name: str) -> dict` — 최근 12개월 `_fetch_month`를 모아 위 함수 호출. 12개월 모두 실패면 `TransactionsUnavailable` 예외.
  - 자동 결정: 같은 동·같은 건축년도 이름이 1개 이상이고 그 이름이 **모두** 유사하면 `auto=True`, `selected`=그 이름들. 아니면 `auto=False`, `selected`=같은 년도이면서 유사한 이름들(미리 체크용).
  - 유사 판정(빌더 재량, 아래 테스트 통과 필수): 공백·괄호와 괄호 안·"아파트"·끝의 "단지"/"차" 제거 후 한쪽이 다른 쪽을 포함하거나 공통 글자 비율 ≥ 0.6.

- [ ] **Step 1: Write failing tests** (헬퍼 `_tx(name, dong, year, n)` 로 n건 생성)
  - `test_multi_name_complex_auto`: 관악드림(동아)·관악드림(삼성) 2003, 관악푸르지오 2004, 모두 같은 동 / naver "관악드림타운", 2003 → `auto True`, `selected == ["관악드림(동아)", "관악드림(삼성)"]`(건수순).
  - `test_suffix_difference_auto`: "동아3차" 1995 / naver "염창동아3차", 1995 → auto, `["동아3차"]`.
  - `test_exact_name_auto`: "DMC우방" / naver "DMC우방" → auto.
  - `test_same_year_dissimilar_asks`: 같은 동·같은 년도에 "푸른마을"만 / naver "힐스테이트녹번" → `auto False`, `selected == []`, candidates에 "푸른마을".
  - `test_other_dong_excluded_and_cancelled_ignored`: 다른 동 이름 제외, `cdealType="O"`만 있는 이름 제외.
  - `test_no_candidates`: `[]` → `{"auto": False, "selected": [], "candidates": []}`.
  - `test_find_raises_when_api_down`: `requests.get`이 항상 예외 → `TransactionsUnavailable`.
  - `test_find_uses_12_months`: FakeAPI 호출 수 == 12.
- [ ] **Step 2: Run** → FAIL
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run** 전체 pytest → PASS
- [ ] **Step 5: Commit** `feat: RTMS name candidates for new apartments`

### Task 4: API 엔드포인트

**Files:**
- Modify: `backend/app.py`, `backend/apartments.py` (cfg 생성 함수)
- Test: `backend/tests/test_add_api.py`

**Interfaces:**
- Consumes: Task 1~3 전부, `scheduler.start_manual_refresh(apt_id) -> str`.
- Produces (HTTP, 프론트가 씀):
  - `GET /api/apartments` 항목에 `custom: bool`, `photoUrl: str | null` 추가.
  - `GET /api/apartments/search?q=` → `200 {"results": [parse_complex_list 항목 + "existingId": str|null]}`; q 2자 미만 400.
  - `POST /api/apartments/candidates` body `{complexNo, query}` → `200 {"complex": 항목, "auto", "selected", "candidates"}`; 이미 있으면 `200 {"existingId": id}`; 단지 못 찾음 400; RTMS 장애 503 `{"error": "잠시 뒤 다시 시도해 주세요"}`.
  - `POST /api/apartments` body `{complexNo, query, searchNames: [..] | null, buildYear: str | null}` (`buildYear` = 고른 후보들의 건축년도가 모두 같을 때 그 값, 아니면 null — 클라이언트가 candidates 응답에서 계산) → `201 {"apartment": /api/apartments 항목과 같은 모양, "refresh": "started"|"busy"|..., "note": str|null}`; 이미 있으면 `200` 같은 모양(기존 단지). 상한 409 `{"error": "추가할 수 있는 단지는 최대 20개예요"}`.
  - `DELETE /api/apartments/<id>` → `200 {"ok": true}`; config 단지 403; 없음 404.
  - `apartments.make_config(complex: dict, search_names: list[str] | None, build_year: str | None) -> tuple[str, dict]` — `search_names`가 비었거나 None이면 `[complex["name"]]`, `note`용으로 호출부가 "실거래가 이름을 못 찾았어요 — 거래가 생기면 표시돼요" 사용. `search_build_year`는 인자로 준 경우만. `info = {address, totalHouseholdCount: households, useApproveYmd: moveinYm, builder, areas: sizeRange + "㎡"}`, `dong`/`gu`/`lawd_cd`/`search_dong`은 검색 항목의 `dong`/`gu`/`lawdCd`/`dong`, `photo_url = photoUrl`, `added_at` = 현재 ISO 시각.
  - 검색 결과 보관: `app._recent_search: dict[complexNo, (expires_at, item)]`, TTL 600초, 만료면 `search_complexes(query)`로 재조회.

- [ ] **Step 1: Write failing tests** (`search_complexes`, `find_name_candidates`, `start_manual_refresh`는 monkeypatch)
  - `test_search_marks_existing`: 결과에 111964 → `existingId == "hillstate-nokbun"`.
  - `test_add_flow`: search → candidates(auto) → POST → 201, `apartment.custom is True`, `GET /api/apartments`에 포함, `photoUrl` 채워짐, `start_manual_refresh`가 새 id로 호출됨.
  - `test_add_double_submit`: 같은 POST 두 번 → 두 번째 200, 같은 id, 목록에 하나.
  - `test_add_after_search_expired`: `_recent_search` 비운 뒤 POST → `search_complexes`가 `query`로 다시 호출되고 201.
  - `test_add_none_found_note`: `searchNames: null` → `note == "실거래가 이름을 못 찾았어요 — 거래가 생기면 표시돼요"`, cfg `search_names == [name]`.
  - `test_add_refresh_busy_note`: `start_manual_refresh`가 `"busy"` → `note == "06:00 갱신 때 채워져요"`, 201.
  - `test_candidates_api_down`: `TransactionsUnavailable` → 503.
  - `test_limit_409`, `test_unknown_complex_400`.
  - `test_delete`: 추가 → 즐겨찾기 PUT → DELETE 200 → `/api/favorites`에서 빠짐, `/api/apartments`에서 빠짐. config 단지 403, 없는 id 404.
- [ ] **Step 2: Run** → FAIL
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run** 전체 pytest → PASS
- [ ] **Step 5: Commit** `feat: apartment search/add/delete API`

### Task 5: 프론트엔드 (검색 시트·이름 확인·삭제·사진)

**Files:**
- Modify: `frontend/src/api/index.js`, `frontend/src/components/Dashboard.jsx`, `frontend/src/components/ApartmentCard.jsx`, `frontend/src/App.css`
- Create: `frontend/src/components/AddApartmentSheet.jsx`

**Interfaces:**
- Consumes: Task 4 HTTP.
- Produces:
  - `api`: `searchComplexes(q) -> Promise<results[]>`, `fetchNameCandidates(complexNo, query)`, `addApartment(complexNo, query, searchNames)`, `deleteApartment(id)`.
  - `<AddApartmentSheet onClose={() => void} onAdded={(apartment, note) => void} onExisting={(id) => void} />`
  - `ApartmentCard`에 prop `onDelete?: () => void` (있을 때만 삭제 버튼), 사진은 `apartment.photoUrl || /apt/<id>.jpg`.
  - Dashboard: 헤더 "비교" 옆 "+ 추가" 버튼(비교 모드에서는 숨김). `onAdded` → 목록에 추가, 새 단지의 구로 `guFilter` 설정 후 선택, note를 기존 `refreshNote`로 표시하고 기존 새로고침 폴링(`fetchRefreshStatus`)을 그 단지로 시작. `onExisting` → 그 단지 선택. 삭제 → `window.confirm` → `deleteApartment` → 목록에서 제거 → 첫 단지 선택.
  - 시트 화면: 스펙 6.5 스케치대로. 상태: 입력/검색 중/결과 없음("검색 결과가 없어요")/확인 단계(체크박스 + "해당 없음")/추가 중/에러 메시지. "이미 있음" 항목은 누르면 `onExisting`.

- [ ] **Step 1: Implement** 위 Interfaces.
- [ ] **Step 2: Run** `npx eslint .` → 0 problems, `npm test` → PASS, `npx vite build --outDir <scratch>` → 성공.
- [ ] **Step 3: Browser verify** (backend는 `RUN_SCHEDULER=0`, `PUBLIC_DATA_VERIFY_SSL=0`): "녹번" 검색 → 힐스테이트녹번 "이미 있음" → 누르면 그 단지 이동 / 목록에 없는 단지 하나 검색·추가 → 자동 또는 확인 단계 → 새 구 칩·단지 선택·수집 진행 표시 / 그 단지 즐겨찾기 후 삭제 → 첫 단지 이동, 즐겨찾기 칩에서 빠짐 / 오피스텔만 나오는 검색어 → "검색 결과가 없어요". 콘솔 에러 없음. 스크린샷.
- [ ] **Step 4: Commit** `feat: add/delete apartments from the app`

### Task 6: 마무리

- [ ] **Step 1:** `PROJECT_STRUCTURE.md`(git 미추적 — 수정만, 커밋 안 함)의 API 표에 새 엔드포인트 4개, 5절에 "화면에서 추가한 단지는 Redis `custom_apartments`에 저장" 한 줄 추가.
- [ ] **Step 2: Run** backend 전체 pytest, frontend lint·test·build 모두 통과 확인.
- [ ] **Step 3: Commit** 플랜 문서 체크 상태 `docs: mark add-apartment plan done`
