/** 거래 목록 → 월별 { month, avg, min, max, count } (월 오름차순). 백엔드 get_monthly_summary와 동일. */
export function monthlySummary(transactions) {
  const byMonth = {};
  for (const t of transactions) {
    (byMonth[t.dealMonth] ||= []).push(t.price);
  }
  return Object.entries(byMonth)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([month, prices]) => ({
      month,
      avg: Math.round(prices.reduce((s, p) => s + p, 0) / prices.length),
      min: Math.min(...prices),
      max: Math.max(...prices),
      count: prices.length,
    }));
}
