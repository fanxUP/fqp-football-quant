import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import MatchDetailPage from './MatchDetailPage';

const mocks = vi.hoisted(() => ({ detail: vi.fn(), features: vi.fn(), predictions: vi.fn(), odds: vi.fn() }));
vi.mock('../core/apiClient', () => ({ api: {
  matches: { detailSection: mocks.detail }, features: mocks.features,
  predictions: mocks.predictions, official: { oddsSnapshots: mocks.odds },
} }));

const match = { id: 8, home_team_name: '甲', away_team_name: '乙', league_name: '测试联赛',
  kickoff_time: '2026-10-01T19:00:00', match_status: 'finished', result_status: 'confirmed' };

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '#/matches/8?q=test&page=2&scope=history&date=2026-10-01');
  mocks.detail.mockResolvedValue({ match, form: { home: [], away: [] },
    h2h: { total_matches: 0, home_wins: 0, draws: 0, away_wins: 0 },
    scores: { ft_home: 0, ft_away: 0, ht_home: null, ht_away: 0 } });
  mocks.features.mockResolvedValue({ snapshots: [] });
  mocks.predictions.mockResolvedValue({ predictions: [] });
});

it('没有赛前存档也能确认对阵与零比分，返回时保留列表条件', async () => {
  render(<MatchDetailPage matchId={8} />);
  await screen.findByText('暂无赛前资料存档');
  expect(screen.getByRole('heading', { name: '甲 VS 乙' })).toBeInTheDocument();
  expect(screen.getByText(/北京时间 2026-10-01 19:00:00/)).toBeInTheDocument();
  expect(screen.queryByText('查看本场推荐')).toBeNull();
  expect(mocks.detail.mock.calls).toEqual([[8, 'overview']]);
  expect(screen.getByText('全场 0 : 0')).toBeInTheDocument();
  expect(screen.getByText('半场 —')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: '返回比赛列表' })).toHaveAttribute('href', '#/matches?q=test&page=2&match_id=8&scope=history&date=2026-10-01');
});

it('拒绝其他比赛的赛程，保留本场预测和原始北京时间', async () => {
  mocks.detail.mockResolvedValue({ match: { ...match, id: 9 } });
  mocks.predictions.mockResolvedValue({ predictions: [{ id: 1, match_id: 8, model_name: 'A', play_type: 'spf', option_code: '3', ev: 0.035, research_evidence: { source_category: 'baseline', bound_sp: 2.71, odds_snapshot_time: '2026-10-01T09:59:00Z' }, predict_time: '2026-10-01T10:00:00Z' }] });
  render(<MatchDetailPage matchId={8} />);
  await screen.findByText(/赛程与所选比赛不一致/);
  expect(screen.queryByText('甲 VS 乙')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /模型预测/ }));
  expect(await screen.findByText('+3.50%')).toBeInTheDocument();
  expect(screen.getByText('市场基线')).toBeVisible();
  expect(screen.getByText(/赔率 2.71/)).toBeVisible();
  expect(screen.getByText('2026-10-01 18:00:00')).toBeInTheDocument();
});

it('只在打开赔率时读取，异场记录可重试且不混合不同时间的选项', async () => {
  const row = { id: 3, match_id: 8, play_type: 'spf', option_code: '3', sp_value: 1.9, snapshot_time: '2026-10-01T16:00:00.123457' };
  mocks.odds.mockResolvedValueOnce({ snapshots: [{ ...row, match_id: 9 }] })
    .mockResolvedValueOnce({ snapshots: [row, { ...row, id: 2, option_code: '1', sp_value: 3.1, snapshot_time: '2026-10-01T16:00:00.123456' }] });
  render(<MatchDetailPage matchId={8} />);
  await screen.findByText('暂无赛前资料存档');
  expect(mocks.odds).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '官方赔率' }));
  await screen.findByText(/赔率赛事 ID/);
  fireEvent.click(screen.getByRole('button', { name: '刷新赔率' }));
  expect(await screen.findByText('1.90')).toBeInTheDocument();
  expect(screen.queryByText('3.10')).toBeNull();
  expect(screen.getByText(/最新时刻的胜平负赔率不全/)).toBeVisible();
  expect(screen.getByText(/16:00:00.123457/)).toBeVisible();
  expect(screen.getByText(/16:00:00.123456/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /模型预测/ }));
  fireEvent.click(screen.getByRole('button', { name: '官方赔率' }));
  expect(screen.getByText('1.90')).toBeVisible();
  expect(mocks.odds).toHaveBeenCalledTimes(2);
  expect(mocks.predictions).toHaveBeenCalledExactlyOnceWith({ match_id: 8, limit: 200, include_summary: false });
  expect(mocks.features).toHaveBeenCalledTimes(1);
});

