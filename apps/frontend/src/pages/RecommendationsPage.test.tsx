import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import RecommendationsPage, {
  buildRecommendationInsightSummary,
  formatRecommendationOptionDisplay,
} from './RecommendationsPage';
import RecommendationReasons from './RecommendationReasons';
import type { LiveRecommendation } from '../core/types';

const { calibration, liveRecommendations, recommendationCandidates } = vi.hoisted(() => ({
  calibration: vi.fn(),
  liveRecommendations: vi.fn(),
  recommendationCandidates: vi.fn(),
}));

const recommendation: LiveRecommendation = {
  prediction_id: 10,
  match_id: 901,
  play_type: 'spf',
  play_type_name: '胜平负',
  option_code: '3',
  option_name: '主胜',
  model_probability: 0.61,
  market_probability: 0.48,
  sp_value: 2.08,
  fair_odds: 1.64,
  ev: 0.12,
  edge: 0.13,
  market_edge: 0.13,
  break_even_probability: 0.4808,
  breakeven_edge: 0.1292,
  confidence: 0.72,
  odds_snapshot_time: '2026-07-08T09:00:00',
  data_completeness: 92,
  validation_status: 'valid',
  model_independent: true,
  predict_time: '2026-07-08T09:00:00',
  model_name: 'xgb-main',
  home_team: '上海海港',
  away_team: '山东泰山',
  league: '中超',
  kickoff_time: '2026-07-08T19:35:00',
  match_status: 'Scheduled',
  match_num_str: '3001',
  ht_home_goals: null,
  ht_away_goals: null,
  ft_home_goals: null,
  ft_away_goals: null,
  et_home_goals: null,
  et_away_goals: null,
  pk_home_goals: null,
  pk_away_goals: null,
  spf_result: null,
  rqspf_result: null,
  total_goals_result: null,
  score_result: null,
  half_full_result: null,
};

vi.mock('../core/apiClient', () => ({
  api: {
    predictions: vi.fn(async () => ({predictions:[]})),
    analysis: { calibration },
    liveRecommendations,
    recommendationCandidates,
  },
}));

vi.mock('../shared/components/TeamLogo', () => ({
  default: ({ nameCn }: { nameCn?: string | null }) => (
    <span data-testid="team-logo" aria-label={`${nameCn}队徽`} />
  ),
}));

