import { describe, it, expect } from 'vitest';
import {
  getAreaType, toPyeong, supplyLabel, areaLabel, areasWithPyeong, extractAreaTypes, supplyRangeLabel,
} from './areaType';

describe('getAreaType', () => {
  it('전용면적을 평형 타입으로 묶는다', () => {
    expect(getAreaType(59.97)).toBe('59');
    expect(getAreaType(84.9)).toBe('84');
    expect(getAreaType(114)).toBe('114');
    expect(getAreaType(200)).toBe('156');
  });
  it('경계값', () => {
    expect(getAreaType(65)).toBe('59');
    expect(getAreaType(65.01)).toBe('74');
  });
  it('없거나 0 이하면 null', () => {
    expect(getAreaType(0)).toBeNull();
    expect(getAreaType(undefined)).toBeNull();
    expect(getAreaType('')).toBeNull();
  });
});

describe('labels', () => {
  it('공급면적 라벨', () => {
    expect(toPyeong(113)).toBe(34);
    expect(supplyLabel(112.6)).toBe('113㎡(34평)');
    expect(supplyLabel(0)).toBe('');
    expect(areaLabel('84')).toBe('113㎡(34평)');
    expect(areaLabel(59.5)).toBe('80㎡(24평)');
  });
  it('config 면적 문자열 변환', () => {
    expect(areasWithPyeong('59㎡, 84㎡')).toBe('80㎡(24평), 113㎡(34평)');
    // 범위(네이버 표기)는 이미 공급면적 — 전용으로 다시 환산하지 않는다
    expect(areasWithPyeong('66~156㎡')).toBe('66~156㎡(20~47평)');
    expect(areasWithPyeong('')).toBe('');
  });
  it('공급면적 범위 라벨 (네이버 검색으로 추가한 단지)', () => {
    expect(supplyRangeLabel('66~152')).toBe('66~152㎡(20~46평)');
    expect(supplyRangeLabel('84')).toBe('84㎡(25평)');
    expect(supplyRangeLabel('')).toBe('');
  });
  it('면적 타입 추출은 중복 없이 정렬', () => {
    expect(extractAreaTypes([{ area: 84.9 }, { area: 59.9 }, { area: 84.1 }, { area: 0 }]))
      .toEqual(['59', '84']);
  });
});
