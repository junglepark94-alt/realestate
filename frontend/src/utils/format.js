// 가격 단위는 모두 만원.

/** 만원 → "8.5억" (소수 1자리 고정) */
export const formatEok1 = (manwon) => `${(manwon / 10000).toFixed(1)}억`;

/** 만원 → "8억" / "8.5억" (정수면 소수점 생략), 값 없으면 '—' */
export const formatEok = (manwon) => {
  if (manwon == null) return '—';
  const eok = manwon / 10000;
  return Number.isInteger(eok) ? `${eok}억` : `${eok.toFixed(1)}억`;
};

/** 차트 Y축 눈금: 만원 → "8" / "8.5" (단위 '억'은 축 unit으로 붙음) */
export const formatAxisEok = (manwon) => {
  const eok = manwon / 10000;
  return Number.isInteger(eok) ? `${eok}` : eok.toFixed(1);
};

/** "2025-06" → "25.06" */
export const shortMonth = (ym) => ym.slice(2).replace('-', '.');

/** "2025-06-14" → "25.06.14" */
export const shortDate = (ymd) => ymd.slice(2).replace(/-/g, '.');

/** 차트 툴팁 라벨: "25.06" → "2025년 06월" */
export const monthTooltipLabel = (label) => `20${label.replace('.', '년 ')}월`;
