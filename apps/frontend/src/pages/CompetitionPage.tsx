import { useState } from 'react';
import { api } from '../core/apiClient';
import { navigate } from '../core/router';
import type { BettingResultBucket, BettingTicket } from '../core/types';
import ReadEvidenceStatus from './ReadEvidenceStatus';
import AgentDecisionTimeline from '../features/competition/AgentDecisionTimeline';
import EmptyState from '../shared/components/EmptyState';
import ErrorState from '../shared/components/ErrorState';
import LoadingSpinner from '../shared/components/LoadingSpinner';
import PageHeader from '../shared/components/PageHeader';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';
import SettlementTrends from './SettlementTrends';

function money(value: number): string {
  return `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function signedMoney(value: number): string {
  return `${value >= 0 ? '+' : '-'}${money(Math.abs(value))}`;
}

function percent(value: number): string {
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(2)}%`;
}

function pnlColor(value: number): string {
  if (value > 0) return 'var(--fqp-danger, #ef4444)';
  if (value < 0) return 'var(--fqp-success, #16a34a)';
  return 'var(--fqp-text)';
}

function sourceLabel(sourceKey: string): string {
  const [owner, kind, source] = sourceKey.split(':');
  const ownerLabel = owner === 'agent' ? '智能代理' : '我的';
  const kindLabel = kind === 'real' ? '实票' : '模拟票';
  const sourceMap: Record<string, string> = {
    manual: '手动',
    ocr: 'OCR',
    time_machine: '时光机补录',
    agent_recommendation: '推荐',
  };
  return `${ownerLabel}${kindLabel} · ${sourceMap[source] || source}`;
}

function ticketLabel(ticket: BettingTicket): string {
  const ticketType = ticket.owner === 'agent'
    ? '智能代理票'
    : ticket.kind === 'real' ? '实票' : '模拟票';
  return `${ticketType} · ${ticket.ticketNumber}`;
}

type SourceRow = [string, BettingResultBucket];

function resultCards(rows: SourceRow[]) {
  const groups = [
    ['me:real', '我的实票'],
    ['me:simulation', '我的模拟票'],
    ['agent:simulation', '智能代理模拟票'],
    ['agent:real', '智能代理实票'],
  ];
  return groups.flatMap(([prefix, label]) => {
    const buckets = rows.filter(([key]) => key.startsWith(prefix + ':')).map(([, bucket]) => bucket);
    if (!buckets.length && prefix === 'agent:real') return [];
    const sum = (key: keyof BettingResultBucket) => buckets.reduce((total, bucket) => total + bucket[key], 0);
    const profit = Math.round(sum('profitLoss') * 100) / 100;
    const settled = sum('settled');
    return [{
      label,
      value: settled ? signedMoney(profit) : '暂无结算',
      color: pnlColor(profit),
      detail: settled ? `已结算 ${settled} 张 · 税后回收 ${money(sum('settledAmount'))}` : '结算后显示净盈亏',
      rate: settled && sum('settledAmount') > profit ? '已结算收益率 ' + percent(profit / (sum('settledAmount') - profit)) : '',
      stake: `总投入 ${money(sum('stake'))} · 待结算 ${sum('pending')} 张`,
    }];
  });
}