describe('RecommendationsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();

    recommendationCandidates.mockResolvedValue({ candidates: [], total: 0, note: '等待可用赛前预测' });
    liveRecommendations.mockResolvedValue({
      status: 'ok',
      recommendations: [recommendation],
      total: 1,
      sales_window: { is_open: true },
    });
  });

  it('先显示命中、保本和风险，切换指标后仍能返回原来的预测', async () => {
    liveRecommendations.mockResolvedValue({ recommendations: [{ ...recommendation, model_probability: .4, sp_value: 3, data_completeness: 71 }] });
    render(<RecommendationsPage embedded />);
    expect(await screen.findByText(/模型估计命中 40.0%，按这份赔率需约 33.3%/)).toBeVisible();
    expect(screen.getByText('未命中可能性 60.0%')).toBeVisible();
    expect(screen.getByText(/低于 80 分要求/)).toHaveTextContent('未命中的可能性也更大');
    expect(screen.queryByText('置信度')).toBeNull();
    fireEvent.click(screen.getByText('查看专业指标'));
    expect(screen.getByText('置信度')).toBeVisible();
    fireEvent.click(screen.getByText('返回简明列表'));
    expect(screen.getByText('未命中可能性 60.0%')).toBeVisible();
  });

  it('按比赛编号精确查看全部玩法，排除编号相似的比赛', async () => {
    liveRecommendations.mockResolvedValue({ recommendations: [
      { ...recommendation, match_id: 9010, home_team: '其他球队' },
      { ...recommendation, play_type: 'zjq', play_type_name: '总进球数', option_name: '3球' },
    ] });
    const select = vi.fn();
    render(<RecommendationsPage embedded focusId={901} onMatchSelect={select} />);
    fireEvent.click(await screen.findByRole('button', { name: '查看推荐理由' }));
    expect(select).toHaveBeenCalledWith(expect.objectContaining({ matchId: 901, playType: 'zjq', alternatives: [] }));
    expect(screen.queryByText(/其他球队/)).toBeNull();

    expect(recommendationCandidates).toHaveBeenCalledWith(901);
  });

  it('跨日回看赛前记录独立于实时推荐和休市状态', async () => {
    recommendationCandidates.mockResolvedValue({match_check:{
      match_id:20, date:'2026-12-27', home:'考文垂', away:'切尔西', kickoff:'2026-12-27T22:00:00',
      historical:true, current:'仅回看存档', total:0, included:0,
    }});
    render(<RecommendationsPage embedded focusId={20}/>);
    expect(await screen.findByText('考文垂 VS 切尔西')).toBeVisible();
    expect(await screen.findByText(/未找到可核实的赛前/)).toBeVisible();
    expect(screen.getByText(/2026-12-27（北京）/)).toBeVisible();
    expect(screen.queryByText(/按现在的条件看|当前休市|最多读取 500/)).toBeNull();
    expect(liveRecommendations).not.toHaveBeenCalled();
  });

  it('按票单确认入选，当前条件变化不覆盖当天记录', async () => {
    recommendationCandidates.mockResolvedValue({ match_check: {
      match_id: 90, date: '2026-12-13', total: 4, included: 2, current: '当前休市',
    } });
    render(<RecommendationsPage embedded focusId={90} />);
    expect(await screen.findByText('今天有 2 张 AI 模拟推荐票选了本场')).toBeInTheDocument();
    expect(screen.getByText(/当前休市/)).toBeInTheDocument();
    expect(screen.getByText(/当时的原因以存档为准/)).toBeInTheDocument();
  });

  it('当前能入选不等于过去入选，换场时不显示上一场结果', async () => {
    recommendationCandidates.mockResolvedValue({ match_check: {
      match_id: 90, date: '2026-12-13', total: 4, included: 0, current: '会选中本场',
    } });
    const view = render(<RecommendationsPage embedded focusId={90} />);
    expect(await screen.findByText('今天的 4 张 AI 模拟推荐票都没选本场')).toBeInTheDocument();
    view.rerender(<RecommendationsPage embedded focusId={901} />);
    expect(await screen.findByText(/暂时无法核对/)).toBeInTheDocument();
    expect(screen.queryByText(/都没选本场/)).toBeNull();
    view.rerender(<RecommendationsPage embedded />);
    expect(await screen.findByLabelText('上海海港 VS 山东泰山')).toBeVisible();
    expect(liveRecommendations.mock.calls.map(([params]) => params.match_id)).toEqual([90, 901, undefined]);
    expect(recommendationCandidates).toHaveBeenLastCalledWith(undefined);
  });

  it('本场未命中时说明读取范围，保留返回详情的入口', async () => {
    render(<RecommendationsPage embedded focusId={90} />);
    expect(await screen.findByText(/1 条记录中未找到本场推荐/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '查看比赛详情' })).toHaveAttribute('href', '#/matches/90');
    expect(screen.queryByText(/上海海港/)).toBeNull();
  });

  it('keeps positive value visible without a single ticket', async () => {
    recommendationCandidates.mockResolvedValue({
      candidates: [], total: 0, note: '无可单关选项', value_total: 1,
      value_candidates: [{
        match_id: 4310, home_team: '主队', away_team: '客队', play_type: 'spf',
        option_code: '0', model_probability: 0.5, sp_value: 2.2, handicap: null,
        single_allowed: false, ev: 0.1,
      }],
    });
    render(<RecommendationsPage />);
    expect(await screen.findByText(/该玩法无单关资格/)).toHaveTextContent('+10.0%');
    expect(screen.queryByLabelText('赛前推荐候选列表')).toBeNull();
  });

  it('shows a late fixture in the candidate list when its prediction becomes available', async () => {
    render(<RecommendationsPage />);
    expect(await screen.findByText('等待可用赛前预测')).toBeInTheDocument();

    recommendationCandidates.mockResolvedValue({
      candidates: [{
        match_id: 902, home_team: '临时加赛主队', away_team: '临时加赛客队',
        play_type: 'spf', option_code: '3', model_probability: 0.6, sp_value: 2.1, handicap: null,
      }],
      total: 1, note: '',
    });
    fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
    expect(await screen.findByText('临时加赛主队 vs 临时加赛客队')).toBeInTheDocument();
    expect(screen.queryByText('等待可用赛前预测')).not.toBeInTheDocument();
  });

  it('shows today’s zero-ticket reason and clears recovered alerts', async () => {
    const outage = '体彩赛程采集已连续 20 分钟未成功';
    recommendationCandidates.mockResolvedValue({
      candidates: [], total: 0, note: '暂无法确认推荐条件',
      ticket_state: { date: '2026-12-10', total: 0, status: 'collection_unavailable', reason: '暂无法确认推荐条件' },
      collection_issues: [{ code: 'schedule', message: outage, alert: true }],
    });
    render(<RecommendationsPage />);
    expect(await screen.findByText('今日模拟票 0 张')).toBeInTheDocument();
    expect(screen.getByText('暂无法确认推荐条件')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(outage);
    expect(screen.getByRole('link', { name: '查看票单记录' })).toHaveAttribute('href', '#/tickets');
    recommendationCandidates.mockResolvedValue({
      candidates: [], total: 0, note: '等待可用赛前预测',
      ticket_state: { date: '2026-12-10', total: 0, status: 'waiting_prediction', reason: '等待可用赛前预测' },
      collection_issues: [],
    });
    fireEvent.click(screen.getByRole('button', { name: '刷新候选' }));
    expect(await screen.findByText('等待可用赛前预测')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps uncalibrated recommendations available without displaying zero confidence', async () => {
    const unknown = { ...recommendation, confidence: null };
    liveRecommendations.mockResolvedValue({ status: 'ok', recommendations: [unknown], total: 1, sales_window: { is_open: true } });
    expect(buildRecommendationInsightSummary([unknown]).strongSignals).toEqual([]);
    render(<RecommendationsPage />);
    fireEvent.click(await screen.findByText('查看专业指标'));
    expect(await screen.findByText('未校准')).toBeInTheDocument();
    expect(screen.queryByText('预测数据格式不正确')).not.toBeInTheDocument();
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
  });

  it.each([false, true])('休市时显示官方提示，已有推荐为 %s', async (hasPublished) => {
    const recommendations = hasPublished ? [recommendation] : [];
    liveRecommendations.mockResolvedValue({
      status: 'ok',
      recommendations,
      total: recommendations.length,
      sales_window: {
        is_open: false,
        message: '官方竞彩休市中，今日 11:00 恢复开售',
      },
    });

    render(<RecommendationsPage embedded />);

    expect(await screen.findByText('官方竞彩休市中，今日 11:00 恢复开售')).toBeInTheDocument();
    if (hasPublished) {
      expect(screen.getByText('休市期间展示最近一次可用赔率及对应 EV，仅供回看。')).toBeInTheDocument();
    }
    expect(liveRecommendations).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/模型基线分析/)).not.toBeInTheDocument();
  });

  it('formats recommendation option rows with odds and settlement result', () => {
    expect(formatRecommendationOptionDisplay({ option_name: '让胜(+1)', sp_value: 1.15 }, 'win')).toBe('主胜(+1)@1.15/胜利');
    expect(formatRecommendationOptionDisplay({ option_name: '让负(+1)', sp_value: 4.32 }, 'lose')).toBe('主负(+1)@4.32/失败');
    expect(formatRecommendationOptionDisplay({ option_name: '让平(+1)', sp_value: 3.9 }, null)).toBe('平(+1)@3.9');
    expect(formatRecommendationOptionDisplay({ play_type: 'bf', option_code: 'other_h', option_name: 'other_h', sp_value: 18 }, null)).toBe('胜其他@18');
  });

  it('只比较相同玩法和让球数，保留同场达标但回报率较低的选项', () => {
    const other = { ...recommendation, prediction_id: 11, ev: 0.2, option_code: '0', confidence: null };
    const mixed = buildRecommendationInsightSummary([recommendation,
      { ...other, play_type: 'rqspf', option_name: '让负(-1)' },
      { ...recommendation, prediction_id: 12, play_type: 'rqspf', option_name: '让胜(+1)' },
    ]);
    expect(mixed.conflictSignals).toHaveLength(0);
    const same = buildRecommendationInsightSummary([recommendation, other]);
    expect(same.strongSignals[0].options[0]).toBe(recommendation);
    expect(same.conflictSignals[0].options[0]).toBe(other);
  });

  it('summarizes strong and conflicting match signals from live recommendations', () => {
    const awayRecommendation: LiveRecommendation = {
      ...recommendation,
      prediction_id: 11,
      option_code: '0',
      option_name: '客胜',
      model_probability: 0.58,
      market_probability: 0.39,
      ev: 0.18,
      edge: 0.19,
      confidence: 0.74,
    };
    const weakerRecommendation: LiveRecommendation = {
      ...recommendation,
      prediction_id: 12,
      match_id: 902,
      home_team: '北京国安',
      away_team: '成都蓉城',
      ev: 0.03,
      edge: 0.04,
      confidence: 0.42,
    };

    const summary = buildRecommendationInsightSummary([
      recommendation,
      awayRecommendation,
      weakerRecommendation,
    ]);

    expect(summary.strongSignals[0]).toMatchObject({
      matchId: 901,
      bestOptionName: '主负',
      directionCount: 2,
    });
    expect(summary.conflictSignals).toHaveLength(1);
    expect(summary.conflictSignals[0]).toMatchObject({
      matchId: 901,
      homeTeam: '上海海港',
      awayTeam: '山东泰山',
    });
  });

  it('passes the grouped match recommendation when a live row is selected', async () => {
    const onMatchSelect = vi.fn();

    render(<RecommendationsPage embedded onMatchSelect={onMatchSelect} />);

    await waitFor(() => {
      expect(screen.getByLabelText('上海海港 VS 山东泰山')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText('查看理由与历史'));

    expect(onMatchSelect).toHaveBeenCalledWith(expect.objectContaining({
      matchId: 901,
      homeTeam: '上海海港',
      awayTeam: '山东泰山',
      playTypeName: '胜平负',
      options: [recommendation],
    }));
  });

  it('locks the live recommendation table to the same column model as its header', async () => {
    const { container } = render(<RecommendationsPage embedded />);

    await waitFor(() => {
      expect(screen.getByLabelText('上海海港 VS 山东泰山')).toBeInTheDocument();
    });

    fireEvent.click(await screen.findByText('查看专业指标'));
    const table = container.querySelector('table.recommendation-table');
    expect(table).not.toBeNull();
    expect(table?.querySelectorAll('colgroup col')).toHaveLength(13);
    expect(table?.querySelectorAll('thead th')).toHaveLength(13);
  });

  it('renders the match cell as home team above away team with logo slots', async () => {
    const { container } = render(<RecommendationsPage embedded />);

    await waitFor(() => {
      expect(screen.getByLabelText('上海海港 VS 山东泰山')).toBeInTheDocument();
    });

    const teamStack = container.querySelector('.recommendation-team-stack');
    expect(teamStack?.textContent).toBe('上海海港山东泰山');
    expect(teamStack?.querySelectorAll('[data-testid="team-logo"]')).toHaveLength(2);
  });
});


