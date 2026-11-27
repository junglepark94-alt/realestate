# 화면에서 단지 검색·추가 — 설계

작성일: 2026-11-27 · 상태: 검토 대기

## 1. 목적

지금은 단지를 추가하려면 `backend/config.py`의 `APARTMENTS`에 손으로 항목을 넣고 재배포해야 한다.
가족이 **가끔 한두 개** 관심 단지를 넣을 수 있도록, 화면에서 아파트명을 검색해 골라 추가하게 한다.
추가한 단지는 기존 단지와 똑같이 매물·실거래가가 매일 06:00에 갱신된다.

## 2. 목표 / 비목표 / 실패 조건

**목표**
- 폰에서 아파트명 입력 → 검색 결과에서 골라 추가 → 바로 그 단지 화면으로 이동.
- 필요한 설정값(네이버 단지번호, 구 코드, 동, 입주년도, 세대수, 건설사, 사진)을 사람이 조사하지 않아도 자동으로 채운다.
- 실거래가 단지명이 애매할 때만 한 단계 더 물어본다 (사용자가 고른 방식 B).
- 화면에서 추가한 단지는 화면에서 지울 수 있다.

**비목표**
- 로그인·사용자별 목록 (가족 공용, 링크만 있으면 사용 — 즐겨찾기와 같은 모델).
- `config.py` 단지를 화면에서 수정·삭제.
- 추가한 단지의 설정을 화면에서 편집 (잘못 추가했으면 지우고 다시 추가).
- 서울 외 지역 차단 (막지 않지만 따로 신경 쓰지도 않음).

**실패 조건 (동작은 해도 실패로 본다)**
- 실거래가가 이름 불일치로 **조용히 0건**이 되는 단지가 생김.
- 단지 추가 때문에 매일 갱신이 네이버에 막히거나, 기존 단지 데이터가 깨짐.
- 재배포·재시작 후 추가한 단지가 사라짐.

## 3. 제약

- 백엔드: Flask, gunicorn **worker 1개 / thread 4개** (메모리 상태 공유 전제). Railway, 컨테이너 파일시스템은 휘발성 → 영구 저장은 `cache` 모듈(운영은 Redis).
- 네이버: `new.land.naver.com` API는 429(rate limit). **`land.naver.com` 구 도메인**만 안정적으로 동작(기존 매물 스크래퍼와 같은 도메인). 모든 Playwright 작업은 `naver_land`의 단일 Playwright 스레드(`_pw_executor`)를 거쳐야 한다.
- 공공 API(RTMS): 구(5자리 lawd_cd)·월 단위 조회. 단지 식별자가 없어 **이름 문자열로 매칭**한다.
- 현재 단지 정의를 쓰는 곳: `app.py`, `scheduler.py`, `services/naver_land.py`, `services/public_data.py`, `sync_listings.py` — 모두 `from config import APARTMENTS`.

## 4. 확인된 사실 (리서치)

**네이버 단지 검색** — `https://land.naver.com/search/complex.naver?query=<검색어>` 페이지를 열면 페이지가
`POST https://land.naver.com/search/complexSearch.naver` 를 호출하고, 응답 JSON의 `complexInfo.complexList[]`에 최대 20개가 온다. 항목 예:

```json
{"complexCode": "111964", "complexName": "힐스테이트녹번", "address": "서울시 은평구 녹번동 ...",
 "cortarNo": "1138010200", "dvsnName": "은평구", "secName": "녹번동",
 "complexTypeCode": "A01", "complexTypeName": "아파트", "moveinYm": "2019.05",
 "constructCompany": "현대엔지니어링(주)", "sizeRangeDisplay": "66~156", "houseHoldNumber": "952",
 "thumbnailUrl1": "https://landthumb-phinf.pstatic.net/...type=f120"}
```

- `cortarNo` 앞 5자리 = RTMS `lawd_cd` (예: 1138010200 → 11380).
- `complexTypeName`에 오피스텔 등도 섞여 오므로 **아파트만** 남긴다.
- 기존 매물 스크래퍼와 같은 방식(페이지 이동 + 응답 가로채기)으로 확인함 (2026-11-27, 로컬).

**실거래가 이름 불일치 사례** (현재 config·캐시에서)
- 네이버 "관악드림타운" → RTMS "관악드림(동아)", "관악드림(삼성)" — **한 단지가 여러 이름**.
- 네이버 "염창동아3차" → RTMS 검색어 "동아3" + 동 필터.
- 네이버 "DMC우방" → RTMS "DMC우방" + 동 필터(증산동).
- 그래서 매칭은 **동(umdNm) + 건축년도(buildYear)** 로 후보를 좁히고, 이름은 보조로 쓴다.

## 5. 접근 방식

