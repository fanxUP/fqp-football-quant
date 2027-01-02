import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../core/apiClient';
import type { EventCatalogMatch, EventSummary } from '../core/types';
import { ApiError } from '../core/types';
import PageHeader from '../shared/components/PageHeader';
import DataTable, { type Column } from '../shared/components/DataTable';
import ErrorState from '../shared/components/ErrorState';
import StatusBadge from '../shared/components/StatusBadge';
import Skeleton from '../shared/components/Skeleton';
import EmptyState from '../shared/components/EmptyState';
import MatchDetailDrawer from '../shared/components/MatchDetailDrawer';
import TeamName from '../shared/components/TeamName';
import { matchResultStatusLabel, matchSaleStatusLabel, matchStatusLabel } from '../shared/constants';
import LeagueCenter from '../features/league-center/LeagueCenter';
import { useEventCenterState } from '../features/league-center/state';

const LEAGUE_COLORS = ['#ef4444', '#f59e0b', '#22c55e', '#3b82f6', '#8b5cf6', '#ec4899', '#06b6d4', '#f97316', '#84cc16', '#14b8a6'];
const PAGE_SIZE = 50;

export default function EventsPage() {
  const [state, update] = useEventCenterState();
  return <div>
    <nav className="events-view-switch" aria-label="联赛与赛事视图">
      <button type="button" aria-pressed={state.view === 'official'} onClick={() => update({ view: 'official' })}>竞彩比赛</button>
      <button type="button" aria-pressed={state.view === 'league'} onClick={() => update({ view: 'league' })}>联赛资料</button>
    </nav>
    {state.view === 'league' ? <LeagueCenter state={state} onChange={update} /> : <OfficialEvents />}
  </div>;
}

