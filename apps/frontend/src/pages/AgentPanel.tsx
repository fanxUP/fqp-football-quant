import { useState } from 'react';
import PageHeader from '../shared/components/PageHeader';
import Card from '../shared/components/Card';
import DataTable, { type Column } from '../shared/components/DataTable';
import { api } from '../core/apiClient';
import type { StaleJob } from '../core/types';
import useManualEvidence from './useManualEvidence';
import useBackgroundRefresh from '../shared/hooks/useBackgroundRefresh';
import ReadEvidenceStatus from './ReadEvidenceStatus';
import './BusinessEvidence.css';
import JobHistory from './JobHistory';
import './AgentPanel.css';
import { agentLabel } from '../shared/constants';
import { formatTimestamp } from '../shared/utils';

type TabKey = 'jobs' | 'stale';

function useAgentRead<T>(fetcher: () => Promise<T>) {
  const resource = useManualEvidence(fetcher);
  useBackgroundRefresh(resource.refresh);
  return resource;
}

function checkedList<T>(rows: T[], label: string): T[] {
  if (!Array.isArray(rows)) throw new Error(`${label}响应格式不正确`);
  return rows;
}

function AgentTable<T extends { id: number }>({ resource, columns, label, emptyText }: {
  resource: ReturnType<typeof useAgentRead<T[]>>; columns: Column<T>[]; label: string; emptyText: string;
}) {
  return <>
    <ReadEvidenceStatus resource={resource} label={label} note="可见页面每 30 秒刷新" />
    {(resource.data !== null || resource.loading) && <Card style={{ padding: 0, overflow: 'hidden' }}>
      <DataTable columns={columns} rows={resource.data ?? []} loading={resource.loading && resource.data === null} emptyText={emptyText} rowKey={row => row.id} />
    </Card>}
  </>;
}

export default function AgentPanel() {
  const [activeTab, setActiveTab] = useState<TabKey>('jobs');
  const [filter, setFilter] = useState('');
  const choose = (tab: TabKey, status = '') => {
    setFilter(status);
    setActiveTab(tab);
  };
  const overview = useAgentRead(async () => {
    const { summary, scheduler } = await api.agentOperations.summary();
    if (!summary || !scheduler ||
        [summary.running_jobs, summary.stale_jobs,
          summary.failed_jobs_24h].some(value => !Number.isSafeInteger(value) || value < 0) ||
        typeof scheduler.running !== 'boolean') throw new Error('代理概览响应格式不正确');
    return { summary, scheduler };
  });
  const summary = overview.data?.summary;
  const scheduler = overview.data?.scheduler;

  return (
    <div className="be-page">
      <PageHeader title="AI 任务监控" subtitle="查看定时服务心跳、执行结果和超时记录。" />
      <ReadEvidenceStatus resource={overview} label="刷新代理概览" note="可见页面每 30 秒刷新" />
      {summary && <Card className="agent-summary">
        <strong>定时服务 · <span>{scheduler?.running ? '在线' : '离线'}</span></strong>
        <small>{scheduler?.heartbeat_at ? `上次心跳 ${formatTimestamp(scheduler.heartbeat_at)}` : '暂无心跳记录'}</small>
        {!scheduler?.running && <p>请先检查本机定时服务。标为运行中的记录可能还没更新。</p>}
        <div className="agent-links">
          <button onClick={() => choose('jobs', 'running')}>运行中的定时任务 <b>{summary.running_jobs}</b></button>
          <button onClick={() => choose('jobs', 'failed')}>近 24 小时失败 <b>{summary.failed_jobs_24h} 次</b></button>
          <button onClick={() => choose('stale')}>运行超过 30 分钟 <b>{summary.stale_jobs} 次</b></button>
        </div>
        <small>超时只表示需要核对进度。失败次数按执行记录的创建时间统计，同一任务可能多次失败。</small>
      </Card>}
      <div className="fqp-tabs agent-tabs">
        {([
          ['jobs', '定时执行'],
          ['stale', '定时执行超时'],
        ] as [TabKey, string][]).map(([key, label]) => (
          <button
            key={key}
            className={`fqp-tab${activeTab === key ? ' active' : ''}`}
            aria-pressed={activeTab === key} onClick={() => choose(key)}
          >
            {label}
          </button>
        ))}
      </div>

      <div key={activeTab} className="fqp-anim-fadeIn">
        {activeTab === 'jobs' && <JobHistory filter={filter} onChange={setFilter} />}
        {activeTab === 'stale' && <StaleJobsTab />}
      </div>
    </div>
  );
}

function StaleJobsTab() {
  const resource = useAgentRead(async () => checkedList((await api.agentOperations.staleJobs()).jobs, '刷新超时调度任务'));
  const columns: Column<StaleJob>[] = [
    { key: 'job_code', title: '调度任务编码' },
    { key: 'job_name', title: '任务名称' },
    { key: 'owner_agent', title: '负责代理', render: (v) => agentLabel(String(v)) },
    { key: 'running_minutes', title: '运行时长', render: (v) => `${Number(v).toFixed(1)} 分钟` },
    { key: 'started_at', title: '开始时间', render: (v) => formatTimestamp(v) },
  ];
  return <AgentTable resource={resource} columns={columns} label="刷新超时调度任务" emptyText="暂无超时调度任务" />;
}