| | 방식 | 장단점 | 결정 |
|---|---|---|---|
| A | 검색 → 고르면 끝, 실거래가 이름은 서버가 자동 선택 | 가장 간단. 매칭이 틀리면 실거래가가 조용히 0건 | 제외 |
| **B** | 검색 → 고르기 → **애매할 때만** 실거래가 이름 확인(복수 선택) | 대부분 한 번에 끝나고, 애매하면 한 단계 더 | **선택 (사용자)** |
| C | 네이버 링크 붙여넣기 | 폰에서 불편, 결국 같은 네이버 조회 필요 | 제외 |
| D | 실거래가 데이터로만 검색 | 네이버 단지번호가 없어 매물이 안 나옴 | 제외 |

## 6. 설계

### 6.1 단지 목록 저장소 (`backend/apartments.py` 신설)

- 화면에서 추가한 단지는 cache 키 `custom_apartments` 에 `{ "ids": [...순서], "items": {id: 설정} }` 으로 저장.
- 설정 형식은 `config.APARTMENTS` 항목과 **같은 키**를 쓴다 (`name, dong, gu, lawd_cd, complex_no, search_names, search_dong, search_build_year, info`) + 추가 필드 `custom: true`, `photo_url`, `added_at`.
- id = `naver-<complexNo>` (config의 slug id와 겹치지 않음).
- **통합 방식:** 기존 코드가 모두 `config.APARTMENTS` dict 객체를 import해 쓰므로, 시작 시 저장된 단지를 **그 dict에 그대로 넣고**, 추가·삭제 때도 같은 dict를 수정한다. 같은 객체를 공유하므로 import한 모듈을 고칠 필요가 없다.
  - 수정은 모듈 lock 안에서. dict를 순회하는 곳(`refresh_all`, `/api/apartments`, `_district_configs`, sync 스크립트)은 `list(APARTMENTS.items())` 스냅샷을 순회하도록 바꾼다 (순회 중 추가·삭제 시 `RuntimeError` 방지).
  - 시작 시 로드는 `app.py`에서 스케줄러 시작 **전에** 한다. `sync_listings.py`도 같은 로드를 호출해 추가 단지까지 보낸다.
- config 단지와 같은 `complex_no`는 추가할 수 없다 (이미 있음 → 그 단지로 이동).
- 추가 단지 수 상한: **20개** (매일 갱신 시간·네이버 차단 위험 제한). 넘으면 안내 메시지.

### 6.2 네이버 단지 검색 (`naver_land.search_complexes(query)`)

- 위 4절 방식. Playwright 스레드에서 실행, 타임아웃 20초.
- 반환: 아파트만, 최대 10개 — `complexNo, name, address, gu, dong, lawdCd, moveinYm, households, builder, sizeRange, photoUrl, alreadyAdded(id 또는 null)`.
- 검색어는 2자 이상. 연속 검색은 Playwright 스레드가 줄을 세우므로 별도 rate limit 없음(가족 용도).

### 6.3 실거래가 이름 후보 (`public_data.find_name_candidates(lawd_cd, dong, build_year, naver_name)`)

1. 해당 구의 **최근 12개월** RTMS 원본을 조회 (`_fetch_month`, 12회 호출. 추가할 때만 발생).
2. `umdNm == dong` 인 거래만 남겨 `aptNm`별로 묶는다: `{aptNm, buildYear, count}`.
3. 점수:
   - 건축년도 일치(`buildYear == moveinYm` 앞 4자리) — 가장 강한 신호.
   - 이름 유사도: 공백·괄호·"아파트"·"단지"·"차" 제거 후 포함 관계 / 공통 글자 비율. (영문↔한글 표기 차이 등 완벽할 필요 없음 — 애매하면 사용자에게 물으므로.)
4. **자동 결정 조건:** 동 + 건축년도가 같은 이름이 1개 이상이고, 그 이름들이 모두 네이버 이름과 유사도 기준을 넘으면 → 그 이름들 전부를 자동 선택 (예: 관악드림(동아)+(삼성)). 그 외에는 **확인 단계**로.
5. 확인 단계 후보: 같은 동의 이름을 점수순 최대 8개, 각 `이름 · 건축년도 · 최근 12개월 거래 n건` 표시, 자동 추천분은 미리 체크.
6. 결과로 저장하는 설정: `search_names = [고른 aptNm들]`, `search_dong = dong`, `search_build_year` = 고른 이름들의 건축년도가 모두 같을 때만 설정.
7. 후보가 0개(신축 등 거래 없음)거나 사용자가 "해당 없음"을 고르면: `search_names = [네이버 이름]` 으로 추가하고 화면에 "실거래가 이름을 못 찾았어요 — 거래가 생기면 표시돼요" 안내. **조용히 0건이 되지 않도록 사용자가 알고 넘어간다.**
8. 이 조회 실패(API 장애) 시 추가를 진행하지 않고 "잠시 뒤 다시 시도" 안내.

