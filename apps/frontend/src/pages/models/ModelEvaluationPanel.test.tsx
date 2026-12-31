import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { EvalModelSummary } from '../../core/types';
import ModelEvaluationPanel from './ModelEvaluationPanel';

const model = (overrides: Partial<EvalModelSummary>): EvalModelSummary => ({
  model_name: 'elo_rating', n: 100, avg_brier: 0.55, avg_logloss: 1.01, avg_rps: 0.2,
  avg_market_probability_move: 0.01, avg_closing_edge: 0.02, avg_odds_clv: null,
  paired_market_samples: 100, brier_improvement_vs_market: 0.03,
  brier_improvement_ci_low: 0.01, brier_improvement_ci_high: 0.05,
  sample_status: 'qualified', is_publishable: true, ...overrides,
});

describe('ModelEvaluationPanel', () => {
  it('达标模型只包含达标模型，并将小样本放入观察区', () => {
    render(<ModelEvaluationPanel models={[
      model({ model_name: 'elo_rating' }),
      model({ model_name: 'xgboost_shadow', n: 24, sample_status: 'monitoring', is_publishable: false, brier_improvement_vs_market: 0.4 }),
    ]} loading={false} error={null} onRetry={vi.fn()} />);
    screen.getByText('查看评估方法与详细指标').click();
    const formal = screen.getByRole('table', { name: '达标模型指标' });
    expect(within(formal).getByText('Elo 实力评分')).toBeInTheDocument();
    expect(within(formal).queryByText('XGBoost 赛前特征模型')).not.toBeInTheDocument();
    expect(within(formal).getByText('0.0100 ~ 0.0500')).toBeInTheDocument();
    expect(within(formal).getByText('暂未采集')).toBeInTheDocument();
    expect(screen.getByText('观察区')).toBeInTheDocument();
  });

  it('接口失败时提供原位重试', () => {
    const retry = vi.fn();
    render(<ModelEvaluationPanel models={[]} loading={false} error="评估指标加载失败，请稍后重试" onRetry={retry} />);
    screen.getByRole('button', { name: '重试' }).click();
    expect(retry).toHaveBeenCalledOnce();
    expect(screen.getByRole('alert')).toHaveTextContent('评估指标加载失败');
  });
});

it('按配对样本和区间解释误差，区间触及零时不下结论', () => {
  const base = model({});
  render(<ModelEvaluationPanel models={[
    base, { ...base, model_name: 'B', brier_improvement_ci_low: 0 },
    { ...base, model_name: 'C', brier_improvement_vs_market: -0.02, brier_improvement_ci_low: -0.03, brier_improvement_ci_high: -0.01 },
    { ...base, model_name: 'D', paired_market_samples: 0, brier_improvement_vs_market: null },
    { ...base, model_name: 'E', n: 5, paired_market_samples: 5, is_publishable: false, sample_status: 'monitoring' },
  ]} loading={false} error={null} onRetry={() => {}} />);
  for (const label of ['模型误差更小', '差异尚不明确', '市场误差更小', '缺少可比数据', '样本不足，先观察']) {
    expect(within(screen.getByRole("list")).getByText(label)).toBeInTheDocument();
  }
});

it('不把市场自身或少量配对比赛判为模型领先', () => {
  render(<ModelEvaluationPanel models={[
    model({ model_name: 'market_baseline' }), model({ paired_market_samples: 99 }),
  ]} loading={false} error={null} onRetry={vi.fn()} />);
  expect(screen.getByRole('list')).toHaveTextContent('市场参照');
  expect(screen.getByRole('list')).toHaveTextContent('可比较场次不足');
  expect(screen.getByRole('table', { name: '达标模型指标' }).closest('details')).not.toHaveAttribute('open');
});

it('只比较同一模型的胜平负首选，数据过期或数量矛盾时不显示变化', () => {
  const sample = { play_type: 'spf', model_name: 'elo_rating', total_samples: 40, total_hits: 21,
    recent_hits: 9, previous_hits: 12, settled_dates: 10, first_date: '2026-11-04', last_date: '2026-12-10' };
  const history = { status: 'ok', window: 20, days: 90, metric: 'rolling_hit_rate' as const, points: [],
    samples: [sample, { ...sample, play_type: 'bf', recent_hits: 12, previous_hits: 9 },
      { ...sample, model_name: 'B', total_samples: 32 }] };
  const props = { models: [model({}), model({ model_name: 'B' })], days: 90, loading: false, error: null, onRetry: vi.fn() };
  const { rerender } = render(<ModelEvaluationPanel {...props} history={history} />);
  const list = screen.getByRole('list');
  expect(list).toHaveTextContent('少猜对 3 场');
  expect(list).toHaveTextContent('12/20 → 9/20 · 截至 2026-12-10');
  expect(list).toHaveTextContent('还需比赛场数 8');
  rerender(<ModelEvaluationPanel {...props} history={{ ...history, stale: true }} />);
  expect(list).toHaveTextContent('近期统计已过期');
  expect(list).not.toHaveTextContent('少猜对');
  rerender(<ModelEvaluationPanel {...props} history={{ ...history, samples: [{ ...sample, total_hits: 22 }] }} />);
  expect(list).toHaveTextContent('暂无分组统计');
  expect(list).not.toHaveTextContent('少猜对');
});

