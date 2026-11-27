import { useEffect, useState } from 'react';

const STEPS = [
  { key: 'listings', label: '네이버 매물' },
  { key: 'transactions', label: '국토부 실거래가' },
];

// 단지를 막 추가했을 때 첫 수집 진행 상황: 단계 + 경과 시간
function CollectingCard({ phase, startedAt }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const secs = Math.max(0, Math.round((now - startedAt) / 1000));
  const activeIndex = Math.max(0, STEPS.findIndex((s) => s.key === phase));

  return (
    <div className="card collecting-card" role="status" aria-live="polite">
      <div className="collecting-head">
        <div className="spinner collecting-spinner" />
        <div>
          <strong>새 단지 데이터를 모으는 중이에요</strong>
          <span className="collecting-time">{secs}초 · 보통 20~40초 걸려요</span>
        </div>
      </div>
      <ol className="collecting-steps">
        {STEPS.map((s, i) => {
          const state = i < activeIndex ? 'done' : i === activeIndex ? 'active' : 'pending';
          return (
            <li key={s.key} className={`collecting-step ${state}`}>
              <span className="collecting-mark">{state === 'done' ? '✓' : i + 1}</span>
              {s.label}
              {state === 'active' && <span className="collecting-now">수집 중…</span>}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export default CollectingCard;
