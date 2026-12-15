import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CompetitionPage from './CompetitionPage';

const apiMocks = vi.hoisted(() => ({
  results: vi.fn(),
  tickets: vi.fn(),
  decisions: vi.fn(),
}));

vi.mock('../core/apiClient', () => ({
  api: {
    betting: { results: apiMocks.results, tickets: apiMocks.tickets },
    competition: { decisions: apiMocks.decisions },
  },
}));

vi.mock('../visualization/ProfitLossTrendChart', () => ({
  default: ({ data }: { data: { meCumulativeProfitLoss: number }[] }) =>
    <div>每日与累计盈亏趋势<output data-testid="cumulative">{data.map(row => row.meCumulativeProfitLoss).join(',')}</output></div>,
}));

describe('CompetitionPage', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    apiMocks.results.mockResolvedValue({
      bySource: {}, settledByPlay: [], updatedAt: null,
    });
    apiMocks.tickets.mockResolvedValue({ tickets: [], total: 0 });
    apiMocks.decisions.mockResolvedValue({
      decisions: [{
        decisionDate: '2026-07-14', status: 'abstained', totalBudget: 500,
        totalStake: 0, unusedBudget: 500, reason: '数据完整度不足，今日不投注',
        updatedAt: '2026-07-14T16:00:00',
      }],
      total: 1,
    });
  });

  it('分开实票和模拟票，待结算投入不稀释已结算收益率', async () => {
    const real = { ticketCount: 2, stake: 100, settledAmount: 30, profitLoss: 10, roi: 0.1, settled: 1, pending: 1, hitCount: 1 };
    const simulation = { ticketCount: 1, stake: 10, settledAmount: 0, profitLoss: -10, roi: -1, settled: 1, pending: 0, hitCount: 0 };
    apiMocks.results.mockResolvedValueOnce({
      bySource: { 'me:real:manual': real, 'me:simulation:manual': simulation }, settledByPlay: [],
    });
    render(<CompetitionPage />);
    expect(await screen.findByText('我的实票')).toBeInTheDocument();
    expect(screen.getByText('我的模拟票')).toBeInTheDocument();
    expect(screen.getByText('+50.00%')).toBeInTheDocument();
    expect(screen.getByText('-100.00%')).toBeInTheDocument();
    expect(screen.getByText('暂无结算')).toBeInTheDocument();
  });

  it('shows the Agent daily buy-or-abstain decision', async () => {
    render(<CompetitionPage />);

    expect(await screen.findByText('每日与累计盈亏趋势')).toBeInTheDocument();
    expect(await screen.findByText('AI 每日决策')).toBeInTheDocument();
    expect(await screen.findByText('已放弃')).toBeInTheDocument();
    expect(screen.getByText('数据完整度不足，今日不投注')).toBeInTheDocument();
    expect(apiMocks.decisions).toHaveBeenCalledWith(14);
  });

  it('shows pending prediction and insufficient conditions as distinct decision states', async () => {
    apiMocks.decisions.mockResolvedValue({
      decisions: [
        { decisionDate: '2026-07-15', status: 'waiting_prediction', totalStake: 0, unusedBudget: 500, reason: '等待可用赛前预测' },
        { decisionDate: '2026-07-14', status: 'insufficient_conditions', totalStake: 0, unusedBudget: 500, reason: '模型证据完整度不足' },
      ],
      total: 2,
    });
    render(<CompetitionPage />);
    expect(await screen.findByText('等待预测')).toBeInTheDocument();
    expect(screen.getByText('条件不足')).toBeInTheDocument();
    expect(screen.queryByText('已放弃')).not.toBeInTheDocument();
  });

  it('uses lottery-oriented section names and readable ticket numbers', async () => {
    apiMocks.tickets.mockResolvedValue({
      tickets: [
        {
          ticketUid: 'real:10', ticketNumber: '20260715008', legacyId: 10,
          owner: 'me', kind: 'real', source: 'manual', status: 'settled',
          date: '2026-07-15', createdAt: '2026-07-15T12:12:39', title: '实票 #10',
          playType: 'mixed', passType: 'single', multiple: 3, betCount: 2,
          matchCount: 2, stake: 12, maxPrize: 198, settledAmount: 0,
          profitLoss: -12, roi: -1, itemCount: 2, route: '/tickets/10', items: [],
        },
        {
          ticketUid: 'agent:52', ticketNumber: '20260714002', legacyId: 52,
          owner: 'agent', kind: 'simulation', source: 'agent_recommendation', status: 'pending',
          date: '2026-07-14', createdAt: '2026-07-14T16:00:00', title: 'Agent 票 #52',
          playType: 'hhgg', passType: '2x1', multiple: 1, betCount: 1,
          matchCount: 2, stake: 2, maxPrize: null, settledAmount: null,
          profitLoss: null, roi: null, itemCount: 2, route: '/competition', items: [],
        },
      ],
      total: 2,
    });

    render(<CompetitionPage />);

    expect(await screen.findByText('彩票汇总')).toBeInTheDocument();
    expect(apiMocks.tickets).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText(/最近 12 张票/));
    expect(await screen.findByText('实票 · 20260715008')).toBeInTheDocument();
    expect(screen.getByText('智能代理票 · 20260714002')).toBeInTheDocument();
    expect(screen.queryByText('实票 #10')).not.toBeInTheDocument();
    expect(screen.queryByText('Agent 票 #52')).not.toBeInTheDocument();
  });

  it('shows a purchased Agent competition ticket with its daily decision', async () => {
    apiMocks.results.mockResolvedValue({
      bySource: {
        'agent:simulation:agent_recommendation': {
          ticketCount: 1, stake: 2, settledAmount: 0, profitLoss: 0,
          roi: 0, settled: 0, pending: 1, hitCount: 0,
        },
      },
      settledByPlay: [], updatedAt: '2026-07-14T16:00:00',
    });
    apiMocks.tickets.mockResolvedValue({
      tickets: [{
        ticketUid: 'agent:52', ticketNumber: '20260714002', legacyId: 52, owner: 'agent', kind: 'simulation',
        source: 'agent_recommendation', status: 'pending', date: '2026-07-14',
        createdAt: '2026-07-14T16:00:00', title: 'Agent 票 #52', playType: 'hhgg',
        passType: '2x1', multiple: 1, betCount: 1, matchCount: 2, stake: 2,
        maxPrize: null, settledAmount: null, profitLoss: null, roi: null, itemCount: 2,
        route: '/competition', expectedValue: 1.0005,
        strategyPool: 'agent_competition_observation', riskLevel: 'high', items: [],
      }],
      total: 1,
    });
    apiMocks.decisions.mockResolvedValue({
      decisions: [{
        decisionDate: '2026-07-14', status: 'purchased', totalBudget: 500,
        totalStake: 2, unusedBudget: 498,
        reason: '已用 2 元生成 1 张高风险虚拟观察票',
        decisionType: 'observation',
        updatedAt: '2026-07-14T16:00:00',
      }],
      total: 1,
    });

    render(<CompetitionPage />);

    fireEvent.click(await screen.findByText(/最近 12 张票/));
    expect(await screen.findByText('智能代理票 · 20260714002')).toBeInTheDocument();
    expect(await screen.findByText('仅作训练观察')).toBeInTheDocument();
    expect(screen.queryByText('已购买')).not.toBeInTheDocument();
    expect(screen.getByText('已用 2 元生成 1 张高风险虚拟观察票')).toBeInTheDocument();
    expect(screen.getByText('模拟投入 ¥2.00')).toBeInTheDocument();
    expect(screen.queryByText(/498.00/)).toBeNull();
  });

  it('按票种和结算日重算累计盈亏，隔离混合过关和不同归属', async () => {
    const row = { date: '2026-12-07', owner: 'me', kind: 'simulation', play: 'spf', count: 1, stake: 10, profit: -10 };
    apiMocks.results.mockResolvedValueOnce({
      bySource: {}, updatedAt: '2026-12-13T12:00:00',
      settledByPlay: [
        { ...row, date: '2026-12-06', profit: 30 },
        row, { ...row, play: 'mixed', profit: 2 },
        { ...row, date: '2026-12-13', owner: 'agent', profit: 1 },
        { ...row, kind: 'real', profit: 80 },
      ],
    });
    render(<CompetitionPage />);
    expect(await screen.findByText('我 · +¥22.00')).toBeInTheDocument();
    expect(screen.getByTestId('cumulative')).toHaveTextContent('30,22,22');
    fireEvent.change(screen.getByLabelText('结算时段'), { target: { value: '7' } });
    expect(screen.getByTestId('cumulative')).toHaveTextContent('-8,-8');
    expect(screen.getByText('单日净亏最多 · 2026-12-07 · −¥8.00')).toBeInTheDocument();
    expect(screen.getAllByText('混合过关 · 1 张')).toHaveLength(2);
    fireEvent.click(screen.getByText(/单日净亏最多/));
    expect(screen.getByText(/当天结算 2 张/).parentElement).toHaveTextContent('胜平负 · 1 张−¥10.00混合过关 · 1 张+¥2.00');
    expect(screen.getByText('智能代理 · +¥1.00')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('趋势票种'), { target: { value: 'real' } });
    expect(screen.getByText('我 · +¥80.00')).toBeInTheDocument();
    expect(screen.getByText('智能代理 · 暂无结算')).toBeInTheDocument();
    expect(screen.queryByText(/单日净亏最多/)).toBeNull();
    expect(screen.getByTestId('cumulative')).toHaveTextContent(/^80$/);
  });

  it('近 30 天按结算日合并同日记录，不把空白日视为持平，票单请求失败不影响汇总', async () => {
    const row = { date: '2026-11-14', owner: 'me', kind: 'simulation', play: 'spf', count: 1, stake: 10, profit: -10 };
    apiMocks.results.mockResolvedValueOnce({
      bySource: {}, updatedAt: '2026-12-13T12:00:00',
      settledByPlay: [{ ...row, date: '2026-11-13', profit: 100 }, row, { ...row, play: 'mixed', profit: 10 },
        { ...row, date: '2026-12-13', profit: -1 }],
    });
    apiMocks.tickets.mockRejectedValueOnce(new Error('offline'));
    render(<CompetitionPage />);
    expect(await screen.findByText('我 · −¥1.00')).toBeVisible();
    expect(screen.getByLabelText('结算时段')).toHaveValue('30');
    expect(screen.getByText(/有结算的 2 天里，赚 0 天、亏 1 天、持平 1 天/)).toBeVisible();
    expect(screen.getByText(/2 个结算日中有 2 天亏损/)).toBeVisible();
    fireEvent.click(screen.getByText(/最近 12 张票/));
    expect(await screen.findByText(/暂时读不到数据/)).toBeVisible();
    expect(screen.getByText('我 · −¥1.00')).toBeVisible();
    fireEvent.change(screen.getByLabelText('结算时段'), { target: { value: 'all' } });
    expect(screen.getByText('我 · +¥99.00')).toBeVisible();
  });

  it('旧接口只有混合曲线时不给出分票种结论', async () => {
    apiMocks.results.mockResolvedValueOnce({ bySource: {}, trend: [{ date: '2026-12-08' }] });
    render(<CompetitionPage />);
    expect(await screen.findByText(/缺少按票种拆分/)).toBeInTheDocument();
    expect(screen.queryByTestId('cumulative')).toBeNull();
  });

  it('refreshes lottery totals while the results page stays open', async () => {
    vi.useFakeTimers();

    render(<CompetitionPage />);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(apiMocks.results).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(30_000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(apiMocks.results).toHaveBeenCalledTimes(2);
    expect(apiMocks.tickets).not.toHaveBeenCalled();
  });

  it('仅在展开时按决策日读取正式推荐，区分猜对和整票盈亏', async () => {
    apiMocks.decisions.mockResolvedValueOnce({ decisions: [{
      decisionDate: '2026-07-13', status: 'purchased', decisionType: 'formal',
      totalStake: 10, unusedBudget: 490, reason: '',
    }] });
    render(<CompetitionPage />);
    const open = await screen.findByText('查看当天选了什么、猜对了吗');
    expect(apiMocks.tickets).not.toHaveBeenCalled();
    apiMocks.tickets.mockResolvedValueOnce({ total: 1,
      summary: { recorded: 1, settled: 1, losing: 1, pending: 0, profitLoss: -10 },
      tickets: [{ ticketUid: 'agent:1', date: '2026-07-13', stake: 10, passType: '2x1', status: 'settled',
        profitLoss: -10, items: [{ homeTeam: '甲', awayTeam: '乙', playType: 'spf', optionCode: 'h', actualResult: 'h', hit: true }] }],
    });
    fireEvent.click(open);
    expect(await screen.findByText('赛果 主胜 · 猜对')).toBeTruthy();
    expect(screen.getAllByText('亏损 10.00 元')).toHaveLength(2);
    expect(apiMocks.tickets).toHaveBeenLastCalledWith(expect.objectContaining({ kind: 'recommendation', date: '2026-07-13' }));
    expect(screen.queryByLabelText('推荐日期')).toBeNull();
  });

  it('决策失败不影响盈亏，可独立重试', async () => {
    apiMocks.decisions.mockRejectedValueOnce(new Error('offline'));
    render(<CompetitionPage />);
    expect(await screen.findByText(/暂时读不到数据/)).toBeTruthy();
    expect(screen.getByText('我的实票')).toBeTruthy();
    fireEvent.click(screen.getByText('刷新决策'));
    expect(await screen.findByText('已放弃')).toBeTruthy();
    expect(apiMocks.results).toHaveBeenCalledTimes(1);
  });
});