describe('预测独立资源与证据分组', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    liveRecommendations.mockResolvedValue({ status: 'ok', recommendations: [recommendation], total: 1, sales_window: { is_open: true } });
  });
  afterEach(() => vi.useRealTimers());

  it('推荐失败有独立重试且没有伪装空数据', async () => {
    liveRecommendations.mockRejectedValueOnce(new Error('预测故障'));
    render(<RecommendationsPage embedded />);
    expect(await screen.findByText(/预测故障/)).toBeInTheDocument();
    expect(screen.queryByText('暂无模型推荐')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '刷新预测' }));
    expect(await screen.findByLabelText('上海海港 VS 山东泰山')).toBeInTheDocument();
  });

  it('搜索联赛筛选和清空保持现有选择联动', async () => {
    const onMatchSelect = vi.fn();
    render(<RecommendationsPage embedded onMatchSelect={onMatchSelect} />);
    await screen.findByLabelText('上海海港 VS 山东泰山');
    fireEvent.click(screen.getByText('搜索球队、联赛或模型'));
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索预测赛事' }), { target: { value: '不存在' } });
    expect(screen.getByText('预测筛选无结果')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '清空预测筛选' }));
    fireEvent.change(screen.getByRole('combobox', { name: '预测联赛' }), { target: { value: '中超' } });
    fireEvent.click(screen.getByText('查看理由与历史'));
    expect(onMatchSelect).toHaveBeenCalledWith(expect.objectContaining({ matchId: 901 }));
  });

  it('不同模型或时间不能合并成同组', async () => {
    liveRecommendations.mockResolvedValue({ status: 'ok', total: 4, recommendations: [recommendation,
      { ...recommendation, prediction_id: 11, model_name: '模型B' },
      { ...recommendation, prediction_id: 12, predict_time: '2026-07-08T10:00:00' },
      { ...recommendation, prediction_id: 13, odds_snapshot_time: '2026-07-08T10:00:00' }], sales_window: { is_open: true } });
    const { container } = render(<RecommendationsPage embedded />);
    await waitFor(() => expect(container.querySelectorAll('.prediction-brief')).toHaveLength(4));
  });

  it('推荐分页每页25组，筛选后回第一页', async () => {
    liveRecommendations.mockResolvedValue({ status: 'ok', total: 26,
      recommendations: Array.from({ length: 26 }, (_, i) => ({ ...recommendation, prediction_id: 20 + i, match_id: 1000 + i, home_team: `界面测试主队${i}` })), sales_window: { is_open: true } });
    const { container } = render(<RecommendationsPage embedded />);
    await waitFor(() => expect(container.querySelectorAll('.prediction-brief')).toHaveLength(25));
    fireEvent.click(screen.getByRole('button', { name: '下一页预测' }));
    expect(container.querySelectorAll('.prediction-brief')).toHaveLength(1);
    fireEvent.click(screen.getByText('搜索球队、联赛或模型'));
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索预测赛事' }), { target: { value: '主队0' } });
    expect(screen.getByText(/第 1 \/ 1 页/)).toBeInTheDocument();
  });

  it('刷新失败保留预测并提示', async () => {
    render(<RecommendationsPage embedded />); await screen.findByLabelText('上海海港 VS 山东泰山');
    liveRecommendations.mockRejectedValueOnce(new Error('刷新断线'));
    fireEvent.click(screen.getByRole('button', { name: '刷新预测' }));
    expect(await screen.findByText(/刷新断线/)).toBeInTheDocument();
    expect(screen.getByLabelText('上海海港 VS 山东泰山')).toBeInTheDocument();
  });

  it('休市空响应保留旧推荐时明确标识', async () => {
    render(<RecommendationsPage embedded />); await screen.findByLabelText('上海海港 VS 山东泰山');
    liveRecommendations.mockResolvedValue({ status: 'resting', recommendations: [], total: 0, sales_window: { is_open: false, message: '休市测试' } });
    fireEvent.click(screen.getByRole('button', { name: '刷新预测' }));
    expect(await screen.findByText(/休市保留上次推荐/)).toBeInTheDocument();
    expect(screen.getByLabelText('上海海港 VS 山东泰山')).toBeInTheDocument();
  });

  it('正EV为空时一次请求返回基线并说明', async () => {
    liveRecommendations.mockResolvedValueOnce({ status: 'ok', recommendations: [recommendation], baseline: true, total: 1, sales_window: { is_open: true } });
    render(<RecommendationsPage embedded />);
    expect(await screen.findByText(/未查到符合默认筛选条件的推荐/)).toBeInTheDocument();
    expect(liveRecommendations).toHaveBeenCalledTimes(1);
    expect(liveRecommendations).toHaveBeenCalledWith(expect.objectContaining({ fallback: true, min_ev: 0.01 }));
  });

  it('每30秒刷新预测，票单从独立入口查看', async () => {
    vi.useFakeTimers(); render(<RecommendationsPage embedded />);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    await act(async () => { vi.advanceTimersByTime(30_000); await Promise.resolve(); });
    expect(liveRecommendations).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('link', { name: '查看票单记录' })).toHaveAttribute('href', '#/tickets');
  });
});


