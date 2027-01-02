import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import RecommendationHistory from './RecommendationHistory';

const tickets = vi.hoisted(() => vi.fn());
const recommendationQuality = vi.hoisted(() => vi.fn().mockResolvedValue({ groups: [] }));
vi.mock('../core/apiClient', () => ({ api: { betting: { tickets, recommendationQuality } } }));

const item = { matchId: 7, homeTeam: '甲', awayTeam: '乙', playType: 'spf', optionCode: 'h', modelProbability: .6 };
const ticket = { ticketUid: 'agent:5', date: '2026-11-25', stake: 10, passType: '2x1', status: 'settled', profitLoss: -10,
  items: [{ ...item, actualResult: 'h', hit: true }, { ...item, matchId: 8, actualResult: 'd', hit: false }] };
const page = { total: 11, summary: { recorded: 9, profitable: 4, losing: 4, pending: 2, settled: 9, profitLoss: 6 },
  tickets: [ticket], nextCursor: 'more' };

it('按全部票统计，单场命中与整票盈亏分开，切日期重置翻页', async () => {
  tickets.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...page, nextCursor: null,
    tickets: [{ ...ticket, items: [{ ...item, actualResult: 'void' }] }] })
    .mockResolvedValueOnce({ total: 0, summary: { recorded: 0 } });
  render(<RecommendationHistory />);
  expect(await screen.findByText('赛果 主胜 · 猜对')).toBeTruthy();
  expect(screen.getByText('赛果 平 · 猜错')).toBeTruthy();
  expect(screen.getByText('盈利 6.00 元')).toBeTruthy();
  expect(screen.getByText('亏损 10.00 元')).toBeTruthy();
  expect(screen.getByText(/盈利 4 张，亏损 4 张，持平 1 张/)).toBeTruthy();
  fireEvent.click(screen.getByText('下一页'));
  expect(await screen.findByText('该场作废')).toBeTruthy();
  expect(tickets).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: 'more' }));
  fireEvent.click(screen.getByText('上一页'));
  expect(await screen.findByText('赛果 主胜 · 猜对')).toBeTruthy();
  expect(tickets).toHaveBeenCalledTimes(2);
  expect(recommendationQuality).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText('推荐日期'), { target: { value: '2026-11-23' } });
  expect(await screen.findByText(/这一天没有正式推荐/)).toBeTruthy();
  expect(tickets).toHaveBeenLastCalledWith({ kind: 'recommendation', date: '2026-11-23', limit: 10, cursor: undefined });
});

it('接口失败可重试，缺失金额不显示持平', async () => {
  tickets.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({ total: 1, summary: { recorded: 0, pending: 0, settled: 1 },
    tickets: [{ ...ticket, profitLoss: null, items: [item] }] });
  render(<RecommendationHistory />);
  fireEvent.click(await screen.findByText('重试'));
  expect(await screen.findByText('暂无结果')).toBeTruthy();
  expect(screen.getByText('缺少结算金额')).toBeTruthy();
  expect(screen.queryByText(/持平/)).toBeNull();
});

it('按玩法显示单场命中率和覆盖场次，统计失败仍可查票', async () => {
  tickets.mockResolvedValue(page);
  const group = { modelName: null, playType: 'spf', matches: 2, picks: 3, hits: 1,
    firstDate: '2026-10-01', lastDate: '2026-10-02' };
  recommendationQuality.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({ groups: [
    group, { ...group, playType: 'bf', matches: 1000, picks: 1000, hits: 0 },
  ] });
  render(<RecommendationHistory />);
  fireEvent.click(await screen.findByText('重试统计'));
  expect(await screen.findByText('命中率 33.3%')).toBeTruthy();
  expect(screen.getByText(/覆盖 2 场 · 不足/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('筛选玩法'), { target: { value: 'bf' } });
  expect(screen.queryByText(/样本有限/)).toBeNull();
  expect(screen.getByText('命中率 0.0%')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('推荐日期'), { target: { value: '2026-10-01' } });
  expect(await screen.findByText(/还没有可核对/)).toBeTruthy();
  expect(recommendationQuality).toHaveBeenLastCalledWith('2026-10-01');
});
