import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import FixtureReport from './FixtureReport';

const fetchReport = vi.hoisted(() => vi.fn());
vi.mock('../../core/apiClient', () => ({ api: { fixtureReport: fetchReport } }));

it('loads on demand and keeps previous stages and unlisted replays accessible', async () => {
  fetchReport.mockResolvedValueOnce({ mode: '真实存档', fixture_id: 4909, pages: [
    { label: '确认首发', markdown: '## 10　赛后复盘\n\n首发意见' },
    { label: '提前赛前', markdown: '原始意见' },
  ] }).mockResolvedValueOnce({ mode: '历史回放', fixture_id: 6898, pages: [{ label: '历史回放', markdown: '未挂牌' }] });
  render(<FixtureReport id={4308} />);
  expect(fetchReport).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('完整单场分析与复盘'));
  expect(await screen.findByText('首发意见')).toBeVisible();
  expect(fetchReport).toHaveBeenCalledWith('official', 4308);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '提前赛前' } });
  expect(screen.getByText('原始意见')).toBeVisible();
  fireEvent.change(screen.getByLabelText('足球比赛编号'), { target: { value: '6898' } });
  fireEvent.click(screen.getByText('查询'));
  expect(await screen.findByText('未挂牌')).toBeVisible();
  expect(fetchReport).toHaveBeenCalledWith('fixture', 6898);
  expect(screen.queryByText('原始意见')).toBeNull();
});
