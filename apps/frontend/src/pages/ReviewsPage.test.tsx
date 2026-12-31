import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ReviewsPage from './ReviewsPage';

const apiMocks = vi.hoisted(() => ({
  daily: vi.fn(),
  playTypeWinRate: vi.fn(),
  weekly: vi.fn(),
  monthly: vi.fn(),
  settlements: vi.fn(),
}));

vi.mock('../core/apiClient', () => ({
  api: {
    reviews: apiMocks,
    settlements: { list: apiMocks.settlements },
  },
}));

vi.mock('../shared/components/DataTable', () => ({
  default: ({ rows, columns }: { rows: Array<{ id?: number }>; columns: Array<{ key: string; render?: (value: unknown, row: { id?: number }) => React.ReactNode }> }) => (
    <div>{rows.map(row => <div key={row.id}>{row.id}{columns.find(c => c.key === 'actions')?.render?.(undefined, row)}</div>)}</div>
  ),
}));
vi.mock('../shared/components/ChartCard', () => ({ default: () => <div /> }));
vi.mock('../shared/components/Card', () => ({ default: ({ children }: { children: React.ReactNode }) => <section>{children}</section> }));
vi.mock('./reviews/PlayTypeWinRateChart', () => ({ default: () => <div /> }));
vi.mock('./reviews/RealProfitLossChart', () => ({ default: () => <div /> }));
vi.mock('./reviews/AutomaticReportArchivePanel', () => ({ default: () => <div>自动赛后报告</div> }));
vi.mock('./reviews/ReportResearchSummary', () => ({ default: () => <div>量化复盘指标</div> }));

describe('ReviewsPage', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    apiMocks.daily.mockResolvedValue({ reviews: [{
      review_date: '2026-08-09', official_match_count: 1, analyzable_match_count: 1,
      simulation_ticket_count: 0, real_ticket_count: 0, real_profit_loss: 0,
      summary_text: '旧日报摘要，不应再展示', suggested_stake: 0, actual_stake: 0,
      budget_usage_rate: 0, max_single_ticket_loss: 0,
    }] });
    apiMocks.playTypeWinRate.mockResolvedValue({ data: [] });
    apiMocks.weekly.mockResolvedValue({ reviews: [] });
    apiMocks.monthly.mockResolvedValue({ reviews: [] });
    apiMocks.settlements.mockResolvedValue({ settlements: [], total: 0 });
  });

  it('区分日报的购票日投入与结算日盈亏', async () => {
    const base = { budget_usage_rate: 0, suggested_stake: 0, max_single_ticket_loss: 0 };
    apiMocks.daily.mockResolvedValueOnce({ reviews: [
      { ...base, review_date: '2026-08-09', actual_stake: 0, real_profit_loss: 3.25 },
      { ...base, review_date: '2026-08-08', actual_stake: 20.5, real_profit_loss: -1 },
    ] });
    render(<ReviewsPage />);
    expect(await screen.findByText('+¥2.25')).toBeInTheDocument();
    expect(screen.getByText('¥20.50')).toBeInTheDocument();
    expect(screen.getByText(/不能直接相除/)).toBeInTheDocument();
  });

  it('日报详情只展示核心指标和自动赛后报告，不再展示旧的单场复盘长表', async () => {
    render(<ReviewsPage />);

    fireEvent.click(await screen.findByRole('button', { name: '查看 2026-08-09 日报' }));

    expect(await screen.findByText('自动赛后报告')).toBeInTheDocument();
    expect(screen.getByText('量化复盘指标')).toBeInTheDocument();
    expect(screen.queryByText(/建议投入|归档预算/)).not.toBeInTheDocument();
    expect(screen.queryByText('旧日报摘要，不应再展示')).not.toBeInTheDocument();
    expect(screen.queryByText('赛后复盘解读')).not.toBeInTheDocument();
    expect(screen.queryByText('单场复盘')).not.toBeInTheDocument();
  });