### 6.4 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/apartments/search?q=` | 6.2 검색 결과 |
| POST | `/api/apartments/candidates` | body `{complexNo, query}` → 네이버 정보 + 6.3 후보·자동결정 여부 `{auto: bool, candidates: [...], selected: [...]}` |
| POST | `/api/apartments` | body `{complexNo, query, searchNames: [...] \| null}` → 단지 저장, 즉시 해당 단지 수동 새로고침 시작, 새 단지 객체 반환. `null`이면 6.3의 7번(후보 없음/해당 없음) 처리 |
| DELETE | `/api/apartments/<id>` | 화면에서 추가한 단지만(config 단지는 403). 목록에서 제거하고 그 단지의 `listings_*`·`transactions_*` 캐시도 지운다. 즐겨찾기는 기존 로직이 자동 제외 |

- 화면 흐름: [추가] → `candidates` 호출 → `auto: true`면 화면에 묻지 않고 바로 `POST /api/apartments`(`selected` 전달), 아니면 확인 단계를 보여준 뒤 고른 이름으로 `POST`.

- `/api/apartments` 응답 항목에 `custom: bool`, `photoUrl` 추가.
- `candidates`·`POST /api/apartments`는 단지 정보를 클라이언트에서 받지 않는다. 서버가 검색 때 메모리에 10분 보관한 결과에서 `complexNo`로 찾고, 만료됐으면 `query`로 다시 검색해 찾는다 — 클라이언트가 임의 `lawd_cd` 등을 넣지 못하게. 그래도 못 찾으면 400.
- 추가 직후 새로고침은 기존 `scheduler.start_manual_refresh`를 쓴다. `busy`(다른 단지 수집 중)면 "06:00 갱신 때 채워져요" 안내만 하고 추가는 성공.

### 6.5 화면

헤더의 "비교" 버튼 옆에 **"+ 추가"** 버튼. 누르면 전체 화면 시트:

```
┌ 단지 추가 ──────────────── ✕ ┐
│ [ 녹번               ] [검색] │
│                               │
│ 힐스테이트녹번         [추가] │
│ 은평구 녹번동 · 952세대 · 2019 │
│ 녹번역e편한세상캐슬     [추가] │
│ 은평구 응암동 · 2,569세대 · 2020│
│ 북한산푸르지오          이미 있음 │
└───────────────────────────────┘
```

[추가] → 자동 결정이면 바로 완료. 아니면:

```
┌ 실거래가 이름 확인 ─────────── ┐
│ 국토부 실거래가에서는 이 단지가 │
│ 어떤 이름인가요? (여러 개 가능) │
│ ☑ 관악드림(동아) · 2003 · 31건   │
│ ☑ 관악드림(삼성) · 2003 · 18건   │
│ ☐ 관악푸르지오 · 2004 · 22건     │
│ ☐ 해당 없음                     │
│                    [완료]       │
└───────────────────────────────┘
```

완료 → 시트 닫힘 → 새 단지의 구 칩 + 단지 선택 → 매물·실거래가는 수집 진행 상태를 기존 새로고침 표시로 보여줌.

- 화면에서 추가한 단지 카드에는 이름 옆 작은 "삭제" 버튼 → 확인창 → 삭제 → 첫 단지로 이동.
- 사진: 추가 단지는 `/apt/<id>.jpg` 대신 `photoUrl`(네이버 썸네일) 사용.
- 새 구가 생기면 구 칩이 자동으로 생긴다 (기존 정렬 규칙).

## 7. 설계자(Claude)가 정한 것 — 사용자 확인 필요

- 추가 단지 상한 20개.
- 삭제는 화면에서 추가한 단지만, 누구나 가능(확인창 있음). config 단지는 화면에서 못 지움.
- "+ 추가" 버튼은 헤더(비교 버튼 옆).
- 이름 확인 단계에 "해당 없음" 선택지 포함, 고르면 안내 문구와 함께 추가.

## 8. 빌더 재량

- 이름 유사도의 정확한 계산식과 자동 결정 임계값 (테스트에 관악드림·염창동아3차·DMC우방 사례 포함).
- 검색 결과 서버 보관 방식(메모리 dict + 만료).
- 시트 UI의 세부 스타일 (기존 `App.css` 톤 유지).
- `info.areas`는 네이버 `sizeRangeDisplay` + "㎡" 그대로 표시 (config의 기존 표기와 같음).

## 9. 테스트

- 백엔드(pytest): 검색 응답 파싱·아파트 필터, `cortarNo`→`lawd_cd`, 후보 점수와 자동 결정(위 3개 사례 + 후보 없음), 저장/재시작 로드, 순회 중 추가·삭제 안전성, config 단지 삭제 403, 중복·상한 처리, 추가 후 `refresh_all`이 새 단지를 포함.
- 프론트(vitest): 순수 로직이 생기면 그 부분. UI는 브라우저로 검색→추가→확인→삭제 흐름 확인 (네이버 검색은 로컬에서 실제 호출 가능).
