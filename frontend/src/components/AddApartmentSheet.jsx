import { useEffect, useState } from 'react';
import {
  searchComplexes, fetchNameCandidates, addApartment, fetchAddLimits,
} from '../api';

// 고른 후보들의 건축년도가 모두 같을 때만 그 값을 실거래가 필터로 쓴다
function commonBuildYear(candidates, names) {
  const years = new Set(candidates.filter((c) => names.includes(c.name)).map((c) => c.buildYear));
  return years.size === 1 ? [...years][0] : null;
}

const NONE = '__none__'; // "해당 없음"

function AddApartmentSheet({ onClose, onAdded, onExisting }) {
  const [query, setQuery] = useState('');
  const [searchedQuery, setSearchedQuery] = useState('');
  const [results, setResults] = useState(null); // null = 아직 검색 안 함
  const [busy, setBusy] = useState(null); // 'search' | complexNo(추가 중)
  const [error, setError] = useState(null);
  const [confirm, setConfirm] = useState(null); // { complex, candidates, picked: Set }
  const [limits, setLimits] = useState(null); // { custom, max }

  useEffect(() => {
    fetchAddLimits().then(setLimits).catch(() => setLimits(null));
  }, []);
  const full = limits != null && limits.custom >= limits.max;

  const search = async (e) => {
    e.preventDefault();
    const q = query.trim();
    if (q.length < 2) {
      setError('검색어를 2자 이상 입력해 주세요');
      return;
    }
    setError(null);
    setBusy('search');
    try {
      setResults(await searchComplexes(q));
      setSearchedQuery(q);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const finish = async (complex, names, buildYear) => {
    setBusy(complex.complexNo);
    setError(null);
    try {
      const res = await addApartment(complex.complexNo, searchedQuery, names, buildYear);
      onAdded(res.apartment, res.note, res.refresh);
    } catch (err) {
      setError(err.message);
      setBusy(null);
    }
  };

  const pick = async (item) => {
    if (item.existingId) {
      onExisting(item.existingId);
      return;
    }
    setBusy(item.complexNo);
    setError(null);
    try {
      const r = await fetchNameCandidates(item.complexNo, searchedQuery);
      if (r.existingId) {
        onExisting(r.existingId);
        return;
      }
      if (r.auto) {
        await finish(r.complex, r.selected, commonBuildYear(r.candidates, r.selected));
        return;
      }
      setConfirm({
        complex: r.complex,
        candidates: r.candidates,
        picked: new Set(r.selected.length ? r.selected : r.candidates.length ? [] : [NONE]),
      });
      setBusy(null);
    } catch (err) {
      setError(err.message);
      setBusy(null);
    }
  };

  const togglePick = (name) => {
    setConfirm((c) => {
      const picked = new Set(c.picked);
      if (name === NONE) return { ...c, picked: new Set(picked.has(NONE) ? [] : [NONE]) };
      picked.delete(NONE);
      if (picked.has(name)) picked.delete(name);
      else picked.add(name);
      return { ...c, picked };
    });
  };

  const submitConfirm = () => {
    const names = [...confirm.picked].filter((n) => n !== NONE);
    finish(confirm.complex, names.length ? names : null, names.length
      ? commonBuildYear(confirm.candidates, names) : null);
  };

  return (
    <div className="popup-overlay add-sheet-overlay" onClick={onClose}>
      <div className="popup-content add-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="popup-header">
          <span>{confirm ? '실거래가 이름 확인' : '단지 추가'}</span>
          <button type="button" className="popup-close" onClick={onClose} aria-label="닫기">&times;</button>
        </div>

        {limits && (
          <p className={`add-limit ${full ? 'full' : ''}`}>
            추가한 단지 <b>{limits.custom}</b> / {limits.max}
            {full
              ? ' · 더 추가하려면 추가한 단지를 지워 주세요'
              : ` · ${limits.max - limits.custom}개 더 추가할 수 있어요`}
          </p>
        )}

        {!confirm && (
          <>
            <form className="add-search" onSubmit={search}>
              <input
                autoFocus
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="아파트 이름 (예: 녹번)"
                enterKeyHint="search"
              />
              <button type="submit" disabled={busy === 'search'}>
                {busy === 'search' ? '검색 중…' : '검색'}
              </button>
            </form>
            {busy === 'search' && <p className="add-hint">네이버 부동산에서 찾는 중이에요 (5~10초)</p>}
            {error && <p className="add-error">{error}</p>}
            {results && results.length === 0 && busy !== 'search' && (
              <p className="empty-text">
                검색 결과가 없어요
                <br />
                <small>이름 일부나 동네·역 이름(예: 아이파크포레, 녹번)으로 검색해 보세요</small>
              </p>
            )}
            {results && results.length > 0 && (
              <ul className="add-results">
                {results.map((r) => (
                  <li key={r.complexNo} className="add-result">
                    <div className="add-result-text">
                      <strong>{r.name}</strong>
                      <span>
                        {r.gu} {r.dong} · {r.households.toLocaleString('ko-KR')}세대
                        {r.moveinYm ? ` · ${r.moveinYm.slice(0, 4)}` : ''}
                      </span>
                    </div>
                    <button
                      type="button"
                      className={`add-result-btn ${r.existingId ? 'existing' : ''}`}
                      onClick={() => pick(r)}
                      disabled={busy !== null || (full && !r.existingId)}
                    >
                      {r.existingId ? '이미 있음' : busy === r.complexNo ? '확인 중…' : '추가'}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}

        {confirm && (
          <>
            <p className="add-confirm-lead">
              국토부 실거래가에서는 <b>{confirm.complex.name}</b>이(가) 어떤 이름인가요? (여러 개 가능)
            </p>
            <ul className="add-candidates">
              {confirm.candidates.map((c) => (
                <li key={`${c.name}-${c.buildYear}`}>
                  <label>
                    <input
                      type="checkbox"
                      checked={confirm.picked.has(c.name)}
                      onChange={() => togglePick(c.name)}
                    />
                    <span>{c.name}</span>
                    <small>{c.buildYear} · {c.count}건</small>
                  </label>
                </li>
              ))}
              <li>
                <label>
                  <input type="checkbox" checked={confirm.picked.has(NONE)} onChange={() => togglePick(NONE)} />
                  <span>해당 없음</span>
                </label>
              </li>
            </ul>
            {error && <p className="add-error">{error}</p>}
            <div className="add-confirm-actions">
              <button type="button" className="add-back" onClick={() => setConfirm(null)} disabled={busy !== null}>
                뒤로
              </button>
              <button
                type="button"
                className="add-done"
                onClick={submitConfirm}
                disabled={busy !== null || confirm.picked.size === 0}
              >
                {busy ? '추가 중…' : '완료'}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export default AddApartmentSheet;
