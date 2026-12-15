import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ModelPerformanceHistory } from '../../core/types';
import ModelDiagnosticsPanel from './ModelDiagnosticsPanel';
import PlayObservations from './PlayObservations';

const historyRequest = vi.hoisted(() => vi.fn());
vi.mock('../../core/apiClient', () => ({ api: { analysis: { performanceHistory: historyRequest } } }));

function sample(model_name: string, play_type: string, total_samples: number, total_hits?: number) {
  return { model_name, play_type, total_samples, total_hits, recent_hits: 12, previous_hits: 8,
    settled_dates: 10, first_date: '2026-10-01', last_date: '2026-10-10' };
}
const history: ModelPerformanceHistory = {
  status: 'ok', metric: 'rolling_hit_rate', days: 90, window: 20, points: [],
  samples: [sample('混合', 'all', 200, 150), sample('甲', 'spf', 30, 29), sample('乙', 'spf', 100, 51),
    sample('丙', 'spf', 29, 20), sample('丁', 'spf', 100), sample('戊', 'spf', 30, 31),
    sample('己', 'bf', 32, 0)],
};

it('复用当前时间段，排除混合、少于30场和无效命中数，按场数展示并能切换玩法', () => {
  render(<ModelDiagnosticsPanel modelNames={[]} source={{ history, retry: vi.fn() }} />);
  fireEvent.click(screen.getByRole('tab', { name: '玩法观察' }));
  expect(historyRequest).not.toHaveBeenCalled();
  expect(screen.getByText(/近 90 天/)).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('有 3 个模型不足 30 场');
  const rows = screen.getAllByRole('listitem');
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent('乙51.0%');
  expect(rows[0]).toHaveTextContent('前 20 场猜对 8 场，最近 20 场猜对 12 场');
  expect(rows[1]).toHaveTextContent('30 场中猜对 29 场，猜错 1 场 · 不足 100 场');
  expect(rows[1]).not.toHaveTextContent('最近 20 场');
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'bf' } });
  expect(screen.getByRole('listitem')).toHaveTextContent('己0.0%32 场中猜对 0 场');
});

it('不把汇总数据当成单项玩法，更新中明确标记旧数据，加载失败不沿用旧值', () => {
  const retry = vi.fn();
  const { rerender } = render(<PlayObservations history={{ ...history, samples: history.samples.slice(0, 1) }} retry={retry} />);
  expect(screen.getByText(/暂无分玩法/)).toBeInTheDocument();
  rerender(<PlayObservations history={{ ...history, stale: true }} retry={retry} />);
  expect(screen.getByText(/上次完成/)).toBeInTheDocument();
  rerender(<PlayObservations history={history} error retry={retry} />);
  expect(screen.queryByRole('list')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  expect(retry).toHaveBeenCalledOnce();
});
