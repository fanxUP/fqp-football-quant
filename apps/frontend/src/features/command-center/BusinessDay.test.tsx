import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { BusinessDay, dailyMatches } from './BusinessDay';
import { highlights } from './FixtureReport';

vi.mock('../../pages/DailyGuide', () => ({ default: () => null }));
const active = vi.hoisted(() => vi.fn());
vi.mock('../../core/apiClient', () => ({ api: {
  matches: { active },
  fixtureReport: async () => ({ pages: [] }),
  liveRecommendations: async () => ({ sales_window: { is_open: false } }),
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

it('keeps cross-midnight listings and prefers the result on a concurrent finish', async () => {
  active.mockResolvedValueOnce(page('current', [game(2), game(1), {...game(3), business_date: '2026-12-31'}]))
    .mockResolvedValueOnce(page('history', [{...game(1), ft_home: 1, ft_away: 3}]));
  const rows = await dailyMatches(day);
  expect(rows.map(x => x.match_id)).toEqual([1,2]);
  expect(rows[0].ft_home).toBe(1);
});

it('overrides selling while closed without dropping unpublished assessments', async () => {
  active.mockResolvedValueOnce(page('current', [game(2)])).mockResolvedValueOnce(page('history', []));
  render(<BusinessDay today={day} />);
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
