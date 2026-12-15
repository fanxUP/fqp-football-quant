import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import BacktestPage from './BacktestPage';

const apiMocks = vi.hoisted(() => ({
  list: vi.fn(),
  get: vi.fn(),
  backtestEquity: vi.fn(),
  create: vi.fn(),
}));

vi.mock('../core/apiClient', () => ({
  api: {
    backtests: {
      list: apiMocks.list,
      get: apiMocks.get,
      create: apiMocks.create,
    },
    dashboard: { backtestEquity: apiMocks.backtestEquity },
  },
}));

vi.mock('../visualization/backtest/BacktestPerformanceCharts', () => ({
  default: ({ windowRows }: { windowRows: Array<{ run_id: number }> }) => <div aria-label="回测图表分析">{windowRows.map(row => `curve-${row.run_id}`).join(",")}</div>,
}));

describe('BacktestPage', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    apiMocks.backtestEquity.mockResolvedValue({ data: { series: [] } });
    apiMocks.list.mockResolvedValue({ runs: [], total: 0, limit: 30, offset: 0 });
  });

  it('快捷范围覆盖默认概率下限，保留其他筛选，跳过时不报成功', async () => {
    apiMocks.create.mockResolvedValue({ status: 'skipped' });
    render(<BacktestPage />);
    fireEvent.change(screen.getByLabelText('最低赔率'), { target: { value: '1.85' } });
    fireEvent.click(screen.getByRole('button', { name: '超过 30%，不超过 40%' }));
    fireEvent.click(screen.getByRole('button', { name: '近 30 天' }));
    const start = screen.getByLabelText('开始日期') as HTMLInputElement;
    const end = screen.getByLabelText('结束日期') as HTMLInputElement;
    expect(Date.parse(end.value) - Date.parse(start.value)).toBe(29 * 86400000);
    expect(apiMocks.create).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '开始回测' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('本次没有启动');
    expect(apiMocks.create).toHaveBeenCalledWith({ signal_strength: 'weak', min_model_prob: .3,
      odds_min: 1.85, walk_forward: true, time_start: start.value, time_end: end.value });
  });

  it('拦截冲突条件，放宽概率后提示无数据', async () => {
    apiMocks.create.mockResolvedValue({ status: 'no_data', run_id: 9 });
    render(<BacktestPage />);
    const submit = screen.getByRole('button', { name: '开始回测' });
    fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2026-03-01' } });
    fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2026-02-01' } });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '不限日期' }));
    fireEvent.click(screen.getByRole('button', { name: '超过 30%，不超过 40%' }));
    fireEvent.change(screen.getByLabelText('最低模型概率（%）'), { target: { value: '45' } });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '不限预测概率' }));
    fireEvent.click(submit);
    expect(await screen.findByRole('alert')).toHaveTextContent('没有符合条件');
    expect(apiMocks.create).toHaveBeenCalledWith({ signal_strength: 'all', min_model_prob: 0, walk_forward: true });
    expect(apiMocks.get).not.toHaveBeenCalled();
  });

  it('将页面上的百分数换算为接口所需的小数', async () => {
    apiMocks.create.mockResolvedValue({});
    render(<BacktestPage />);
    fireEvent.click(screen.getByText('调整模型、概率和赔率范围'));
    fireEvent.change(screen.getByLabelText('最低预期收益率（%）'), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: '开始回测' }));
    await waitFor(() => expect(apiMocks.create).toHaveBeenCalledWith(expect.objectContaining({ min_model_prob: 0.35, ev_min: 0.02 })));
  });

  it('明确说明时间窗回测不会重新训练模型', async () => {
    render(<BacktestPage />);

    expect(await screen.findByText('历史回测')).toBeInTheDocument();
    expect(screen.getByText('滚动时间窗（不重训模型）')).toBeInTheDocument();
  });

  it('查看回测详情后直接展示图表分析', async () => {
    apiMocks.list.mockResolvedValue({
      runs: [{ id: 19, name: '全量回测', status: 'completed', created_at: '2026-07-12' }],
      total: 1,
    });
    apiMocks.get.mockResolvedValue({
      run: { id: 19 },
      windows: [],
      results: [{
        window_index: null,
        model_name: 'elo_rating',
        n_bets: 100,
        n_wins: 40,
        hit_rate: 0.4,
        roi: 0.08,
        total_profit: 8,
        max_drawdown_pct: 7,
      }],
    });
    apiMocks.backtestEquity.mockResolvedValue({ data: { series: [] } });

    render(<BacktestPage />);
    fireEvent.click(await screen.findByRole('button', { name: '查看' }));

    expect(await screen.findByLabelText('回测图表分析')).toBeInTheDocument();
    expect(screen.getByText('赚 8.00 元')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '📈 查看资金曲线' })).not.toBeInTheDocument();
  });

  it('明确标记旧回测口径且不用于模型上线判断', async () => {
    apiMocks.list.mockResolvedValue({
      runs: [{
        id: 18,
        name: '旧全量回测',
        config: { methodology_version: 2 },
        status: 'completed',
        created_at: '2026-07-07',
      }],
      total: 1,
    });
    apiMocks.get.mockResolvedValue({
      run: { id: 18, config: { methodology_version: 2 } },
      windows: [],
      results: [{
        window_index: null,
        model_name: 'elo_rating',
        n_bets: 100,
        n_wins: 40,
        hit_rate: 0.4,
        roi: 0.08,
        total_profit: 8,
        max_drawdown_pct: 7,
      }],
    });
    apiMocks.backtestEquity.mockResolvedValue({ data: { series: [] } });

    render(<BacktestPage />);

    expect(await screen.findByText('旧口径')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '查看' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('旧口径结果仅供归档');
    expect(screen.queryByLabelText('回测可信度体检')).not.toBeInTheDocument();
    expect(screen.queryByText('满足上线门槛')).not.toBeInTheDocument();
    expect(screen.queryByText('未完全满足上线门槛')).not.toBeInTheDocument();
  });

  it('将按预测时点盘口判分的回测标记为当前 V6 口径', async () => {
    apiMocks.list.mockResolvedValue({
      runs: [{
        id: 21,
        name: '预测时点盘口回测',
        config: { methodology_version: 6 },
        status: 'completed',
        created_at: '2026-07-15',
      }],
      total: 1,
    });

    render(<BacktestPage />);

    expect(await screen.findByText('当前 V6')).toBeInTheDocument();
  });
});

