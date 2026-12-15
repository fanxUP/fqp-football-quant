import type { BacktestResult } from '../core/types';
import { simulatedProfit, validDay } from './BacktestPeriods';

// V6 compute_metrics records one balance per bet to four decimal places.
const scale = 10000;
const initial = 100 * scale;

export function profitScenarios(row: BacktestResult, stake: unknown) {
  const curve = row.equity_curve;
  if (!Array.isArray(curve) || curve.length !== row.n_bets || !Number.isFinite(row.total_profit)) return null;
  const fixed = typeof stake === 'number' && Number.isFinite(stake) && stake > 0 ? stake : null;
  let balance = initial;
  const best: { date: string; profit: number; index: number }[] = [];
  let wins = 0;
  for (const [i, point] of curve.entries()) {
    if (!point || !Number.isFinite(point.bankroll) || !validDay(point.date)) return null;
    const next = Math.round(point.bankroll * scale);
    const profit = next - balance;
    if (!Number.isSafeInteger(next) || !Number.isSafeInteger(profit)) return null;
    balance = next;
    if (profit < 0 && fixed && Math.abs(profit + fixed * scale) > 1) return null;
    if (profit <= 0) continue;
    wins++;
    best.push({ date: point.date, profit, index: i + 1 });
    best.sort((a, b) => b.profit - a.profit);
    if (best.length > 3) best.pop();
  }
  // The stored total is rounded to two decimal places.
  const total = balance - initial;
  if (wins !== row.n_wins || Math.abs(total - row.total_profit * scale) > 50.001) return null;
  let remaining = total;
  return best.slice(0, row.n_bets - 1).map(item => {
    remaining -= item.profit;
    return { ...item, remaining, odds: fixed ? 1 + item.profit / scale / fixed : null };
  });
}

function amount(value: number) {
  if (value && Math.abs(value) < scale / 100) return (value > 0 ? '赚' : '亏') + '不足 0.01 单位';
  return simulatedProfit(value / scale);
}

export default function BacktestStability({ row, scenarios }: {
  row: BacktestResult; scenarios: ReturnType<typeof profitScenarios>;
}) {
  if (!scenarios) return <p className="be-note">逐笔余额不完整或与汇总不符，暂时无法判断盈利是否集中。</p>;
  if (!scenarios.length) return <p className="be-note">只有一笔模拟或没有盈利记录，无法比较去掉盈利记录后的表现。</p>;
  const focus = scenarios.findIndex(item => item.remaining <= 0);
  const count = focus < 0 ? scenarios.length : focus + 1;
  const result = scenarios[count - 1];
  return <div className="backtest-periods bt-stability">
    <strong>去掉赚得最多的 {count} 笔，剩下 {row.n_bets - count} 笔{amount(result.remaining)}。</strong>
    <details>
      <summary>查看每次去掉的是哪一笔</summary>
      <p className="be-note">按单笔净盈利从高到低依次去掉，最多去掉 3 笔，至少保留 1 笔。同一天也按笔分开。{result.odds !== null && '赔率按固定投入和余额变化估算。'}</p>
      {scenarios.map((item, i) => <div key={item.index}>
        <span>{item.date} · 第 {item.index} 笔</span>
        <span>{item.odds !== null && `赔率约 ${item.odds.toFixed(2)} · `}{amount(item.profit)}</span>
        <strong>共去掉 {i + 1} 笔后，{amount(item.remaining)}</strong>
      </div>)}
      <p className="be-note">只从历史总盈亏中扣除这些净盈利，其他记录保持不变。剩下的记录即使盈利，也不能证明今后能稳定赚钱。</p>
    </details>
  </div>;
}