function ResultBucketTable({ rows }: { rows: SourceRow[] }) {
  if (rows.length === 0) {
    return <EmptyState icon="彩票" title="暂无彩票汇总" description="投注或结算后会自动生成彩票统计" />;
  }

  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="fqp-table" style={{ width: '100%', fontSize: '13px' }}>
        <thead>
          <tr>
            <th>来源</th>
            <th style={{ textAlign: 'right' }}>票数</th>
            <th style={{ textAlign: 'right' }}>总投入</th>
            <th style={{ textAlign: 'right' }}>税后回收</th>
            <th style={{ textAlign: 'right' }}>盈亏</th>
            <th style={{ textAlign: 'right' }}>已结算收益率</th>
            <th style={{ textAlign: 'right' }}>结算</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([key, bucket]) => {
            // Only settled tickets contribute to net prizes and profit.
            const settledStake = Math.round((bucket.settledAmount - bucket.profitLoss) * 100) / 100;
            return (
              <tr key={key}>
                <td style={{ fontWeight: 600 }}>{sourceLabel(key)}</td>
                <td className="fqp-mono" style={{ textAlign: 'right' }}>{bucket.ticketCount}</td>
                <td className="fqp-mono" style={{ textAlign: 'right' }}>{money(bucket.stake)}</td>
                <td className="fqp-mono" style={{ textAlign: 'right' }}>{bucket.settled ? money(bucket.settledAmount) : '—'}</td>
                <td className="fqp-mono" style={{ textAlign: 'right', color: pnlColor(bucket.profitLoss) }}>
                  {bucket.settled ? signedMoney(bucket.profitLoss) : '—'}
                </td>
                <td className="fqp-mono" style={{ textAlign: 'right', color: pnlColor(bucket.roi) }}>{bucket.settled && settledStake > 0 ? percent(bucket.profitLoss / settledStake) : '—'}</td>
                <td className="fqp-mono" style={{ textAlign: 'right' }}>{bucket.settled}/{bucket.ticketCount}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function TicketRow({ ticket }: { ticket: BettingTicket }) {
  return (
    <tr>
      <td className="fqp-mono" style={{ fontWeight: 600 }}>{ticketLabel(ticket)}</td>
      <td>{ticket.owner === 'agent' ? '智能代理' : '我的'}</td>
      <td>{ticket.kind === 'real' ? '实票' : '模拟票'}</td>
      <td className="fqp-mono">{ticket.date}</td>
      <td className="fqp-mono" style={{ textAlign: 'right' }}>{money(ticket.stake)}</td>
      <td className="fqp-mono" style={{ textAlign: 'right' }}>
        {ticket.settledAmount === null ? '-' : money(ticket.settledAmount)}
      </td>
      <td className="fqp-mono" style={{ textAlign: 'right', color: pnlColor(ticket.profitLoss || 0) }}>
        {ticket.profitLoss === null ? '-' : signedMoney(ticket.profitLoss)}
      </td>
      <td>{ticket.status === 'settled' ? '已结算' : ticket.status === 'cancelled' ? '已取消' : '待结算'}</td>
    </tr>
  );
}

export default function CompetitionPage() {
  const [showRecent, setShowRecent] = useState(false);
  const { data: results, loading, error, refresh } = useReadOnlyResource(() => api.betting.results({ limit: 300 }));

  if (loading) return <LoadingSpinner text="加载结算盈亏..." size="lg" />;

  if (error && !results) {
    return (
      <div>
        <PageHeader title="结算盈亏" />
        <ErrorState message={error} onRetry={() => refresh()} />
      </div>
    );
  }

  if (!results) {
    return <EmptyState icon="结果" title="暂无结算盈亏" />;
  }

  const sourceRows = Object.entries(results.bySource).sort((a, b) => b[1].stake - a[1].stake);
  const cards = resultCards(sourceRows);

  return (
    <div>
      {error && <p role="alert">刷新失败，仍显示上次的结算数据。<button className="fqp-btn" onClick={() => refresh()}>重试</button></p>}
      <PageHeader
        title="结算盈亏"
        subtitle="净盈亏等于税后返还减去投入。只统计已结算的票，模拟资金与实票分开看。"
        actions={(
          <button className="fqp-btn fqp-btn-secondary" onClick={() => navigate('/betting?tab=tickets')}>
            查看票单记录
          </button>
        )}
      />

      <SettlementTrends results={results} />
      <details className="settlement-extra" open={!results.settledByPlay}>
        <summary>全部历史汇总与待结算票数（不受上方筛选影响）</summary>
        <p>按来源汇总有明细的票。总投入还包括本次查到的待结算票。</p>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12, marginBottom: 16 }}>
          {cards.map((card) => (
            <div key={card.label} className="fqp-card" style={{ padding: 16 }}>
              <div style={{ fontSize: 12, color: 'var(--fqp-text-muted)', marginBottom: 8 }}>{card.label}</div>
              <div style={{ fontSize: 24, fontWeight: 800, color: card.color }}>{card.value}</div>
              <div style={{ fontSize: 12, color: 'var(--fqp-text-muted)', marginTop: 6 }}>{card.detail}</div>
              {card.rate && <div style={{ fontSize: 13, marginTop: 6 }}>{card.rate}</div>}
              <div style={{ fontSize: 12, marginTop: 6 }}>{card.stake}</div>
            </div>
          ))}
        </div>

        <div className="fqp-card" style={{ padding: 16, marginBottom: 16 }}>
          <div style={{ fontWeight: 700, marginBottom: 12 }}>彩票汇总</div>
          <p style={{ fontSize: 13 }}>已结算收益率 = 净盈亏 ÷ 已结算票的投入。待结算票不参与计算。</p>
          <ResultBucketTable rows={sourceRows} />
        </div>
      </details>
      <AgentDecisionTimeline />
      <details className="settlement-extra" onToggle={event => setShowRecent(event.currentTarget.open)}>
        <summary>最近 12 张票（全部票种和状态）</summary>
        {showRecent && <RecentTickets />}
      </details>
    </div>
  );
}

function RecentTickets() {
  const resource = useReadOnlyResource(() => api.betting.tickets({ limit: 12 }));
  const recentTickets = resource.data?.tickets ?? [];
  return <>
    <ReadEvidenceStatus resource={resource} label="刷新票单" note="按购买日期查看，包含待结算票。" />
    {resource.data && (recentTickets.length > 0 ? (
      <div style={{ overflowX: 'auto' }}>
        <table className="fqp-table" style={{ width: '100%', fontSize: 13 }}>
          <thead>
            <tr>
              <th>票据</th>
              <th>归属</th>
              <th>类型</th>
              <th>日期</th>
              <th style={{ textAlign: 'right' }}>总投入</th>
              <th style={{ textAlign: 'right' }}>税后回收</th>
              <th style={{ textAlign: 'right' }}>盈亏</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {recentTickets.map((ticket) => <TicketRow key={ticket.ticketUid} ticket={ticket} />)}
          </tbody>
        </table>
      </div>
    ) : (
      <EmptyState icon="彩票" title="暂无彩票" description="在投注台提交或导入 OCR 彩票后会出现在这里" />
    ))}
  </>;
}
