import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import ModelPerformanceCharts from './ModelPerformanceCharts';
import { ThemeProvider } from '../app/ThemeContext';

vi.mock('./timeseries/LightweightLineChart', () => ({
  default: ({ ariaLabel, height }: { ariaLabel: string; height: number }) => (
    <div role="img" aria-label={ariaLabel} data-height={height} />
  ),
}));

describe('ModelPerformanceCharts', () => {
  it('用横向标签在单张加高图表中切换六种视图', () => {
    const onPlayTypeChange = vi.fn();
    render(
      <ThemeProvider>
        <ModelPerformanceCharts
          points={[
            { date: '2026-07-11', play_type: 'all', model_name: 'elo_rating', hit_rate: 0.45, sample_size: 10 },
            { date: '2026-07-12', play_type: 'all', model_name: 'elo_rating', hit_rate: 0.55, sample_size: 20 },
            { date: '2026-07-12', play_type: 'spf', model_name: 'elo_rating', hit_rate: 0.5, sample_size: 12 },
          ]}
          samples={[
            {
              play_type: 'all', model_name: 'elo_rating', total_samples: 20,
              settled_dates: 2, first_date: '2026-07-11', last_date: '2026-07-12',
            },
          ]}
          days={365}
          modelNames={['elo_rating']}
          selectedModels={['elo_rating']}
          playType="spf"
          window={20}
          onPlayTypeChange={onPlayTypeChange}
        />
      </ThemeProvider>,
    );

    expect(screen.getByText('胜平负 · 模型对比')).toBeInTheDocument();
    expect(screen.getByText('命中率仅作辅助趋势；正式结论以 Brier、Log Loss 与校准表现为主。')).toBeInTheDocument();
    expect(screen.getAllByText('Elo 实力评分').length).toBeGreaterThan(0);
    expect(screen.getByText('样本日期不足')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: '胜平负 · 模型对比滚动命中率对比' })).toBeInTheDocument();
    expect(screen.getByRole('img')).toHaveAttribute('data-height', '500');
    expect(screen.getAllByRole('img')).toHaveLength(1);
    const tabs = screen.getByRole('tablist', { name: '模型表现图表' });
    expect(tabs).toHaveTextContent('跨玩法概览');
    expect(tabs).toHaveTextContent('胜平负');
    expect(tabs).toHaveTextContent('让球胜平负');
    expect(tabs).toHaveTextContent('比分');
    expect(tabs).toHaveTextContent('总进球数');
    expect(tabs).toHaveTextContent('半全场');
    expect(screen.getByRole('tab', { name: '胜平负' })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: '比分' }));
    expect(onPlayTypeChange).toHaveBeenCalledWith('bf');
    expect(screen.getByText('查看图表数据')).toBeInTheDocument();
  });
});

it('按两组不同比赛比较命中率，样本不足或加载中不提示升降', () => {
  const chart = (size: number, loading = false) => <ThemeProvider>
    <ModelPerformanceCharts points={Array.from({ length: 8 }, (_, index) => ({
      date: '2026-07-0' + (index + 1), model_name: 'elo_rating', play_type: 'spf',
      sample_size: index ? 20 : size, hit_rate: index ? 0.45 : 0.6,
    }))} samples={[{ model_name: 'elo_rating', play_type: 'spf', first_date: '2026-07-01', last_date: '2026-07-08',
      settled_dates: 8, total_samples: 20 + size, total_hits: 21, previous_hits: 12, recent_hits: 9 }]} days={30} modelNames={['elo_rating']} selectedModels={['elo_rating']}
      playType="spf" window={20} loading={loading} onPlayTypeChange={vi.fn()} />
  </ThemeProvider>;
  const { rerender } = render(chart(19));
  expect(screen.getByText('样本不足，先观察')).toBeInTheDocument();
  expect(screen.getByText('19')).toBeInTheDocument();
  expect(screen.getByText('还需比赛场数 1')).toBeInTheDocument();
  rerender(chart(20));
  expect(screen.getByText('猜错 19 次预测')).toBeInTheDocument();
  expect(screen.getByText(/60.0% → 45.0% · -15.0 个百分点/)).toBeInTheDocument();
  rerender(chart(20, true));
  expect(screen.queryByText(/-15.0 个百分点/)).toBeNull();
  expect(screen.queryByText('导出 CSV')).toBeNull();
});