const run = (id: number, name = `界面测试${id}`) => ({ id, name, status: 'completed', created_at: '2026-10-08', config: { methodology_version: 6 } });
const detail = (id: number) => ({ run: run(id), results: [{ window_index: null, model_name: `model-${id}`, n_bets: 0, n_wins: 0, hit_rate: 0, roi: 0, total_profit: 0 }], windows: [] });
const deferred = <T,>() => { let resolve!: (value: T) => void; const promise = new Promise<T>(r => { resolve = r; }); return { promise, resolve }; };

describe('BacktestPage evidence isolation', () => {
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
  beforeEach(() => {
    vi.resetAllMocks();
    apiMocks.list.mockResolvedValue({ runs: [run(1), run(2)], total: 55 });
    apiMocks.backtestEquity.mockResolvedValue({ data: { series: [] } });
  });
  it('分组切换时分开说明盈亏和可配对场次，忽略数量有误的分组', async () => {
    const base = { n_bets: 5, n_matches: 5, n_hits: 2, roi: -.125, count: 4, matches: 4,
      model_brier: 0.2, market_brier: 0.22 };
    const segments = { league: [{ ...base, key: '英超' }], odds: [{ ...base, key: 'lt2', n_bets: 6 }],
      option: [{ ...base, key: '1', matches: 0, count: 0, market_brier: null, model_brier: null }] };
    const row = { ...detail(1).results[0], ...base, market_comparison: { ...base, segments } };
    apiMocks.get.mockResolvedValue({ ...detail(1), results: [row] });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    fireEvent.click(await screen.findByText('哪些比赛赚了，哪些亏了？'));
    expect(screen.getByText('英超 · 每模拟投入 100 元亏 12.50 元')).toBeVisible();
    expect(screen.getByText(/可比较 4 场（4 笔），模型误差更小 · 样本少/)).toBeVisible();
    const select = screen.getByRole('combobox', { name: '按什么分组' });
    expect(select).not.toHaveTextContent('赔率区间');
    fireEvent.change(select, { target: { value: 'option' } });
    expect(screen.getByText(/平局 · 每模拟投入/)).toBeVisible();
    expect(screen.getByText('暂无有效的市场对比')).toBeVisible();
    expect(screen.queryByText(/英超 · 每模拟投入/)).toBeNull();
  });
  it.each([
    [0, 0.2, '模型误差更小'], [0.21, 0.2, '市场误差更小'], [0.2, 0.2, '双方误差相同'],
  ] as const)('只对照同一批选项的误差 %s / %s', async (model, market, verdict) => {
    const row = { ...detail(1).results[0], n_bets: 10, brier_score: 0.8,
      market_comparison: { count: 8, matches: 7, model_brier: model, market_brier: market } };
    apiMocks.get.mockResolvedValue({ ...detail(1), results: [row] });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    const group = await screen.findByLabelText('模型与市场对比');
    expect(group).toHaveTextContent(verdict);
    expect(group).toHaveTextContent('可比较 8 笔，涉及 7 场不同比赛。另有 2 笔');
    fireEvent.click(screen.getByText('查看双方误差和计算方法'));
    expect(screen.getByText('模型 ' + model.toFixed(6))).toBeVisible();
    expect(screen.getByText('市场 0.200000')).toBeVisible();
    expect(screen.getByLabelText('回测可信度体检').textContent?.includes('本次模型概率误差高于市场')).toBe(model > market);
  });
  it.each([null, { count: 0, matches: 0 }, { count: 3, matches: 4, model_brier: 0.1, market_brier: 0.4 }])(
    '对比缺失或数量矛盾时不从旧指标推断优劣 %j', async market_comparison => {
      const row = { ...detail(1).results[0], n_bets: 5, brier_score: 0.2, clv: 0.3, market_comparison };
      apiMocks.get.mockResolvedValue({ ...detail(1), results: [row] });
      render(<BacktestPage />);
      fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
      expect(await screen.findByText(/暂时无法比较模型与市场/)).toBeVisible();
      expect(screen.queryByLabelText('模型与市场对比')).not.toBeInTheDocument();
    });
  it('小样本同时显示临界风险、盈利集中和亏损时段', async () => {
    const row = { ...detail(1).results[0], n_bets: 10, n_wins: 3, hit_rate: 0.3, roi: 0.1,
      max_drawdown_pct: 30, total_profit: 1,
      equity_curve: [98, 97, 96, 95, 94, 93, 92, 95, 97, 101].map(bankroll => ({ date: '2026-01-01', bankroll })) };
    apiMocks.get.mockResolvedValue({ ...detail(1), results: [row,
      { ...row, window_index: 0, total_profit: -1 }, { ...row, window_index: 1, total_profit: 2 }],
      windows: [0, 1].map(i => ({ window_index: i, test_start_date: '2026-01-01', test_end_date: '2026-01-30' })) });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    const check = await screen.findByLabelText('回测可信度体检');
    expect(check).toHaveTextContent('盈利依赖赚得最多的 1 笔');
    expect(check).toHaveTextContent('资金曾从高点下跌至少 30%');
    expect(check).toHaveTextContent('命中率未超过 30%');
    expect(check).toHaveTextContent('2 个时段中有 1 个亏损');
    expect(check).toHaveTextContent('模拟不足 1,000 次');
  });
  it('达到千次但缺少记录时明确列出未知项，不等同于千场独立比赛', async () => {
    const row = { ...detail(1).results[0], n_bets: 1000, n_wins: 400, hit_rate: 0.4, roi: 0.01, total_profit: 10 };
    apiMocks.get.mockResolvedValue({ ...detail(1), results: [row] });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    const check = await screen.findByLabelText('回测可信度体检');
    expect(check).toHaveTextContent('资料不足');
    expect(check).toHaveTextContent('暂时无法核实盈利是否集中、最大跌幅、不同时段的表现');
    expect(check).toHaveTextContent('至少 1,000 场不同比赛');
    expect(check).not.toHaveTextContent('模拟不足');
  });
  it('按笔扣除同一天的盈利，指出首次持平并展示估算赔率', async () => {
    const row = { ...detail(1).results[0], n_bets: 6, n_wins: 3, total_profit: 3,
      equity_curve: [102, 101, 104, 103, 104, 103].map(bankroll => ({ date: '2026-01-01', bankroll })) };
    apiMocks.get.mockResolvedValue({ ...detail(1), run: { ...run(1), config: { methodology_version: 6, stake_per_bet: 1 } }, results: [row] });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    expect(await screen.findByText('去掉赚得最多的 1 笔，剩下 5 笔持平。')).toBeVisible();
    fireEvent.click(screen.getByText('查看每次去掉的是哪一笔'));
    expect(screen.getByText('2026-01-01 · 第 3 笔')).toBeVisible();
    expect(screen.getByText('赔率约 4.00 · 赚 3.00 单位')).toBeVisible();
    expect(screen.getByText('共去掉 2 笔后，亏 2.00 单位')).toBeVisible();
    expect(screen.getByText('共去掉 3 笔后，亏 3.00 单位')).toBeVisible();
  });
  it.each([[102, 101], [102, 99, 98]])('逐笔数据缺失或不符时不推断盈利集中度 %j', async (...balances) => {
    const row = { ...detail(1).results[0], n_bets: 3, n_wins: 1, total_profit: 0,
      equity_curve: balances.map(bankroll => ({ date: '2026-01-01', bankroll })) };
    apiMocks.get.mockResolvedValue({ ...detail(1), results: [row] });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    expect(await screen.findByText(/逐笔余额不完整/)).toBeVisible();
    expect(screen.queryByText(/去掉赚得最多/)).not.toBeInTheDocument();
  });
  it('分清净收益、回撤和连续亏损，只比较本模型有模拟的时段', async () => {
    const row = { ...detail(1).results[0], n_bets: 100, n_wins: 40, hit_rate: 0.4, roi: 0.08,
      total_profit: 8, max_drawdown_pct: 14.25, longest_losing_streak: 6 };
    apiMocks.get.mockResolvedValue({ ...detail(1), results: [row,
      { ...row, window_index: 1, total_profit: 15 }, { ...row, window_index: 0, total_profit: -7 },
      { ...row, window_index: 1, model_name: 'other', total_profit: -99 },
      { ...row, window_index: 2, n_bets: 0, total_profit: 0 }],
      windows: [0, 1, 2].map(i => ({ window_index: i, test_start_date: '2026-01-0' + (i+1), test_end_date: '2026-01-30' })) });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    expect(await screen.findByText('赚 8.00 单位')).toBeVisible();
    expect(screen.getByText('14.25%')).toBeVisible();
    expect(screen.getByText('6 次')).toBeVisible();
    expect(screen.getByText(/2 个有模拟的时段中/)).toHaveTextContent('盈利 1 个，亏损 1 个，持平 0 个');
    expect(screen.getByText(/亏损最多/)).toHaveTextContent('2026-01-01 至 2026-01-30，模拟 100 次，亏 7.00 单位');
    fireEvent.click(screen.getByText(/查看各时段盈亏/));
    expect(screen.getByText(/时段可能重叠/)).toBeVisible();
    expect(screen.queryByText(/99.00 单位/)).not.toBeInTheDocument();
  });
  it('分段重复时保留总结果，不重复计算亏损时段', async () => {
    const row = { ...detail(1).results[0], n_bets: 10, total_profit: -4, roi: -0.4 };
    const period = { ...row, window_index: 0 };
    apiMocks.get.mockResolvedValue({ ...detail(1), results: [row, period, period],
      windows: [{ window_index: 0, test_start_date: '2026-01-01', test_end_date: '2026-01-31' }] });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    expect(await screen.findByText('亏 4.00 单位')).toBeVisible();
    expect(screen.getByText(/分段日期或盈亏记录不完整或重复/)).toBeVisible();
    expect(screen.queryByText(/有模拟的时段中/)).not.toBeInTheDocument();
  });
  it('快速切换记录忽略旧详情并清空旧结果', async () => {
    const first = deferred<ReturnType<typeof detail>>();
    apiMocks.get.mockImplementation((id: number) => id === 1 ? first.promise : Promise.resolve(detail(id)));
    render(<BacktestPage />);
    const buttons = await screen.findAllByRole('button', { name: '查看' });
    fireEvent.click(buttons[0]); fireEvent.click(buttons[1]);
    await screen.findAllByText('model-2');
    await act(async () => { first.resolve(detail(1)); });
    expect(screen.queryByText('model-1')).not.toBeInTheDocument();
    expect(screen.getAllByText('model-2')).toHaveLength(2);
    expect(screen.getByText(/没有符合条件的模拟记录/)).toBeInTheDocument();
  });
  it('迟到的曲线不会覆盖另一次运行的窗口', async () => {
    const first = deferred<{ data: { series: Array<{ run_id: number }> } }>();
    apiMocks.get.mockImplementation((id: number) => Promise.resolve(detail(id)));
    apiMocks.backtestEquity.mockImplementation(({ run_id }: { run_id: number }) => run_id === 1 ? first.promise : Promise.resolve({ data: { series: [{ run_id: 2 }] } }));
    render(<BacktestPage />);
    const buttons = await screen.findAllByRole('button', { name: '查看' });
    fireEvent.click(buttons[0]); await screen.findAllByText('model-1');
    fireEvent.click(buttons[1]); await screen.findByText('curve-2');
    await act(async () => { first.resolve({ data: { series: [{ run_id: 1 }] } }); });
    expect(screen.queryByText('curve-1')).not.toBeInTheDocument();
    expect(screen.getByText('curve-2')).toBeInTheDocument();
  });
  it('详情失败可以独立重试且不误报空结果', async () => {
    apiMocks.get.mockRejectedValueOnce(new Error('详情故障')).mockResolvedValue(detail(1));
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    await screen.findByText(/详情故障/);
    expect(screen.queryByText('暂无该回测的聚合结果')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '刷新回测详情' }));
    await screen.findAllByText('model-1');
    expect(apiMocks.list).toHaveBeenCalledTimes(1);
  });
  it('拒绝与所选运行不一致的详情', async () => {
    apiMocks.get.mockResolvedValue(detail(2));
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    expect(await screen.findByText(/回测详情与所选运行不一致/)).toBeInTheDocument();
    expect(screen.queryByText('model-2')).not.toBeInTheDocument();
  });
  it('曲线失败不阻断指标并可独立重试', async () => {
    apiMocks.get.mockResolvedValue(detail(1));
    apiMocks.backtestEquity.mockRejectedValueOnce(new Error('曲线故障')).mockResolvedValue({ data: { series: [{ run_id: 1 }] } });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    await screen.findAllByText('model-1'); await screen.findByText(/曲线故障/);
    fireEvent.click(screen.getByRole('button', { name: '刷新窗口趋势' }));
    await screen.findByText('curve-1');
    expect(apiMocks.get).toHaveBeenCalledTimes(1);
  });
  it('可搜索玩法和模型，选择两条才读取，标明不同的测试时段和概率', async () => {
    const entry = (id: number) => ({ ...run(id), config: { methodology_version: 6, play_types: ['spf'],
      signal_strength: id === 1 ? 'weak' : 'strong', min_model_prob: .35, model_names: ['elo_rating'] } });
    apiMocks.list.mockResolvedValue({ runs: [entry(1), entry(2)], total: 2 });
    apiMocks.get.mockImplementation(async (id: number) => ({ run: entry(id),
      windows: [{ test_start_date: '2026-01-01', test_end_date: '2026-02-0' + id }],
      results: [{ window_index: null, model_name: 'elo_rating', roi: id === 1 ? .05 : -.02, n_bets: 10 }] }));
    render(<BacktestPage />);
    expect(await screen.findByText(/概率至少 35%，最高 40%/)).toBeVisible();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '实力评分' } });
    fireEvent.click(screen.getByLabelText('对照回测 #1'));
    expect(apiMocks.get).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText('对照回测 #2'));
    expect(await screen.findByText(/实际测试时段不同.*概率设置不同/)).toBeVisible();
    expect(screen.getByText(/请先核对比赛日期/)).toBeVisible();
    expect(screen.queryByText(/从盈利转为亏损/)).toBeNull();
    expect(screen.getByText(/#1 · 模拟 10 次 · 赚 5.00 元/)).toBeVisible();
    expect(screen.getByText(/#2 · 模拟 10 次 · 亏 2.00 元/)).toBeVisible();
    fireEvent.click(screen.getByText('移除 #1'));
    expect(screen.queryByText(/实际测试时段不同/)).toBeNull();
  });

  it('拒绝对照串号结果，重试后不将零次模拟显示成持平', async () => {
    apiMocks.get.mockResolvedValueOnce(detail(99)).mockImplementation(async (id: number) => detail(id));
    render(<BacktestPage />);
    fireEvent.click(await screen.findByLabelText('对照回测 #1'));
    fireEvent.click(screen.getByLabelText('对照回测 #2'));
    fireEvent.click(await screen.findByText('重新读取'));
    expect(await screen.findAllByText(/没有模拟记录/)).toHaveLength(2);
    expect(screen.getAllByText(/未找到该模型/)).toHaveLength(2);
    expect(screen.queryByText(/持平/)).toBeNull();
  });

  it('筛选有限列表且分页，并区分全局总数', async () => {
    apiMocks.list.mockResolvedValue({ runs: Array.from({ length: 23 }, (_, i) => run(i + 1)), total: 55 });
    render(<BacktestPage />);
    expect(await screen.findAllByRole('button', { name: '查看' })).toHaveLength(10);
    expect(screen.getByText(/已获取 23.*数据库共 55/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '下一页回测' }));
    expect(screen.getByText('2 / 3 页')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索回测记录' }), { target: { value: '界面测试23' } });
    expect(screen.getAllByRole('button', { name: '查看' })).toHaveLength(1);
    expect(screen.getByText('1 / 1 页')).toBeInTheDocument();
  });
  it('列表刷新失败保留记录并手动恢复', async () => {
    apiMocks.list.mockResolvedValueOnce({ runs: [run(1)], total: 1 }).mockRejectedValueOnce(new Error('列表故障')).mockResolvedValue({ runs: [], total: 0 });
    render(<BacktestPage />); await screen.findByText('界面测试1');
    fireEvent.click(screen.getByRole('button', { name: '刷新回测列表' }));
    await screen.findByText(/列表故障/); expect(screen.getByText('界面测试1')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '刷新回测列表' }));
    await waitFor(() => expect(screen.queryByText('界面测试1')).not.toBeInTheDocument());
  });
  it('提交概率0保留为0', async () => {
    apiMocks.create.mockResolvedValue({ status: 'ok' });
    render(<BacktestPage />); await screen.findByText('界面测试1');
    fireEvent.change(screen.getByLabelText('最低模型概率（%）'), { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: '开始回测' }));
    await waitFor(() => expect(apiMocks.create).toHaveBeenCalledWith(expect.objectContaining({ min_model_prob: 0 })));
  });
  it('可见时轮询列表，隐藏时停止读取', async () => {
    vi.useFakeTimers();
    render(<BacktestPage />);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(apiMocks.list).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(30_000); await Promise.resolve(); });
    expect(apiMocks.list).toHaveBeenCalledTimes(2);
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); vi.advanceTimersByTime(60_000); });
    expect(apiMocks.list).toHaveBeenCalledTimes(2);
    visibility.mockRestore();
  });
  it('拒绝混入其他运行的窗口趋势', async () => {
    apiMocks.get.mockResolvedValue(detail(1));
    apiMocks.backtestEquity.mockResolvedValue({ data: { series: [{ run_id: 2 }] } });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    expect(await screen.findByText(/窗口趋势与所选运行不一致/)).toBeInTheDocument();
    expect(screen.queryByText('curve-2')).not.toBeInTheDocument();
  });
  it('后端以空图表返回读取故障时明确报错', async () => {
    apiMocks.get.mockResolvedValue(detail(1));
    apiMocks.backtestEquity.mockResolvedValue({ empty: true, empty_reason: '无法读取回测视图', series: [] });
    render(<BacktestPage />);
    fireEvent.click((await screen.findAllByRole('button', { name: '查看' }))[0]);
    expect(await screen.findByText(/无法读取回测视图/)).toBeInTheDocument();
  });

});

