import RepeatedErrors from './RepeatedErrors';
import { render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import LeagueTrend from './LeagueTrend';
import type { Match } from './forecastEvidence';

const higher: Match = {
  match_id: 1, home: '红队', away: '蓝队', date: '2026-12-10', result: '3',
  model: 1.46, market: .375, model_vector: { '3': .1, '1': .1, '0': .8 },
  market_vector: { '3': .5, '1': .25, '0': .25 },
};
const lower: Match = { ...higher, result: '0', model: .54,
  model_vector: { '3': .3, '1': .3, '0': .4 }, market_vector: { '3': .25, '1': .25, '0': .5 } };
const neutral = { ...higher, model: .375, model_vector: higher.market_vector };
const rows = Array.from({ length: 20 }, (_, i) => ({
  ...(i >= 4 ? neutral : i % 2 ? lower : higher), match_id: i + 1,
}));

function view(matches: Match[], offset = 0, previous?: Match[], priorOffset = 0) {
  return <LeagueTrend trend={{ start: '2026-11-01', end: '2026-12-11',
    previous_model: .5 + priorOffset, previous_market: previous ? .375 + priorOffset : .5, recent_model: .5 + offset, recent_market: .375 + offset,
    leagues: ['甲', '乙'].map((league, i) => ({ league, previous_count: 10, previous_gap: previous ? 1.25 : 0,
      previous_matches: previous?.filter((_, index) => Math.floor(index / 2) % 2 === i),
      recent_count: 10, recent_gap: 1.25, recent_matches: matches.slice(i * 2, i * 2 + 2)
        .concat(matches.slice(4 + i * 8, 12 + i * 8)) })),
  }} />;
}

it('跨联赛归纳重复偏差，方向相反时分开列出，能核对具体比赛', () => {
  render(view(rows));
  screen.getByText('哪些偏差反复出现？ · 可核对 20/20 场').click();
  const group = screen.getByText('客胜概率高于市场 · 2 场');
  group.click();
  expect(screen.getByText('客胜概率低于市场 · 2 场')).toBeVisible();
  expect(within(group.closest('details')!).getAllByRole('link').map(a => a.getAttribute('href'))).toEqual(['#/war-room/1', '#/war-room/3']);
  expect(screen.getAllByText('模型 80.0% · 市场 25.0%')).toHaveLength(2);
});

it('不把缺失或不一致的概率当成证据，跨联赛重复和均值不一致时隐藏汇总', () => {
  const partial = rows.map((row, i) => i < 2 ? { ...row, market_vector: null } : row);
  const { rerender } = render(view(partial));
  screen.getByText('哪些偏差反复出现？ · 可核对 18/20 场').click();
  expect(screen.getByText(/没有同一偏差出现两次/)).toBeVisible();
  rerender(view(rows.map((row, i) => i === 2 ? higher : row)));
  expect(screen.queryByText(/哪些偏差/)).toBeNull();
  rerender(view(rows, .1));
  expect(screen.queryByText(/哪些偏差/)).toBeNull();
  expect(screen.getByText('哪些联赛影响了相对表现？')).toBeVisible();
});

const previous = rows.map((row, i) => ({
  ...row, match_id: i + 21, date: '2026-11-12',
  model_vector: i === 0 || i === 2 ? { '3': .1, '1': .8, '0': .1 } : row.model_vector,
}));

it('比较两组完整比赛，保留消失的偏差和前期比赛链接', () => {
  render(view(rows, 0, previous));
  screen.getByText(/哪些偏差反复出现？ · 前 20 场/).click();
  expect(screen.getByText('客胜概率高于市场 · 0 → 2 场（变多）')).toBeVisible();
  expect(screen.getByText('客胜概率低于市场 · 2 → 2 场（持平）')).toBeVisible();
  const old = screen.getByText('平局概率高于市场 · 2 → 0 场（变少）');
  old.click();
  expect(within(old.closest('details')!).getAllByRole('link').map(a => a.getAttribute('href')))
    .toEqual(['#/war-room/21', '#/war-room/23']);
});

it('跨期重复、顺序异常、均值不符或任意一期缺概率时只显示近期统计', () => {
  const { rerender } = render(view(rows, 0, previous, .1));
  const fallback = () => expect(screen.getByText(/哪些偏差反复出现？ · 可核对/)).toBeVisible();
  fallback();
  for (const patch of [{ match_id: 1 }, { date: '2026-12-11' }, { model_vector: null }]) {
    rerender(view(rows, 0, [{ ...previous[0], ...patch }, ...previous.slice(1)]));
    fallback();
  }
  rerender(view([{ ...rows[0], market_vector: null }, ...rows.slice(1)], 0, previous));
  fallback();
});

it('同样出现两次时，优先展示累计额外误差更大的一组，并可核对单场', () => {
  render(view(rows, 0, previous));
  screen.getByText(/哪些偏差反复出现？ · 前 20 场/).click();
  const impact = screen.getAllByText(/累计多出误差/);
  expect(impact.map(node => node.textContent)).toEqual([
    '累计多出误差 0.0000 → 2.1700 · 近期占 86.8%',
    '累计多出误差 0.3300 → 0.3300 · 近期占 13.2%',
    '累计多出误差 2.1700 → 0.0000 · 近期占 0.0%',
  ]);
  impact[0].click();
  expect(screen.getAllByText('本场多出误差 1.0850')[0]).toBeVisible();
});

it('未重复的比赛也计入总额，资料不完整时隐藏占比', () => {
  const single = rows.map((row, i) => i === 1 ? {
    ...row, result: '1' as const, market_vector: { '3': .25, '1': .5, '0': .25 },
    model_vector: { '3': .3, '1': .4, '0': .3 },
  } : row);
  const { rerender } = render(view(single));
  expect(screen.getByText('累计多出误差 2.1700 · 近期占 86.8%')).toBeInTheDocument();
  rerender(view(rows.map((row, i) => i === 1 ? { ...row, market_vector: null } : row)));
  expect(screen.getByText('累计多出误差 2.1700')).toBeInTheDocument();
  expect(screen.queryByText(/近期占/)).toBeNull();
});

it('并列最大只去掉一场，前后两期分别计算，近期资料不完整时不推算', () => {
  const { rerender } = render(view(rows, 0, previous));
  screen.getByText(/哪些偏差反复出现？ · 前 20 场/).click();
  screen.getByText('客胜概率高于市场 · 0 → 2 场（变多）').click();
  expect(screen.getAllByText('第一场占这类额外误差的 50.0%（并列最高）。')).toHaveLength(4);
  expect(screen.getAllByText('去掉这一场，还剩 1 场，额外误差合计 1.0850。')[0]).toBeVisible();
  rerender(view(rows.map((row, i) => i === 1 ? { ...row, market_vector: null } : row)));
  expect(screen.queryByText(/去掉这一场/)).toBeNull();
});

it('先展示误差最大的比赛，再看去掉它后是否仍有多场同类偏差', () => {
  const mild = { ...lower, model: .4056, model_vector: { '3': .26, '1': .26, '0': .48 } };
  const matches = rows.map(({ match_id }) => ({
    ...(match_id === 3 ? lower : match_id <= 2 ? mild : neutral), match_id,
  }));
  render(<RepeatedErrors matches={matches} previous={[]} trend={{
    start: '2026-11-01', end: '2026-12-11', previous_model: .5, previous_market: .5,
    recent_model: .3863, recent_market: .375,
  }} />);
  screen.getByText(/哪些偏差反复出现/).click();
  screen.getByText('客胜概率低于市场 · 3 场').click();
  expect(screen.getAllByRole('link')[0]).toHaveAttribute('href', '#/war-room/3');
  expect(screen.getByText('第一场占这类额外误差的 72.9%。')).toBeVisible();
  expect(screen.getByText('去掉这一场，还剩 2 场，额外误差合计 0.0612。')).toBeVisible();
});

it('把偏差比赛与同期全部比赛比较，恰好一半来自同一联赛时不突出该联赛', () => {
  const { rerender } = render(view(rows, 0, previous));
  screen.getByText(/哪些偏差反复出现？ · 前 20 场/).click();
  const summary = screen.getByText('客胜概率高于市场 · 0 → 2 场（变多）');
  summary.click();
  const panel = within(summary.closest('details')!);
  panel.getByText('这些比赛有什么共同点？').click();
  expect(panel.getByText('模型和市场首选不同')).toBeVisible();
  expect(panel.getAllByText('同期全部 2/20（10.0%）')[0]).toBeVisible();
  expect(panel.getByText('市场首选主胜')).toBeVisible();
  expect(panel.queryByText(/^来自/)).toBeNull();
  rerender(view(rows.map((row, i) => i === 1 ? { ...row, market_vector: null } : row)));
  expect(screen.queryByText('这些比赛有什么共同点？')).toBeNull();
});

it('联赛缺失时仍比较首选，并列不算首选不同，和整体一样常见的特点不展示', () => {
  const tied = { ...higher, model_vector: { '3': .1, '1': .45, '0': .45 }, model: 1.215 };
  const matches = Array.from({ length: 20 }, (_, i) => ({
    ...(i < 2 ? { ...higher, model_vector: { '3': .4, '1': .1, '0': .5 }, model: .62 }
      : i < 4 ? tied : neutral), match_id: i + 1, league: i < 2 ? '甲' : null,
  }));
  render(<RepeatedErrors matches={matches} previous={[]} trend={{
    start: '2026-11-01', end: '2026-12-11', previous_model: .5, previous_market: .5,
    recent_model: .4835, recent_market: .375,
  }} />);
  screen.getByText(/哪些偏差反复出现/).click();
  const summary = screen.getByText('客胜概率高于市场 · 2 场');
  summary.click();
  const panel = within(summary.closest('details')!);
  panel.getByText('这些比赛有什么共同点？').click();
  expect(panel.getByText(/联赛资料不全/)).toBeVisible();
  expect(panel.getByText('同期全部 2/20（10.0%）')).toBeVisible();
  expect(panel.queryByText('市场首选主胜')).toBeNull();
});

it('首选分歧按全期统计，纳入模型胜出和双方都错的比赛，排除双方任一并列', () => {
  const win = { ...higher, model: higher.market, market: higher.model,
    model_vector: higher.market_vector, market_vector: higher.model_vector };
  const tie = { '3': .1, '1': .45, '0': .45 };
  const cases: Match[] = [win, win, higher, { ...higher, result: '1', market: .875 },
    { ...neutral, model_vector: tie, model: 1.215 }, { ...neutral, market_vector: tie, market: 1.215 }];
  const matches = rows.map(({ match_id }, i) => ({ ...(cases[i] ?? neutral), match_id }));
  const mean = (side: 'model' | 'market') => matches.reduce((sum, m) => sum + m[side], 0) / 20;
  render(<RepeatedErrors matches={matches} previous={[]} trend={{
    start: '2026-11-01', end: '2026-12-11', previous_model: .5, previous_market: .5,
    recent_model: mean('model'), recent_market: mean('market'),
  }} />);
  screen.getByText(/谁猜对得更多/).click();
  expect(screen.getByText('首选相同 14 场 · 并列未计 2 场')).toBeVisible();
  expect(screen.getByText('模型猜对 2 场 · 市场猜对 1 场 · 都猜错 1 场')).toBeVisible();
  screen.getByText('逐场核对赛果').click();
  const panel = within(document.querySelector('.model-disagreements')! as HTMLElement);
  expect(panel.getAllByRole('link').map(a => a.getAttribute('href')))
    .toEqual(['#/war-room/4', '#/war-room/3', '#/war-room/2', '#/war-room/1']);
  expect(panel.getByText('2026-12-10 · 赛果 平局')).toBeVisible();
});

it('分期展示首选结果，保留前期场数，近期缺资料时隐藏', () => {
  const { rerender } = render(view(rows, 0, previous));
  screen.getByText(/谁猜对得更多/).click();
  expect(screen.getByText('最近 20 场 · 2 场首选不同')).toBeVisible();
  expect(screen.getByText('前 20 场 · 2 场首选不同')).toBeVisible();
  rerender(view(rows.map((row, i) => i ? row : { ...row, model_vector: null })));
  expect(screen.queryByText(/谁猜对得更多/)).toBeNull();
});

it('首选信心比较合并两期，每场只计一次，前期不完整时退回近期', () => {
  const { rerender } = render(view(rows, 0, previous));
  const title = screen.getByText('模型越有信心，真的越准吗？');
  title.click();
  const panel = within(title.closest('details')!);
  expect(panel.getByText(/最近 40 场双方/)).toBeVisible();
  expect(panel.getByText('实际猜对 32/32（100.0%）')).toBeVisible();
  expect(panel.getByText('实际猜对 0/4（0.0%）')).toBeVisible();
  expect(panel.getByText(/没有随首选概率一直上升/)).toBeVisible();
  rerender(view(rows));
  expect(panel.getByText(/最近 20 场双方/)).toBeVisible();
  expect(panel.getByText('实际猜对 0/2（0.0%）')).toBeVisible();
  rerender(view([{ ...higher, model_vector: null }, ...rows.slice(1)]));
  expect(screen.queryByText(/模型越有信心/)).toBeNull();
});

it('相似预测只统计更早日期，跨联赛合计，前期不完整时退回近期', () => {
  const { rerender } = render(view(rows, 0, previous));
  expect(screen.getAllByText('过去有 16 场预测相似，猜对 16 场（100.0%）')).toHaveLength(16);
  expect(screen.getAllByText('过去有 2 场预测相似，猜对 2 场')).toHaveLength(2);
  rerender(view(rows, 0, previous, .1));
  expect(screen.queryByText(/场预测相似/)).toBeNull();
  expect(screen.getAllByText(/最近 20 场有市场对照的比赛中，有 0 场日期更早/)).toHaveLength(20);
});
