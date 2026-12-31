import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { api } from '../core/apiClient';
import { navigate } from '../core/router';
import type { BettingTicket, BettingTicketItemSummary, BettingTicketSummary } from '../core/types';
import { ApiError } from '../core/types';
import {
  calculateLedgerStats,
  groupTicketsByDate,
  ticketKindLabel,
  ticketOutcome,
  ticketOutcomeLabel,
  ticketOutcomeWatermark,
  ticketOwnerLabel,
  ticketPrimaryMatchLabel,
  ticketSourceLabel,
} from '../core/bettingTickets';
import PageHeader from '../shared/components/PageHeader';
import useBackgroundRefresh from '../shared/hooks/useBackgroundRefresh';
import ErrorState from '../shared/components/ErrorState';
import './BusinessEvidence.css';
import LoadingSpinner from '../shared/components/LoadingSpinner';
import EmptyState from '../shared/components/EmptyState';
import TeamName from '../shared/components/TeamName';
import { optionLabel, passTypeLabel, playTypeLabel, riskLabel, statusLabel, strategyPoolLabel } from '../shared/constants';

type DateFilter = 'all' | string;

const ODDS_SOURCE_LABELS = new Map([
  ['synthetic_model', '模型估算'],
  ['official_pre_close', '官方停售前'],
  ['official_pre_kickoff', '官方开球前'],
]);

function oddsEvidence(item: BettingTicketItemSummary): string {
  return [
    item.oddsSource && ODDS_SOURCE_LABELS.get(item.oddsSource),
    item.oddsSnapshotId != null && `赔率快照 #${item.oddsSnapshotId}`,
    item.oddsSnapshotTime && `${item.oddsSnapshotTime.replace('T', ' ')}（北京时间）`,
  ].filter(Boolean).join(' · ');
}

function money(value: number | null | undefined): string {
  return `¥${Number(value || 0).toFixed(2)}`;
}

function signedMoney(value: number | null | undefined): string {
  const amount = Number(value || 0);
  const sign = amount > 0 ? '+' : amount < 0 ? '-' : '';
  return `${sign}¥${Math.abs(amount).toFixed(2)}`;
}

