import { useLiveStatus } from '../features/command-center/LiveStatus';
import EnglishBackfill from "./EnglishBackfill";
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../core/apiClient';
import { ApiError, type TodayMatch, type OfficialCollectionStatus } from '../core/types';
import PageHeader from '../shared/components/PageHeader';
import Card from '../shared/components/Card';
import StatusBadge from '../shared/components/StatusBadge';
import Skeleton from '../shared/components/Skeleton';
import useBackgroundRefresh from '../shared/hooks/useBackgroundRefresh';
import { buildDataHealthRows, formatPipelineTime, type PipelineStatus } from './dataHealthPresentation';

import MonitoringOverview from './MonitoringOverview';

interface HealthStatus {
  service: string;
  status: 'ok' | 'warning' | 'error';
  detail: string;
  lastCheck: string;
}

interface Stage8Metrics {
  official_collection_rate: number | null;
  odds_missing_rate: number | null;
  backup_success: boolean | null;
  evidence_chain_completeness: number | null;
  data_contamination_count: number | null;
}

interface OpsHealth {
  status: string;
  snapshot_date: string | null;
  snapshot_time: string | null;
  metrics: Stage8Metrics;
  services: {
    scheduler: boolean | null;
    worker: boolean | null;
    api: boolean | null;
    db: boolean | null;
  } | null;
  disk_usage_pct: number | null;
  notes: string | null;
}

const STAGE8_TARGETS: Record<string, { label: string; target: string; pass: (v: number | boolean | null) => boolean }> = {
  official_collection_rate: { label: '官方采集成功率', target: '≥ 98%', pass: (v) => typeof v === 'number' && v >= 0.98 },
  odds_missing_rate: { label: '赔率快照缺失率', target: '≤ 2%', pass: (v) => typeof v === 'number' && v <= 0.02 },
  backup_success: { label: '备份结果', target: '应成功', pass: (v) => v === true },
  evidence_chain_completeness: { label: '证据链完整率', target: '= 100%', pass: (v) => typeof v === 'number' && v >= 1.0 },
  data_contamination_count: { label: '数据污染', target: '= 0', pass: (v) => typeof v === 'number' && v === 0 },
};

const STATUS_DOT_LEGEND = [
  { status: 'ok', label: '绿色：正常/成功' },
  { status: 'warning', label: '黄色：降级/过期' },
  { status: 'error', label: '红色：失败/异常' },
  { status: 'info', label: '蓝色：信息/跳过/未运行' },
  { status: 'disabled', label: '灰色：停用' },
] as const;

