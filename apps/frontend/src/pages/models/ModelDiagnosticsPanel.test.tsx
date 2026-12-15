import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ModelDiagnosticsPanel from './ModelDiagnosticsPanel';

const apiMocks = vi.hoisted(() => ({ calibration: vi.fn(), conditionPerformance: vi.fn(), modelCompare: vi.fn(), recommendations: vi.fn() }));
vi.mock('../../core/apiClient', () => ({ api: { analysis: apiMocks } }));

describe('ModelDiagnosticsPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMocks.calibration.mockResolvedValue({ status: 'ok', model_name: 'elo_rating', bins: [{ bin_center: 0.5, pred_mean: 0.5, actual_freq: 0.45, count: 20 }], ece: 0.05, mce: 0.05, n_predictions: 20 });
    apiMocks.conditionPerformance.mockResolvedValue({ status: 'ok', dimension: 'league', segments: [] });
    apiMocks.modelCompare.mockResolvedValue({ status: 'ok', models: [], total_models: 0, radar_dimensions: [] });
    apiMocks.recommendations.mockResolvedValue({ status: 'ok', recommendations: [] });
  });

  it('只比较当前模型满百场的组，切换分组失败可重试且不沿用旧数据', async () => {
    apiMocks.conditionPerformance.mockResolvedValueOnce({ status: 'ok', dimension: 'league', segments: [
      { model_name: 'elo_rating', league_name: '甲联赛', n: 100, avg_brier: .52 },
      { model_name: 'elo_rating', league_name: '乙联赛', n: 125, avg_brier: .63 },
      { model_name: 'elo_rating', league_name: '小联赛', n: 5, avg_brier: .8 },
      { model_name: 'maher_poisson', league_name: '丙联赛', n: 150, avg_brier: .3 },
    ] }).mockRejectedValueOnce(new Error()).mockResolvedValueOnce({
      status: 'ok', dimension: 'odds_range', segments: [
        { model_name: 'elo_rating', odds_range: '未知', n: 120, avg_brier: .8 },
        { model_name: 'elo_rating', odds_range: '高概率 (≥70%)', n: 105, avg_brier: .6 },
      ],
    });
    render(<ModelDiagnosticsPanel modelNames={['elo_rating']} />);
    fireEvent.click(screen.getByRole('tab', { name: '不同情况下的误差' }));
    expect(await screen.findByRole('status')).toHaveTextContent('误差最小 甲联赛 (0.5200) · 误差最大 乙联赛');
    expect(screen.getByText('小联赛')).toBeInTheDocument();
    expect(screen.queryByText('丙联赛')).toBeNull();
    fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'odds_range' } });
    fireEvent.click(await screen.findByText('重试'));
    expect(await screen.findByRole('status')).toHaveTextContent('暂不比较高低');
    expect(screen.getByText('≥70%')).toBeInTheDocument();
    expect(screen.queryByText('甲联赛')).toBeNull();
  });

  it('按需读取校准和条件切片接口', async () => {
    render(<ModelDiagnosticsPanel modelNames={['elo_rating']} />);
    expect(await screen.findByText('45.0%')).toBeInTheDocument();
    expect(screen.getAllByText('高估 5.0 个百分点')).toHaveLength(2);
    fireEvent.click(screen.getByRole('tab', { name: '预测概率准吗？' }));
    expect(screen.getByText('45.0%')).toBeInTheDocument();
    expect(apiMocks.calibration).toHaveBeenCalledWith({ model_name: 'elo_rating' });
    fireEvent.click(screen.getByRole('tab', { name: '不同情况下的误差' }));
    expect(await screen.findByText('当前分组没有足够记录')).toBeInTheDocument();
    expect(apiMocks.conditionPerformance).toHaveBeenCalledWith('league');
  });

  it('指出中间组的偏差，按同一模型查看各联赛，不自动换成字母排序的第一个模型', async () => {
    apiMocks.calibration.mockResolvedValueOnce({ status: 'ok', model_name: 'maher_poisson', n_predictions: 300, ece: .05, mce: .12,
      bins: [[.2, .19], [.4, .28], [.7, .72]].map(([pred_mean, actual_freq]) => ({ pred_mean, actual_freq, count: 100 })) });
    apiMocks.conditionPerformance.mockResolvedValueOnce({ status: 'ok', dimension: 'league', segments: [
      { model_name: 'elo_rating', league_name: '甲联赛', n: 100, avg_brier: .5 },
      { model_name: 'maher_poisson', league_name: '乙联赛', n: 120, avg_brier: .6 },
    ] });
    render(<ModelDiagnosticsPanel modelNames={['maher_poisson', 'elo_rating']} />);
    expect(await screen.findByText(/这 100 个选项平均预测为 40.0%/)).toHaveTextContent('高估 12.0 个百分点');
    expect(screen.getByText('40.0%').closest('tr')).toHaveTextContent('最大');
    fireEvent.click(screen.getByRole('button', { name: '查看这个模型在各联赛的误差' }));
    expect(await screen.findByText('乙联赛')).toBeInTheDocument();
    expect(screen.queryByText('甲联赛')).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: '不同情况下的误差' })).toHaveFocus();
  });

  it.each([
    [.1, .9, 20, '有 2 组偏差并列最大'],
    [.2001, .8002, 20, '各组平均预测与实际发生比例都持平'],
    [.1, .9, 21, '分组数据不完整'],
    [null, .9, 20, '分组数据不完整'],
  ] as const)('处理并列、显示精度和缺失记录 %s %s %s', async (a, b, count, message) => {
    apiMocks.calibration.mockResolvedValueOnce({ status: 'ok', model_name: 'elo_rating', n_predictions: count, ece: .1, mce: .1,
      bins: [{ pred_mean: .2, actual_freq: a, count: 10 }, { pred_mean: .8, actual_freq: b, count: 10 }] });
    render(<ModelDiagnosticsPanel modelNames={['elo_rating']} />);
    expect(await screen.findByText(new RegExp(message))).toBeInTheDocument();
    expect(screen.queryByText('预测偏差最大的一组')).not.toBeInTheDocument();
  });

  it('接口失败时显示错误并允许重试', async () => {
    apiMocks.calibration.mockRejectedValueOnce(new Error('offline'));
    render(<ModelDiagnosticsPanel modelNames={['elo_rating']} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('诊断数据加载失败');
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    await waitFor(() => expect(apiMocks.calibration).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('45.0%')).toBeInTheDocument();
  });

  it('没有模型时不请求混合统计，记录不足时不显示零误差', async () => {
    apiMocks.calibration.mockResolvedValueOnce({ status: 'ok', model_name: 'elo_rating', bins: [], ece: 0, mce: 0, n_predictions: 8 });
    const { rerender } = render(<ModelDiagnosticsPanel modelNames={[]} />);
    expect(apiMocks.calibration).not.toHaveBeenCalled();
    rerender(<ModelDiagnosticsPanel modelNames={['elo_rating']} />);
    expect(await screen.findByText(/目前有 8 条/)).toBeInTheDocument();
    expect(screen.queryByText(/ECE/)).not.toBeInTheDocument();
  });

  it('快速切换时保留新模型的结果，允许多个组的预测均值相同', async () => {
    let finish!: (value: unknown) => void;
    apiMocks.calibration.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce({ status: 'ok', model_name: 'maher_poisson', n_predictions: 40, ece: .05, mce: .1,
        bins: [.7, .8].map(actual_freq => ({ pred_mean: .7, actual_freq, count: 20, bin_center: .7 })) });
    render(<ModelDiagnosticsPanel modelNames={['elo_rating', 'maher_poisson']} />);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'maher_poisson' } });
    expect(await screen.findByText('80.0%')).toBeInTheDocument();
    await act(async () => finish({ status: 'ok', model_name: 'elo_rating', bins: [], n_predictions: 3 }));
    expect(screen.getByText('持平')).toBeInTheDocument();
    expect(screen.getAllByText('低估 10.0 个百分点')).toHaveLength(2);
  });
});

