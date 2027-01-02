import { act, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { BusinessDay, dailyMatches } from './BusinessDay';
import { api } from '../../core/apiClient';
import { highlights } from './FixtureReport';

vi.mock('../../pages/DailyGuide', () => ({ default: () => null }));
const active = vi.hoisted(() => vi.fn());
vi.mock('../../core/apiClient', () => ({ api: {
  matches: { active },
  fixtureReport: vi.fn(async () => ({ pages: [] })),
} }));
const day = '2026-12-30';
const game = (id: number) => ({
  match_id: id, business_date: day, match_num_str: '周三00'+id,
  home_team_name: '甲', away_team_name: '乙', league_name: '英超',
  match_status: 'scheduled', sale_status: 'selling', kickoff_time: '2099-12-31T03:30:00',
});
const page = (scope: string, matches: object[]) => ({
  matches, scope, limit: 500, offset: 0, total: matches.length, started_total: 0,
  selected_in_scope: false, selected_in_filter: false, leagues: [], statuses: [],
});

it('loads current and finished cross-midnight listings in one day query', async () => {
  active.mockResolvedValueOnce(page('day', [game(2), {...game(1), ft_home: 1, ft_away: 3}]));
  const rows = await dailyMatches(day);
  expect(active).toHaveBeenCalledTimes(1);
  expect(active).toHaveBeenCalledWith({ scope: 'day', date_from: day, date_to: day, offset: 0, limit: 500 });
  expect(rows.map(x => x.match_id)).toEqual([1,2]);
  expect(rows[0].ft_home).toBe(1);
});

it('overrides selling while closed without dropping unpublished assessments', async () => {
  active.mockResolvedValueOnce(page('day', [game(2)]));
  render(<BusinessDay today={day} windowData={{ is_open: false, closes_at: '2026-12-30T22:00:00' }} />);
  expect(await screen.findByText(/周三002.*休市/)).toBeVisible();
  expect(await screen.findByText(/独立报告待生成/)).toBeVisible();
  expect(screen.queryByText(/场次开售/)).toBeNull();
});

it('reads the final saved stage and never derives a verdict from missing text', () => {
  const data = highlights('|阶段|截止时间|原概率|原方向|体彩去水概率|综合|购买|\n|提前|2026-12-30|甲|主胜|乙|主胜|否|\n|首发|2026-12-31|丙|客胜|丁|平局|否|');
  expect(data.row?.slice(3,6)).toEqual(['客胜','丁','平局']);
  expect(data.verdict).toBeUndefined();
  expect(highlights('无预测').row).toBeUndefined();
});

it('defers offscreen reports and stops polling after leaving the viewport', async () => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  let enter!: (visible: boolean) => void;
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: (rows: { isIntersecting: boolean }[]) => void) {
      enter = visible => callback([{ isIntersecting: visible }]);
    }
    observe() {}
    disconnect() {}
  });
  try {
    active.mockResolvedValue(page('day', [game(1)]));
    await act(async () => { render(<BusinessDay today={day} />); });
    await act(async () => enter(false));
    expect(api.fixtureReport).not.toHaveBeenCalled();
    await act(async () => enter(true));
    expect(api.fixtureReport).toHaveBeenCalledTimes(1);
    await act(async () => enter(false));
    await act(async () => { await vi.advanceTimersByTimeAsync(180000); });
    expect(api.fixtureReport).toHaveBeenCalledTimes(1);
    await act(async () => enter(true));
    expect(api.fixtureReport).toHaveBeenCalledTimes(2);
  } finally { vi.unstubAllGlobals(); vi.useRealTimers(); }
});

it('reuses only matching pages and requests a full page on manual refresh', async () => {
  const { loadActiveMatches } = await import('./activeMatches');
  const pages = new Map();
  const query = { scope: 'day' as const, date_from: day, date_to: day };
  const full = { ...page('day', [game(1)]), revision: 'r1' };
  const { matches: _rows, ...metadata } = full;
  active.mockResolvedValueOnce(full).mockResolvedValueOnce({ ...metadata, unchanged: true, total: 2 })
    .mockResolvedValueOnce({ ...metadata, unchanged: true }).mockResolvedValueOnce(full);
  const first = await loadActiveMatches(query, pages);
  const same = await loadActiveMatches(query, pages);
  expect(same.matches).toBe(first.matches);
  expect(same.total).toBe(2);
  expect(active.mock.lastCall?.[0].revision).toBe('r1');
  await expect(loadActiveMatches({ ...query, offset: 500 }, pages)).rejects.toThrow('版本不符');
  await loadActiveMatches(query, pages, true);
  expect(active.mock.lastCall?.[0].revision).toBe('initial');
});
