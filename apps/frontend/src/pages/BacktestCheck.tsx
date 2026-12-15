import { useMemo, useState, type ReactNode } from 'react';
import type { BacktestResult, BacktestSegment, BacktestWindow } from '../core/types';
import BacktestMisses from './BacktestMisses';
import BacktestStability, { profitScenarios } from './BacktestStability';
import BacktestPeriods, { modelPeriods } from './BacktestPeriods';

function pairedScores(data: BacktestResult['market_comparison'], bets: number) {
  if (!data) return null;
  const { count, matches, model_brier: model, market_brier: market } = data;
  if (!Number.isSafeInteger(count) || count < 1 || count > bets ||
      !Number.isSafeInteger(matches) || matches < 1 || matches > count ||
      model == null || !Number.isFinite(model) || model < 0 || model > 1 ||
      market == null || !Number.isFinite(market) || market < 0 || market > 1) return null;
  return { count, matches, model, market };
}

function MarketComparison({ row, scores }: {
  row: BacktestResult; scores: ReturnType<typeof pairedScores>;
}) {
  if (!scores) {
    const reason = !row.market_comparison ? '这次回测没有保存双方的对比数据'
      : row.market_comparison.count === 0 ? '没有可配对的市场概率' : '对比数据不完整或有误';
    return <p className="be-note">{reason}，暂时无法比较模型与市场。</p>;
  }
  const { count, matches, model, market } = scores;
  const excluded = row.n_bets - count;
  const verdict = model === market ? '双方误差相同' : model < market ? '模型误差更小' : '市场误差更小';
  return <div className="backtest-periods bt-market" role="group" aria-label="模型与市场对比">
    <strong>谁的概率更接近赛果？本次{verdict}</strong>
    <p>可比较 {count} 笔，涉及 {matches} 场不同比赛。{excluded > 0 && `另有 ${excluded} 笔缺少有效市场概率，双方都未计入。`}</p>
    <details>
      <summary>查看双方误差和计算方法</summary>
      <div><span>模型 {model.toFixed(6)}</span><span>市场 {market.toFixed(6)}</span></div>
      <p className="be-note">只比较本次模拟选中的同场、同一选项。用预测时的模型概率和市场概率分别对照赛果，命中记 1，未命中记 0。概率与赛果之差的平方取平均（Brier 分数），越小越好。完整指标中的模型分数包含全部模拟。</p>
    </details>
    <p className="be-note">{matches < 1000 && '可比较的比赛不足 1,000 场。'}本次比较无法证明长期优势或盈利能力。</p>
  </div>;
}

export default function BacktestCheck({ current, row, stake, windows, rows, children }: {
  current: boolean; row: BacktestResult; stake: unknown; windows: BacktestWindow[];
  rows: BacktestResult[]; children: ReactNode;
}) {
  const scenarios = useMemo(() => current ? profitScenarios(row, stake) : null, [current, row, stake]);
  const periods = useMemo(() => current ? modelPeriods(row.model_name, rows, windows) : null,
    [current, row.model_name, rows, windows]);
  if (!current) return <>{children}</>;

  const scores = pairedScores(row.market_comparison, row.n_bets);
  const issues: string[] = [];
  const missing: string[] = [];
  const profitable = row.total_profit > 0;
  if (!Number.isFinite(row.total_profit)) missing.push('净盈亏');
  else if (!profitable) issues.push(row.total_profit < 0 ? '全程模拟亏损' : '全程模拟持平');
  if (row.roi == null) missing.push('收益率');
  else if (profitable && row.roi <= 0) issues.push('记录的收益率未超过零');

  if (profitable) {
    const index = scenarios?.findIndex(item => item.remaining <= 0) ?? -1;
    if (!scenarios?.length) missing.push('盈利是否集中');
    else if (index >= 0) issues.push(`盈利依赖赚得最多的 ${index + 1} 笔`);
  }
  if (row.max_drawdown_pct == null) missing.push('最大跌幅');
  else if (row.max_drawdown_pct >= 30) issues.push('资金曾从高点下跌至少 30%');
  if (row.hit_rate == null || row.hit_rate < 0 || row.hit_rate > 1) missing.push('命中率');
  else if (row.hit_rate <= 0.30) issues.push('命中率未超过 30%');
  if (!periods || periods.length < 2) missing.push('不同时段的表现');
  else {
    const lost = periods.filter(p => p.total_profit < 0).length;
    if (lost) issues.push(`${periods.length} 个时段中有 ${lost} 个亏损`);
  }
  if (row.n_bets < 1000) issues.push('模拟不足 1,000 次');
  if (scores && scores.model > scores.market) issues.push('本次模型概率误差高于市场');

  return <>
    <div className="bt-check" role="group" aria-label="回测可信度体检">
      <strong>回测体检 · {issues.length ? '需要留意' : missing.length ? '资料不足' : '仍需验证'}</strong>
      {issues.length > 0 && <p>{issues.join('，')}。</p>}
      {missing.length > 0 && <p>暂时无法核实{missing.join('、')}。</p>}
      {!scores && row.n_bets >= 1000 && <p>模拟次数可能包含同一场比赛。请核对是否覆盖至少 1,000 场不同比赛，再与市场预测比较。</p>}
    </div>
    {children}
    <MarketComparison scores={scores} row={row} />
    <BacktestMisses row={row} />
    <Segments row={row} />
    <BacktestStability row={row} scenarios={scenarios} />
    <BacktestPeriods periods={periods} />
  </>;
}

