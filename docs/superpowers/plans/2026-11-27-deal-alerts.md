# 실거래 텔레그램 알림 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 화면에서 🔔를 켠 단지에 새 실거래(또는 해제)가 잡히면 사용자 텔레그램으로 알린다.

**Architecture:** `backend/alerts.py`가 저장(어느 단지가 켜졌는지, 본 거래 키), 비교, 메시지 작성, 텔레그램 전송을 맡는다. 스케줄러가 단지의 실거래를 새로 받은 직후 `alerts.check`를 부른다. 화면은 ★ 옆 🔔 토글.

**Tech Stack:** Flask, requests(Telegram Bot API `sendMessage`), pytest · React, axios

**Spec:** `docs/superpowers/specs/2026-11-27-deal-alerts-design.md`

## Global Constraints

- 환경 변수 `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` — 둘 다 있어야 기능이 켜짐. 토큰은 로그·응답·예외 메시지에 절대 안 나옴.
- 저장 키: `alerts` → `{"ids": [...]}`, `alert_seen_<id>` → `{"keys": [...]}` (중복 허용 리스트).
- 거래 키: `f"{date}|{price}|{floor}|{area}"`.
- 해제 판정 창: 거래 날짜가 오늘로부터 6개월 이내.
- 문구(정확히): 켤 때 `🔔 {name} 실거래 알림을 켰어요` / 새 거래 제목 `🏠 {name} 새 실거래` / 해제 제목 `❌ {name} 해제된 거래` / 거래 줄 `{yy.mm.dd} · {공급㎡(평)} · {floor}층 · {x.x}억` / 에러 `텔레그램 설정이 필요해요`(미설정), `텔레그램 설정을 확인해 주세요`(전송 실패).
- 공급면적 라벨은 프론트 `areaLabel`과 같은 표(39→52, 49→66, 59→80, 74→99, 84→113, 114→151, 134→178, 156→198; 전용 경계 42/52/65/78/92/120/145).

## Review Focus

1. 실거래 API 장애로 빈 목록을 받음 → 해제 알림 폭탄 없이 건너뜀. (Task 1 테스트)
2. 텔레그램 전송 실패 → "본 것"을 갱신하지 않아 다음 갱신 때 다시 보냄. (Task 1 테스트)
3. 전송 실패 예외·로그에 봇 토큰이 섞임 → 가려짐. (Task 1 테스트)
4. 같은 날·같은 층·같은 가격·같은 면적 거래 2건 → 두 건 모두 새 거래로 잡힘(키 개수 비교). (Task 1 테스트)
5. 알림 켠 추가 단지를 삭제 → 알림도 꺼짐. (Task 2 테스트)

---

### Task 1: `backend/alerts.py`

**Files:** Create `backend/alerts.py`, Test `backend/tests/test_alerts.py`

**Interfaces — Produces:**
- `class AlertSendError(Exception)`
- `is_configured() -> bool`
- `deal_key(tx: dict) -> str`
- `area_label(area: float) -> str` → `"113㎡(34평)"`, 빈 값이면 `""`
- `enabled_ids() -> list[str]`
- `enable(apt_id: str, name: str, transactions: list[dict]) -> None` — 본 것 저장 후 확인 메시지 전송; 전송 실패 시 `AlertSendError`를 올리고 **켜지 않음**(저장 롤백).
- `disable(apt_id: str) -> None` (본 것도 삭제)
- `check(apt_id: str, name: str, transactions: list[dict], today: date | None = None) -> dict` → `{"new": [tx], "cancelled": [tx], "sent": bool}`. 꺼져 있거나 미설정이면 `{"new": [], "cancelled": [], "sent": False}`. `transactions`가 비었는데 본 것이 있으면 아무것도 안 함.
- `send_telegram(text: str) -> None` — `POST https://api.telegram.org/bot{token}/sendMessage` json `{chat_id, text}`, timeout 10, 실패 시 토큰을 `***`로 가린 메시지로 `AlertSendError`.

- [ ] **Step 1: 실패하는 테스트** (`requests.post`를 기록용 가짜로 교체, env는 monkeypatch)
  - `test_not_configured`: env 없음 → `is_configured() is False`, `check(...)["sent"] is False`.
  - `test_area_label`: `area_label(84.9) == "113㎡(34평)"`, `area_label(59.5) == "80㎡(24평)"`, `area_label(0) == ""`.
  - `test_enable_baselines_and_confirms`: 거래 3건으로 enable → 보낸 메시지 1개 `== "🔔 테스트단지 실거래 알림을 켰어요"`, 같은 3건으로 check → `new == []`, 전송 없음.
  - `test_new_deal_message`: enable 후 새 거래 `{"date":"2026-11-13","price":134000,"floor":"12","area":84.9}` 추가 check → 메시지 `== "🏠 테스트단지 새 실거래\n26.11.13 · 113㎡(34평) · 12층 · 13.4억"`; 다시 같은 목록 check → 전송 없음.
  - `test_identical_twin_deals`: 똑같은 거래 2건이 새로 생김 → `len(new) == 2`, 메시지 줄 2개.
  - `test_cancelled_recent_only` (`today=date(2026,11,27)`): enable 후 2026-10-01 거래와 2025-01-01 거래가 사라짐 → `cancelled`엔 2026-10-01만, 메시지 `❌ 테스트단지 해제된 거래` 포함, 2025 거래는 조용히 제거.
  - `test_empty_list_skips`: 본 것 있음 + `check(..., [])` → 전송 없음, 본 것 유지.
  - `test_send_failure_retries_next_time`: 전송이 예외 → `sent False`, 본 것 그대로; 다음 check(성공) → 같은 거래 전송.
  - `test_enable_send_failure_does_not_enable`: 전송 실패 → `AlertSendError`, `enabled_ids() == []`.
  - `test_token_redacted`: 토큰이 URL에 든 `ConnectionError` → `AlertSendError` 메시지와 caplog에 토큰 없음.