const deferred = <T,>() => { let resolve!: (value: T) => void; const promise = new Promise<T>(r => { resolve = r; }); return { promise, resolve }; };
it('手动刷新时禁用重复提交，失败时区分旧结果和首次读取失败', async () => {
  const pending = deferred<{ reviews: [] }>();
  apiMocks.daily.mockRejectedValueOnce(new Error('首次请求超时'))
    .mockReturnValueOnce(pending.promise).mockRejectedValueOnce(new Error('刷新超时'));
  render(<ReviewsPage />);
  expect(await screen.findByText(/暂时读不到数据/)).toBeVisible();
  expect(screen.queryByText('暂无日报数据')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '刷新日报' }));
  expect(screen.getByRole('button', { name: '刷新日报中…' })).toBeDisabled();
  await act(async () => pending.resolve({ reviews: [] }));
  await screen.findByText('暂无日报数据');
  fireEvent.click(screen.getByRole('button', { name: '刷新日报' }));
  expect(await screen.findByText(/仍显示上次的结果/)).toBeVisible();
  expect(screen.getByText(/上次读取成功.*北京时间/)).toBeVisible();
  const detail = screen.getByText('查看失败原因');
  expect(detail.parentElement).not.toHaveAttribute('open');
  fireEvent.click(detail);
  expect(detail.parentElement).toHaveAttribute('open');
});

it('玩法统计失败不阻断日报详情', async () => {
  apiMocks.playTypeWinRate.mockRejectedValue(new Error('玩法故障'));
  render(<ReviewsPage />);
  fireEvent.click(await screen.findByRole('button', { name: '查看 2026-08-09 日报' }));
  expect(screen.getByText('自动赛后报告')).toBeInTheDocument();
  expect(screen.getByText(/玩法故障/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '刷新玩法统计' })).toBeInTheDocument();
});
it('日报失败可独立恢复，无需重载页面', async () => {
  apiMocks.daily.mockRejectedValueOnce(new Error('日报故障')).mockResolvedValue({ reviews: [] });
  render(<ReviewsPage />);
  await screen.findByText(/日报故障/);
  expect(screen.queryByText('暂无日报数据')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '刷新日报' }));
  await screen.findByText('暂无日报数据');
  expect(apiMocks.playTypeWinRate).toHaveBeenCalledTimes(1);
});
it('周报以原生按钮选择并携带归档日期', async () => {
  apiMocks.weekly.mockResolvedValue({ reviews: [{ id: 4, week_start: '2026-10-01', week_end: '2026-10-07', created_at: '2026-10-08' }] });
  render(<ReviewsPage />); fireEvent.click(screen.getByRole('button', { name: '周报' }));
  const button = await screen.findByRole('button', { name: '查看周报 2026-10-01' });
  fireEvent.click(button);
  expect(button).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText('自动赛后报告')).toBeInTheDocument();
});
it('结算日期快速切换忽略旧金额', async () => {
  const old = deferred<{ settlements: Array<{ id: number; stake_amount: number; profit_loss: number }> ; total: number }>();
  apiMocks.settlements.mockImplementation(({ date }: { date: string }) => date === '2026-10-01' ? old.promise : Promise.resolve({ settlements: [], total: 0 }));
  render(<ReviewsPage />); fireEvent.click(screen.getByRole('button', { name: '结算记录' }));
  const input = screen.getByLabelText('结算日期');
  fireEvent.change(input, { target: { value: '2026-10-01' } });
  fireEvent.change(input, { target: { value: '2026-10-02' } });
  await waitFor(() => expect(apiMocks.settlements).toHaveBeenLastCalledWith({ date: '2026-10-02', limit: 100 }));
  await act(async () => { old.resolve({ settlements: [{ id: 11, stake_amount: 666, profit_loss: 22 }], total: 1 }); });
  expect(screen.queryByText('¥666.00')).not.toBeInTheDocument();
});
it('结算同日期刷新失败保留成功金额且提示口径', async () => {
  apiMocks.settlements.mockResolvedValueOnce({ settlements: [{ id: 11, ticket_id: 1, ticket_source: 'real', settle_time: '2026-10-09', stake_amount: 10, profit_loss: 0, prize_amount: 10, is_won: true }], total: 1 }).mockRejectedValue(new Error('结算故障'));
  render(<ReviewsPage />); fireEvent.click(screen.getByRole('button', { name: '结算记录' }));
  await screen.findByText('¥10.00');
  fireEvent.click(screen.getByRole('button', { name: '刷新结算记录' }));
  await screen.findByText(/结算故障/);
  expect(screen.getByText('¥10.00')).toBeInTheDocument();
  expect(screen.getByText(/仅合计下方.*最多 100.*可能不含当天全部结算/)).toBeInTheDocument();
});
it('切换结算日期失败不显示上个日期金额', async () => {
  apiMocks.settlements.mockResolvedValueOnce({ settlements: [{ id: 12, ticket_id: 1, stake_amount: 777, prize_amount: 0, profit_loss: 1 }], total: 1 }).mockRejectedValue(new Error('新日期故障'));
  render(<ReviewsPage />); fireEvent.click(screen.getByRole('button', { name: '结算记录' }));
  await screen.findByText('¥777.00');
  fireEvent.change(screen.getByLabelText('结算日期'), { target: { value: '2026-10-01' } });
  await screen.findByText(/新日期故障/);
  expect(screen.queryByText('¥777.00')).not.toBeInTheDocument();
});