function OfficialEvents() {
  const [matches, setMatches] = useState<EventCatalogMatch[]>([]);
  const [events, setEvents] = useState<EventSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const hasLoadedInitialData = useRef(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedLeague, setSelectedLeague] = useState<string>('__all__');
  const [selectedMatchId, setSelectedMatchId] = useState<number | null>(null);

  const loadMatches = useCallback((leagueName: string | null, offset = 0) => {
    setLoading(true);
    setError(null);
    api.events.catalog({ source: 'official', league_name: leagueName ?? undefined, limit: PAGE_SIZE, offset })
      .then((res) => {
        setMatches(res.matches);
        setTotal(res.total);
        setOffset(offset);
        setLoading(false);
      })
      .catch((e) => {
        setError(e instanceof ApiError ? e.message : '加载失败');
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    if (hasLoadedInitialData.current) return;
    hasLoadedInitialData.current = true;
    api.events.list().then((res) => setEvents(res.events)).catch(() => undefined);
    loadMatches(null);
  }, [loadMatches]);

  const selectLeague = (leagueName: string | null) => {
    const key = leagueName || '__all__';
    if (key === selectedLeague) return;
    setSelectedLeague(key);
    loadMatches(leagueName);
  };

  const isAll = selectedLeague === '__all__';
  const leagueMatches = matches;

  if (loading) return (
    <div>
      <PageHeader title="联赛与赛事" />
      <div style={{ display: 'flex', gap: '16px' }}>
        <div style={{ width: '200px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
          <Skeleton variant="card" height={56} count={8} />
        </div>
        <div style={{ flex: 1 }}>
          <Skeleton variant="card" height={400} />
        </div>
      </div>
    </div>
  );
  if (error) return (
    <div>
      <PageHeader title="联赛与赛事" />
      <ErrorState message={error} onRetry={() => window.location.reload()} />
    </div>
  );

  const matchColumns: Column<EventCatalogMatch>[] = [
    {
      key: 'source_match_code',
      title: '编号',
      width: '90px',
      render: (v) => <span className="fqp-mono" style={{ color: 'var(--fqp-accent)', fontWeight: 600 }}>{String(v)}</span>,
    },
    {
      key: 'kickoff_time',
      title: '开赛时间',
      width: '150px',
      render: (v) => <span className="fqp-mono" style={{ fontSize: '12px' }}>{String(v).replace('T', ' ').slice(0, 16)}</span>,
    },
    { key: 'home_team_name', title: '主队', render: (v) => <TeamName name={String(v)} /> },
    {
      key: 'ft_home_goals',
      title: '比分',
      width: '70px',
      render: (_v, row) => {
        if (row.ft_home_goals != null && row.ft_away_goals != null) {
          return <span className="fqp-mono" style={{ fontWeight: 700, color: 'var(--fqp-accent)' }}>{row.ft_home_goals}:{row.ft_away_goals}</span>;
        }
        return <span style={{ color: 'var(--fqp-text-muted)' }}>—</span>;
      },
    },
    { key: 'away_team_name', title: '客队', render: (v) => <TeamName name={String(v)} /> },
    ...(isAll ? [{ key: 'league_name', title: '联赛', width: '120px' as const }] : []),
    {
      key: 'source',
      title: '来源',
      width: '120px',
      render: (v) => {
        return <StatusBadge status={v === 'official' ? 'ok' : 'error'} label={v === 'official' ? '体彩官方' : '非官方'} />;
      },
    },
    {
      key: 'match_status',
      title: '状态',
      width: '180px',
      render: (v, row) => (
        <div style={{ display: 'grid', gap: '4px', justifyItems: 'start' }}>
          <StatusBadge status={row.status_note ? 'warning' : 'info'} label={matchStatusLabel(String(v))} />
          {row.status_note && <small>{row.status_note}</small>}
          {row.sale_status && <small>销售记录 · {matchSaleStatusLabel(row.sale_status)}</small>}
          {row.result_status && row.result_status !== 'missing' && <small>{matchResultStatusLabel(row.result_status)}</small>}
        </div>
      ),
    },
  ];

  const totalMatches = isAll ? total : events.reduce((s, e) => s + e.match_count, 0) || total;

  const selectedEvent = isAll ? null : events.find((e) => e.league_name === selectedLeague);
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.ceil(total / PAGE_SIZE);

  return (
    <div>
      <PageHeader title="联赛与赛事" subtitle={`联赛赛程与赛果 · ${events.length} 个联赛 · ${totalMatches} 场比赛 · 仅展示有官方体彩编号的中国竞彩网比赛`} />

      <div style={{ display: 'flex', gap: '16px', alignItems: 'flex-start' }}>
        {/* ── Left: league nav ── */}
        <div style={{
          width: '200px', minWidth: '200px', flexShrink: 0,
          display: 'flex', flexDirection: 'column', gap: '4px',
        }}>
          {/* "全部赛事" item */}
          <div
            onClick={() => selectLeague(null)}
            style={{
              cursor: 'pointer', padding: '10px 14px', borderRadius: '8px',
              borderLeft: `3px solid ${isAll ? 'var(--fqp-accent)' : 'transparent'}`,
              background: isAll ? 'var(--fqp-hover-bg)' : 'transparent',
              marginBottom: '6px',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontWeight: isAll ? 700 : 500, fontSize: '14px', color: isAll ? 'var(--fqp-text)' : 'var(--fqp-text-muted)' }}>
                全部赛事
              </span>
              <span style={{
                fontSize: '11px', fontWeight: 600,
                color: isAll ? 'var(--fqp-accent)' : 'var(--fqp-text-muted)',
                background: isAll ? 'var(--fqp-accent)20' : 'transparent',
                padding: '2px 8px', borderRadius: '10px',
              }}>
                {totalMatches}
              </span>
            </div>
            <div style={{ fontSize: '10px', color: 'var(--fqp-text-muted)', marginTop: '2px' }}>
              全部联赛
            </div>
          </div>

          {events.map((evt, i) => {
            const isActive = evt.league_name === selectedLeague;
            const color = LEAGUE_COLORS[i % LEAGUE_COLORS.length];
            return (
              <div
                key={evt.league_name}
                onClick={() => selectLeague(evt.league_name)}
                className="fqp-anim-slideLeft"
                style={{
                  cursor: 'pointer',
                  padding: '10px 14px',
                  borderRadius: '8px',
                  borderLeft: `3px solid ${isActive ? color : 'transparent'}`,
                  background: isActive ? 'var(--fqp-hover-bg)' : 'transparent',
                  transition: 'background 0.15s, border-color 0.2s ease',
                  animationDelay: `${i * 30}ms`,
                }}
                onMouseEnter={(e) => {
                  if (!isActive) e.currentTarget.style.background = 'var(--fqp-hover-subtle)';
                }}
                onMouseLeave={(e) => {
                  if (!isActive) e.currentTarget.style.background = 'transparent';
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{
                    fontWeight: isActive ? 700 : 500,
                    fontSize: '14px',
                    color: isActive ? 'var(--fqp-text)' : 'var(--fqp-text-muted)',
                  }}>
                    {evt.league_name}
                  </span>
                  <span style={{
                    fontSize: '11px', fontWeight: 600,
                    color: isActive ? color : 'var(--fqp-text-muted)',
                    background: isActive ? `${color}20` : 'transparent',
                    padding: '2px 8px', borderRadius: '10px',
                  }}>
                    {evt.match_count}
                  </span>
                </div>
                <div style={{ fontSize: '10px', color: 'var(--fqp-text-muted)', marginTop: '2px' }}>
                  {String(evt.first_match).slice(0, 10)} → {String(evt.last_match).slice(0, 10)}
                </div>
              </div>
            );
          })}
        </div>

        {/* ── Right: match data panel ── */}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{
            marginBottom: '12px', padding: '12px 16px',
            background: 'var(--fqp-panel-overlay)', borderRadius: '8px',
            display: 'flex', alignItems: 'center', gap: '16px',
          }}>
            <span style={{ fontWeight: 700, fontSize: '16px' }}>
              {isAll ? '全部赛事' : selectedLeague}
            </span>
            <span style={{ color: 'var(--fqp-text-muted)', fontSize: '13px' }}>
              {total} 场比赛 · 全部具备体彩官方编号
            </span>
            {selectedEvent && (
              <span style={{ color: 'var(--fqp-text-muted)', fontSize: '12px' }}>
                {String(selectedEvent.first_match).slice(0, 10)} → {String(selectedEvent.last_match).slice(0, 10)}
              </span>
            )}
          </div>

          {leagueMatches.length > 0 ? (
            <>
              <div style={{
                background: 'var(--fqp-panel)', borderRadius: '8px',
                padding: 0, overflow: 'hidden',
              }}>
                <DataTable
                  columns={matchColumns}
                  rows={leagueMatches}
                  emptyText="该赛事暂无比赛"
                  onRowClick={(row) => setSelectedMatchId(row.source_row_id)}
                  rowKey={(row) => `${row.source}-${row.source_row_id}`}
                  selectedRowKey={selectedMatchId}
                />
              </div>
              {total > PAGE_SIZE && (
                <div style={{ display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: '10px', marginTop: '12px' }}>
                  <button className="fqp-btn" disabled={offset === 0} onClick={() => loadMatches(isAll ? null : selectedLeague, 0)}>首页</button>
                  <button className="fqp-btn" disabled={offset === 0} onClick={() => loadMatches(isAll ? null : selectedLeague, Math.max(0, offset - PAGE_SIZE))}>上一页</button>
                  <span style={{ fontSize: '12px', color: 'var(--fqp-text-muted)' }}>第 {page}/{pageCount} 页 · 每页 {PAGE_SIZE} 场</span>
                  <button className="fqp-btn" disabled={offset + PAGE_SIZE >= total} onClick={() => loadMatches(isAll ? null : selectedLeague, offset + PAGE_SIZE)}>下一页</button>
                </div>
              )}
            </>
          ) : (
            <EmptyState icon="⚽" title="暂无比赛" description="该赛事下没有找到比赛数据" />
          )}
        </div>
      </div>

      <MatchDetailDrawer compact
        matchId={selectedMatchId}
        onClose={() => setSelectedMatchId(null)}
      />
    </div>
  );
}
