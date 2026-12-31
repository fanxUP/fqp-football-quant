import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import PickConfidence from './PickConfidence';
import type { Match } from './forecastEvidence';

function match(p: number, result: Match['result']): Match {
  const model_vector = { '3': p, '1': .25, '0': .75 - p };
  return { match_id: 1, date: '2026-12-01', home: '甲', away: '乙', model_vector,
    result, model: (p - Number(result === '3')) ** 2 + (.25 - Number(result === '1')) ** 2 + (.75 - p) ** 2,
    market: .375 };
}

it('按未舍入概率分组，50% 和 60% 归入较高组，排除并列', () => {
  const games = [match(.49, '1'), match(.5, '3'), match(.58, '1'), match(.6, '3'), match(.375, '3')];
  render(<PickConfidence matches={games} en={false} />);
  screen.getByText(/模型越有信心/).click();
  expect(screen.getByText(/并列的 1 场未计入/)).toBeVisible();
  expect(screen.getByText('平均预测 54.0%')).toBeVisible();
  expect(screen.getByText('实际猜对 1/2（50.0%）')).toBeVisible();
  expect(screen.getByText(/猜对的比例越高/)).toBeVisible();
});

it('单组不推断趋势，两组可以持平或反向变化', () => {
  const show = (matches: Match[]) => <PickConfidence matches={matches} en={false} />;
  const { rerender } = render(show([match(.55, '3')]));
  screen.getByText(/模型越有信心/).click();
  expect(screen.getByText(/暂时无法比较/)).toBeVisible();
  rerender(show([match(.55, '3'), match(.7, '3')]));
  expect(screen.getByText(/猜对的比例相同/)).toBeVisible();
  rerender(show([match(.55, '3'), match(.7, '1')]));
  expect(screen.getByText(/猜对的比例反而越低/)).toBeVisible();
});

it('逐场复盘只列猜错的唯一首选，按概率再按日期排列，区分市场判断', () => {
  const games = [
    { ...match(.6, '1'), market_vector: { '3': .5, '1': .25, '0': .25 } },
    { ...match(.7, '1'), match_id: 2, market_vector: { '3': .1, '1': .8, '0': .1 } },
    { ...match(.7, '1'), match_id: 3, date: '2026-12-02', market_vector: { '3': .2, '1': .2, '0': .6 } },
    { ...match(.49, '1'), match_id: 4, home: null, market_vector: { '3': .4, '1': .4, '0': .2 } },
    { ...match(.75, '3'), match_id: 5 }, { ...match(.375, '1'), match_id: 6 },
  ];
  render(<PickConfidence matches={games} en={false} />);
  screen.getByText(/模型越有信心/).click();
  screen.getByText('复盘猜错的 4 场 · 最高首选概率 70.0%').click();
  expect(screen.getAllByRole('link').map(a => a.getAttribute('href')))
    .toEqual([3, 2, 1, 4].map(id => '#/war-room/' + id));
  expect(screen.getByText('比赛 #4')).toBeVisible();
  expect(screen.getByText('市场首选并列')).toBeVisible();
  expect(screen.getByText('市场猜对 · 平局 80.0%')).toBeVisible();
  expect(screen.getByText('首选相同，都猜错 · 主胜 50.0%')).toBeVisible();
  expect(screen.getByText('首选不同，都猜错 · 客胜 60.0%')).toBeVisible();
  expect(screen.getByText('赛前平局概率 · 模型 25.0% · 市场 80.0%')).toBeVisible();
});

it('全部猜对或并列时隐藏错场复盘', () => {
  render(<PickConfidence matches={[match(.6, '3'), match(.375, '1')]} en={false} />);
  expect(screen.queryByText(/复盘猜错/)).toBeNull();
});

it('只比较至少六成的唯一首选，双方首选不同和模型首选都可核对，联赛缺失则跳过', () => {
  const games = [
    { ...match(.6, '1'), league: '甲' }, { ...match(.7, '1'), league: null },
    ...[3, 4].map(match_id => ({ ...match(.6, '3'), match_id, league: '乙',
      result: '0' as const, model_vector: { '3': .2, '1': .2, '0': .6 } })),
    { ...match(.5999, '3'), league: '甲' }, { ...match(.5999, '1'), league: '乙' },
  ].map((game, i) => ({ ...game, match_id: i + 1, market_vector: { '3': .2, '1': .2, '0': .6 } }));
  render(<PickConfidence matches={games} en={false} />);
  screen.getByText(/模型越有信心/).click();
  screen.getByText(/有把握却猜错的比赛/).click();
  expect(screen.getByText('首选概率至少 60% · 猜错 2 场 · 猜对 2 场')).toBeVisible();
  expect(screen.getByText('模型首选主胜')).toBeVisible();
  expect(screen.getByText('模型和市场首选不同')).toBeVisible();
  expect(screen.getAllByText('猜错组 2/2（100.0%）')).toHaveLength(2);
  expect(screen.getAllByText('猜对组 0/2（0.0%）')).toHaveLength(2);
  expect(screen.queryByText('市场首选客胜')).toBeNull();
  expect(screen.getByText(/已跳过联赛比较/)).toBeVisible();
});

it('样本不足时只报场数，两组同样常见的特点和恰好一半的联赛不突出', () => {
  const games = ['甲', '乙', '丙', '丙'].map((league, i) => ({
    ...match(.65, i < 2 ? '1' : '3'), match_id: i + 1, league, market_vector: { '3': .4, '1': .4, '0': .2 },
  }));
  const { rerender } = render(<PickConfidence matches={games.slice(0, 3)} en={false} />);
  screen.getByText(/模型越有信心/).click();
  screen.getByText(/有把握却猜错的比赛/).click();
  expect(screen.getByText(/各需至少 2 场/)).toBeVisible();
  rerender(<PickConfidence matches={games} en={false} />);
  expect(screen.getByText(/未发现符合条件的共同点/)).toBeVisible();
});
