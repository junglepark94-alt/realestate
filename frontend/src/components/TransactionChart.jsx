import {
  LineChart, Line, XAxis, YAxis, CartesianGrid,
  Tooltip, ResponsiveContainer,
} from 'recharts';
import { areaLabel } from '../utils/areaType';
import { formatEok1, formatAxisEok, shortMonth, monthTooltipLabel } from '../utils/format';
import { CHART_MARGIN, GRID_PROPS, X_AXIS_PROPS, Y_AXIS_PROPS, TOOLTIP_STYLE } from '../utils/chartTheme';

const SERIES = [
  { key: 'avg', name: '평균', color: '#3182f6' },
  { key: 'max', name: '최고', color: '#f04452' },
  { key: 'min', name: '최저', color: '#00c473' },
];

function TransactionChart({ data, loading, areaType }) {
  if (loading) {
    return (
      <div className="card">
        <div className="skeleton skeleton-title" style={{ width: 150, marginBottom: 18 }} />
        <div className="skeleton skeleton-block" />
        <div className="skeleton skeleton-row" style={{ marginTop: 18 }} />
        <div className="skeleton skeleton-row" />
      </div>
    );
  }
  if (!data || !data.summary?.length) {
    return (
      <div className="card">
        <h3>실거래가 추이 &middot; {areaLabel(areaType)}</h3>
        <p className="empty-text">해당 면적의 실거래 데이터가 없습니다</p>
      </div>
    );
  }

  // Shorten month labels: "2025-06" → "25.06"
  const chartData = data.summary.map((d) => ({
    ...d,
    label: shortMonth(d.month),
  }));

  return (
    <div className="card">
      <h3>
        실거래가 추이 &middot; {areaLabel(areaType)}
        <span className="h3-sub">24개월</span>
      </h3>
      <div className="chart-wrap">
        <ResponsiveContainer width="100%" height={260}>
          <LineChart data={chartData} margin={CHART_MARGIN}>
            <CartesianGrid {...GRID_PROPS} />
            <XAxis {...X_AXIS_PROPS} />
            <YAxis {...Y_AXIS_PROPS} tickFormatter={formatAxisEok} />
            <Tooltip
              formatter={(v, name) => [formatEok1(v), name]}
              labelFormatter={monthTooltipLabel}
              contentStyle={TOOLTIP_STYLE}
            />
            {SERIES.map(({ key, name, color }) =>
              key === 'avg' ? (
                <Line key={key} type="monotone" dataKey={key} name={name} stroke={color} strokeWidth={2.5} dot={{ r: 2.5, fill: color, strokeWidth: 0 }} activeDot={{ r: 5 }} />
              ) : (
                <Line key={key} type="monotone" dataKey={key} name={name} stroke={color} strokeWidth={1} strokeDasharray="4 4" dot={false} />
              )
            )}
          </LineChart>
        </ResponsiveContainer>
      </div>

      {/* Legend inline */}
      <div className="chart-legend">
        {SERIES.map(({ key, name, color }) => (
          <span key={key}><i style={{ background: color }} />{name}</span>
        ))}
      </div>

      {data.transactions?.length > 0 && (
        <div className="recent-transactions">
          <h4>최근 거래</h4>
          <div className="tx-list">
            {data.transactions.slice(-8).reverse().map((t, i) => (
              <div className="tx-row" key={i}>
                <span className="tx-date">{t.date}</span>
                <span className="tx-price price">{formatEok1(t.price)}</span>
                <span className="tx-info">
                  {areaLabel(t.area)} &middot; {t.floor}층
                  {t.dealType === '직거래' && <span className="direct-tag">직거래</span>}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default TransactionChart;