describe('预测数值与边界', () => {
  beforeEach(() => { vi.clearAllMocks(); });
  it('按北京时间显示来源时间，用百分点和百分比分别显示概率差与回报率', async () => {
    liveRecommendations.mockResolvedValue({ status: 'ok', recommendations: [recommendation], total: 1 });
    render(<RecommendationsPage embedded />);
    fireEvent.click(await screen.findByText('查看专业指标'));
    expect(await screen.findByText('预测 2026-07-08 09:00:00')).toBeInTheDocument();
    expect(screen.getByText('赔率 2026-07-08 09:00:00')).toBeInTheDocument();
    expect(screen.getByText('+13.0')).toBeInTheDocument();
    expect(screen.getByText('+12.00%')).toBeInTheDocument();
  });
  it('零概率和负EV准确显示', async () => {
    liveRecommendations.mockResolvedValue({ status: 'ok', recommendations: [{ ...recommendation, model_probability: 0, ev: -0.12 }], total: 1 });
    render(<RecommendationsPage embedded />);
    fireEvent.click(await screen.findByText('查看专业指标'));
    expect(await screen.findByText('0.0%')).toBeInTheDocument(); expect(screen.getByText('-12.00%')).toBeInTheDocument();
    expect(screen.queryByText('+-12.00%')).not.toBeInTheDocument();
  });
  it('非法概率拒绝而非NaN显示', async () => {
    liveRecommendations.mockResolvedValue({ status: 'ok', recommendations: [{ ...recommendation, model_probability: NaN }], total: 1 });
    render(<RecommendationsPage embedded />);
    expect(await screen.findByText(/预测数据格式不正确/)).toBeInTheDocument(); expect(screen.queryByText('NaN%')).not.toBeInTheDocument();
  });
  it('搜索模型后仍保留同场相反结果，排除其他比赛', async () => {
    const onMatchSelect = vi.fn();
    const other = { ...recommendation, prediction_id: 11, model_name: '模型B', option_code: '0', option_name: '客胜' };
    liveRecommendations.mockResolvedValue({ status: 'ok', recommendations: [recommendation, other, { ...other, match_id: 902 }], total: 3 });
    render(<RecommendationsPage embedded onMatchSelect={onMatchSelect} />);
    fireEvent.change(await screen.findByLabelText('搜索预测赛事'), { target: { value: 'xgb-main' } });
    expect(await screen.findByText(/最多只能命中一种/)).toBeVisible();
    fireEvent.click(screen.getByText('查看理由与历史'));
    expect(onMatchSelect).toHaveBeenCalledWith(expect.objectContaining({ options: [recommendation], alternatives: [other] }));
  });
  it('分组选择只返回该模型证据并支持键盘', async () => {
    const onMatchSelect = vi.fn();
    liveRecommendations.mockResolvedValue({ status: 'ok', recommendations: [recommendation, { ...recommendation, prediction_id: 11, model_name: '模型B' }], total: 2 });
    render(<RecommendationsPage embedded onMatchSelect={onMatchSelect} />);
    fireEvent.click(await screen.findByText('查看专业指标'));
    const labels = await screen.findAllByLabelText('上海海港 VS 山东泰山');
    fireEvent.keyDown(labels[1].closest('tr')!, { key: 'Enter' });
    expect(onMatchSelect).toHaveBeenCalledWith(expect.objectContaining({ options: [expect.objectContaining({ model_name: '模型B' })] }));
    fireEvent.click(screen.getByLabelText('强信号队列').querySelector('button')!);
    expect(onMatchSelect).toHaveBeenLastCalledWith(expect.objectContaining({ options: [recommendation] }));
  });
});