describe('同场比较', () => {
  it('默认使用交集最大的组合，交换模型时同步误差，不用全量记录补齐空交集', async () => {
    apiMocks.modelCompare.mockResolvedValueOnce({
      status: 'ok', models: ['C', 'A', 'B'].map(name => ({ name, n_predictions: 150, brier: .1 })),
      pairs: [
        { first_model: 'A', second_model: 'C', matches: 7, first_brier: 0, second_brier: 0 },
        { first_model: 'A', second_model: 'B', matches: 120, first_brier: .5, second_brier: .6 },
      ],
    });
    render(<ModelDiagnosticsPanel modelNames={[]} />);
    fireEvent.click(screen.getByRole('tab', { name: '模型对比' }));
    const status = await screen.findByRole('status');
    expect(status).toHaveTextContent('共同评估 120 场，A的平均误差更小');
    const [first, second] = screen.getAllByRole('combobox');
    fireEvent.change(first, { target: { value: 'B' } });
    expect(second).toHaveValue('A');
    expect(first.parentElement).toHaveTextContent('0.6000');
    fireEvent.change(second, { target: { value: 'C' } });
    expect(status).toHaveTextContent('还没有可共同评估的比赛');
    expect(first.parentElement).not.toHaveTextContent('0.6000');
    fireEvent.change(first, { target: { value: 'A' } });
    expect(status).toHaveTextContent('共同评估 7 场，平均误差相同');
    expect(status).toHaveTextContent('不足 100 场');
  });

  it('交换模型时保持结论和逐场领先次数，差值区间同步反向', async () => {
    apiMocks.modelCompare.mockResolvedValueOnce({ status: 'ok', models: [{ name: 'A' }, { name: 'B' }],
      pairs: [{ first_model: 'A', second_model: 'B', matches: 100, first_brier: .52, second_brier: .55,
        first_lower: 40, second_lower: 55, gap_ci: [-.05, -.01] }] });
    render(<ModelDiagnosticsPanel modelNames={[]} />);
    fireEvent.click(screen.getByRole('tab', { name: '模型对比' }));
    const status = await screen.findByRole('status');
    expect(status).toHaveTextContent('A的平均误差更小，低了 0.0300');
    expect(status).toHaveTextContent('逐场领先的次数反而更少');
    expect(status).toHaveTextContent('另有 5 场持平');
    expect(status).toHaveTextContent('差距范围不含零');
    expect(status).toHaveTextContent('-0.050000 至 -0.010000');
    fireEvent.change(screen.getAllByRole('combobox')[0], { target: { value: 'B' } });
    expect(status).toHaveTextContent('A的平均误差更小，低了 0.0300');
    expect(status).toHaveTextContent('B有 55 场误差更小，A有 40 场误差更小');
    expect(status).toHaveTextContent('0.010000 至 0.050000');
  });

  it.each([
    [[-.02, 0], '难以判断'],
    [[-.03, .01], '难以判断'],
    [[.01, .03], '缺少可核对'],
    [null, '缺少可核对'],
  ] as const)('区间不支持明确结论且逐场计数不符时避免误导 %s', async (gap_ci, message) => {
    apiMocks.modelCompare.mockResolvedValueOnce({ status: 'ok', models: [{ name: 'A' }, { name: 'B' }],
      pairs: [{ first_model: 'A', second_model: 'B', matches: 120, first_brier: .5, second_brier: .51,
        first_lower: 70, second_lower: 60, gap_ci }] });
    render(<ModelDiagnosticsPanel modelNames={[]} />);
    fireEvent.click(screen.getByRole('tab', { name: '模型对比' }));
    const status = await screen.findByRole('status');
    expect(status).toHaveTextContent(message);
    expect(status).not.toHaveTextContent('逐场看');
    expect(status).not.toHaveTextContent('差距范围不含零');
  });

  it('旧接口没有交集信息时不推断双方预测过同一批比赛', async () => {
    apiMocks.modelCompare.mockResolvedValueOnce({ status: 'ok', models: [{ name: 'A' }, { name: 'B' }] });
    render(<ModelDiagnosticsPanel modelNames={[]} />);
    fireEvent.click(screen.getByRole('tab', { name: '模型对比' }));
    expect(await screen.findByRole('status')).toHaveTextContent('暂时无法获取共同比赛数据');
  });
});