- [ ] **Step 2: Run** `python -m pytest tests/test_alerts.py -q` → FAIL (`ModuleNotFoundError`)
- [ ] **Step 3: Implement** — 비교는 `collections.Counter`로 키 개수 차이. 가격 표기 `f"{price/10000:.1f}억"`.
- [ ] **Step 4: Run** 전체 pytest → PASS
- [ ] **Step 5: Commit** `feat: Telegram alert core (store, diff, send)`

### Task 2: API와 갱신 연결

**Files:** Modify `backend/app.py`, `backend/scheduler.py`, `backend/apartments.py`; Test `backend/tests/test_alerts_api.py`

**Interfaces — Consumes** Task 1 전부. **Produces (HTTP):**
- `GET /api/alerts` → `{"configured": bool, "ids": [...]}` (목록에 없는 id 제외)
- `PUT /api/alerts/<id>` → 200 `{"ids": [...]}`; 없는 단지 404; 미설정 400 `{"error": "텔레그램 설정이 필요해요"}`; 전송 실패 502 `{"error": "텔레그램 설정을 확인해 주세요"}`. 기준 거래는 `get_transactions(apt, months=24, apt_id=id)`.
- `DELETE /api/alerts/<id>` → 200 `{"ids": [...]}`
- `scheduler._refresh_transactions(apt_id)`가 받은 데이터로 `alerts.check(apt_id, name, data)` 호출 (예외는 로그만).
- `apartments.remove_custom`이 `alerts.disable(apt_id)` 호출.

- [ ] **Step 1: 실패하는 테스트**
  - `test_alerts_get_reports_configured`, `test_put_requires_config_400`, `test_put_send_failure_502`, `test_put_and_delete` (PUT → ids 포함, 확인 메시지 1건; DELETE → 빠짐), `test_put_unknown_404`.
  - `test_refresh_triggers_check`: `get_transactions`를 새 거래 포함 목록으로 바꾸고 `scheduler._refresh_transactions(id)` → 텔레그램 전송 1건.
  - `test_removing_custom_apartment_disables_alert`.
- [ ] **Step 2: Run** → FAIL
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run** 전체 pytest → PASS
- [ ] **Step 5: Commit** `feat: alert API and refresh hook`

### Task 3: 화면 🔔 토글 + 설정 안내

**Files:** Modify `frontend/src/api/index.js`, `frontend/src/components/Dashboard.jsx`, `frontend/src/components/ApartmentCard.jsx`, `frontend/src/App.css`; Create `docs/telegram-alerts.md`

**Interfaces — Produces:**
- api: `fetchAlerts() -> {configured, ids}`, `setAlert(id, on) -> ids` (에러는 서버 `error` 문구로 throw).
- `ApartmentCard` props: `alertsConfigured`, `alertOn`, `onToggleAlert` — `alertsConfigured`일 때만 ★ 옆 🔔 버튼(`aria-pressed`, 꺼짐 표시는 흐리게).
- Dashboard: 시작 시 `fetchAlerts`; 토글 실패 시 `window.alert(메시지)`.
- `docs/telegram-alerts.md`: BotFather로 봇 만들기 → 토큰, 봇에 아무 메시지 → `https://api.telegram.org/bot<토큰>/getUpdates`에서 `chat.id` 확인 → Railway Variables에 두 값 → 재배포 → 화면 🔔.

- [ ] **Step 1: Implement**
- [ ] **Step 2: Run** `npx eslint .` 0 problems, `npm test` PASS, 빌드 성공.
- [ ] **Step 3: Browser verify** (로컬, 가짜 텔레그램 서버 없이): 설정 없음 → 🔔 안 보임. `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`를 일부러 틀린 값으로 넣고 재시작 → 🔔 보임, 켜면 "텔레그램 설정을 확인해 주세요" 알림 후 꺼진 상태 유지. 콘솔 에러 없음. (실제 전송은 사용자가 토큰을 넣은 뒤 확인.)
- [ ] **Step 4: Commit** `feat: bell toggle for deal alerts + setup guide`
