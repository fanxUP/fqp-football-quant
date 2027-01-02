import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { OfficialMatchOddsOverview } from '../../core/types';
import { api } from '../../core/apiClient';
import OfficialOddsPanel from './OfficialOddsPanel';

vi.mock('../../core/apiClient', () => ({ api: { official: { matchOddsOverview: vi.fn() } } }));
vi.mock('../../pages/ReadEvidenceStatus', () => ({
  default: ({ resource, label }: { resource: { refresh: () => Promise<void> }; label: string }) => (
    <button type="button" onClick={() => void resource.refresh()}>{label}</button>
  ),
}));
vi.mock('../../pages/odds/OddsSnapshotHeatmap', () => ({
  default: ({ sources, playType }: { sources: { id: string }[]; playType: string }) => (
    <div data-testid="heatmap" data-play={playType}>{sources.map(source => source.id).join(',')}</div>
  ),
}));
vi.mock('../../visualization', () => ({
  OddsSeriesChart: ({ data, playType }: { data: unknown[]; playType: string }) => (
    <div data-testid="odds-chart" data-play={playType}>{data.length} points</div>
  ),
}));

const spfPoint = {
  snapshot_id: 1, snapshot_time: '2026-12-31T10:00:00+08:00', play_type: 'spf',
  option_code: 'h', option_name: '主胜', sp_value: 2.1, handicap: null,
  implied_probability: 1 / 2.1, prev_sp_value: null,
};
const response: OfficialMatchOddsOverview = {
  status: 'ok', match_id: 19,
  capture_status: { status: 'complete', capture_kind: 'periodic', failure_reason: null },
  plays: {
    spf: [spfPoint], rqspf: [], bf: [],
    zjq: [{ ...spfPoint, snapshot_id: 2, play_type: 'zjq', option_code: '2', option_name: '2球' }],
    bqc: [],
  },
  reference_1x2: { bet365: { opening: [2.4, 3.1, 2.8], latest: [2.3, 3.2, 2.9] } },
  reference_unavailable: false,
};

beforeEach(() => { vi.clearAllMocks(); });

it('loads a single match and shows third-party rows only for official 1X2 odds', async () => {
  vi.mocked(api.official.matchOddsOverview).mockResolvedValue(response);
  render(<OfficialOddsPanel matchId={19} kickoff="2027-01-01T20:00:00" />);

  expect(await screen.findByTestId('heatmap')).toHaveAttribute('data-play', 'spf');
  expect(screen.getByTestId('heatmap').textContent).toContain('bet365');
  expect(screen.getByText('体彩采集：采集完整')).toBeInTheDocument();
  expect(api.official.matchOddsOverview).toHaveBeenCalledWith(19);

  fireEvent.click(screen.getByRole('tab', { name: '总进球数' }));
  expect(screen.getByTestId('heatmap')).toHaveAttribute('data-play', 'zjq');
  expect(screen.getByTestId('heatmap').textContent).not.toContain('bet365');
  expect(screen.getByTestId('odds-chart')).toHaveAttribute('data-play', 'zjq');
});

it('refuses an odds response for a different match', async () => {
  vi.mocked(api.official.matchOddsOverview).mockResolvedValue({ ...response, match_id: 20 });
  render(<OfficialOddsPanel matchId={19} kickoff="2027-01-01T20:00:00" />);

  expect(await screen.findByRole('alert')).toHaveTextContent('赔率读取失败');
  expect(screen.queryByTestId('heatmap')).toBeNull();
});
