// TransactionChart·CompareView 공용 recharts 스타일
export const CHART_MARGIN = { top: 8, right: 12, left: -8, bottom: 0 };

export const GRID_PROPS = { strokeDasharray: '3 3', stroke: '#f2f4f6', vertical: false };

export const X_AXIS_PROPS = {
  dataKey: 'label',
  tick: { fontSize: 11, fill: '#8b95a1' },
  tickLine: false,
  axisLine: { stroke: '#e5e8eb' },
  interval: 'preserveStartEnd',
};

export const Y_AXIS_PROPS = {
  tick: { fontSize: 11, fill: '#8b95a1' },
  tickLine: false,
  axisLine: false,
  width: 42,
  unit: '억',
  domain: ['auto', 'auto'],
};

export const TOOLTIP_STYLE = {
  fontSize: '13px',
  borderRadius: '12px',
  border: 'none',
  boxShadow: '0 8px 24px rgba(25, 31, 40, 0.12)',
};
