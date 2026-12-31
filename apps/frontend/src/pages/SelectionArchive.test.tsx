import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import SelectionArchive from './SelectionArchive';

const checks = vi.hoisted(() => vi.fn());
vi.mock('../core/apiClient', () => ({ api: { recommendationChecks: checks } }));
const runs = [{ id: 7, time: '17:00:00', tickets: 2 }, { id: 3, time: '16:00:00', tickets: 0 }];
const row = { matchId: 8, home: '红山', away: '海港', selected: true, reason: '排名第一' };
const page = { available: true, runs, check: { id: 7, note: '已生成模拟票', matches: [
  row, { ...row, matchId: 9, home: '青山', reason: '资料不全', selected: false },
] } };

it('只在展开时读取，切换检查时间清除筛选并按当时结果展示', async () => {
  checks.mockResolvedValueOnce(page).mockResolvedValueOnce({ ...page, check: {
    id: 3, note: '等待预测', matches: [],
  } });
  render(<SelectionArchive day="2026-12-10" />);
  expect(checks).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('查看当天逐场筛选记录'));
  fireEvent.click(await screen.findByLabelText('只看未选中'));
  expect(screen.queryByText('排名第一')).toBeNull();
  expect(screen.getByText('资料不全')).toBeTruthy();
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '3' } });
  expect(await screen.findByText('等待预测')).toBeTruthy();
  expect(checks).toHaveBeenLastCalledWith('2026-12-10', 3);
  expect(screen.queryByText('资料不全')).toBeNull();
});

it('本场未记录时不套用其他场次原因，切换日期后区分未启用与无记录', async () => {
  checks.mockResolvedValueOnce(page).mockResolvedValueOnce({ available: false, runs: [] })
    .mockResolvedValueOnce({ available: true, runs: [], check: null });
  const view = render(<SelectionArchive day="2026-12-10" matchId={99} />);
  fireEvent.click(screen.getByText('查看本场当时的筛选记录'));
  expect(await screen.findByText(/没有记录本场/)).toBeTruthy();
  expect(screen.queryByText('资料不全')).toBeNull();
  view.rerender(<SelectionArchive day="2026-12-09" matchId={99} />);
  expect(await screen.findByText(/尚未启用/)).toBeTruthy();
  view.rerender(<SelectionArchive day="2026-12-08" matchId={99} />);
  expect(await screen.findByText(/当天没有保存/)).toBeTruthy();
});

it('只看当次落选但猜对的场次，作废、待确认和没有选项的比赛不算猜错', async () => {
  const pick = { model_name: 'elo', play_type: 'spf', option_code: '3', model_probability: .5, ev: .1, sp_value: 2.2 };
  checks.mockResolvedValueOnce({ ...page, check: { ...page.check, matches: [
    { ...row, pick, review: { status: 'miss', actual: '1' } },
    ...['hit', 'void', 'pending'].map((status, i) => ({
      ...row, selected: false, matchId: 10 + i, home: '蓝山' + i, pick,
      review: status === 'hit' ? { status, actual: '3' } : { status },
    })),
    page.check.matches[1],
  ] } });
  render(<SelectionArchive day="2026-12-10" />);
  fireEvent.click(screen.getByText('查看当天逐场筛选记录'));
  expect(await screen.findByText(/猜对 1 场，猜错 0 场，另有 3 场未计入/)).toBeTruthy();
  expect(screen.getByText('猜错了')).toBeTruthy();
  fireEvent.click(screen.getByText('只看落选但猜对的 1 场'));
  expect(screen.getAllByRole('link')).toHaveLength(1);
  expect(screen.getByText('蓝山0 对 海港')).toBeTruthy();
  fireEvent.click(screen.getByText('显示全部比赛'));
  expect(screen.getAllByRole('link')).toHaveLength(5);
});

it('跨日时定位有本场明细的检查，并保留业务日入口', async () => {
  checks.mockResolvedValueOnce({ ...page, check: { ...page.check, id: 3 } });
  render(<SelectionArchive day="2026-12-26" matchId={8} archives={[
    {day:'2026-12-26', run:3}, {day:'2026-12-27', run:null},
  ]} />);
  fireEvent.click(screen.getByText('查看本场当时的筛选记录'));
  expect(await screen.findByText(/默认定位本场最近一次记录/)).toBeVisible();
  expect(checks).toHaveBeenLastCalledWith('2026-12-26', 3);
  expect(screen.getByText(/2026-12-27 · 无本场明细/)).toBeInTheDocument();
});