describe('沿用历史条件', () => {
  const config = {
    methodology_version: 6, stake_per_bet: 1, signal_strength: 'weak', min_model_prob: .315,
    play_types: ['spf'], model_names: ['elo_rating', 'market_baseline'], time_start: '2026-09-01',
    time_end: null, walk_forward: false, train_window_days: 365, test_window_days: 90, step_days: 90,
    league_ids: null, risk_levels: null, confidence_min: null, vote_directions: null, model_ids: null,
    odds_min: 1.8, odds_max: 3, ev_min: 0, ev_max: null,
  };
  function show(...configs: Partial<typeof config>[]) {
    vi.resetAllMocks();
    apiMocks.list.mockResolvedValue({ runs: configs.map((c, i) => ({
      id: i + 1, status: 'completed', name: '测试', config: { ...config, ...c },
    })), total: configs.length });
    render(<BacktestPage />);
  }

  it('只填入设置，显示修改前后，手动提交才发送正确比例和模型名单', async () => {
    show({});
    apiMocks.create.mockResolvedValue({ status: 'skipped' });
    fireEvent.click(await screen.findByLabelText('沿用回测 #1 的条件'));
    expect(screen.getByRole('form')).toHaveFocus();
    expect(screen.getByText(/条件未变/)).toBeInTheDocument();
    expect(screen.getByLabelText('最低模型概率（%）')).toHaveValue(31.5);
    fireEvent.change(screen.getByLabelText('最低预期收益率（%）'), { target: { value: '-2' } });
    expect(screen.getByText('最低预期收益率从 0% 改为 -2%')).toBeInTheDocument();
    expect(apiMocks.create).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('开始回测'));
    expect(await screen.findByRole('alert')).toHaveTextContent('本次没有启动');
    expect(apiMocks.create).toHaveBeenCalledWith({ model_names: config.model_names, signal_strength: 'weak',
      min_model_prob: .315, odds_min: 1.8, odds_max: 3, ev_min: -.02, walk_forward: false, time_start: '2026-09-01' });
  });

  it('完成后对照原记录，复用新详情，不重复请求或干扰手动选择', async () => {
    show({});
    apiMocks.create.mockResolvedValue({ status: 'ok', run_id: 9, total_bets: 80 });
    apiMocks.backtestEquity.mockResolvedValue({ data: { series: [] } });
    apiMocks.get.mockImplementation(async (id: number) => ({
      run: { id, status: 'completed', config: { ...config, odds_min: id === 1 ? 1.8 : 2 } },
      windows: [{ test_start_date: '2026-09-01', test_end_date: '2026-10-01' }],
      results: [{ window_index: null, model_name: 'elo_rating', n_bets: id === 1 ? 100 : 80,
        roi: id === 1 ? -.02 : .035, max_drawdown_pct: id === 1 ? 12 : 8.5,
        longest_losing_streak: id === 1 ? 4 : 5, n_wins: 30, total_profit: id === 1 ? -2 : 2.8 }],
    }));
    fireEvent.click(await screen.findByLabelText('对照回测 #1'));
    fireEvent.click(screen.getByLabelText('沿用回测 #1 的条件'));
    fireEvent.change(screen.getByLabelText('最低赔率'), { target: { value: '2' } });
    fireEvent.click(screen.getByText('开始回测'));
    const note = await screen.findByText(/从亏损转为盈利/);
    expect(note).toHaveTextContent('跌幅缩小，最长连亏增加');
    expect(note).toHaveTextContent('不足 1,000 次模拟');
    fireEvent.click(screen.getByText('查看具体差额'));
    const change = await screen.findByText(/净收益增加 5.50 元/);
    expect(change).toHaveTextContent('模拟次数减少 20 次');
    expect(change).toHaveTextContent('最大跌幅减少 3.50 个百分点');
    expect(change).toHaveTextContent('最长连亏增加 1 次');
    expect(screen.getByText(/赔率设置不同/)).toBeVisible();
    expect(screen.getByText('移除 #1')).toBeVisible();
    expect(apiMocks.get).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByText('查看'));
    expect(screen.queryByText(/新回测 #9 与原回测/)).toBeNull();
    await screen.findByText('回测详情 #1');
  });

  it('逐个模型说明亏损收窄、风险变化和数据不足，不把缺失值当成零', async () => {
    show({}, {});
    apiMocks.get.mockImplementation(async (id: number) => {
      const row = { window_index: null, n_bets: 1200, max_drawdown_pct: id === 1 ? 5 : 8,
        longest_losing_streak: id === 1 ? 4 : 3, roi: id === 1 ? -.05 : -.02 };
      return { run: { id, config, status: 'completed' },
        windows: [{ test_start_date: '2026-09-01', test_end_date: '2026-10-01' }],
        results: [
          { ...row, model_name: 'a' },
          { ...row, model_name: 'b', roi: id === 1 ? 0 : .03 },
          { ...row, model_name: 'c', roi: null },
          { ...row, model_name: 'd', longest_losing_streak: 1300, roi: 0 },
          { ...row, model_name: 'e', max_drawdown_pct: 5, roi: .02 },
        ] };
    });
    fireEvent.click(await screen.findByLabelText('对照回测 #1'));
    fireEvent.click(screen.getByLabelText('对照回测 #2'));
    expect(await screen.findByText(/亏得更少，仍未盈利/)).toHaveTextContent('先查看亏损集中在哪些时段');
    expect(screen.getByText(/从持平转为盈利/)).toHaveTextContent('资金从高点跌得更深，最长连亏缩短');
    expect(screen.getByText(/缺少盈亏数据/)).toBeVisible();
    expect(screen.getByText(/两次都持平/)).toHaveTextContent('暂时无法比较风险');
    expect(screen.getByText(/盈利相同/)).toHaveTextContent('检查盈利能否保持');
    expect(screen.queryByText(/不足 1,000 次模拟/)).toBeNull();
  });

  it('不把沿用来源编号当成新结果', async () => {
    show({});
    apiMocks.create.mockResolvedValue({ status: 'ok', run_id: 1, total_bets: 80 });
    fireEvent.click(await screen.findByLabelText('沿用回测 #1 的条件'));
    fireEvent.click(screen.getByText('开始回测'));
    expect(await screen.findByRole('alert')).toHaveTextContent('未能确认回测结果');
    expect(apiMocks.get).not.toHaveBeenCalled();
  });

  it('可恢复历史条件，切换记录后仍能回到原草稿', async () => {
    show({}, { odds_min: 2, test_window_days: 365, step_days: 30 });
    const input = screen.getByLabelText('最低赔率');
    fireEvent.change(input, { target: { value: '1.55' } });
    fireEvent.click(await screen.findByLabelText('沿用回测 #1 的条件'));
    fireEvent.change(input, { target: { value: '2.3' } });
    fireEvent.click(screen.getByText('恢复历史条件'));
    expect(input).toHaveValue(1.8);
    fireEvent.click(screen.getByLabelText('沿用回测 #2 的条件'));
    expect(input).toHaveValue(2);
    fireEvent.click(screen.getByText('返回原草稿'));
    expect(input).toHaveValue(1.55);
    expect(apiMocks.create).not.toHaveBeenCalled();
  });

  it('不沿用旧版本、部分缺失、额外筛选、无模型及无法精确还原的记录', async () => {
    show({ methodology_version: 5 }, { ev_max: undefined }, { walk_forward: true, test_window_days: 30 }, { model_names: [] },
      { play_types: ['spf', 'rqspf'] }, { min_model_prob: .31333 }, { time_start: '2026-02-30' });
    expect(await screen.findAllByText(/无法沿用/)).toHaveLength(7);
    expect(screen.queryByText('沿用条件')).toBeNull();
    expect(screen.getAllByText('查看')).toHaveLength(7);
  });
});
