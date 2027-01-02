import { fireEvent, act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import HealthPage from './DataHealthPage';
import { LiveStatusProvider } from '../features/command-center/LiveStatus';

function DataHealthPage() {
  return <LiveStatusProvider><HealthPage /></LiveStatusProvider>;
}

const { mockToday, mockHealth, mockOpsHealth, mockPipeline, mockCollectionStatus } = vi.hoisted(() => ({
  mockToday: vi.fn(),
  mockHealth: vi.fn(),
  mockOpsHealth: vi.fn(),
  mockPipeline: vi.fn(),
  mockCollectionStatus: vi.fn(),
}));

vi.mock('../core/apiClient', () => ({
  api: {
    dashboard: { today: async () => ({ data: { kpis: [] } }) },
    matches: { today: mockToday },
    health: mockHealth,
    ops: {
      health: mockOpsHealth,
      pipeline: mockPipeline,
    },
    official: {
      collectionStatus: mockCollectionStatus,
    },
  },
}));

describe('DataHealthPage', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    mockToday.mockResolvedValue({ matches: [] });
    mockHealth.mockResolvedValue({ status: 'ok', service: 'fqp' });
    mockOpsHealth.mockResolvedValue({ status: 'no_data' });
    mockPipeline.mockResolvedValue({
      sources: [{
        name: 'sporttery', source_type: 'results', status: 'ok',
        last_success: '2026-07-15T03:00:06Z', last_failure: null, failures: 0, latency_ms: 4033,
      }],
      jobs: [],
    });
    mockCollectionStatus.mockResolvedValue({
      total: 1,
      items: [
        {
          id: 3,
          business_date: '2026-07-01',
          crawl_type: 'results',
          source_name: 'sporttery',
          status: 'blocked',
          source_url: 'https://webapi.sporttery.cn/gateway/jc/football/getMatchResultV1.qry',
          source_artifact_path: null,
          source_artifact_hash: null,
          records_found: 0,
          records_inserted: 0,
          records_updated: 0,
          error_message: '567 Restricted Access',
          updated_at: '2026-07-11T12:00:00',
        },
      ],
    });
  });

  it('切页复用公共状态，手动检测校验同版响应，拒绝错误版本', async () => {
    mockPipeline.mockResolvedValueOnce({ sources: [], jobs: [], revision: 'a' })
      .mockResolvedValueOnce({ unchanged: true, revision: 'a' })
      .mockResolvedValueOnce({ unchanged: true, revision: 'b' });
    const view = render(<LiveStatusProvider><div /></LiveStatusProvider>);
    await act(async () => { await Promise.resolve(); });
    view.rerender(<LiveStatusProvider><HealthPage /></LiveStatusProvider>);
    await screen.findByText('官方历史数据采集');
    expect(mockPipeline).toHaveBeenCalledTimes(1);
    expect(mockHealth).toHaveBeenCalledTimes(1);
    const refresh = () => fireEvent.click(screen.getByRole('button', { name: '重新检测' }));
    refresh();
    await screen.findByText('官方历史数据采集');
    expect(mockPipeline).toHaveBeenLastCalledWith('a', true);
    expect(screen.queryByText(/暂时无法读取数据源和任务/)).toBeNull();
    refresh();
    expect(await screen.findByText(/暂时无法读取数据源和任务/)).toBeVisible();
  });

  it('shows blocked official result collection as an actionable local import notice', async () => {
    render(<DataHealthPage />);

    expect(await screen.findByText('官方历史数据采集')).toBeInTheDocument();
    expect(screen.getByText('体彩官方结果暂不可自动读取')).toBeInTheDocument();
    expect(screen.getByText(/不会使用第三方赛果替代体彩官方结果/)).toBeInTheDocument();
    expect(screen.getByText(/保存体彩官网 HTML 或 HAR 文件/)).toBeInTheDocument();
    expect(screen.queryByText('500.com 赛果补充源')).not.toBeInTheDocument();
    expect(mockCollectionStatus).toHaveBeenCalledWith({ limit: 8 });
  });

  it('uses degraded operational health for the overall system badge', async () => {
    mockOpsHealth.mockResolvedValue({
      status: 'degraded',
      snapshot_date: '2026-07-13',
      metrics: {
        official_collection_rate: 1,
        odds_missing_rate: 1,
        backup_success: true,
        evidence_chain_completeness: null,
        data_contamination_count: null,
      },
      services: { scheduler: false, worker: true, api: true, db: true },
      disk_usage_pct: 20,
      notes: '部分指标未达标',
    });

    render(<DataHealthPage />);

    expect(await screen.findByText('系统运行降级')).toBeInTheDocument();
    expect(screen.queryByText('系统运行正常')).not.toBeInTheDocument();
  });

  it('keeps platform and technology proper names in English for the Simplified Chinese UI', async () => {
    render(<DataHealthPage />);

    expect(await screen.findByText('Service Name')).toBeInTheDocument();
    expect(screen.getByText('Frontend Version')).toBeInTheDocument();
    expect(screen.getByText('Phase 8 — Red-Black Tech')).toBeInTheDocument();
    expect(screen.getByText('Configuration Mode')).toBeInTheDocument();
    expect(screen.getByText('Local Service Stack — PostgreSQL')).toBeInTheDocument();
  });

  it('shows distinct source roles and current normalized task status', async () => {
    mockPipeline.mockResolvedValue({
      sources: [
        {
          name: 'sporttery', source_type: 'results', status: 'error',
          last_success: null, last_failure: '2026-07-15T03:00:02Z', failures: 192, latency_ms: 0,
        },
        {
          name: 'sporttery_v2', source_type: 'schedule', status: 'ok',
          last_success: '2026-07-15T02:40:00Z', last_failure: null, failures: 0, latency_ms: 381,
        },
        {
          name: 'sporttery', source_type: 'odds', status: 'ok',
          last_success: '2026-07-15T03:08:19Z', last_failure: null, failures: 0, latency_ms: 250,
        },
      ],
      jobs: [
        {
          code: 'official_odds_snapshot', name: '赔率快照采集', status: 'success',
          finished_at: '2026-07-15T03:08:19Z', error: null,
          schedule: '按开盘/每30分钟/开赛时', category: 'official',
        },
      ],
    });

    render(<DataHealthPage />);

    expect(await screen.findByText('官方竞彩赛果 (sporttery.cn)')).toBeInTheDocument();
    expect(screen.getByText('官方竞彩赛程 (sporttery.cn)')).toBeInTheDocument();
    expect(screen.getByText('官方竞彩赔率 (sporttery.cn)')).toBeInTheDocument();
    expect(screen.queryByText('500.com 赛果补充源')).not.toBeInTheDocument();
    expect(screen.getByText('1 个已记录任务')).toBeInTheDocument();
    expect(screen.getByText(/最近成功: .*按开盘\/每30分钟\/开赛时/)).toBeInTheDocument();
  });

  it('shows stale sources and never-run jobs without claiming success', async () => {
    mockPipeline.mockResolvedValue({
      sources: [{
        name: 'sporttery_v2', source_type: 'schedule', status: 'stale',
        last_success: '2026-07-14T02:40:00Z', last_failure: null, failures: 0, latency_ms: 381,
      }],
      jobs: [{
        code: 'generate_monthly_review', name: '月报生成', status: 'pending',
        finished_at: null, error: null, schedule: '每月1日 10:00', category: 'review',
      }],
    });

    render(<DataHealthPage />);

    expect(await screen.findByText(/状态已过期/)).toBeInTheDocument();
    expect(screen.getByText(/尚未运行: 尚无记录/)).toBeInTheDocument();
  });

  it('shows a right-aligned legend for every task status light color', async () => {
    render(<DataHealthPage />);

    const legend = await screen.findByTestId('data-health-status-legend');
    expect(legend).toHaveAttribute('aria-label', '状态灯说明');
    expect(legend).toHaveTextContent('绿色：正常/成功');
    expect(legend).toHaveTextContent('黄色：降级/过期');
    expect(legend).toHaveTextContent('红色：失败/异常');
    expect(legend).toHaveTextContent('蓝色：信息/跳过/未运行');
    expect(legend).toHaveTextContent('灰色：停用');
    expect(legend).toHaveStyle({ justifyContent: 'flex-end' });
    expect(legend.querySelectorAll('.fqp-status-dot')).toHaveLength(5);
  });

  it('页面保持打开时自动刷新监控状态', async () => {
    vi.useFakeTimers();

    render(<DataHealthPage />);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(mockPipeline).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(30_000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(mockPipeline).toHaveBeenCalledTimes(1);
    expect(mockHealth).toHaveBeenCalledTimes(2);
    expect(mockCollectionStatus).toHaveBeenCalledTimes(2);
  });

  it('刷新失败后不再把旧的成功记录显示为当前状态', async () => {
    mockCollectionStatus.mockResolvedValueOnce({ items: [{ status: 'ok', records_inserted: 1, records_updated: 0 }] })
      .mockRejectedValueOnce(new Error());
    mockPipeline.mockRejectedValueOnce(new Error());
    render(<DataHealthPage />);
    expect(await screen.findByText('已导入')).toBeVisible();
    expect(screen.getByText(/暂时无法读取数据源和任务/)).toBeVisible();
    await act(async () => { window.dispatchEvent(new Event('focus')); });
    expect(mockCollectionStatus).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '重新检测' }));
    expect(await screen.findByText(/历史采集记录读取失败/)).toBeVisible();
    expect(screen.queryByText('已导入')).toBeNull();
  });

  it('counts overlapping gaps once and separates them from job failures', async () => {
    mockToday.mockResolvedValue({ matches: [{ odds_count: 0, snapshot_time: null }] });
    mockPipeline.mockResolvedValue({ sources: [], jobs: [
      { code: 'feature_snapshot_build', status: 'degraded', category: 'model' },
      { code: 'model_prediction', status: 'not_due', category: 'model' },
    ] });
    render(<DataHealthPage />);
    expect(await screen.findByText('今天开赛 1 场，1 场需核对')).toBeVisible();
    expect(screen.getByText(/1 场没有官方赔率，1 场尚未生成资料/)).toBeVisible();
    expect(screen.getByText('逐场核对资料')).toHaveAttribute('href', '#/analysis?section=features');
    expect(screen.getByText('生成比赛预测')).toBeVisible();
    fireEvent.click(screen.getByLabelText('只看需核对'));
    expect(screen.queryByText('生成比赛预测')).toBeNull();
    expect(screen.getByText('请逐场核对缺少的资料和生成时间。')).toBeVisible();
  });

  it('keeps task results when today cannot be read', async () => {
    mockToday.mockRejectedValueOnce(new Error());
    render(<DataHealthPage />);
    expect(await screen.findByText('今日赛程读取失败，暂时无法判断。')).toBeVisible();
    expect(screen.getByText('官方竞彩赛果 (sporttery.cn)')).toBeVisible();
  });
});