describe('单场推荐依据', () => {
  beforeEach(() => { calibration.mockReset(); });
  const result = (bins: unknown[]) => ({ status: 'ok', model_name: recommendation.model_name, bins });
  it('按最接近的历史组解释概率，同一组多个选项只请求一次', async () => {
    calibration.mockResolvedValue(result([
      { pred_mean: 0.2, actual_freq: 0.1, count: 30 },
      { pred_mean: 0.56, actual_freq: 0.5, count: 30 },
    ]));
    render(<RecommendationReasons options={[recommendation, { ...recommendation, option_code: '1', option_name: '平', model_probability: 0.2, ev: -0.1 }]} />);
    expect(await screen.findByText(/56.0%，实际命中 50.0%/)).toBeInTheDocument();
    expect(screen.getByText(/20.0%，实际命中 10.0%/)).toBeInTheDocument();
    expect(screen.getByText(/高估了约 12.92 个百分点/)).toBeInTheDocument();
    expect(screen.getByText(/有 39.0% 的可能猜错/)).toBeVisible();
    expect(screen.getByText(/实际命中率比预测低 6.0 个百分点/)).toBeInTheDocument();
    expect(screen.getByText(/赔率约为 1.639/)).toBeInTheDocument();
    expect(screen.getByText(/已经没有预期收益/)).toBeInTheDocument();
    expect(screen.getByText(/未超过保本线/)).toBeInTheDocument();
    expect(calibration).toHaveBeenCalledExactlyOnceWith({ model_name: 'xgb-main', n_bins: 10 });
  });
  it('同一模型的不同选项分别说明冲突和赔率时间', async () => {
    calibration.mockResolvedValue(result([]));
    render(<RecommendationReasons options={[recommendation, { ...recommendation,
      prediction_id: 12, option_code: '1', option_name: '平局', odds_snapshot_time: '2026-07-08T08:30:00' }]} />);
    expect(screen.getByText(/同场还有预测选了平局/)).toBeVisible();
    expect(screen.getAllByText('需要核实')).toHaveLength(2);
    expect(screen.getByText(/赔率取自 2026-07-08 08:30:00/)).toBeVisible();
    expect(screen.getByText(/赔率取自 2026-07-08 09:00:00/)).toBeVisible();
    expect(await screen.findAllByText(/历史样本不足/)).toHaveLength(2);
  });
  it('正预期也可能更容易猜错', async () => {
    calibration.mockResolvedValue(result([]));
    render(<RecommendationReasons options={[{ ...recommendation, sp_value: 3, model_probability: 0.4, ev: 0.2 }]} />);
    expect(screen.getByText(/未命中的可能性也更大/)).toBeInTheDocument();
    expect(screen.getByText(/有 60.0% 的可能猜错/)).toBeVisible();
    expect(await screen.findByText(/历史样本不足/)).toBeInTheDocument();
  });
  it('让球保留盘口，不套用胜平负历史', () => {
    render(<RecommendationReasons options={[{ ...recommendation, play_type: 'rqspf', option_name: '让胜(-1)' }]} />);
    expect(screen.getByText(/让胜\(-1\)/)).toBeInTheDocument();
    expect(screen.getByText(/暂无同模型/)).toBeInTheDocument();
    expect(calibration).not.toHaveBeenCalled();
  });
  it('区分历史加载失败、重试成功但没有接近的组', async () => {
    calibration.mockRejectedValueOnce(new Error()).mockResolvedValueOnce(result([{ pred_mean: 0.55, actual_freq: 0.4, count: 10 }]));
    render(<RecommendationReasons options={[recommendation]} />);
    fireEvent.click(await screen.findByText('重试历史对照'));
    expect(await screen.findByText(/没有平均概率相差/)).toBeInTheDocument();
  });
  it('休市详情保留其他模型的相反结果，不将概率相加', async () => {
    calibration.mockResolvedValue(result([]));
    render(<RecommendationReasons options={[recommendation]} reviewOnly="当前休市" alternatives={[
      { ...recommendation, prediction_id: 11, model_name: '模型B', option_code: '0', option_name: '客胜' },
    ]} />);
    expect(screen.getByText(/客胜 · 模型B/)).toBeInTheDocument();
    expect(screen.getByText(/先放弃沿用/)).toBeInTheDocument();
    expect(await screen.findByText(/历史样本不足/)).toBeInTheDocument();
  });
  it.each([null, 79.9, 110])('资料分数为 %s 时提示核对，不列入达标摘要', async data_completeness => {
    calibration.mockResolvedValue(result([]));
    const option = { ...recommendation, data_completeness };
    expect(buildRecommendationInsightSummary([option]).strongSignals).toEqual([]);
    render(<RecommendationReasons options={[option]} />);
    expect(screen.getByText('先核实赛前资料')).toBeVisible();
    expect(screen.getByText(data_completeness === 79.9 ? /低于 80 分要求/ : /完整度未知/)).toBeVisible();
    expect(screen.queryByText('去模拟选号核对赔率')).toBeNull();
    expect(screen.getByText('核对本场资料和阵容')).toHaveAttribute('href', '#/matches/901');
    expect(await screen.findByText(/历史样本不足/)).toBeVisible();
  });

  it('80 分只表示资料达标，仍需核对其他结果', async () => {
    calibration.mockResolvedValue(result([]));
    const option = { ...recommendation, data_completeness: 80 };
    expect(buildRecommendationInsightSummary([option]).strongSignals).toHaveLength(1);
    render(<RecommendationReasons options={[option]} alternatives={[
      { ...option, prediction_id: 12, option_code: '0', option_name: '客胜', model_name: '乙模型' },
    ]} />);
    expect(screen.getByText('先看不同预测')).toBeVisible();
    expect(screen.getByText(/同场还有预测选了客胜/)).toBeVisible();
    expect(screen.getByText(/80 分。此分数不代表命中概率/)).toBeVisible();
    expect(screen.getByText(/客胜 · 乙模型/)).toBeVisible();
    expect(await screen.findByText(/历史样本不足/)).toBeVisible();
  });

  it('空历史不显示为零命中', async () => {
    calibration.mockResolvedValue(result([]));
    render(<RecommendationReasons options={[recommendation]} />);
    expect(await screen.findByText(/历史样本不足/)).toBeInTheDocument();
  });
});