export default function DataHealthPage() {
  const [matches, setMatches] = useState<TodayMatch[] | null>(null);
  const [filterProblems, setFilterProblems] = useState<boolean | null>(null);
  const live = useLiveStatus();
  const basic = live.health.error ? null : live.health.data;
  const health: HealthStatus | null = basic ? {
    service: basic.service || 'fqp',
    status: basic.status === 'ok' ? 'ok' : 'error',
    detail: basic.status === 'ok' ? '后端服务正常响应' : `状态: ${basic.status}`,
    lastCheck: formatPipelineTime(new Date(live.health.receivedAt!).toISOString()),
  } : null;
  const [opsHealth, setOpsHealth] = useState<OpsHealth | null>(null);
  const [opsStatus, setOpsStatus] = useState<string | null>(null);
  const pipeline = live.pipeline.error ? null : (live.pipeline.data?.snapshot as unknown as PipelineStatus | undefined) ?? null;
  const [officialCollection, setOfficialCollection] = useState<OfficialCollectionStatus[] | null>(null);
  const [officialCollectionError, setOfficialCollectionError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const latestRequest = useRef(0);
  const fetchHealth = useCallback(async (showLoading = true) => {
    const request = ++latestRequest.current;
    if (showLoading) {
      setLoading(true);
      setError(null);
    }
    try {
      const [today, ops, collection] = await Promise.all([
        api.matches.today().catch(() => null),
        api.ops.health().catch(() => null),
        api.official.collectionStatus({ limit: 8 }).catch(() => null),
      ]);
      if (request !== latestRequest.current) return;
      setMatches(today?.matches ?? null);
      const snapshot = ops as unknown as OpsHealth | null;
      setOpsStatus(snapshot?.status ?? null);
      setOpsHealth(snapshot?.metrics && snapshot.status !== 'no_data' ? snapshot : null);
      setOfficialCollection(collection?.items ?? null);
      setOfficialCollectionError(collection ? null : '官方采集记录暂时无法读取');
      setError(null);
    } catch (e) {
      if (request !== latestRequest.current) return;
      setMatches(null);
      setOpsHealth(null);
      setOpsStatus(null);
      setOfficialCollection(null);
      setOfficialCollectionError('官方采集记录暂时无法读取');
      setError(e instanceof ApiError ? e.message : '检测失败');
    } finally {
      if (request === latestRequest.current) setLoading(false);
    }
  }, []);

  useEffect(() => { void fetchHealth(); }, [fetchHealth]);
  useBackgroundRefresh(() => fetchHealth(false));

  if (loading || live.health.loading || live.pipeline.loading) return (
    <div>
      <PageHeader title="系统监控" />
      <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
        <Skeleton variant="card" height={56} />
        <Skeleton variant="card" height={200} />
        <Skeleton variant="card" height={160} />
        <Skeleton variant="table-row" count={12} />
      </div>
    </div>
  );

  const priority = { error: 0, warning: 1, info: 2, ok: 3 };
  const sources = buildDataHealthRows(pipeline).sort((a, b) => priority[a.status] - priority[b.status]);
  const problems = sources.filter(row => row.status === 'error' || row.status === 'warning');

  const onlyProblems = filterProblems ?? (sources.length > 10 && problems.length > 0);
  const stage8Passes = opsHealth?.metrics
    ? Object.entries(STAGE8_TARGETS).filter(([key, cfg]) => {
        const val = opsHealth.metrics[key as keyof Stage8Metrics];
        return cfg.pass(val);
      }).length
    : 0;
  const stage8Total = Object.keys(STAGE8_TARGETS).length;
  const latestOfficialCollection = officialCollection?.[0] ?? null;
  const guidance = [
    !matches && '今日赛程读取失败，请重新检测。',
    !opsHealth && '缺少运行指标，暂时无法判断备份是否成功。',
    opsHealth?.metrics.backup_success === false && '备份失败，请检查备份任务和存储空间。',
    !pipeline && '暂时无法读取数据源和任务，请重新检测。',
    pipeline && !sources.length && '尚无数据源或任务记录，请等待首次运行。',
    problems.length > 0 && `${problems.length} 项数据源或任务需核对，请查看下方列表。`,
    officialCollectionError && '历史采集记录读取失败，请重新检测。',
    latestOfficialCollection?.status === 'blocked' && '官方历史赛果采集受阻，请核对赛果后再复盘。',
    latestOfficialCollection?.status === 'partial' && '部分历史记录尚未匹配，请核对比赛和日期。',
    latestOfficialCollection && !['ok', 'blocked', 'partial'].includes(latestOfficialCollection.status) && '官方历史采集未成功，请检查最近的采集记录。',
    opsHealth && stage8Passes < stage8Total && '部分运行指标未达标或缺少数据，请展开运行指标查看。',
    opsHealth?.services && Object.values(opsHealth.services).includes(false) && '部分服务异常，请展开运行指标查看服务状态。',
  ].filter((item): item is string => typeof item === 'string');
  const overallHealth = (() => {
    if (health?.status !== 'ok') return { status: 'error' as const, label: '无法确认服务正常', detail: '请检查网络和后端服务，再重新检测。' };
    if (opsStatus === 'critical') {
      return { status: 'error' as const, label: '系统运行异常', detail: opsHealth?.notes || '关键运行指标异常' };
    }
    if (opsStatus === 'degraded') {
      return { status: 'warning' as const, label: '系统运行降级', detail: opsHealth?.notes || '部分运行指标未达标' };
    }
    if (opsStatus === 'no_data') {
      return { status: 'warning' as const, label: '监控数据不足', detail: '服务已连接，尚未收到运行报告。' };
    }
    if (guidance.length || pipeline?.collection_alerts?.length || opsStatus !== 'healthy') {
      return { status: 'warning' as const, label: '有项目需要核对', detail: '服务可连接，请查看下方提示。' };
    }
    return { status: 'ok' as const, label: '系统运行正常', detail: '已检测的服务和任务未报告异常。' };
  })();
  const officialCollectionBadge = officialCollectionError
    ? { status: 'warning' as const, label: '读取失败' }
    : latestOfficialCollection?.status === 'ok'
    ? { status: 'ok' as const, label: '已导入' }
    : latestOfficialCollection?.status === 'partial'
    ? { status: 'warning' as const, label: '部分待匹配' }
    : latestOfficialCollection?.status === 'blocked'
    ? { status: 'warning' as const, label: '需本地导入' }
    : latestOfficialCollection
    ? { status: 'error' as const, label: '需处理' }
    : { status: 'info' as const, label: '暂无记录' };
  const statusDotLegend = (
    <div
      data-testid="data-health-status-legend"
      aria-label="状态灯说明"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'flex-end',
        flexWrap: 'wrap',
        gap: '6px 14px',
        maxWidth: '100%',
        minWidth: 0,
        fontSize: '11px',
        color: 'var(--fqp-text-muted)',
        textAlign: 'right',
      }}
    >
      {STATUS_DOT_LEGEND.map(({ status, label }) => (
        <span key={status} style={{ display: 'inline-flex', alignItems: 'center', whiteSpace: 'nowrap' }}>
          <span className={`fqp-status-dot fqp-status-dot-${status}`} aria-hidden="true" />
          <span>{label}</span>
        </span>
      ))}
    </div>
  );

  return (
    <div>
      <PageHeader title="系统监控" subtitle="页面可见时每 30 秒检查一次。检测只读取状态，不会重新采集数据。"
        actions={<button type="button" className="fqp-btn" onClick={() => { void live.health.refresh(); void live.pipeline.refresh(); void fetchHealth(); }}>重新检测</button>} />
      <Card style={{ marginBottom: 20 }}>
        <div role="status" style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
          <StatusBadge status={overallHealth.status} label={overallHealth.label} dot />
          <span>{overallHealth.detail}</span>
          {health && <span style={{ marginLeft: 'auto', fontSize: 12 }}>最近检测 {health.lastCheck}（北京时间）</span>}
        </div>
        {guidance.length > 0 && <ul className="settings-help">{guidance.map(item => <li key={item}>{item}</li>)}</ul>}
      </Card>

      <EnglishBackfill />
      <MonitoringOverview matches={matches} />

      {!!pipeline?.collection_alerts?.length && (
        <Card title="体彩采集告警" style={{ marginBottom: 20 }}>
          <ul role="alert">
            {pipeline.collection_alerts.map(alert => <li key={alert.code}>{alert.message}</li>)}
          </ul>
        </Card>
      )}

      <Card
        title="官方历史数据采集"
        action={<StatusBadge status={officialCollectionBadge.status} label={officialCollectionBadge.label} dot />}
        style={{ marginBottom: '20px' }}
      >
        {officialCollectionError ? (
          <div style={{ fontSize: '13px', color: 'var(--fqp-text-muted)' }}>
            采集状态暂时不可读取：{officialCollectionError}
          </div>
        ) : latestOfficialCollection?.status === 'blocked' ? (
          <div>
            <div style={{ fontSize: '13px', fontWeight: 600, marginBottom: '6px' }}>
              体彩官方结果暂不可自动读取
            </div>
            <div style={{ fontSize: '13px', color: 'var(--fqp-text-muted)', lineHeight: 1.6 }}>
              系统不会使用第三方赛果替代体彩官方结果；可稍后重试自动采集，或在浏览器保存体彩官网 HTML 或 HAR 文件后再本地导入。
            </div>
          </div>
        ) : latestOfficialCollection ? (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '16px', fontSize: '13px', color: 'var(--fqp-text-muted)' }}>
            <span>日期：{latestOfficialCollection.business_date}</span>
            <span>类型：{latestOfficialCollection.crawl_type}</span>
            <span>发现：{latestOfficialCollection.records_found}</span>
            <span>写入：{latestOfficialCollection.records_inserted + latestOfficialCollection.records_updated}</span>
            {latestOfficialCollection.source_artifact_path && <span>来源：本地导入文件</span>}
          </div>
        ) : (
          <div style={{ fontSize: '13px', color: 'var(--fqp-text-muted)' }}>
            暂无官方历史数据采集记录；首次采集或导入后会在这里留下可追溯状态。
          </div>
        )}
      </Card>

      <Card title="数据源与任务状态" style={{ marginBottom: 20 }}>
        {error && <p role="alert">{error}</p>}
        {!sources.length ? <span>{pipeline ? '尚无记录' : '读取失败'}</span> : <>
          <div className="monitor-filter">
            <strong>共 {sources.length} 项 · {problems.length} 项需核对</strong>
            <label><input type="checkbox" checked={onlyProblems}
              onChange={event => setFilterProblems(event.target.checked)} />只看需核对</label>
          </div>
          {onlyProblems && !problems.length && <p>当前列表没有报告异常或过期。未运行和按计划跳过的任务可在全部列表中查看。</p>}
          {(onlyProblems ? problems : sources).map(src => (
            <article key={src.key} className="monitor-row">
              <div>
                <span className={`fqp-status-dot fqp-status-dot-${src.status}`} aria-hidden="true" />
                <strong>{src.name}</strong>
                <small> · {src.key.startsWith('source:') ? '数据源'
                  : src.type === 'model' ? '模型' : src.type === 'review' ? '复盘与维护' : '采集与处理'}</small>
              </div>
              {src.guidance && <span>{src.guidance}</span>}
              <small>{src.detail}</small>
            </article>
          ))}
          <details><summary>状态灯说明</summary>{statusDotLegend}</details>
        </>}
      </Card>
      <details style={{ marginTop: 20 }}>
        <summary style={{ cursor: 'pointer', padding: '12px 0' }}>运行指标与服务信息{opsHealth ? ` · ${stage8Passes}/${stage8Total} 项达标` : ' · 暂无运行指标'}</summary>
      {/* Stage 8: Operational Health KPIs */}
      {opsHealth && (
        <Card
          title={`运行指标达标项 (${stage8Passes}/${stage8Total})`}
          style={{ marginBottom: '20px' }}
        >
          {/* Overall status banner */}
          <div
            style={{
              marginBottom: '16px',
              padding: '10px 14px',
              borderRadius: 'var(--fqp-radius-sm)',
              background:
                opsHealth.status === 'healthy'
                  ? 'rgba(0,255,136,0.08)'
                  : opsHealth.status === 'critical'
                  ? 'rgba(255,42,61,0.1)'
                  : 'rgba(255,193,7,0.08)',
              borderLeft: `3px solid ${
                opsHealth.status === 'healthy'
                  ? 'var(--fqp-green-neon)'
                  : opsHealth.status === 'critical'
                  ? 'var(--fqp-red-neon)'
                  : 'var(--fqp-yellow)'
              }`,
              fontSize: '13px',
            }}
          >
            <strong>
              {stage8Passes} 项达标，缺少数据的项目显示为「—」
            </strong>
            {opsHealth.notes && (
              <span style={{ marginLeft: '12px', color: 'var(--fqp-text-muted)' }}>
                {opsHealth.notes}
              </span>
            )}
            {opsHealth.snapshot_time && (
              <span style={{ float: 'right', fontSize: '11px', color: 'var(--fqp-text-muted)' }}>
                快照: {formatPipelineTime(opsHealth.snapshot_time)}
              </span>
            )}
          </div>

          {/* KPI grid — staggered entrance */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))', gap: '12px' }}>
            {Object.entries(STAGE8_TARGETS).map(([key, cfg], i) => {
              const val = opsHealth.metrics[key as keyof Stage8Metrics];
              const passing = cfg.pass(val);
              let displayVal = '—';
              if (typeof val === 'number') {
                if (key === 'data_contamination_count') {
                  displayVal = String(val);
                } else {
                  displayVal = (val * 100).toFixed(1) + '%';
                }
              } else if (typeof val === 'boolean') {
                displayVal = val ? '成功' : '失败';
              }
              return (
                <div
                  key={key}
                  style={{
                    padding: '12px',
                    background: 'var(--fqp-panel-overlay)',
                    borderRadius: 'var(--fqp-radius-sm)',
                    border: `1px solid ${val == null ? 'var(--fqp-border)' : passing ? 'rgba(0,255,136,0.2)' : 'rgba(255,42,61,0.2)'}`,
                    animation: 'fqpPopIn 0.35s ease both',
                    animationDelay: `${i * 60}ms`,
                  }}
                >
                  <div style={{ fontSize: '12px', color: 'var(--fqp-text-muted)', marginBottom: '4px' }}>
                    {cfg.label}
                    <span style={{ marginLeft: '6px', fontSize: '10px', opacity: 0.6 }}>{cfg.target}</span>
                  </div>
                  <div
                    style={{
                      fontSize: '20px',
                      fontWeight: 600,
                      color: val == null ? 'var(--fqp-text-muted)' : passing ? 'var(--fqp-green-neon)' : 'var(--fqp-red-neon)',
                    }}
                  >
                    {displayVal}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Service status + disk */}
          {opsHealth.services && (
            <div style={{ marginTop: '16px', display: 'flex', gap: '24px', flexWrap: 'wrap', fontSize: '12px' }}>
              {Object.entries(opsHealth.services).map(([svc, ok]) => (
                <span key={svc}>
                  <span
                    className={`fqp-status-dot fqp-status-dot-${ok == null ? 'info' : ok ? 'ok' : 'error'}`}
                    style={{ display: 'inline-block', marginRight: '4px' }}
                  />
                  {svc} {ok == null ? '未知' : ok ? '正常' : '异常'}
                </span>
              ))}
              {opsHealth.disk_usage_pct != null && (
                <span style={{ color: 'var(--fqp-text-muted)', marginLeft: 'auto' }}>
                  磁盘: {opsHealth.disk_usage_pct}%
                </span>
              )}
            </div>
          )}
        </Card>
      )}

      {/* Info card */}
      <Card title="服务信息" style={{ marginBottom: '20px' }}>
        <div style={{ display: 'flex', gap: '32px', flexWrap: 'wrap' }}>
          <div>
            <div className="fqp-label">Service Name</div>
            <div>{health?.service || '—'}</div>
          </div>
          <div>
            <div className="fqp-label">Frontend Version</div>
            <div>Phase 8 — Red-Black Tech</div>
          </div>
          <div>
            <div className="fqp-label">Configuration Mode</div>
            <div>Local Service Stack — PostgreSQL</div>
          </div>
          <div>
            <div className="fqp-label">调度任务</div>
            <div>{pipeline?.jobs.length ?? 0} 个已记录任务</div>
          </div>
        </div>
      </Card>

      </details>
    </div>
  );
}
