import { fireEvent, render, screen } from '@testing-library/react';
import { act } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AnalysisPage, { FeatureImportanceTab, ShapExplainTab } from './AnalysisPage';
import type { ModelCompareItem } from '../core/types';
import ModelDiagnosticsPanel from './models/ModelDiagnosticsPanel';

const mocks = vi.hoisted(() => ({ compare: vi.fn(), importance: vi.fn(), modelInfo: vi.fn(), shap: vi.fn() }));
vi.mock('../core/apiClient', () => ({ api: { analysis: {
  modelCompare: mocks.compare,
  featureImportance: mocks.importance,
  featureModelInfo: mocks.modelInfo,
  shapExplanation: mocks.shap,
  recommendations: async () => ({ recommendations: [] }),
  calibration: async ({ model_name }: { model_name: string }) => ({ status: 'ok', model_name, bins: [], ece: 0, mce: 0, n_predictions: 0 }),
} } }));
vi.mock('../shared/components/ChartCard', () => ({ default: ({ emptyReason, title }: { emptyReason?: string; title?: string }) => <div>{title}{emptyReason}</div> }));
vi.mock('./RecommendationsPage', () => ({ default: () => null }));
vi.mock('../features/analysis/TodayCoverage', () => ({ default: () => null }));

function model(name: string, changes: Partial<ModelCompareItem> = {}): ModelCompareItem {
  return { name, n_predictions: 20, brier: 0.4, log_loss: 0.8, rps: 0.2,
    market_probability_move: null, closing_edge: null, odds_clv: null, flb_score: null,
    roi: 0.1, sharpe: 1, hit_rate: 0.5, profit_factor: 1.1, ...changes };
}

describe('模型对比的未知指标', () => {
  it('模型诊断的共享对比表格也能读取未知损失', async () => {
    mocks.compare.mockResolvedValue({ status: 'ok', models: [model('未知诊断模型', {
      brier: null, log_loss: null,
    })] });
    render(<ModelDiagnosticsPanel modelNames={['未知诊断模型']} />);
    await screen.findByText(/目前有 0 条已结算的胜平负选项记录/);
    fireEvent.click(screen.getByRole('tab', { name: '模型对比' }));
    expect(await screen.findByText('未知诊断模型')).toBeInTheDocument();
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(2);
  });
});

function readyImportance(nSamples = 150, warning: string | null = null) {
  return { status: 'ok', method: 'permutation', rankings: [
    { feature: 'home_rest_days', label: '主队休息天数', importance: 0.1 },
  ], model_accuracy: 0.6, n_features: 1, model_info: {
    status: 'ok', n_samples: nSamples, n_features: 1, train_accuracy: 0.6,
    trained_at: '2026-10-29T00:00:00+00:00', artifact_id: 'fixture', warning,
  } };
}