it('合法空日报响应移除旧详情，错误刷新保留归档', async () => {
  render(<ReviewsPage />);
  fireEvent.click(await screen.findByRole('button', { name: '查看 2026-08-09 日报' }));
  apiMocks.daily.mockRejectedValueOnce(new Error('归档故障')).mockResolvedValueOnce({ reviews: [] });
  fireEvent.click(screen.getByRole('button', { name: '刷新日报' }));
  await screen.findByText(/归档故障/);
  expect(screen.getByText('自动赛后报告')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '刷新日报' }));
  await screen.findByText('暂无日报数据');
  expect(screen.queryByText('自动赛后报告')).not.toBeInTheDocument();
});
it('结算NaN响应保留旧金额而不是呈现错误数字', async () => {
  apiMocks.settlements.mockResolvedValueOnce({ settlements: [{ id: 11, ticket_id: 1, stake_amount: 12, prize_amount: 0, profit_loss: 0 }], total: 1 }).mockResolvedValueOnce({ settlements: [{ id: 11, stake_amount: NaN, prize_amount: 0, profit_loss: 0 }], total: 1 });
  render(<ReviewsPage />); fireEvent.click(screen.getByRole('button', { name: '结算记录' }));
  await screen.findByText('¥12.00');
  fireEvent.click(screen.getByRole('button', { name: '刷新结算记录' }));
  await screen.findByText(/结算金额格式不正确/);
  expect(screen.getByText('¥12.00')).toBeInTheDocument();
  expect(screen.queryByText(/¥NaN/)).not.toBeInTheDocument();
});
it('月报通过原生按钮打开且刷新失败不丢失归档', async () => {
  apiMocks.monthly.mockResolvedValueOnce({ reviews: [{ id: 5, review_month: '2026-09', created_at: '2026-10-01' }] }).mockRejectedValue(new Error('月报故障'));
  render(<ReviewsPage />); fireEvent.click(screen.getByRole('button', { name: '月报' }));
  fireEvent.click(await screen.findByRole('button', { name: '查看月报 2026-09' }));
  fireEvent.click(screen.getByRole('button', { name: '刷新月报' }));
  await screen.findByText(/月报故障/);
  expect(screen.getByText('自动赛后报告')).toBeInTheDocument();
});

it('非法玩法统计独立报错，日报仍可查看', async () => {
  apiMocks.playTypeWinRate.mockResolvedValue({ data: [{ play_type: 'spf', settle_date: '2026-10-08', total: 1, wins: 2, win_rate: 2 }] });
  render(<ReviewsPage />);
  await screen.findByText(/玩法统计格式不正确/);
  expect(await screen.findByRole('button', { name: '查看 2026-08-09 日报' })).toBeInTheDocument();
});

