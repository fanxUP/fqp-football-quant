import { act, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import GlobalStatusBar from '../features/command-center/GlobalStatusBar';
import DashboardPage from './DashboardPage';
import { LiveStatusProvider } from '../features/command-center/LiveStatus';

const api = vi.hoisted(() => ({
  health: vi.fn().mockResolvedValue({ status: 'ok' }),
  ops: { pipeline: vi.fn().mockResolvedValue({ jobs: [], sources: [] }) },
  dashboard: {
    today: vi.fn().mockResolvedValue({ data: { kpis: [], extras: {} } }),
  },
}));

vi.mock('../core/apiClient', () => ({ api }));
vi.mock('../features/command-center/MatchOverview', () => ({ default: () => <div /> }));
describe('DashboardPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.dashboard.today.mockResolvedValue({
      data: {
        kpis: [
          { key: 'match_count', label: '在售比赛', value: 7 },
          { key: 'predicted_match_count', label: '已预测比赛', value: 15 },
          { key: 'baseline_count', value: 7 }, { key: 'independent_count', value: 1 },
          { key: 'non_independent_count', value: 5 }, { key: 'unknown_count', value: 2 },
          { key: 'ai_stake_today', label: 'AI 模拟投入', value: 120 },
          { key: 'pending_settlement_count', label: '待开奖', value: 3 },
        ],
        extras: {},
      },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('offers all six shortcuts even if today’s statistics fail', async () => {
    api.dashboard.today.mockRejectedValueOnce(new Error('offline'));
    render(<LiveStatusProvider><DashboardPage /></LiveStatusProvider>);
    await screen.findByText(/今日统计读取失败/);
    const guide = within(screen.getByRole('navigation', { name: '比赛与复盘指南' }));
    expect(guide.getAllByRole('link').map(link => link.getAttribute('href'))).toEqual([
      '#/matches', '#/analysis?section=pre_match', '#/betting?tab=tickets', '#/betting?tab=bet-slip',
      '#/matches?scope=history', '#/reports',
    ]);
  });

  it('separates predicted matches from selling matches and identifies pending simulations', async () => {
    render(<LiveStatusProvider><DashboardPage /></LiveStatusProvider>);
    await screen.findByText('7 场');
    expect(screen.getByText('15 场')).toBeVisible();
    expect(screen.getByText('仅基线 7 · 有独立判断 1 · 派生或回退 5 · 来源待核 2')).toBeVisible();
    expect(screen.getByText('含已停售比赛')).toBeVisible();
    expect(screen.getByRole('link', { name: /模拟票待结算.*3 张/ })).toHaveAttribute('href', '#/betting?tab=tickets');
  });

  it('leaves alerts to the global bar and distinguishes zero from missing data', async () => {
    api.ops.pipeline.mockResolvedValueOnce({ jobs: [{ status: 'failed' }], sources: [] });
    api.dashboard.today.mockResolvedValueOnce({ data: { kpis: [{ key: 'match_count', value: 0 }] } });
    render(<LiveStatusProvider><GlobalStatusBar onDashboard /><DashboardPage /></LiveStatusProvider>);
    expect(await screen.findByText('0 场')).toBeVisible();
    expect(screen.getByText('— 场')).toBeVisible();
    expect(screen.getByRole('link', { name: /1 条告警/ })).toHaveAttribute('href', '#/data-health');
    expect(screen.getByRole('link', { name: /看预测/ })).toHaveAttribute('href', '#/analysis?section=pre_match');
    expect(screen.queryByText(/预测场数未知/)).toBeNull();
  });

  it('使用真实 Agent 投入和待开奖数，并定时刷新驾驶舱', async () => {
    vi.useFakeTimers();
    localStorage.setItem('fqp-settings', JSON.stringify({ dailyBudget: 250 }));
    render(<LiveStatusProvider><DashboardPage /></LiveStatusProvider>);
    localStorage.removeItem('fqp-settings');
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      vi.advanceTimersByTime(700);
    });

    expect(screen.getByText('今日模拟投入 ¥120')).toBeVisible();
    expect(screen.getByText('本机每日预算 ¥250')).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('value', '120');
    expect(screen.getByRole('progressbar')).toHaveAttribute('max', '250');
    expect(screen.getByRole('link', { name: /自动任务与执行记录/ })).toHaveAttribute('href', '#/agents');

    await act(async () => {
      vi.advanceTimersByTime(30_000);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(api.dashboard.today).toHaveBeenCalledTimes(2);
  });
});
