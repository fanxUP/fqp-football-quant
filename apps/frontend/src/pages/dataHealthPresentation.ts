import type { SportteryCollectionIssue } from '../core/types';
import { formatTimestamp } from '../shared/utils';

export interface PipelineSource {
  name: string;
  source_type: string;
  status: string;
  last_success: string | null;
  last_failure: string | null;
  failures: number;
  latency_ms: number;
}

export interface PipelineJob {
  code: string;
  name: string;
  status: string;
  finished_at: string | null;
  error: string | null;
  detail?: string | null;
  schedule: string;
  category: 'official' | 'model' | 'review';
}

export interface PipelineStatus {
  sources: PipelineSource[];
  jobs: PipelineJob[];
  collection_alerts?: SportteryCollectionIssue[];
}

export interface DataHealthRow {
  key: string;
  name: string;
  type: 'official' | 'supplemental' | 'model' | 'review';
  status: 'ok' | 'warning' | 'error' | 'info';
  detail: string;
  guidance?: string;
}

const SOURCE_NAMES: Record<string, string> = {
  'sporttery:results': '官方竞彩赛果 (sporttery.cn)',
  'sporttery:odds': '官方竞彩赔率 (sporttery.cn)',
  'sporttery:schedule': '官方竞彩赛程 (sporttery.cn)',
  'sporttery_v2:schedule': '官方竞彩赛程 (sporttery.cn)',
  'sporttery:traditional_lottery': '传统足彩 (sporttery.cn)',
};

export function formatPipelineTime(value: string | null): string {
  if (!value) return '尚无记录';
  return formatTimestamp(value);
}

function sourceRow(source: PipelineSource): DataHealthRow {
  const sourceKey = `${source.name}:${source.source_type}`;
  const isSupplemental = source.source_type === 'supplemental';
  const isHealthy = source.status === 'ok';
  const isStale = source.status === 'stale';
  const eventTime = isHealthy ? source.last_success : source.last_failure;
  return {
    key: `source:${sourceKey}`,
    name: SOURCE_NAMES[sourceKey] ?? `${source.name} · ${source.source_type}`,
    type: isSupplemental ? 'supplemental' : 'official',
    status: isHealthy ? 'ok' : (isStale || isSupplemental ? 'warning' : 'error'),
    guidance: isHealthy ? undefined : source.source_type === 'results'
      ? '赛果可能尚未更新，请核对比分后再复盘。'
      : source.source_type === 'odds' ? '请核对比赛详情里的赔率更新时间。'
      : source.source_type === 'schedule' ? '赛程可能有遗漏，请核对比赛和开赛时间。' : undefined,
    detail: source.status === 'unknown' ? '状态未知，请稍后重新检测。' : isStale
      ? `状态已过期: 最近成功 ${formatPipelineTime(source.last_success)} · 请检查调度服务`
      : isHealthy
      ? `最近成功: ${formatPipelineTime(eventTime)} · 延迟 ${source.latency_ms}ms`
      : `最近失败: ${formatPipelineTime(eventTime)} · 累计失败 ${source.failures} 次`,
  };
}

const jobHelp: Record<string, [string, string]> = {
  official_schedule: ['更新竞彩赛程', '请先核对今天有哪些比赛、开赛时间是否有变化。'],
  official_odds_snapshot: ['记录竞彩赔率', '赔率可能没有更新，请在比赛详情中查看记录时间。'],
  feature_snapshot_build: ['整理赛前资料', '请逐场核对缺少的资料和生成时间。'],
  model_prediction: ['生成比赛预测', '部分比赛可能没有新预测，请在比赛详情中核对预测时间。'],
  recommendation_candidate: ['筛选推荐选项', '今日推荐可能尚未更新，请核对推荐时间。'],
  settle_finished_matches: ['更新赛果', '请核对最终比分，结算可能延迟。'],
  settle_tickets: ['结算票单', '部分票单可能仍待结算，请稍后查看票单记录。'],
};

function jobRow(job: PipelineJob): DataHealthRow {
  const statusMap: Record<string, DataHealthRow['status']> = {
    success: 'ok',
    failed: 'error',
    running: 'info',
    skipped: 'info',
    policy_skipped: 'info',
    recovering: 'info',
    not_due: 'info',
    stale: 'warning',
    degraded: 'warning',
    pending: 'info',
  };
  const statusLabel: Record<string, string> = {
    success: '最近成功',
    failed: '最近失败',
    running: '正在执行',
    skipped: '按策略跳过',
    policy_skipped: '按策略跳过',
    recovering: '启动恢复中',
    not_due: '当前周期未到期',
    stale: '状态已过期',
    degraded: '数据降级',
    pending: '尚未运行',
  };
  const status = statusMap[job.status] ?? 'warning';
  const help = jobHelp[job.code];
  return {
    key: `job:${job.code}`,
    name: help?.[0] ?? job.name,
    guidance: status === 'error' || status === 'warning' ? help?.[1] : undefined,
    type: job.category,
    status,
    detail: `${statusLabel[job.status] ?? '状态未知'}: ${formatPipelineTime(job.finished_at)} · ${job.schedule}${job.detail ? ` · ${job.detail}` : ''}`,
  };
}

export function buildDataHealthRows(pipeline: PipelineStatus | null): DataHealthRow[] {
  if (!pipeline) return [];
  return [...pipeline.sources.map(sourceRow), ...pipeline.jobs.map(jobRow)];
}
