import { describe, it, expect } from 'vitest';
import { formatEok1, formatEok, formatAxisEok, shortMonth, shortDate, monthTooltipLabel } from './format';
import { monthlySummary } from './stats';

describe('format', () => {
  it('억 단위', () => {
    expect(formatEok1(85000)).toBe('8.5억');
    expect(formatEok1(80000)).toBe('8.0억');
    expect(formatEok(80000)).toBe('8억');
    expect(formatEok(85000)).toBe('8.5억');
    expect(formatEok(null)).toBe('—');
    expect(formatAxisEok(120000)).toBe('12');
  });
  it('날짜', () => {
    expect(shortMonth('2025-06')).toBe('25.06');
    expect(shortDate('2025-06-14')).toBe('25.06.14');
    expect(monthTooltipLabel('25.06')).toBe('2025년 06월');
  });
});

describe('monthlySummary', () => {
  it('월별 평균·최저·최고·건수 (월 오름차순)', () => {
    const txs = [
      { dealMonth: '2025-02', price: 100 },
      { dealMonth: '2025-01', price: 90 },
      { dealMonth: '2025-02', price: 121 },
    ];
    expect(monthlySummary(txs)).toEqual([
      { month: '2025-01', avg: 90, min: 90, max: 90, count: 1 },
      { month: '2025-02', avg: 111, min: 100, max: 121, count: 2 },
    ]);
  });
  it('빈 입력', () => {
    expect(monthlySummary([])).toEqual([]);
  });
});
