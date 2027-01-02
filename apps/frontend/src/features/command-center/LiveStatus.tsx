import { createContext, useContext, useRef, type ReactNode } from 'react';
import { api } from '../../core/apiClient';
import type { DashboardTodayKpi, SportterySalesWindow } from '../../core/types';
import useReadOnlyResource from './useReadOnlyResource';

export interface TodaySummary {
  kpis: DashboardTodayKpi[];
  sales?: SportterySalesWindow;
  businessDate: string;
  source: string;
  responseTime: string | null;
}
export interface PipelineSummary { running: number | null; alerts: number | null }
export function pipelineSummary(value: Record<string, unknown>): PipelineSummary {
  if (!Array.isArray(value.jobs) || !Array.isArray(value.sources)) throw new Error('任务状态数据格式异常');
  const collectionAlerts = Array.isArray(value.collection_alerts) ? value.collection_alerts : null;
  const jobs = collectionAlerts
    ? value.jobs.filter(row => row.code !== 'official_schedule' && row.code !== 'official_odds_snapshot')
    : value.jobs;
  const sources = collectionAlerts
    ? value.sources.filter(row => !(['sporttery', 'sporttery_v2'].includes(row.name)
      && ['schedule', 'odds'].includes(row.source_type)))
    : value.sources;
  return {
    running: value.jobs.length ? value.jobs.filter(row => row.status === 'running').length : null,
    alerts: !value.jobs.length && !value.sources.length && !collectionAlerts?.length ? null : (collectionAlerts?.length ?? 0)
      + [...jobs, ...sources].filter(row => ['failed', 'error', 'degraded', 'stale', 'unavailable'].includes(row.status)).length,
  };
}
async function fetchToday(): Promise<TodaySummary> {
  const value = await api.dashboard.today();
  const data = value.data;
  if (value.code !== undefined && value.code !== 0) throw new Error('总览接口返回异常');
  if (!data || data.empty || !Array.isArray(data.kpis) || data.kpis.some(row => !row.key || !Number.isFinite(row.value))) {
    throw new Error('总览数据缺失或格式异常');
  }
  return { sales: data.extras?.sales_window as SportterySalesWindow | undefined, kpis: data.kpis, businessDate: String(data.extras?.business_date ?? ''), source: data.meta?.source ?? '未提供', responseTime: data.meta?.updated_at ?? null };
}
function useLiveResources() {
  const previous = useRef<(PipelineSummary & { snapshot: Record<string, unknown> }) | null>(null);
  async function loadPipeline(manual: boolean) {
    const revision = previous.current?.snapshot.revision;
    const snapshot = await api.ops.pipeline(typeof revision === 'string' ? revision : 'initial', manual);
    if (snapshot.unchanged === true) {
      if (!previous.current || typeof revision !== 'string' || snapshot.revision !== revision) {
        throw new Error('任务状态版本不符');
      }
      return previous.current;
    }
    previous.current = { ...pipelineSummary(snapshot), snapshot };
    return previous.current;
  }
  return {
    today: useReadOnlyResource(fetchToday),
    health: useReadOnlyResource(api.health),
    pipeline: useReadOnlyResource(loadPipeline, 60_000),
  };
}
type LiveResources = ReturnType<typeof useLiveResources>;
const Context = createContext<LiveResources | null>(null);
export function LiveStatusProvider({ children }: { children: ReactNode }) {
  const state = useLiveResources();
  return <Context.Provider value={state}>{children}</Context.Provider>;
}
export function useLiveStatus() {
  const value = useContext(Context);
  if (!value) throw new Error('LiveStatusProvider is required');
  return value;
}
