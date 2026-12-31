import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MatchDetailSections, TodayMatch } from '../../core/types';
import MatchEvidence from './MatchEvidence';

const { detail, oddsSnapshots } = vi.hoisted(() => ({ detail: vi.fn(), oddsSnapshots: vi.fn() }));
vi.mock('../../core/apiClient', () => ({ api: { matches: { detailSection: detail }, official: { oddsSnapshots } } }));
const match = { match_id: 11, home_team_name: '界面测试主队', away_team_name: '界面测试客队', league_name: '界面测试联赛', kickoff_time: '2026-07-12T19:35:00', match_status: 'Selling' } as TodayMatch;
function response(id = 11) {
  return { match: { id, home_team_name: match.home_team_name, away_team_name: match.away_team_name }, predictions: { models: [
    { source_category: 'independent', model_name: '测试模型A', play_type: 'spf', predict_time: '2026-07-12T10:00:00', option_code: '3', model_probability: 0 },
    { source_category: 'independent', model_name: '测试模型B', play_type: 'spf', predict_time: '2026-07-12T10:00:00', option_code: '3', model_probability: .8 },
  ] } } as MatchDetailSections['core'];
}
beforeEach(() => { detail.mockReset(); oddsSnapshots.mockReset(); detail.mockResolvedValue(response()); oddsSnapshots.mockResolvedValue({ snapshots: [] }); });
describe('MatchEvidence shared by command center and matches', () => {
  it('retains the match status when the fixture sale is paused', async () => {
    render(<MatchEvidence match={{ ...match, match_status: 'scheduled', sale_status: 'paused' }} />);
    expect(screen.getByText(/待开赛/)).toBeInTheDocument();
    expect(screen.getByText(/销售记录.*暂停销售/)).toBeInTheDocument();
    expect(await screen.findByText('0.0%')).toBeInTheDocument();
  });
  it('uses the catalogue status note when kickoff has passed without a confirmed result', async () => {
    render(<MatchEvidence match={{
      ...match, match_status: 'Selling', sale_status: 'finished',
      status_note: '开球时间已过，实际状态待核实',
    }} />);
    expect(screen.getByText(/开球时间已过，实际状态待核实/)).toBeInTheDocument();
    expect(screen.getByText(/销售记录.*已停售/)).toBeInTheDocument();
    expect(await screen.findByText('0.0%')).toBeInTheDocument();
  });
  it('shows zero probability, isolates model groups, and offers the correct deep link', async () => {
    render(<MatchEvidence match={match} />);
    expect(await screen.findByText('0.0%')).toBeInTheDocument();
    expect(screen.queryByText('80.0%')).not.toBeInTheDocument();
    const select = screen.getByLabelText('模型 / 玩法 / 预测时间');
    const options = within(select).getAllByRole('option');
    fireEvent.change(select, { target: { value: (options[1] as HTMLOptionElement).value } });
    expect(screen.getByText('80.0%')).toBeInTheDocument();
    expect(screen.queryByText('0.0%')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '完整比赛详情' })).toHaveAttribute('href', '#/matches/11');
  });
  it('rejects a detail response belonging to another match', async () => {
    detail.mockResolvedValueOnce(response(12)); render(<MatchEvidence match={match} />);
    expect(await screen.findByText(/赛事 ID 不一致/)).toBeInTheDocument();
    expect(screen.queryByText('0.0%')).not.toBeInTheDocument();
  });
  it('ignores late old detail and odds after changing the selected ID', async () => {
    let resolveOld!: (value: MatchDetailSections['core']) => void;
    let resolveOdds!: (value: unknown) => void;
    detail.mockReturnValueOnce(new Promise(resolve => { resolveOld = resolve; })).mockResolvedValueOnce({ ...response(12), predictions: { models: [] } });
    oddsSnapshots.mockReturnValueOnce(new Promise(resolve => { resolveOdds = resolve; })).mockResolvedValueOnce({ snapshots: [] });
    const view = render(<MatchEvidence key={11} match={match} />);
    await waitFor(() => expect(detail).toHaveBeenCalledWith(11, 'core'));
    view.rerender(<MatchEvidence key={12} match={{ ...match, match_id: 12 }} />);
    await screen.findByText('暂无模型预测');
    await act(async () => { resolveOld(response()); resolveOdds({ snapshots: [{ match_id: 11, id: 1, play_type: 'spf', option_code: '3', sp_value: 1.23, snapshot_time: '2026-07-12T10:00:00', is_open: true }] }); });
    expect(screen.queryByText('0.0%')).not.toBeInTheDocument();
    expect(screen.queryByText('1.23')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: '完整比赛详情' })).toHaveAttribute('href', '#/matches/12');
  });
  it('keeps the last successful evidence and reports a manual refresh failure', async () => {
    render(<MatchEvidence match={match} />); await screen.findByText('0.0%');
    detail.mockRejectedValueOnce(new Error('详情网络失败'));
    fireEvent.click(screen.getAllByRole('button', { name: '刷新' })[0]);
    expect(await screen.findByText(/详情网络失败.*保留上次成功数据/)).toBeInTheDocument();
    expect(screen.getByText('0.0%')).toBeInTheDocument();
  });
  it('does not substitute model output for missing official odds or accept mismatched odds IDs', async () => {
    oddsSnapshots.mockResolvedValueOnce({ snapshots: [{ match_id: 12, id: 1, snapshot_time: '2026-07-12T10:00:00' }] });
    render(<MatchEvidence match={match} />);
    expect(await screen.findByText(/赔率赛事 ID 或快照不一致/)).toBeInTheDocument();
    expect(screen.queryByText('暂无官方赔率快照')).not.toBeInTheDocument();
  });
});