function pct(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(1)}%`;
}

function canDeleteTicket(ticket: BettingTicket): boolean {
  return ticket.kind === 'real'
    || (ticket.kind === 'simulation' && ticket.owner === 'me' && ticket.source === 'manual' && ticket.status === 'pending');
}

function ticketOutcomeColor(outcome: ReturnType<typeof ticketOutcome>): string {
  if (outcome === 'won') return 'var(--fqp-danger, #ef4444)';
  if (outcome === 'lost') return 'var(--fqp-success, #16a34a)';
  return 'var(--fqp-warning)';
}

function isMiss(item: BettingTicketItemSummary) {
  return Boolean(item.actualResult && item.actualResult !== 'void' && item.hit === false);
}

function needsReview({ status, settledAmount, profitLoss, stake, refundedStake }: BettingTicket) {
  return status === 'settled' && (settledAmount == null || profitLoss == null || settledAmount < 0
    || Math.round(settledAmount * 100) - Math.round(stake * 100) !== Math.round(profitLoss * 100)
    || (refundedStake != null && (!Number.isFinite(refundedStake) || refundedStake < 0 || refundedStake > settledAmount)));
}

function playLabel(item: BettingTicketItemSummary) {
  const play = playTypeLabel(item.playType);
  if (item.playType !== 'rqspf') return play;
  return play + (item.handicap == null ? '（让球数未知）' : '（主队 ' + (item.handicap > 0 ? '+' : '') + item.handicap + '）');
}

function TicketPreview({ ticket, items }: { ticket: BettingTicket; items: BettingTicketItemSummary[] }) {
  if (ticket.status !== 'settled') return null;
  if (needsReview(ticket)) return <span className="ticket-preview">结算金额待核对，暂不判断盈亏</span>;
  const resolved = items.filter(item => item.actualResult && item.actualResult !== 'void' && item.hit != null);
  const profitable = (ticket.profitLoss ?? 0) > 0;
  const first = resolved.find(item => item.hit === profitable) ?? resolved[0];
  const voids = items.filter(item => item.actualResult === 'void').length;
  const unknown = Math.max(ticket.itemCount, items.length) - resolved.length - voids;
  const otherResults = [
    resolved.length > 1 && '另有 ' + (resolved.length - 1) + ' 项已判定',
    voids > 0 && voids + ' 项作废',
    unknown > 0 && unknown + ' 项待核对',
  ].filter(Boolean).join(' · ');
  const refund = ticket.refundedStake;
  return <span className="ticket-preview">
    {refund != null && refund > 0 && <b>{refund === ticket.settledAmount ? '返还全部来自退款' : '返还含退款 ' + money(refund)}</b>}
    {first && first.actualResult
      ? <span>{first.hit ? '命中' : '未命中'} · {first.homeTeam} 对 {first.awayTeam} · {playLabel(first)}选了{optionLabel(first.playType, first.optionCode || first.optionName)}，结果为{optionLabel(first.playType, first.actualResult)}</span>
      : voids > 0 && unknown === 0
        ? '全部选项作废' : '缺少逐项结算结果，无法判断命中情况'}
    {first && otherResults && <span>{otherResults}</span>}
  </span>;
}

function SettlementReading({ ticket, items }: { ticket: BettingTicket; items: BettingTicketItemSummary[] }) {
  const { settledAmount, profitLoss, refundedStake } = ticket;
  const misses = items.filter(isMiss);
  const hits = items.filter(item => item.actualResult && item.actualResult !== 'void' && item.hit === true).length;
  const voids = items.filter(item => item.actualResult === 'void').length;
  const unknown = Math.max(items.length, ticket.itemCount) - hits - misses.length - voids;
  const consistent = !needsReview(ticket) && settledAmount != null && profitLoss != null;
  return (
    <section className="ticket-reading" aria-label="结算复盘">
      <strong>{!consistent ? '金额缺失或不一致，请核对结算记录'
        : profitLoss === 0 ? '返还与投入相同，净盈亏为零'
        : profitLoss > 0 ? '扣除投入后净赚 ' + money(profitLoss)
        : (settledAmount > 0 ? '有返还，但没收回投入，净亏 ' : '没有返还，净亏 ') + money(-profitLoss)}</strong>
      {consistent && refundedStake != null && refundedStake > 0 && <p>返还中已包含退款 {money(refundedStake)}，无需再加一次。</p>}
      {voids > 0 && refundedStake == null && <p>未记录单独的退款金额。串关中有比赛作废，不一定退回本金。</p>}
      {voids > 0 && refundedStake === 0 && <p>作废场次按赔率 1 计算，本票没有单独退款。</p>}
      {items.length || unknown ? <p>按选项统计 · 命中 {hits} 项 · 未命中 {misses.length} 项 · 作废 {voids} 项
        {unknown > 0 && ' · 结果未知 ' + unknown + ' 项'}</p> : <p>缺少逐项赛果，无法判断哪些选项命中。</p>}
      {items.length > 1 && ticket.passType !== 'single' && <p>每注串关里的有效选项都要命中，该注才有奖金。选项命中数不等于中奖注数。</p>}
    </section>
  );
}

function TicketCard({ ticket, deleting, onDelete }: {
  ticket: BettingTicket;
  deleting: boolean;
  onDelete: (ticket: BettingTicket) => void;
}) {
  const [fullItems, setFullItems] = useState<BettingTicketItemSummary[] | null>(null);
  const [loadingItems, setLoadingItems] = useState(false);
  const [itemsError, setItemsError] = useState('');
  const original = fullItems ?? ticket.items ?? [];
  const items = ticket.status === 'settled'
    ? [...original].sort((a, b) => Number(isMiss(b)) - Number(isMiss(a)))
    : original;

  const loadItems = async () => {
    setLoadingItems(true);
    setItemsError('');
    try {
      setFullItems(await api.betting.realTicketItems(ticket.legacyId));
    } catch {
      setItemsError('投注项读取失败，请重试。');
    } finally {
      setLoadingItems(false);
    }
  };

  const review = needsReview(ticket);
  const pl = !review && ticket.status === 'settled' ? ticket.profitLoss : null;
  const outcome = review ? 'unknown' : ticketOutcome(ticket);
  const outcomeStyle = {
    '--lottery-outcome-color': ticketOutcomeColor(outcome),
  } as CSSProperties;
  const plColor = pl === null || pl === undefined
    ? 'var(--fqp-text-muted)'
    : ticketOutcomeColor(outcome);

  return (
    <details className="lottery-ticket-card" data-outcome={outcome} style={outcomeStyle}>
      <summary className="lottery-ticket-summary">
        <span className="lottery-ticket-watermark" aria-hidden="true">
          {!review && ticketOutcomeWatermark(ticket)}
        </span>
        <span className="lottery-ticket-top">
          <span>
            <span className="lottery-ticket-title">{ticketKindLabel(ticket)} · {playTypeLabel(ticket.playType)}</span>
            <span className="lottery-ticket-meta">彩票编号 {ticket.ticketNumber}</span>
          </span>
        </span>

        <span className="lottery-ticket-grid" aria-label="彩票金额摘要">
          <span>
            <span>投入</span>
            <strong>{money(ticket.stake)}</strong>
          </span>
          <span>
            <span>税后返还</span>
            <strong>{ticket.settledAmount == null ? "—" : money(ticket.settledAmount)}</strong>
          </span>
          <span>
            <span>净盈亏</span>
            <strong style={{ color: plColor }}>{review ? '待核对' : pl == null || pl === 0 ? ticketOutcomeLabel(ticket) : signedMoney(pl)}</strong>
          </span>
        </span>

        <TicketPreview ticket={ticket} items={items} />
        <span className="lottery-ticket-foot">
          <span>{ticket.status === 'settled' ? [passTypeLabel(ticket.passType), ticket.matchCount > 0 && ticket.matchCount + ' 场', ticket.betCount != null && ticket.betCount + ' 注'].filter(Boolean).join(' · ')
            : ticketPrimaryMatchLabel(ticket) + (ticket.matchCount > 1 && ticket.items?.length ? ' 等 ' + ticket.matchCount + ' 场' : '')}</span>
          <span className="lottery-expand-cue">
            <span className="lottery-expand-open">展开</span>
            <span className="lottery-expand-close">收起</span>
          </span>
        </span>
      </summary>

      <div className="lottery-ticket-details">
        {ticket.status === 'settled' && <SettlementReading ticket={ticket} items={items} />}
        {ticket.kind === 'simulation' && ticket.owner === 'me' && (
          <details className="ticket-basis" open={ticket.status !== 'settled'}><summary>选号依据</summary>
            <div>{ticket.notes || '这张票没有保存选号依据。'}</div>
          </details>
        )}
        {items.length > 0 && (
          <div className="lottery-match-list" aria-label="投注比赛">
            {items.map((item) => {
              const evidence = oddsEvidence(item);
              return (
                <div key={`${item.matchId}-${item.playType}-${item.optionCode}`} className="lottery-match-row" data-missed={ticket.status === 'settled' && isMiss(item)}>
                  {item.matchId ? <a href={'#/war-room/' + item.matchId} aria-label={'查看比赛 ' + item.matchCode}>{item.matchCode}</a> : <span>{item.matchCode}</span>}
                  <strong style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <TeamName name={item.homeTeam} size={18} /><span className="fqp-versus">VS</span><TeamName name={item.awayTeam} size={18} />
                  </strong>
                  <em>{playLabel(item)} · 选了{optionLabel(item.playType, item.optionCode || item.optionName)}{item.spValue ? ` @ ${item.spValue}` : ''}{evidence && ` · ${evidence}`}</em>
                  {ticket.status === 'settled' && <em className="ticket-result">
                    {item.actualResult === 'void' ? '该场作废，按赔率 1 结算'
                      : item.actualResult ? <>赛果 {optionLabel(item.playType, item.actualResult)}
                        {item.hit != null && <b>{item.hit ? ' · 命中' : ' · 未命中'}</b>}</> : '未保存这项的结算结果'}
                  </em>}
                </div>
              );
            })}
          </div>
        )}
        {ticket.kind === 'real' && !fullItems && ticket.itemCount > items.length && (
          <button type="button" className="fqp-btn" onClick={loadItems} disabled={loadingItems}>
            {loadingItems ? '正在读取投注项…' : `查看全部 ${ticket.itemCount} 个投注项`}
          </button>
        )}
        {itemsError && <span role="alert">{itemsError}</span>}

        <details className="ticket-metadata" open={ticket.status !== 'settled'}>
          <summary>票面信息与结算时间</summary>
          <div className="lottery-detail-grid">
            <div>
              <span>彩票编号</span>
              <strong>{ticket.ticketNumber}</strong>
            </div>
            <div>
              <span>购买日期</span>
              <strong>{ticket.date || '未归档'}</strong>
            </div>
            <div>
              <span>玩法</span>
              <strong>{playTypeLabel(ticket.playType)}</strong>
            </div>
            <div>
              <span>串关</span>
              <strong>{passTypeLabel(ticket.passType)}</strong>
            </div>
          </div>

          <div className="lottery-detail-grid">
            <div>
              <span>注数 / 倍数</span>
              <strong>{ticket.betCount ?? '—'} 注 · {ticket.multiple} 倍</strong>
            </div>
            <div>
              <span>理论最高</span>
              <strong>{ticket.maxPrize === null ? '—' : money(ticket.maxPrize)}</strong>
            </div>
            <div>
              <span>净盈亏 / 回报率</span>
              <strong style={{ color: plColor }}>
                {pl === null || pl === undefined ? '—' : `${signedMoney(pl)} / ${pct(ticket.roi)}`}
              </strong>
            </div>
            <div>
              <span>比赛项数</span>
              <strong>{ticket.itemCount} 项</strong>
            </div>
            <div>
              <span>结算时间</span>
              <strong>{ticket.settledAt ? ticket.settledAt.slice(0, 16).replace('T', ' ') : ticket.status === 'pending' ? '待结算' : '—'}</strong>
            </div>
            <div>
              <span>状态</span>
              <strong>{statusLabel(ticket.status)}</strong>
            </div>
          </div>
        </details>
        <div className="lottery-detail-note">
          {ticket.source === 'agent_recommendation' && (
            <span>智能代理推荐：{strategyPoolLabel(ticket.strategyPool || 'main')} · 风险等级 {ticket.riskLevel ? riskLabel(ticket.riskLevel) : '—'}</span>
          )}
          <span>{ticketKindLabel(ticket)} · {ticketSourceLabel(ticket)} · {review ? '待核对' : ticketOutcomeLabel(ticket)}</span>
          {ticket.confirmStatus && <span>确认状态：{statusLabel(ticket.confirmStatus)}</span>}
          {ticket.linkedSimulationId && <span>关联投注票：#{ticket.linkedSimulationId}</span>}

        </div>

        {canDeleteTicket(ticket) && (
          <button
            type="button"
            className="fqp-btn fqp-btn-danger"
            aria-label={`删除彩票 ${ticket.title}`}
            disabled={deleting}
            onClick={() => onDelete(ticket)}
          >
            {deleting ? '删除中...' : '删除彩票'}
          </button>
        )}

      </div>
    </details>
  );
}

function TicketColumn({ showAmounts, title, tickets, summary, deletingTicketId, onDelete }: {
  showAmounts: boolean;
  title: string;
  tickets: BettingTicket[];
  summary?: BettingTicketSummary;
  deletingTicketId: number | null;
  onDelete: (ticket: BettingTicket) => void;
}) {
  const stats = summary ?? calculateLedgerStats(tickets);
  const grouped = groupTicketsByDate(tickets);
  const review = tickets.some(needsReview);

  return (
    <section className="lottery-column" aria-label={title}>
      <div className="lottery-column-head">
        <div>
          <h3>{title}</h3>
          <p>{stats.total} 张{showAmounts && ' · 投入 ' + money(stats.stake)} · 已结算 {stats.settled}</p>
        </div>
        {showAmounts && <div className="lottery-column-pnl">
          <span>已结算净盈亏</span>
          <strong style={{ color: review ? undefined : ticketOutcomeColor((stats.profitLoss ?? 0) > 0 ? 'won' : (stats.profitLoss ?? 0) < 0 ? 'lost' : 'even') }}>
            {review ? '待核对' : stats.settled && stats.profitLoss != null ? signedMoney(stats.profitLoss) : "—"}
          </strong>
        </div>}
      </div>

      {grouped.length === 0 ? (
        <EmptyState
          icon="票"
          title={stats.total > 0 ? '本页暂无彩票' : '暂无彩票'}
          description={stats.total > 0 ? '符合筛选的彩票还在后续页面，请加载更多或按日期筛选。' : '当前条件下还没有记录，可以切换票单类型或日期。'}
        />
      ) : (
        <div className="lottery-date-list">
          {grouped.map(([date, items]) => (
            <div key={date} className="lottery-date-group">
              <div className="lottery-date-index">
                <span>{date}</span>
                <em>{items.length} 张</em>
              </div>
              <div className="lottery-ticket-stack">
                {items.map((ticket) => (
                  <TicketCard
                    key={ticket.ticketUid}
                    ticket={ticket}
                    deleting={deletingTicketId === ticket.legacyId}
                    onDelete={onDelete}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

type TicketPage = Awaited<ReturnType<typeof api.betting.tickets>>;

function checkedTicketPage(page: TicketPage): TicketPage {
  const validSummary = (value: BettingTicketSummary) => value
    && [value.total, value.settled, value.pending].every(count => Number.isSafeInteger(count) && count >= 0)
    && Number.isFinite(value.stake) && value.stake >= 0 && (value.profitLoss == null || Number.isFinite(value.profitLoss));
  if (!page || !Array.isArray(page.tickets) || page.tickets.length > 100 || !validSummary(page.summary)
    || page.summary.total < page.tickets.length || !page.byOwner || Object.values(page.byOwner).some(value => !validSummary(value))
    || !(page.nextCursor === null || (typeof page.nextCursor === 'string' && page.nextCursor.length > 0))
    || new Set(page.tickets.map(ticket => ticket.ticketUid)).size !== page.tickets.length
    || page.tickets.some(ticket => !ticket.ticketUid || !Number.isSafeInteger(ticket.legacyId) || ticket.legacyId <= 0
      || !['me', 'agent'].includes(ticket.owner) || !['real', 'simulation'].includes(ticket.kind)
      || !Number.isFinite(ticket.stake) || ticket.stake < 0
      || [ticket.maxPrize, ticket.settledAmount, ticket.profitLoss, ticket.roi, ticket.multiple, ticket.betCount].some(value => value != null && !Number.isFinite(value)))) throw new Error('彩票分页或统计格式不正确');
  return page;
}

export default function TicketsPage() {
  const [kind, setKind] = useState<BettingTicket['kind'] | ''>('');
  const [dateFilter, setDateFilter] = useState<DateFilter>('all');
  const [statusFilter, setStatusFilter] = useState('');
  return <div className="be-page">
      <PageHeader
        title="票单记录"
        subtitle="净盈亏等于税后返还减去投入。展开票单可逐场核对选号和赛果。"
        actions={
          <button className="fqp-btn fqp-btn-primary" onClick={() => navigate('/betting?tab=bet-slip')}>
            去模拟选号
          </button>
        }
      />
        <div className="lottery-filters">
          <select aria-label="票单类型" className="fqp-select" value={kind}
            onChange={e => setKind(e.target.value as typeof kind)}>
            <option value="">全部票单</option>
            <option value="real">只看实票</option>
            <option value="simulation">只看模拟票</option>
          </select>
          <label>
            购买日期
            <input className="fqp-select" type="date" value={dateFilter === 'all' ? '' : dateFilter} onChange={(e) => setDateFilter(e.target.value || 'all')} />
          </label>
          <button type="button" className="fqp-btn" onClick={() => setDateFilter('all')} disabled={dateFilter === 'all'}>全部日期</button>
          <select aria-label="彩票状态" className="fqp-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">全部状态</option>
            <option value="settled">已结算</option>
            <option value="won">有返还（含退款）</option>
            <option value="lost">无返还</option>
            <option value="cancelled">已取消</option>
            <option value="pending">待结算</option>
          </select>
        </div>
    <TicketsQuery kind={kind} key={`${kind}:${dateFilter}:${statusFilter}`} dateFilter={dateFilter} statusFilter={statusFilter} />
  </div>;
}

function TicketsQuery({ kind, dateFilter, statusFilter }: { kind: BettingTicket['kind'] | ''; dateFilter: DateFilter; statusFilter: string }) {
  const [tickets, setTickets] = useState<BettingTicket[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deletingTicketId, setDeletingTicketId] = useState<number | null>(null);
  const [lastUpdated, setLastUpdated] = useState('');
  const [summary, setSummary] = useState<BettingTicketSummary>({ total: 0, stake: 0, settled: 0, pending: 0 });
  const [byOwner, setByOwner] = useState<Partial<Record<'me' | 'agent', BettingTicketSummary>>>({});
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const requestVersion = useRef(0);

  const fetchTickets = useCallback(async (showLoading = true) => {
    const version = ++requestVersion.current;
    if (showLoading) setLoading(true);
    try {
      const page = checkedTicketPage(await api.betting.tickets({
        kind: kind || undefined,
        date: dateFilter === 'all' ? undefined : dateFilter,
        status: statusFilter || undefined, limit: 100,
      }));
      if (version !== requestVersion.current) return;
      if (kind && page.tickets.some(ticket => ticket.kind !== kind)) throw new Error('返回的票单类型不符，暂不显示金额。');
      setTickets(page.tickets);
      setSummary(page.summary);
      setByOwner(page.byOwner);
      setNextCursor(page.nextCursor);
      setLastUpdated(new Date().toLocaleString('zh-CN', { hour12: false }));
      setError(null);
    } catch (e) {
      if (version === requestVersion.current) setError(e instanceof Error ? e.message : '加载失败');
    } finally {
      if (version === requestVersion.current) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [kind, dateFilter, statusFilter]);

  useEffect(() => {
    void fetchTickets();
    return () => { requestVersion.current += 1; };
  }, [fetchTickets]);
  useBackgroundRefresh(() => {
    if (deletingTicketId === null && !loading && !loadingMore && tickets.length <= 100) return fetchTickets(false);
  });

  const loadMore = async () => {
    if (!nextCursor || loadingMore) return;
    const version = ++requestVersion.current;
    setLoadingMore(true);
    try {
      const page = checkedTicketPage(await api.betting.tickets({
        kind: kind || undefined,
        date: dateFilter === 'all' ? undefined : dateFilter,
        status: statusFilter || undefined, limit: 100, cursor: nextCursor,
      }));
      if (version !== requestVersion.current) return;
      if (kind && page.tickets.some(ticket => ticket.kind !== kind)) throw new Error('返回的票单类型不符，暂不显示金额。');
      if (page.nextCursor === nextCursor) throw new Error('分页游标未前进，请刷新彩票');
      setLastUpdated(new Date().toLocaleString('zh-CN', { hour12: false }));
      setTickets((current) => Array.from(new Map([...current, ...page.tickets].map((ticket) => [ticket.ticketUid, ticket])).values()));
      setNextCursor(page.nextCursor);
      setSummary(page.summary);
      setByOwner(page.byOwner);
      setError(null);
    } catch (e) {
      if (version === requestVersion.current) setError(e instanceof Error ? e.message : '加载更多失败');
    } finally {
      if (version === requestVersion.current) setLoadingMore(false);
    }
  };

  const deleteTicket = async (ticket: BettingTicket) => {
    const message = ticket.kind === 'simulation'
      ? '删除后将退回该票金额，确认删除这张彩票吗？'
      : '删除后无法恢复，确认删除这张彩票吗？';
    if (!window.confirm(message)) return;

    setDeleteError(null);
    setDeletingTicketId(ticket.legacyId);
    try {
      if (ticket.kind === 'simulation') {
        await api.simulator.tickets.delete(ticket.legacyId);
      } else {
        await api.betting.deleteTicket(ticket.legacyId);
      }
      await fetchTickets(false);
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : '删除彩票失败');
    } finally {
      setDeletingTicketId(null);
    }
  };

  const myTickets = tickets.filter((ticket) => ticket.owner === 'me');
  const agentTickets = tickets.filter((ticket) => ticket.owner === 'agent');
  const stats = summary;


  return (
    <div>
      <div className="lottery-toolbar">
        <div className="lottery-toolbar-stats">
          <span>{lastUpdated ? `${stats.total} 张彩票` : "彩票总数 —"}</span>
          {!kind && <span>选择实票或模拟票后可查看各自的投入和盈亏。</span>}
          <em>{lastUpdated ? `${stats.settled} 已结算 / ${stats.pending} 待结算` : "结算统计 —"}</em>
        </div>

      </div>

      <div className="be-status">
        <span>{lastUpdated ? `接收时间 ${lastUpdated}` : '本筛选尚无成功数据'} · 统计按当前购买日期和状态计算{tickets.length > 100 ? ' · 手动刷新将重新读取首页' : ''}</span>
        <button type="button" disabled={loading || loadingMore || deletingTicketId !== null} onClick={() => void fetchTickets(false)}>刷新彩票</button>
      </div>
      {loading && <LoadingSpinner text="加载彩票台账..." size="lg" />}
      {deleteError && <div className="lottery-delete-error" role="alert">{deleteError}</div>}

      {error && (
        <div role="alert">
          {tickets.length > 0 && '数据尚未更新：'}
          <ErrorState message={error} onRetry={() => fetchTickets()} />
        </div>
      )}
      {lastUpdated && <div className="lottery-ledger">
          <TicketColumn
            showAmounts={!!kind}
            title={ticketOwnerLabel('me')}
            tickets={myTickets}
            summary={byOwner.me}
            deletingTicketId={deletingTicketId}
            onDelete={deleteTicket}
          />
          <TicketColumn
            showAmounts={!!kind}
            title={ticketOwnerLabel('agent')}
            tickets={agentTickets}
            summary={byOwner.agent}
            deletingTicketId={deletingTicketId}
            onDelete={deleteTicket}
          />
      </div>}
      {lastUpdated && <div aria-live="polite" aria-busy={loadingMore}>
        <p>已显示 {tickets.length} / {stats.total} 张{tickets.length > 100 ? ' · 浏览历史时暂停自动刷新' : ''}</p>
        {nextCursor && <button type="button" className="fqp-btn fqp-btn-primary" disabled={loadingMore || deletingTicketId !== null} onClick={() => void loadMore()}>{loadingMore ? '加载中...' : '加载更多'}</button>}
      </div>}
    </div>
  );
}