const dimensions = { league: '联赛', odds: '赔率区间', option: '胜平负选项' };
type Dimension = keyof typeof dimensions;
const labels: Record<Exclude<Dimension, 'league'>, Record<string, string>> = {
  odds: { lt2: '低于 2', lt3: '从 2 到不足 3', gte3: '3 及以上' },
  option: { '3': '主胜', '1': '平局', '0': '客胜' },
};

function SegmentRow({ item, dimension }: { item: BacktestSegment; dimension: Dimension }) {
  const scores = pairedScores(item, item.n_bets);
  const name = dimension === 'league' ? item.key : labels[dimension][item.key];
  const result = item.roi === 0 ? '持平' : (item.roi > 0 ? '赚 ' : '亏 ') +
    (Math.abs(item.roi) < .00005 ? '不到 0.01' : (Math.abs(item.roi) * 100).toFixed(2)) + ' 元';
  return <li>
    <strong>{name} · 每模拟投入 100 元{result}</strong>
    <div>{item.n_matches} 场比赛，模拟 {item.n_bets} 笔，命中 {item.n_hits} 笔</div>
    {scores && scores.matches <= item.n_matches ?
      <div>可比较 {scores.matches} 场（{scores.count} 笔），{scores.model === scores.market
        ? '双方误差相同' : scores.model < scores.market ? '模型误差更小' : '市场误差更小'}
        {scores.matches < 1000 && ' · 样本少'}</div>
      : <div>暂无有效的市场对比</div>}
  </li>;
}

function Segments({ row }: { row: BacktestResult }) {
  const [selected, setSelected] = useState<Dimension>('league');
  const groups = row.market_comparison?.segments;
  if (!groups) return null;
  const available = (Object.keys(dimensions) as Dimension[]).filter(key => {
    const items = groups[key];
    if (!Array.isArray(items) || !items.length || !items.every(i =>
      i && typeof i.key === 'string' && i.key.trim() && (key === 'league' || Object.keys(labels[key]).includes(i.key)) &&
      Number.isSafeInteger(i.n_bets) && i.n_bets > 0 && Number.isFinite(i.roi) && i.roi >= -1 &&
      Number.isSafeInteger(i.n_matches) && i.n_matches > 0 && i.n_matches <= i.n_bets &&
      Number.isSafeInteger(i.n_hits) && i.n_hits >= 0 && i.n_hits <= i.n_bets)) return false;
    const total = items.reduce((sum, i) => sum + i.n_bets, 0);
    return key === 'option' ? total <= row.n_bets : total === row.n_bets;
  });
  if (!available.length) return null;
  const dimension = available.includes(selected) ? selected : available[0];
  const items = [...(groups[dimension] ?? [])];
  const order = ['lt2', 'lt3', 'gte3', '3', '1', '0'];
  items.sort((a, b) => dimension === 'league' ? b.n_matches - a.n_matches :
    order.indexOf(a.key) - order.indexOf(b.key));
  return <details className="backtest-periods bt-segments">
    <summary>哪些比赛赚了，哪些亏了？</summary>
    <label>按什么分组 <select value={dimension} onChange={e => setSelected(e.target.value as Dimension)}>
      {available.map(key => <option key={key} value={key}>{dimensions[key]}</option>)}
    </select></label>
    <p className="be-note">{dimension === 'league' ? '比赛多的联赛排在前面。' :
      dimension === 'option' ? '只看普通胜平负，按模拟时选的结果分组。' : '按模拟时所选选项的赔率分组。'}
      盈亏包含组内全部模拟。误差只比较双方都有预测的选项，少于 1,000 场时尤其容易受偶然结果影响。</p>
    <ul>{items.map(item => <SegmentRow key={item.key} item={item} dimension={dimension} />)}</ul>
  </details>;
}