function setupComparison(probs = [.55, .25, .2], prices = [3, 3.2, 2], time = '2026-07-12T11:00:00') {
  const data = response();
  const [first, second] = data.predictions!.models;
  data.predictions!.models = [
    { ...first, play_type: 'bf', predict_time: '2026-07-12T12:00:00' },
    ...probs.map((model_probability, i) => ({ ...first, option_code: ['3', '1', '0'][i], model_probability })),
    ...[.1, .3, .6].map((model_probability, i) => ({ ...second, option_code: ['3', '1', '0'][i], model_probability })),
  ];
  detail.mockResolvedValue(data);
  oddsSnapshots.mockResolvedValue({ snapshots: prices.map((sp_value, i) => ({
    match_id: 11, id: i + 1, play_type: 'had', option_code: ['h', 'd', 'a'][i], sp_value, snapshot_time: time, is_open: true,
  })) });
  render(<MatchEvidence match={match} />);
}

describe('pre-match outlook', () => {
  it('defaults to SPF, compares each model separately and withdraws a stale comparison', async () => {
    setupComparison();
    await screen.findByText('模型和赔率看法不同');
    expect(screen.getByText(/预测 07\/12 10:00 · 赔率 07\/12 11:00/)).toBeInTheDocument();
    const select = screen.getByRole('combobox') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: select.options[2].value } });
    expect(screen.getByText('两边都更看好客队胜')).toBeInTheDocument();
    oddsSnapshots.mockRejectedValueOnce(new Error('连接失败'));
    fireEvent.click(screen.getAllByRole('button', { name: '刷新' })[1]);
    await screen.findByText('赔率读取失败');
    expect(screen.queryByText('两边都更看好客队胜')).not.toBeInTheDocument();
    expect(screen.getByText('2.00')).toBeInTheDocument();
  });
  it('does not break ties', async () => {
    setupComparison([.4, .4, .2]);
    await screen.findByText('有并列结果');
    expect(screen.getByText(/主队胜、平局/)).toBeInTheDocument();
  });
  it('rejects incomplete odds and invalid totals independently', async () => {
    setupComparison([.9, .4, .2], [2, 3]);
    await screen.findByText('三项概率合计异常');
    expect(screen.getByText('同一时间的三项赔率不全或异常')).toBeInTheDocument();
  });
  it('excludes odds at kickoff', async () => {
    setupComparison(undefined, undefined, match.kickoff_time);
    await screen.findByText('无法确认赔率记录于赛前');
  });
});
