import { useState } from 'react';
import { api } from '../core/apiClient';
import { parseDetail, referenceRows } from '../features/command-center/execution';
import { agentLabel, statusLabel } from '../shared/constants';
import { formatTimestamp } from '../shared/utils';
import useBackgroundRefresh from '../shared/hooks/useBackgroundRefresh';
import Card from '../shared/components/Card';
import StatusBadge from '../shared/components/StatusBadge';
import ReadEvidenceStatus from './ReadEvidenceStatus';
import useManualEvidence from './useManualEvidence';

const fields: Record<string, string> = {
  predictions: '预测条数', matches_processed: '处理场次', snapshots: '快照数', votes: '投票数',
  inserted: '新增', updated: '更新', skipped: '跳过', errors: '错误数', collected: '采集',
  settled: '结算', features_built: '生成特征数', count: '数量', match_id: '比赛编号',
  model_version_id: '模型版本编号', feature_snapshot_id: '赛前资料编号', odds_snapshot_id: '赔率快照编号',
  snapshot_id: '快照编号', prediction_id: '预测编号', ticket_id: '票单编号', backtest_run_id: '回测编号',
  status: '状态', dependencies: '依赖任务', dry_run: '试运行',
};

function JobResult({ id }: { id: number }) {
  const resource = useManualEvidence(async () => parseDetail(await api.executions.detail(id), id));
  const job = resource.data;
  useBackgroundRefresh(resource.refresh, 30_000, !job?.finished_at);
  const rows = referenceRows(job?.output_refs ?? {});
  return <div className="agent-result">
    <ReadEvidenceStatus resource={resource} label="刷新执行结果" />
    {job && <>
      <p>执行 #{id} · {statusLabel(job.status)} · 重试 {job.retry_count} 次{job.finished_at && ` · 结束于 ${formatTimestamp(job.finished_at)}`}</p>
      {rows.length ? <ul>{rows.map(({ key, value }) => {
        const field = key.split('.').pop()!;
        const label = fields[field] ?? (field.endsWith('_ids') ? fields[field.slice(0, -1)] : undefined);
        const display = field === 'dry_run' ? (value === 'true' ? '是' : '否') : field === 'status' ? statusLabel(value) : value;
        return <li key={key}>{label ?? key} · <b>{display}</b></li>;
      })}</ul> : <p>没有可展示的产出记录，无法判断实际生成了多少数据。</p>}
      {job.has_error && <p>本次执行记录了错误。如需排查，请用执行编号 #{id} 核对服务器日志。</p>}
    </>}
  </div>;
}

export default function JobHistory({ filter, onChange }: { filter: string; onChange: (value: string) => void }) {
  return <>
    <select className="fqp-select" aria-label="执行状态" value={filter} onChange={event => onChange(event.target.value)}>
      <option value="">全部执行状态</option>
      <option value="running">运行中</option>
      <option value="failed">失败</option>
      <option value="success">成功</option>
      <option value="skipped">已跳过</option>
    </select>
    <p>按创建时间从新到旧，最多显示 100 条。{filter === 'failed' && '这里包括 24 小时以前的失败。切回全部状态，核对同一任务后来是否成功。'}</p>
    <JobList key={filter} filter={filter} />
  </>;
}

function JobList({ filter }: { filter: string }) {
  const [selected, setSelected] = useState<number | null>(null);
  const resource = useManualEvidence(async () => {
    const { jobs } = await api.agentOperations.jobs(filter);
    if (!Array.isArray(jobs)) throw new Error('执行记录响应格式不正确');
    return jobs;
  });
  useBackgroundRefresh(resource.refresh);
  return <>
    <ReadEvidenceStatus resource={resource} label="刷新任务执行" note="页面可见时每 30 秒刷新" />
    {resource.data?.length === 0 && <p>暂无符合条件的执行记录</p>}
    {resource.data?.map(job => <Card className="agent-run" key={job.id}>
      <div>
        <StatusBadge status={job.status === 'failed' ? 'error' : job.status === 'success' ? 'ok' : 'info'} label={statusLabel(job.status)} />
        <strong>{job.job_name}</strong>
        <button className="fqp-btn" aria-expanded={selected === job.id} onClick={() => setSelected(selected === job.id ? null : job.id)}>
          {selected === job.id ? '收起结果' : '查看结果'}
        </button>
      </div>
      <small><span>{job.job_code}</span> · {agentLabel(job.owner_agent)} · {job.started_at ? `开始于 ${formatTimestamp(job.started_at)}` : '未记录开始时间'}
        {job.duration_ms != null && <> · 耗时 <span>{(job.duration_ms / 1000).toFixed(1)}s</span></>}</small>
      {job.status === 'failed' && <p>先核对后续执行和<a href="#/data-health">数据监控</a>，确认数据是否仍缺失，避免重复运行。</p>}
      {selected === job.id && <JobResult id={job.id} />}
    </Card>)}
  </>;
}