describe('解释模型工件读取', () => {
  beforeEach(() => {
    mocks.importance.mockReset();
    mocks.modelInfo.mockReset();
    mocks.shap.mockReset();
  });

  it('从比赛详情直达单场分析，重复点击当前栏目保留比赛且不加载对比', async () => {
    window.history.replaceState(null, '', '#/analysis?section=explanations&factorMatch=88');
    mocks.compare.mockClear();
    mocks.shap.mockResolvedValue({ status: 'error', error: '暂无该场说明' });
    mocks.importance.mockResolvedValue(readyImportance());
    render(<AnalysisPage />);
    expect(await screen.findByText('暂无该场说明')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '单场胜平负分析' }));
    expect(screen.getByLabelText('比赛编号')).toHaveValue('88');
    expect(mocks.shap).toHaveBeenCalledExactlyOnceWith(88, 15);
    expect(screen.getByRole('link', { name: /模型对比与诊断/ })).toHaveAttribute('href', '#/models');
    fireEvent.click(screen.getByRole('button', { name: '资料重要性' }));
    expect((await screen.findAllByText('主队休息天数'))[0]).toBeVisible();
    expect(mocks.compare).not.toHaveBeenCalled();
    window.history.replaceState(null, '', '#/analysis');
  });

  it('一次读取排名和同版本信息，加载时不再声称训练', async () => {
    mocks.importance.mockResolvedValue(readyImportance());
    render(<FeatureImportanceTab />);
    expect(screen.getByText('读取特征重要性...')).toBeInTheDocument();
    expect(await screen.findByText('150')).toBeInTheDocument();
    expect(screen.getAllByText('主队休息天数')[0]).toBeVisible();
    expect(screen.getAllByText('下降 10.00 个百分点')[0]).toBeVisible();
    expect(screen.getByText('特征重要性排名（排列重要性）')).toBeInTheDocument();
    expect(mocks.importance).toHaveBeenCalledTimes(1);
    expect(mocks.modelInfo).not.toHaveBeenCalled();
    expect(screen.queryByText(/至少50条/)).not.toBeInTheDocument();
  });

  it('区分下降、不变和反向变化，波动只在明细中显示', async () => {
    mocks.importance.mockResolvedValue({ ...readyImportance(), rankings: [
      { feature: 'x', label: '休息天数', importance: -0.03 },
      { feature: 'y', label: '历史交手', importance: 0 },
      { feature: 'z', label: '近期进球', importance: 0.015, std: 0.002 },
      { feature: 'bad', label: '异常值', importance: null },
    ] });
    render(<FeatureImportanceTab />);
    await screen.findByText('150');
    expect(screen.getAllByText('下降 1.50 个百分点')[0]).toBeVisible();
    expect(screen.getByText('上升 3.00 个百分点')).not.toBeVisible();
    fireEvent.click(screen.getByText(/查看排名、切换/));
    expect(screen.getByText('上升 3.00 个百分点')).toBeVisible();
    expect(screen.getByText('平均不变')).toBeVisible();
    expect(screen.getByText(/标准差.*0.20 个百分点/)).toBeVisible();
    expect(screen.queryByText('异常值')).toBeNull();
  });

  it('空排名不推断没有影响，切换增益后不显示百分点', async () => {
    mocks.importance.mockResolvedValueOnce({ ...readyImportance(), rankings: [] })
      .mockResolvedValueOnce({ ...readyImportance(), method: 'gain' });
    render(<FeatureImportanceTab />);
    expect(await screen.findByText(/暂无可用排名/)).toBeVisible();
    fireEvent.click(screen.getByText(/查看排名、切换/));
    fireEvent.click(screen.getByRole('button', { name: '增益重要性' }));
    expect((await screen.findAllByText('分组得分 0.100000'))[0]).toBeVisible();
    expect(screen.queryByText(/个百分点/)).toBeNull();
  });

  it('只有零分时不列出主要因素', async () => {
    mocks.importance.mockResolvedValue({ ...readyImportance(), rankings: [
      { feature: 'x', label: '休息天数', importance: 0 },
    ] });
    render(<FeatureImportanceTab />);
    expect(await screen.findByText(/平均都没有下降/)).toBeVisible();
    expect(screen.getByText('休息天数')).not.toBeVisible();
  });

  it('保留后台真实未就绪原因，重试只重新读取', async () => {
    mocks.importance.mockResolvedValueOnce({ status: 'error', error: '训练数据不足（需要至少100场独立已结算比赛）' })
      .mockResolvedValueOnce(readyImportance());
    render(<FeatureImportanceTab />);
    expect(await screen.findByText(/需要至少100场独立已结算比赛/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByText('150')).toBeInTheDocument();
    expect(mocks.importance).toHaveBeenCalledTimes(2);
    expect(mocks.modelInfo).not.toHaveBeenCalled();
  });

  it('更新失败继续显示旧有效结果及告警，新结果到达后清除告警', async () => {
    mocks.importance.mockResolvedValueOnce(readyImportance(150, '训练任务未成功'))
      .mockResolvedValueOnce(readyImportance(180));
    render(<FeatureImportanceTab />);
    expect(await screen.findByRole('status')).toHaveTextContent('当前显示上一份有效结果：训练任务未成功');
    expect(screen.getByText('150')).toBeInTheDocument();
    fireEvent.click(screen.getByText(/查看排名、切换/));
    fireEvent.click(screen.getByRole('button', { name: '增益重要性' }));
    expect(await screen.findByText('180')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(mocks.importance).toHaveBeenLastCalledWith({ method: 'gain', top_n: 20 });
    fireEvent.click(screen.getByRole('button', { name: '排列重要性' }));
    expect(await screen.findByText('150')).toBeInTheDocument();
    expect(mocks.importance).toHaveBeenCalledTimes(2);
  });

  it('切换方法后，较慢的旧请求不能覆盖新排名和模型信息', async () => {
    let finishOld!: (result: ReturnType<typeof readyImportance>) => void;
    mocks.importance.mockImplementationOnce(() => new Promise((resolve) => { finishOld = resolve; }))
      .mockResolvedValueOnce(readyImportance(240));
    render(<FeatureImportanceTab />);
    fireEvent.click(screen.getByText(/查看排名、切换/));
    fireEvent.click(screen.getByRole('button', { name: '增益重要性' }));
    expect(await screen.findByText('240')).toBeInTheDocument();
    await act(async () => { finishOld(readyImportance(120)); });
    expect(screen.getByText('240')).toBeInTheDocument();
    expect(screen.queryByText('120')).not.toBeInTheDocument();
  });

  it('网络读取失败明确显示错误并允许重试', async () => {
    mocks.importance.mockRejectedValueOnce(new Error('network fixture')).mockResolvedValueOnce(readyImportance());
    render(<FeatureImportanceTab />);
    expect(await screen.findByRole('button', { name: '重试' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByText('150')).toBeInTheDocument();
  });

  it('按主胜分数分组，缺失值有提示，零贡献只留在明细中', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88, home_team: '甲', away_team: '乙',
      predicted_probs: { home: 0.5, draw: 0.3, away: 0.2 }, base_values: [],
      shap_values: [['home_rest_days', -0.1, 6], ['休息', 0.3, null], ['天气', 0, 0], ['排名', -0.5, 1]]
        .map(([label, shap_value, feature_value]) => ({ feature: label, label, shap_value, feature_value })) });
    render(<ShapExplainTab initialMatchId={88} />);
    expect((await screen.findAllByRole('listitem')).map(el => el.textContent))
      .toEqual(['排名', '主队休息 6 天']);
    expect(screen.getByText(/有 1 项缺失资料/)).toBeVisible();
    expect(screen.getByText('主胜概率最高，比平局高 20.0 个百分点')).toBeVisible();
    expect(screen.getByText('天气')).not.toBeVisible();
    fireEvent.change(screen.getByLabelText('比赛编号'), { target: { value: '89' } });
    fireEvent.click(screen.getByText('查看分析'));
    expect(await screen.findByText('返回的比赛与所选比赛不一致')).toBeVisible();
    expect(screen.queryByText('50.0%')).toBeNull();
  });

  it('默认解释客胜，切换后同一资料可反向或归零，原始明细一起切换', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88,
      predicted_probs: { home: 0.25, draw: 0.25, away: 0.5 },
      shap_values: [{ feature: 'away_rest_days', label: '休息', feature_value: 4,
        shap_value: -0.1, outcome_scores: { home: -0.1, draw: 0, away: 0.25 } }] });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByRole('button', { name: /客胜/, pressed: true })).toBeVisible();
    expect(screen.getByText('客队休息 4 天').closest('section')).toHaveTextContent('推高客胜分数');
    fireEvent.click(screen.getByText(/查看原始分数/));
    expect(screen.getByText('+0.25')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /平局/ }));
    expect(screen.getByText('平局分数变化')).toBeVisible();
    expect(screen.queryByRole('listitem')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /主胜/ }));
    expect(screen.getByText('客队休息 4 天').closest('section')).toHaveTextContent('压低主胜分数');
    expect(screen.getByText('-0.1')).toBeVisible();
    expect(mocks.shap).toHaveBeenCalledTimes(1);
  });

  it('对比最接近的两项，按变化差值排序，切换对照和方向不重读', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88,
      predicted_probs: { home: 0.42, draw: 0.21, away: 0.37 },
      shap_values: [
        { feature: 'x', label: '进攻', feature_value: 1, outcome_scores: { home: 0.1, draw: 0.04, away: 0.3 } },
        { feature: 'y', label: '防守', feature_value: 2, outcome_scores: { home: -0.1, draw: 0.1, away: -0.2 } },
        { feature: 'z', label: '相同', feature_value: 3, outcome_scores: { home: 0.8, draw: 0, away: 0.8 } },
      ] });
    render(<ShapExplainTab initialMatchId={88} />);
    fireEvent.click(await screen.findByText('对比两个结果'));
    expect(screen.getByLabelText('对比结果')).toHaveValue('away');
    expect(screen.getByText('主胜概率比客胜高 5.0 个百分点')).toBeVisible();
    expect(screen.getAllByRole('listitem').map(e => e.textContent)).toEqual(['防守', '进攻']);
    expect(screen.getAllByRole('listitem')[0].closest('section')).toHaveTextContent('更有利于主胜');
    fireEvent.click(screen.getByText(/查看原始分数/));
    expect(screen.getByText('-0.2', { selector: 'td' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('对比结果'), { target: { value: 'draw' } });
    expect(screen.getByText('主胜概率比平局高 21.0 个百分点')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /客胜/ }));
    expect(screen.getByText('客胜概率比主胜低 5.0 个百分点')).toBeVisible();
    expect(screen.getByText('+0.2', { selector: 'td' })).toBeVisible();
    fireEvent.click(screen.getByText('返回单项分析'));
    expect(screen.getByText('客胜分数变化')).toBeVisible();
    expect(mocks.shap).toHaveBeenCalledTimes(1);
  });

  it('平局和客胜并列时默认选中平局', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88,
      predicted_probs: { home: 0.2, draw: 0.4, away: 0.4 },
      shap_values: [{ feature: 'x', label: '天气', feature_value: null, shap_value: 0,
        outcome_scores: { home: 0, draw: -0.2, away: 0.1 } }] });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByRole('button', { name: /平局/, pressed: true })).toBeVisible();
    expect(screen.getByText(/缺失资料影响了平局分数/)).toBeVisible();
    fireEvent.click(screen.getByText('对比两个结果'));
    expect(screen.getByText(/平局和客胜概率相同/)).toBeVisible();
    expect(screen.getByText(/缺失资料影响了平局与客胜的分差/)).toBeVisible();
    expect(screen.queryByRole('listitem')).toBeNull();
  });

  it('客胜领先时只说明主胜分数，两侧按相同比例展示', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88,
      predicted_probs: { home: 0.25, draw: 0.25, away: 0.5 },
      shap_values: [
        { feature: 'home_attack_strength_score', label: '进攻', shap_value: 0.12, feature_value: 1.8 },
        { feature: 'away_rest_days', label: '休息', shap_value: -0.24, feature_value: 4 },
      ] });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByText('客胜概率最高，比主胜、平局高 25.0 个百分点')).toBeVisible();
    expect(screen.getByText(/只提供主胜/)).toBeVisible();
    expect(screen.queryByText('对比两个结果')).toBeNull();
    expect(screen.getByText('主队近期场均进 1.8 球').querySelector('i')).toHaveStyle({ width: '50%' });
    expect(screen.getByText('客队休息 4 天').querySelector('i')).toHaveStyle({ width: '100%' });
  });

  it('按展示精度处理并列，只有缺失项时不冒充已知因素', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88,
      predicted_probs: { home: 0.4001, draw: 0.3999, away: 0.2 },
      shap_values: [{ feature: 'x', label: '排名', shap_value: 0.12, feature_value: null }] });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByText(/主胜、平局并列最高/)).toBeVisible();
    expect(screen.getByText(/有 1 项缺失资料/)).toBeVisible();
    expect(screen.queryByRole('listitem')).toBeNull();
    fireEvent.click(screen.getByText(/查看原始分数/));
    expect(screen.getByText('缺失')).toBeVisible();
  });

  it('概率合计异常时不输出领先判断', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88,
      predicted_probs: { home: 0.5, draw: 0.4, away: 0.3 } });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByText(/合计异常/)).toBeVisible();
    expect(screen.queryByText(/概率最高/)).toBeNull();
  });

  it('切换比赛后不显示迟到的旧错误', async () => {
    let finish!: (v: unknown) => void;
    mocks.shap.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce({ status: 'error', error: '新比赛暂无资料' });
    render(<ShapExplainTab initialMatchId={88} />);
    fireEvent.change(screen.getByLabelText('比赛编号'), { target: { value: '89' } });
    fireEvent.click(screen.getByText('查看分析'));
    expect(await screen.findByText('新比赛暂无资料')).toBeVisible();
    await act(async () => finish({ status: 'error', error: '旧比赛暂无资料' }));
    expect(screen.queryByText('旧比赛暂无资料')).toBeNull();
  });

  it('SHAP 页面显示同一后台未就绪原因', async () => {
    mocks.shap.mockResolvedValue({ status: 'error', error: '解释模型尚未就绪，等待后台训练任务生成结果' });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByText('解释模型尚未就绪，等待后台训练任务生成结果')).toBeInTheDocument();
  });

  it('SHAP 读取上一份有效工件时保留更新失败提示', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88, home_team: '主队', away_team: '客队',
      predicted_probs: { home: 0.5, draw: 0.3, away: 0.2 }, shap_values: [], base_values: [],
      warning: '后台训练失败' });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByRole('status')).toHaveTextContent('后台训练失败');
    expect(screen.getByText('50.0%')).toBeInTheDocument();
  });

  it('SHAP 原始分数基准不被显示成百分比', async () => {
    mocks.shap.mockResolvedValue({ status: 'ok', match_id: 88, home_team: '主队', away_team: '客队',
      predicted_probs: { home: 0.5, draw: 0.3, away: 0.2 }, shap_values: [], base_values: [0.2, 0.3, 0.4] });
    render(<ShapExplainTab initialMatchId={88} />);
    expect(await screen.findByText('0.4000 / 0.3000 / 0.2000')).toBeInTheDocument();
    expect(screen.getByText('基准值（原始分数）')).toBeInTheDocument();
    expect(screen.queryByText('40.0% / 30.0% / 20.0%')).not.toBeInTheDocument();
    expect(screen.getByText('50.0%')).toBeInTheDocument();
  });
});
