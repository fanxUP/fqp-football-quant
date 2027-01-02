import { act, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { highlights, Summary } from './FixtureReport';

const fetchReport = vi.hoisted(() => vi.fn());
vi.mock('../../core/apiClient', () => ({ api: { fixtureReport: fetchReport } }));

it('reads the final saved stage without inferring a verdict from missing text', () => {
  const data = highlights('|阶段|截止时间|原概率|原方向|体彩去水概率|综合|购买|\n|提前|2026-12-30|甲|主胜|乙|主胜|否|\n|首发|2026-12-31|丙|客胜|丁|平局|否|');
  expect(data.row?.slice(3, 6)).toEqual(['客胜', '丁', '平局']);
  expect(data.verdict).toBeUndefined();
  expect(highlights('无预测').row).toBeUndefined();
});

it('shows only the current summary and leaves full reports to the war room', async () => {
  fetchReport.mockResolvedValueOnce({ mode: '真实存档', fixture_id: 4909, pages: [
    { label: '确认首发', markdown: '**综合倾向 主胜**\n\n赛后原文' },
    { label: '提前赛前', markdown: '原始意见' },
  ] });
  render(<Summary id={4308} />);
  expect(await screen.findByText('综合倾向 主胜')).toBeVisible();
  expect(fetchReport).toHaveBeenCalledWith('official', 4308, { revision: undefined });
  expect(screen.queryByText('赛后原文')).toBeNull();
  expect(screen.queryByText('原始意见')).toBeNull();
  expect(screen.queryByRole('combobox')).toBeNull();
});

it('keeps the displayed version on unchanged polls and updates on replacement', async () => {
  vi.useFakeTimers();
  try {
    fetchReport.mockReset().mockResolvedValueOnce({ revision: 'a', pages: [{ markdown: '**综合倾向 平局**' }] })
      .mockResolvedValueOnce({ revision: 'a', unchanged: true, pages: [] })
      .mockResolvedValueOnce({ revision: 'b', pages: [{ markdown: '**综合倾向 客胜**' }] });
    await act(async () => { render(<Summary id={7} />); });
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(180000);
    });
    expect(fetchReport).toHaveBeenCalledTimes(2);
    expect(fetchReport).toHaveBeenLastCalledWith('official', 7, { revision: 'a' });
    expect(screen.getByText('综合倾向 平局')).toBeVisible();
    await act(async () => { await vi.advanceTimersByTimeAsync(180000); });
    expect(screen.getByText('综合倾向 客胜')).toBeVisible();
  } finally { vi.useRealTimers(); }
});
