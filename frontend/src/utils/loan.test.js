import { describe, it, expect } from 'vitest';
import { maxLoan, effectiveLtv, monthlyPayment, amortizationSummary } from './loan';

describe('maxLoan (투기과열지구)', () => {
  it('9억 이하는 40%', () => {
    expect(maxLoan(50000)).toBe(20000);
    expect(maxLoan(90000)).toBe(36000);
  });
  it('9~15억 구간은 20% 추가', () => {
    expect(maxLoan(100000)).toBe(38000); // 3.6억 + 1억×20%
    expect(maxLoan(150000)).toBe(48000); // 3.6억 + 6억×20%
  });
  it('15억 초과분은 0%', () => {
    expect(maxLoan(200000)).toBe(48000);
  });
  it('잘못된 입력은 0', () => {
    expect(maxLoan(-1)).toBe(0);
    expect(maxLoan('abc')).toBe(0);
  });
});

describe('maxLoan (생애최초)', () => {
  it('LTV 80%, 한도 6억', () => {
    expect(maxLoan(50000, { firstHome: true })).toBe(40000);
    expect(maxLoan(100000, { firstHome: true })).toBe(60000);
  });
});

describe('상환 계산', () => {
  it('실효 LTV', () => {
    expect(effectiveLtv(100000, 40000)).toBe(40);
    expect(effectiveLtv(0, 1000)).toBe(0);
  });
  it('원리금균등 월 상환액 (3억, 4%, 30년 ≈ 143.2만원)', () => {
    expect(monthlyPayment(30000, 4, 30)).toBeCloseTo(143.22, 1);
  });
  it('금리 0%면 원금을 나눈 값', () => {
    expect(monthlyPayment(12000, 0, 10)).toBe(100);
  });
  it('총 이자 = 총 상환 − 원금', () => {
    const s = amortizationSummary(30000, 4, 30);
    expect(s.months).toBe(360);
    expect(s.totalInterest).toBeCloseTo(s.totalPayment - 30000, 6);
  });
});