it('按选项数量汇总命中率，避免对每日百分比取平均', async () => {
  apiMocks.playTypeWinRate.mockResolvedValue({ data: [
    { play_type: 'spf', settle_date: '2026-10-08', total: 1, wins: 1, win_rate: 1 },
    { play_type: 'spf', settle_date: '2026-10-09', total: 9, wins: 0, win_rate: 0 },
  ] });
  render(<ReviewsPage />);
  expect(await screen.findByText('10.0%')).toBeInTheDocument();
  expect(screen.getByText('10 项里命中 1 项，未中 9 项')).toBeInTheDocument();
});

it('从亏损日查结算，分别显示实票和模拟票的亏损', async () => {
  const base = { budget_usage_rate: 0, suggested_stake: 0, max_single_ticket_loss: 0, actual_stake: 0 };
  apiMocks.daily.mockResolvedValue({ reviews: [
    { ...base, review_date: '2026-08-09', real_profit_loss: -1 },
    { ...base, review_date: '2026-08-08', real_profit_loss: -8 },
  ] });
  apiMocks.settlements.mockResolvedValue({ settlements: [
    { id: 1, ticket_source: 'real', ticket_id: 34, profit_loss: -8, stake_amount: 8, prize_amount: 0 },
    { id: 2, ticket_source: 'simulator', ticket_id: 56, profit_loss: -50, stake_amount: 50, prize_amount: 0 },
  ] });
  render(<ReviewsPage />);
  fireEvent.click(await screen.findByText('查看当天结算'));
  expect(await screen.findByText(/单张亏损最多的是 #34/)).toBeInTheDocument();
  expect(screen.getByText(/单张亏损最多的是 #56/)).toBeInTheDocument();
  expect(apiMocks.settlements).toHaveBeenCalledWith({ date: '2026-08-08', limit: 100 });
});

});

it('识别月报接口的 month，并按结算盈亏显示正负与零', async () => {
  apiMocks.monthly.mockResolvedValue({ reviews: [
    { id: 6, month: '2026-10', profit_loss: -12.5, total_stake: 0 },
    { id: 5, month: '2026-09', profit_loss: 4, total_stake: 100 },
    { id: 4, month: '2026-08', profit_loss: 0 },
  ] });
  render(<ReviewsPage />);
  fireEvent.click(screen.getByRole('button', { name: '月报' }));
  expect(await screen.findByText('净亏 ¥12.50')).toBeVisible();
  expect(screen.getByText('净赚 ¥4.00')).toBeVisible();
  expect(screen.getByText('净盈亏 ¥0.00')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '查看月报 2026-10' }));
  expect(screen.getByText('量化复盘指标')).toBeVisible();
});

it('无票按业务日读取绑定赔率，排除待确认赛果', async () => {
  Object.assign(apiMocks, { matchCards: vi.fn(async (date: string) => ({
    date, total: 2, cards: ['confirmed', 'pending'].map((status, i) => ({
      matchId: i + 4308, homeTeamName: i ? '待定队' : '甲队', awayTeamName: '乙队',
      result: { status, homeGoals: 1, awayGoals: 0, spfResult: '3' },
      oddsComparisonStatus: 'cutoff_unknown',
      modelSignals: [{ optionCode: '3', playType: 'spf', modelName: 'A', sourceCategory: 'baseline',
        predictTime: date + 'T00:01:00', predictionOdds: 2.45, predictionOddsTime: '2026-12-26T23:58:00', modelProbability: .4 }],
    })),
  })) });
  render(<ReviewsPage />);
  fireEvent.click(screen.getByText('赛前胜平负与已确认赛果'));
  expect(await screen.findByRole('link', { name: '查看赛后复盘' })).toHaveAttribute('href', '#/war-room/4308?section=review');
  fireEvent.click(screen.getByText('核对赛前预测与原赔率'));
  expect(screen.queryByText(/待定队/)).toBeNull();
  expect(screen.getByText(/原赔率 2.45/)).toBeVisible();
  expect(screen.getByText(/缺精确停售时间/)).toBeVisible();
});