it('区分自身误差和相对市场的变化，排除样本不足、市场自身和无效误差', () => {
  const trend = { start: '2026-11-02', end: '2026-12-11', previous_model: .6, recent_model: .5,
    previous_market: .65, recent_market: .45 };
  render(<ModelEvaluationPanel models={[
    model({ paired_trend: trend }),
    model({ model_name: 'B', paired_trend: { ...trend, previous_market: .55 } }),
    model({ model_name: 'C', paired_trend: { ...trend, recent_model: .65, recent_market: .75 } }),
    model({ model_name: 'D', paired_market_samples: 39, paired_trend: trend }),
    model({ model_name: 'E', paired_trend: { ...trend, recent_model: NaN } }),
    model({ model_name: 'market_baseline', paired_trend: trend }),
  ]} loading={false} error={null} onRetry={vi.fn()} />);
  const list = within(screen.getByRole('list'));
  expect(list.getAllByText(/概率误差(下降|上升) ·/)).toHaveLength(3);
  list.getByText('概率误差下降 · 相对市场有退步').click();
  expect(list.getByText('模型 0.6000 → 0.5000 · 市场 0.6500 → 0.4500')).toBeVisible();
  expect(list.getByText('概率误差下降 · 相对市场无变化')).toBeInTheDocument();
  expect(list.getByText('概率误差上升 · 相对市场有改善')).toBeInTheDocument();
});

it('分清联赛场次变化和场均变化，明细不完整时只展示总趋势', () => {
  const leagues = [
    { league: '乙组', previous_count: 10, recent_count: 0, previous_gap: 1, recent_gap: null },
    { league: '甲组', previous_count: 10, recent_count: 15, previous_gap: -2, recent_gap: 1.5 },
    { league: null, previous_count: 0, recent_count: 5, previous_gap: null, recent_gap: -.5 },
  ];
  const trend = { start: '2026-11-02', end: '2026-12-11', previous_model: .6, recent_model: .5,
    previous_market: .65, recent_market: .45, leagues };
  const view = (rows: NonNullable<EvalModelSummary['paired_trend']>['leagues']) => <ModelEvaluationPanel
    models={[model({ paired_trend: { ...trend, leagues: rows } })]}
    loading={false} error={null} onRetry={vi.fn()} />;
  const { rerender } = render(view(leagues));
  screen.getByText('概率误差下降 · 相对市场有退步').click();
  screen.getByText('哪些联赛影响了相对表现？').click();
  expect(screen.getByText('拖累 0.1750')).toBeVisible();
  expect(screen.getByText('甲组').parentElement).toHaveTextContent('场均相对表现变差');
  expect(screen.getByText('乙组').parentElement).toHaveTextContent('只在前 20 场出现');
  expect(screen.getByText('联赛未知').parentElement).toHaveTextContent('只在最近 20 场出现');
  for (const rows of [leagues.slice(1), [...leagues, leagues[0]], [{ ...leagues[0], previous_gap: 0 }, ...leagues.slice(1)]]) {
    rerender(view(rows));
    expect(screen.queryByText('哪些联赛影响了相对表现？')).toBeNull();
    expect(screen.getByText('概率误差下降 · 相对市场有退步')).toBeVisible();
  }
});

it('按单场误差差值排序，保留赛果和比赛入口，异常记录不影响联赛汇总', () => {
  const matches = Array.from({ length: 20 }, (_, i) => ({
    match_id: i + 1, home: '红队', away: '蓝队', date: '2026-12-09', result: '1' as const,
    model: i === 19 ? .8 : i === 0 ? .2 : .5, market: .5,
  }));
  const view = (recent_matches: typeof matches) => <ModelEvaluationPanel
    models={[model({ paired_trend: { start: '2026-11-01', end: '2026-12-10', previous_model: .6,
      previous_market: .65, recent_model: .5, recent_market: .5,
      leagues: [{ league: '甲组', previous_count: 20, recent_count: 20, previous_gap: -1, recent_gap: 0, recent_matches }],
    } })]} loading={false} error={null} onRetry={vi.fn()} />;
  const { rerender } = render(view(matches));
  screen.getByText('概率误差下降 · 相对市场有退步').click();
  screen.getByText('哪些联赛影响了相对表现？').click();
  screen.getByText('查看近期比赛 · 1/20 场误差高于市场').click();
  const links = screen.getAllByRole('link', { name: '红队 vs 蓝队' });
  expect(links[0]).toHaveAttribute('href', '#/war-room/20');
  expect(links[0].parentElement).toHaveTextContent('赛果为平局模型 0.8000 · 市场 0.5000 (+0.3000)');
  expect(links[19]).toHaveAttribute('href', '#/war-room/1');
  for (const patch of [{ match_id: 2 }, { market: .4 }, { model: NaN }, { date: '2025-01-01' }]) {
    rerender(view([{ ...matches[0], ...patch }, ...matches.slice(1)]));
    expect(screen.queryByText(/查看近期比赛/)).toBeNull();
    expect(screen.getByText('甲组')).toBeVisible();
  }
});

it('概览按模型计数，排除市场自身，区间触零和样本不足都归入暂难判断', () => {
  const baseline = model({ model_name: 'market_baseline' });
  const view = (models: EvalModelSummary[]) => <ModelEvaluationPanel models={models} loading={false} error={null} onRetry={vi.fn()} />;
  const { rerender } = render(view([baseline, model({}),
    model({ model_name: 'B', paired_market_samples: 99 }),
    model({ model_name: 'C', brier_improvement_ci_low: 0 }),
    model({ model_name: 'D', brier_improvement_vs_market: -.02, brier_improvement_ci_low: -.03, brier_improvement_ci_high: -.01 }),
  ]));
  expect(screen.getByText('模型更准').nextElementSibling).toHaveTextContent('1');
  expect(screen.getByText('市场更准').nextElementSibling).toHaveTextContent('1');
  expect(screen.getByText('暂难判断').nextElementSibling).toHaveTextContent('2');
  rerender(view([baseline]));
  expect(screen.queryByText('模型更准')).toBeNull();
  expect(screen.getByText('目前只有市场参照，暂无模型可比较。')).toBeVisible();
});
