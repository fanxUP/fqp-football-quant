import type { BacktestResult, BacktestWindow } from '../core/types';

export function simulatedProfit(value: number) {
  if (!Number.isFinite(value)) return '—';
  if (value === 0) return '持平';
  return `${value > 0 ? '赚' : '亏'} ${Math.abs(value).toFixed(2)} 单位`;
}

export function validDay(day: string) {
  return /^\d{4}-\d\d-\d\d$/.test(day) && Number.isFinite(Date.parse(day))
    && new Date(day).toISOString().slice(0, 10) === day;
}

export function modelPeriods(model: string, rows: BacktestResult[], windows: BacktestWindow[]) {
  const dates = new Map(windows.filter(w => w && Number.isSafeInteger(w.window_index)).map(w => [w.window_index, w]));
  const records = rows.filter(r => r.model_name === model && r.window_index !== null && r.n_bets > 0);
  const periods = records.flatMap(row => {
    const w = dates.get(row.window_index!);
    if (!w || !validDay(w.test_start_date) || !validDay(w.test_end_date) ||
      w.test_start_date > w.test_end_date || !Number.isFinite(row.total_profit)) return [];
    return [{ ...row, range: `${w.test_start_date} 至 ${w.test_end_date}` }];
  }).sort((a, b) => a.total_profit - b.total_profit || a.range.localeCompare(b.range));
  if (dates.size !== windows.length || periods.length !== records.length ||
      new Set(records.map(r => r.window_index)).size !== records.length) {
    return null;
  }
  return periods;
}

export default function BacktestPeriods({ periods }: { periods: ReturnType<typeof modelPeriods> }) {
  if (!periods) {
    return <p className="be-note">分段日期或盈亏记录不完整或重复，暂不比较。</p>;
  }
  if (periods.length < 2) return <p className="be-note">有模拟记录的时段不足两个，暂时无法比较不同时段的表现。</p>;
  const lost = periods.filter(p => p.total_profit < 0).length;
  const won = periods.filter(p => p.total_profit > 0).length;
  const worst = periods[0];
  return <div className="backtest-periods">
    <strong>{periods.length} 个有模拟的时段中，盈利 {won} 个，亏损 {lost} 个，持平 {periods.length - won - lost} 个</strong>
    {lost > 0 && <p>亏损最多{periods[1].total_profit === worst.total_profit ? '（并列，列出其中一段）' : ''} · {worst.range}，模拟 {worst.n_bets} 次，{simulatedProfit(worst.total_profit)}。</p>}
    <details>
      <summary>查看各时段盈亏（从低到高）</summary>
      <p className="be-note">只列出该模型有模拟的时段。时段可能重叠，同一笔模拟可能重复出现，盈亏不能直接相加。</p>
      {periods.map(p => <div key={p.window_index}>
        <span>{p.range}</span><span>模拟 {p.n_bets} 次</span><strong>{simulatedProfit(p.total_profit)}</strong>
      </div>)}
    </details>
  </div>;
}
