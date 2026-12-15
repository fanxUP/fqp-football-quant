import type { BacktestResult } from '../core/types';

const names: Record<string, string> = { '3': '主胜', '1': '平局', '0': '客胜' };
const codes = ['3', '1', '0'];
const percent = (n: number) => (n * 100).toFixed(1) + '%';

function readOptions(row: BacktestResult) {
  const options = row.market_comparison?.segments?.option;
  if (!Array.isArray(options) || !options.length || options.length > 3) return null;
  const seen = new Set<string>();
  const groups = [];
  let total = 0;
  let missed = 0;
  for (const option of options) {
    if (!option) return null;
    const { key, outcomes, n_bets: bets, n_hits: hits, mean_probability: mean } = option;
    if (!codes.includes(key) || seen.has(key) || !outcomes ||
        !Number.isSafeInteger(bets) || bets <= 0 || outcomes[key] !== hits ||
        codes.some(code => !Number.isSafeInteger(outcomes[code]) || outcomes[code] < 0) ||
        codes.reduce((sum, code) => sum + outcomes[code], 0) !== bets ||
        mean == null || !Number.isFinite(mean) || mean < 0 || mean > 1) return null;
    seen.add(key);
    total += bets;
    missed += bets - hits;
    const errors = codes.filter(code => code !== key && outcomes[code] > 0)
      .map(code => ({ label: '选' + names[key] + '，实际' + names[code], count: outcomes[code] }));
    groups.push({ key, bets, hits, mean, errors });
  }
  if (total > row.n_bets || total - missed > row.n_wins || missed > row.n_bets - row.n_wins) return null;
  return { groups, total, missed };
}

export default function BacktestMisses({ row }: { row: BacktestResult }) {
  const review = readOptions(row);
  if (!review) return null;
  const { groups, total, missed } = review;
  const errors = groups.flatMap(g => g.errors);
  const most = Math.max(0, ...errors.map(e => e.count));
  const common = errors.filter(e => e.count === most);
  return <details className="backtest-periods bt-segments">
    <summary>胜平负复盘 · {total} 笔中有 {missed} 笔未中</summary>
    <p className="be-note">按模拟时选的结果统计。回测会考虑预期收益，选项不一定是模型认为最可能的结果。</p>
    {most > 1 && <p><strong>最常见的未中情况</strong> · {common.map(e => e.label + '（' + e.count + ' 笔）').join('、')}</p>}
    {most === 1 && <p>每种未中情况只出现一次，暂未发现重复情况。</p>}
    <ul>{groups.map(g => <li key={g.key}>
      <strong>选{names[g.key]} {g.bets} 笔，命中 {g.hits} 笔</strong>
      {g.errors.map(e => <div key={e.label}>{e.label} · {e.count} 笔</div>)}
      <div>模型平均估计 {percent(g.mean)}，实际命中 {percent(g.hits / g.bets)}</div>
    </li>)}</ul>
    <p className="be-note">同一选项选得越多，未中次数也可能越多。{total < 1000 && '本次不足 1,000 笔。'}如果实际命中率偏低，可换个时段检查是否反复出现。单次回测无法确定失误原因。</p>
  </details>;
}
