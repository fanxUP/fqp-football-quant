import GlobalStatusBar from './GlobalStatusBar';
import { StrictMode } from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LiveStatusProvider, useLiveStatus, pipelineSummary } from './LiveStatus';
const api = vi.hoisted(() => ({ health: vi.fn(), ops: { pipeline: vi.fn() }, dashboard: { today: vi.fn() } }));
vi.mock('../../core/apiClient', () => ({ api }));
function ReadStatus() { const { today } = useLiveStatus(); return <><div>{today.data?.businessDate || '未知业务日'}</div><div>{today.data?.kpis[0]?.value ?? '缺失'}</div><div>{today.error}</div></>; }
const summary = { code: 0, data: { kpis: [{ key: 'count', value: 0 }], extras: { business_date: '2026-10-08' }, meta: { source: 'view', updated_at: '2026-10-08T23:00:00+08:00' } } };
describe('shared live evidence', () => {
  beforeEach(() => { vi.clearAllMocks(); api.health.mockResolvedValue({ status: 'ok' }); api.ops.pipeline.mockResolvedValue({ sources: [], jobs: [] }); api.dashboard.today.mockResolvedValue(summary); });
  afterEach(() => { vi.useRealTimers(); });
  it('loads once in StrictMode and gives consumers the same response', async () => {
    render(<StrictMode><LiveStatusProvider><ReadStatus /><ReadStatus /></LiveStatusProvider></StrictMode>);
    await waitFor(() => expect(screen.getAllByText('2026-10-08')).toHaveLength(2));
    expect(api.dashboard.today).toHaveBeenCalledTimes(1); expect(api.health).toHaveBeenCalledTimes(1);
  });
  it('retains valid zero after a refresh failure', async () => {
    vi.useFakeTimers(); render(<LiveStatusProvider><ReadStatus /></LiveStatusProvider>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    api.dashboard.today.mockRejectedValue(new Error('刷新失败'));
    await act(async () => { vi.advanceTimersByTime(30_000); await Promise.resolve(); await Promise.resolve(); });
    expect(screen.getByText('0')).toBeInTheDocument(); expect(screen.getByText('刷新失败')).toBeInTheDocument();
  });
  it('rejects empty dashboard responses without displaying fabricated zeros', async () => {
    api.dashboard.today.mockResolvedValue({ code: 0, data: { empty: true } }); render(<LiveStatusProvider><ReadStatus /></LiveStatusProvider>);
    await screen.findByText('总览数据缺失或格式异常'); expect(screen.getByText('缺失')).toBeInTheDocument();
  });
  it('counts actual reported statuses without treating unobserved jobs as completed', () => {
    expect(pipelineSummary({ jobs: [{ status: 'running' }, { status: 'pending' }, { status: 'stale' }], sources: [{ status: 'degraded' }] })).toEqual({ running: 1, alerts: 2 });
  });
  it('counts sales-window Sporttery alerts once and ignores raw Sporttery job failures', () => {
    const value = {
      jobs: [{ code: 'official_schedule', status: 'failed' }, { code: 'model_prediction', status: 'failed' }],
      sources: [{ name: 'sporttery', source_type: 'schedule', status: 'error' }],
    };
    expect(pipelineSummary({ ...value, collection_alerts: [] })).toEqual({ running: 0, alerts: 1 });
    expect(pipelineSummary({ ...value, collection_alerts: [{ code: 'schedule' }] })).toEqual({ running: 0, alerts: 2 });
  });
});

describe('global status bar', () => {
  beforeEach(() => {
    api.health.mockResolvedValue({ status: 'ok' });
    api.ops.pipeline.mockResolvedValue({ jobs: [], sources: [] });
    api.dashboard.today.mockResolvedValue({ data: { ...summary.data, kpis: [{ key: 'predicted_match_count', value: 0 }] } });
  });
  afterEach(() => { vi.useRealTimers(); });
  const show = () => render(<LiveStatusProvider><GlobalStatusBar /></LiveStatusProvider>);

  it('distinguishes zero predictions from missing monitoring records', async () => {
    show();
    expect(await screen.findByText(/已预测 0 场/)).toHaveAttribute('href', '#/analysis?section=pre_match');
    expect(screen.getByText(/暂无记录/)).toHaveAttribute('href', '#/data-health');
    expect(screen.queryByText(/暂无告警/)).toBeNull();
  });

  it('retries failed reads and separates monitoring from connectivity', async () => {
    api.ops.pipeline.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ jobs: [{ status: 'running' }, { status: 'failed' }], sources: [] });
    api.dashboard.today.mockResolvedValue(summary);
    show();
    await screen.findByRole("link", { name: /数据与任务.*读取失败/ });
    expect(screen.getByText(/预测场数未知/)).toBeInTheDocument();
    await act(async () => { screen.getByRole('button', { name: '重新检测' }).click(); });
    expect(screen.getByText(/1 条告警/)).toBeInTheDocument();
    expect(screen.getByText('服务已连接')).toBeInTheDocument();
    screen.getByText('状态详情').click();
    expect(screen.getByText(/运行中的任务 · 1/)).toHaveAttribute('href', '#/agents');
    expect(screen.getByText(/总览来源 · view/)).toBeVisible();
  });

  it('marks previous counts when both refreshes fail', async () => {
    vi.useFakeTimers();
    api.ops.pipeline.mockResolvedValueOnce({ jobs: [{ status: 'success' }], sources: [] });
    show();
    await act(async () => { await Promise.resolve(); });
    api.dashboard.today.mockRejectedValueOnce(new Error('offline')).mockRejectedValueOnce(new Error('offline'));
    api.ops.pipeline.mockRejectedValueOnce(new Error('offline'));
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(screen.getAllByText(/显示上次结果/).length).toBeGreaterThanOrEqual(2);
  });
});
