import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import LeagueEvidence from './LeagueEvidence';

it('显示已覆盖的历史负荷和缺阵，缺少轮换样本不补零', () => {
  const record = { n: 5, wins: 2, draws: 2, losses: 1, gf: 6, ga: 4, halfFull: {} };
  const side = { recent: record, venue: record, standing: null, intervalHours: null,
    last14: 3, scheduled14: 0, windowComplete: true };
  const details = {
    stats: 0, averages: [], lineups: 3, starters: [], reported: 1, estimated: 1,
    loads: [], injuries: 0, injuryMatch: null, absences: [],
    squad: { regulars: ['甲'], changes: [], retained: null, heavy: ['甲 180分钟'],
      workload: [{ days: 7, total: 3, covered: 2, estimated: 1, leaders: ['甲 180分钟'] }],
      linked: 1, assessed: 1, impact: ['乙 1场'] },
  };
  render(<LeagueEvidence value={{ verified: true, cutoff: '2026-05-20T02:30',
    home: { ...side, details }, away: side, meetings: record, official: [], markets: [] }} />);
  expect(screen.getByText(/缺少可比的相邻场次/)).toBeTruthy();
  expect(screen.getByText(/分钟覆盖 2\/3 场，含估算 1 场/)).toBeTruthy();
  expect(screen.getByText(/疲劳提示/)).toBeTruthy();
  expect(screen.getByText(/当时缺少的主力 乙 1场/)).toBeTruthy();
});