it('只比较最近一次胜平负预测，不混入早期的大差距', async () => {
  const base = { research_evidence: {source_category:'independent'}, match_id: 8, model_name: '甲模型', play_type: 'spf', option_code: '3', market_probability: 0.4 };
  mocks.predictions.mockResolvedValue({ predictions: [
    { ...base, id: 1, model_probability: 0.7, predict_time: '2026-10-01T09:00:00' },
    { ...base, id: 3, option_code: '1', model_probability: .3, market_probability: .3, predict_time: '2026-10-01T10:00:00' },
    { ...base, id: 4, option_code: '0', model_probability: .35, market_probability: .35, predict_time: '2026-10-01T10:00:00' },
    { ...base, id: 2, model_probability: 0.35, predict_time: '2026-10-01T10:00:00' },
  ] });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText(/模型比市场低 5.0 个百分点/)).toBeInTheDocument();
});

it('未完赛不展示复盘，赔率只对比上一组同一玩法的同一选项', async () => {
  mocks.detail.mockResolvedValue({ match: { ...match, kickoff_time: '2099-01-01T12:00:00', match_status: 'scheduled', result_status: 'pending' } });
  const quote = { match_id: 8, play_type: 'spf', option_code: '3', snapshot_time: '2026-10-01T12:00:00' };
  mocks.odds.mockResolvedValue({ snapshots: [
    { ...quote, id: 1, sp_value: 1.9 },
    { ...quote, id: 2, sp_value: 2.2, play_type: 'had', snapshot_time: '2026-10-01T13:00:00' },
    { ...quote, id: 3, sp_value: 1.8, snapshot_time: '2026-10-01T14:00:00' },
  ] });
  render(<MatchDetailPage matchId={8} />);
  await screen.findByText('甲 VS 乙');
  expect(screen.queryByText('冷门复盘')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '官方赔率' }));
  expect(await screen.findByText('降 0.10')).toBeInTheDocument();
});

it('分别显示双方真实样本量，交锋以本场主队为准', async () => {
  const game = { date: '2026-09-20T12:00:00', is_home: false, opponent: '丙', goals_for: 2, goals_against: 1 };
  mocks.detail.mockImplementation(async (_, section) => section === 'overview' ? {
    match, form: { home: [game], away: [] }, h2h: { total_matches: 3, home_wins: 1, draws: 2, away_wins: 0 },
  } : { match });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText('近 1 场 · 1 胜 0 平 0 负')).toBeInTheDocument();
  expect(screen.getByText('暂无可核实的近期比赛')).toBeInTheDocument();
  expect(screen.getByText(/双方交手 3 场，本场主队取得 1 胜 2 平 0 负/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/查看对手/));
  expect(screen.getByText(/客场 2 : 1 对 丙/)).toBeVisible();
});

it('排除开赛时及之后的预测，按确认比分回看赛前概率，保留并列', async () => {
  const base = { research_evidence: {source_category:'independent'}, match_id: 8, model_name: '甲模型', play_type: 'spf', predict_time: '2026-10-01T10:59:59Z' };
  mocks.predictions.mockResolvedValue({ predictions: [
    { ...base, id: 1, option_code: '3', model_probability: 0.4 },
    { ...base, id: 2, option_code: '1', model_probability: 0.2 },
    { ...base, id: 3, option_code: '0', model_probability: 0.4 },
    { ...base, id: 4, option_code: '1', model_probability: 0.99, predict_time: '2026-10-01T11:00:00Z' },
  ] });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText(/主胜、主负并列概率最高/)).toBeInTheDocument();
  expect(screen.getByText(/实际为平，模型赛前给出的概率为 20.0%/)).toBeInTheDocument();
  expect(screen.queryByText(/99.0%/)).toBeNull();
});

it('赛前直接查看对应比赛的推荐', async () => {
  mocks.detail.mockResolvedValue({ match: { ...match, kickoff_time: '2099-01-01T12:00:00', match_status: 'scheduled', result_status: 'pending' } });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByRole('link', { name: '查看本场推荐' })).toHaveAttribute('href', '#/analysis?section=pre_match&match=8&q=test&page=2&scope=history&date=2026-10-01');
});

