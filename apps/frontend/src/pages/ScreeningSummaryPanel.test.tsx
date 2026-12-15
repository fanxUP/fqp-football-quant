import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import ScreeningSummaryPanel from './ScreeningSummaryPanel';

const summary = vi.hoisted(() => vi.fn());
vi.mock('../core/apiClient', () => ({ api: { screeningSummary: summary } }));

it('按能核对的场次计算比例，切换时间不保留过期结果', async () => {
  const base = { available: true, daysRecorded: 2, selected: 1, start: '2026-12-01', end: '2026-12-07' };
  const group = { reason: '名额已满', hit: 1, miss: 1, noPick: 0, void: 1, pending: 2, incomplete: 0 };
  summary.mockResolvedValueOnce({ ...base, groups: [group, { ...group, reason: '赔率缺失', hit: 0, miss: 0, noPick: 4 }] })
    .mockResolvedValueOnce({ ...base, groups: [], daysRecorded: 0 })
    .mockResolvedValueOnce({ available: false });
  const view = render(<ScreeningSummaryPanel day="" />);
  expect(summary).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('查看落选原因'));
  expect(await screen.findByText(/猜对比例 50.0%/)).toBeTruthy();
  expect(summary).toHaveBeenCalledWith('', 30);
  expect(screen.getByText('暂无可核对的比赛')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('落选统计范围'), { target: { value: '7' } });
  expect(await screen.findByText('这段时间没有筛选记录。')).toBeTruthy();
  expect(screen.queryByText('名额已满')).toBeNull();
  view.rerender(<ScreeningSummaryPanel day="2026-12-07" />);
  expect(await screen.findByText('逐场存档尚未启用。')).toBeTruthy();
  expect(summary).toHaveBeenLastCalledWith('2026-12-07', 7);
});