it('对比相同场数的攻守表现，按本场主客身份拆出子集并保留交手时的主客顺序', async () => {
  const home = Array.from({ length: 5 }, (_, i) => ({
    date: `2026-09-${20 - i}T12:00:00`, is_home: i < 2, opponent: '丙', goals_for: 2, goals_against: 1,
  }));
  const away = home.map(r => ({ ...r, goals_for: 1, goals_against: 0 }));
  mocks.detail.mockImplementation(async (_, section) => section === 'overview' ? {
    match, form: { home, away }, h2h: { total_matches: 1, home_wins: 0, draws: 0, away_wins: 1,
      recent_matches: [{ date: '2026-05-01T13:00:00', home: '乙', away: '甲', home_goals: 3, away_goals: 0, league: '春季杯' }] },
  } : { match });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText('各自近 5 场，主队多进 5 球，客队少失 5 球。')).toBeVisible();
  expect(screen.getByText('其中 2 场是主场，2 胜 0 平 0 负')).toBeVisible();
  expect(screen.getByText('其中 3 场是客场，3 胜 0 平 0 负')).toBeVisible();
  fireEvent.click(screen.getByText('查看最近 1 次交手'));
  expect(screen.getByText(/春季杯/)).toHaveTextContent('乙 3 : 0 甲');
});

it('不足五场不比较总数，剔除本场开赛时的交锋明细', async () => {
  const game = { date: '2026-09-20T12:00:00', is_home: false, opponent: '丙', goals_for: 0, goals_against: 0 };
  mocks.detail.mockImplementation(async (_, section) => section === 'overview' ? {
    match, form: { home: [game], away: [] }, h2h: { total_matches: 1, home_wins: 1, draws: 0, away_wins: 0,
      recent_matches: [{ date: match.kickoff_time, home: '甲', away: '乙', home_goals: 1, away_goals: 0 }] },
  } : { match });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText(/暂不比较进球和失球总数/)).toBeVisible();
  expect(screen.getByText('这 1 场没有主场比赛')).toBeVisible();
  expect(screen.queryByText(/查看最近 1 次交手/)).toBeNull();
});

it('首屏只比较同批完整预测，缺项来自最近的赛前存档，刷新失败后撤下旧结论', async () => {
  const rows = (model_name: string, values: number[]) => values.map((model_probability, i) => ({
    research_evidence: {source_category:'independent'}, match_id: 8, model_name, model_probability, option_code: ['3', '1', '0'][i],
    play_type: 'spf', predict_time: '2026-10-01T16:00:00',
  }));
  mocks.predictions.mockResolvedValue({ predictions: [
    ...rows('甲', [.5, .3, .2]), ...rows('乙', [.3, .2, .5]), ...rows('丙', [.7]),
    ...rows('丁', [.4, .4, .2]),
  ] });
  mocks.features.mockResolvedValue({ snapshots: [
    { id: 2, match_id: 8, snapshot_time: match.kickoff_time, dimension_status: { weather: 'missing' } },
    { id: 1, match_id: 8, snapshot_time: '2026-10-01T18:59:00', dimension_status: { lineup: 'partial', injury: 'missing' } },
  ] });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText(/模型有分歧，1 个看好主胜，1 个看好客胜，1 个模型有并列结果，1 组数据异常/)).toBeVisible();
  expect(screen.getByText(/缺少伤停。阵容仅有部分资料。其余项目状态未知/)).toBeVisible();
  expect(screen.queryByText(/缺少天气/)).toBeNull();
  mocks.features.mockRejectedValueOnce(new Error('网络错误'));
  fireEvent.click(screen.getByRole('button', { name: '刷新赛前资料' }));
  expect(await screen.findByText(/资料读取失败，请在/)).toBeVisible();
  expect(screen.queryByText(/缺少伤停/)).toBeNull();
});

it('同秒不同批次的选项不拼成完整预测，也不推导市场差距', async () => {
  mocks.predictions.mockResolvedValue({ predictions: ['3','1','0'].map((option_code, i) => ({
    id: i + 1, research_evidence: {source_category:'independent'}, match_id: 8, model_name: '甲模型', play_type: 'spf', option_code,
    model_probability: [.5,.25,.25][i], market_probability: .3, predict_time: `2026-10-01T10:00:00.00${i}Z`,
  })) });
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText(/1 组数据异常/)).toBeVisible();
  expect(screen.queryByText(/与当时市场相差最大/)).toBeNull();
});

it('历史市场基准缺来源字段也不计独立票，不与自身比较', async () => {
  mocks.detail.mockResolvedValue({match});
  mocks.predictions.mockResolvedValue({predictions: ['3','1','0'].map((option_code, i) => ({
    match_id:8, id:i+1, model_name:'market_baseline', play_type:'spf', option_code,
    model_probability:[.2,.3,.5][i], market_probability:[.2,.3,.5][i], predict_time:'2026-10-01T10:00:00Z',
  }))});
  render(<MatchDetailPage matchId={8} />);
  expect(await screen.findByText(/胜平负仅有市场基线/)).toBeVisible();
  expect(screen.getByText('回看赛前记录')).toBeVisible();
  expect(screen.queryByText(/与当时市场相差最大/)).toBeNull();
});
