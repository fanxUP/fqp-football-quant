import RoomLink from '../features/war-room/RoomLink';
import { kickoffValue } from '../features/command-center/activeMatches';
import { useEffect, useRef, useState } from 'react';
import PageHeader from '../shared/components/PageHeader';
import Skeleton from '../shared/components/Skeleton';
import TeamName from '../shared/components/TeamName';
import { matchResultStatusLabel, matchSaleStatusLabel, matchStatusLabel } from '../shared/constants';
import MatchEvidence from '../features/command-center/MatchEvidence';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';
import { formatTime } from '../features/command-center/presentation';
import { useCatalogReader } from '../features/command-center/activeMatches';
import type { MatchCatalogQuery } from '../core/types';
import useMatchCenterState, { matchAnalysisHref, matchFilters } from './useMatchCenterState';
import './MatchesPage.css';

const PAGE_SIZE = 50;

export default function MatchesPage() {
  const [state, update] = useMatchCenterState();
  const { query, league, status, sort, page, selectedId, scope, historyDate, upcoming } = state;
  const request: MatchCatalogQuery = { limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE, q: query, league, status, sort, scope,
    ...(upcoming ? { upcoming_only: true } : {}),
    selected_id: selectedId ?? undefined, ...(scope === 'history' ? { date_from: historyDate, date_to: state.historyEnd || historyDate } : {}) };
  const requestKey = JSON.stringify(request);
  // Bind each response to its query; a slower earlier query must not replace it.
  const read = useCatalogReader();
  const fetchMatches = async (manual: boolean) => ({ ...await read(request, manual), requestKey });
  const list = useReadOnlyResource(fetchMatches, 30_000, scope === 'current', requestKey);
  const data = list.data?.requestKey === requestKey ? list.data : null;
  const matches = data?.matches;
  const leagues = [...(data?.leagues ?? [])];
  const statuses = [...(data?.statuses ?? [])];
  // Keep disappearing filter values visible until the user clears them.
  if (league && !leagues.includes(league)) leagues.push(league);
  if (status && !statuses.includes(status)) statuses.push(status);
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const currentPage = data ? Math.floor(data.offset / PAGE_SIZE) + 1 : page;
  useEffect(() => { if (data && page !== currentPage) update({ page: currentPage, warning: state.warning }); }, [data, page, currentPage, state.warning, update]);
  const current = matches ?? [];
  const selected = selectedId === null ? current[0] : current.find(match => match.match_id === selectedId);
  const rows = useRef<HTMLUListElement>(null);
  const preview = useRef<HTMLDivElement>(null);
  const showPreview = useRef(false);
  const selectedKey = selected?.match_id;
  useEffect(() => {
    if (selectedId === null || selectedKey !== selectedId) return;
    const listNode = rows.current;
    const row = listNode?.querySelector('.is-selected');
    if (listNode && row) {
      const bounds = listNode.getBoundingClientRect();
      const item = row.getBoundingClientRect();
      if (item.top < bounds.top || item.bottom > bounds.bottom) {
        listNode.scrollTop += item.top - bounds.top - 4;
      }
    }
    if (showPreview.current) {
      showPreview.current = false;
      preview.current?.focus({ preventScroll: true });
      preview.current?.scrollIntoView?.({ block: 'start' });
    }
  }, [selectedId, selectedKey]);
  const targetExists = data?.selected_in_scope;
  const filteredActive = Boolean(query || league || status || upcoming || sort !== 'asc');
  function detailHref(id: number) {
    const filters = matchFilters(state);
    return `#/matches/${id}${filters}`;
  }
  function resetFilters() { update({ query: '', league: '', status: '', sort: 'asc', upcoming: false, page: 1, selectedId: null }); }
  function changePage(next: number) { update({ page: next, selectedId: null }); }
  function selectMatch(id: number) {
    if (!current.some(match => match.match_id === id)) return;
    showPreview.current = window.innerWidth <= 900;
    if (id === selectedId) {
      if (showPreview.current) {
        showPreview.current = false;
        preview.current?.focus({ preventScroll: true });
        preview.current?.scrollIntoView?.({ block: 'start' });
      }
      return;
    }
    update({ selectedId: id });
  }

  return <div className="mc-page">
    <PageHeader
      title="比赛列表"
      subtitle={scope === 'history' ? '按体彩业务日查赛果，结束日留空只查一天，跨夜比赛可能归在开球前一天。' : upcoming ? '只显示计划开球时间还没到的比赛，销售状态请看每场记录。' : '包括未来赛程和近48小时内尚未确认结束的比赛。'}
      actions={scope === 'history'
        ? <a className="fqp-btn fqp-btn-secondary" href="#/reports">查看复盘与报告</a>
        : <a className="fqp-btn fqp-btn-secondary" href="#/analysis?section=pre_match">查看今日预测</a>}
    />
    <a className="cc-detail-link" href="#/">全日比赛 · 按体彩业务日查看预测与复盘</a>
    <section className="mc-toolbar cc-panel" aria-label="赛事筛选">
      <label>赛事范围<select aria-label="赛事范围" value={upcoming ? 'upcoming' : scope} onChange={event => update({ upcoming: event.target.value === 'upcoming', scope: event.target.value === 'history' ? 'history' : 'current', page: 1, selectedId: null })}><option value="current">当前赛程</option><option value="upcoming">只看未到开球时间</option><option value="history">历史档案 · 查赛果</option></select></label>
      {scope === 'history' && <label>体彩业务日<input type="date" aria-label="体彩业务日" value={historyDate} onChange={event => { if (event.target.value) update({ historyDate: event.target.value, historyEnd: state.historyEnd >= event.target.value ? state.historyEnd : '', page: 1, selectedId: null }); }} /></label>}
      {scope === 'history' && <label>结束日（可选）<input type="date" min={historyDate} value={state.historyEnd}
        onChange={event => {
          const end = event.target.value;
          if (!end || end >= historyDate) update({ historyEnd: end, page: 1, selectedId: null });
        }} /></label>}
      <label>搜索赛事<input type="search" placeholder="球队、联赛、赛事 ID 或编号" value={query} onChange={event => update({ query: event.target.value, page: 1, selectedId: null })} /></label>
      <label>联赛<select aria-label="联赛" value={league} onChange={event => update({ league: event.target.value, page: 1, selectedId: null })}><option value="">全部联赛</option>{leagues.map(value => <option key={value} value={value}>{value}</option>)}</select></label>
      <details className="mc-options">
        <summary>更多筛选{status && ` · ${matchStatusLabel(status)}`}{sort === 'desc' && ' · 从晚到早'}</summary>
      <label>赛事状态<select aria-label="赛事状态" value={status} onChange={event => update({ status: event.target.value, page: 1, selectedId: null })}><option value="">全部状态</option>{statuses.map(value => <option key={value} value={value}>{matchStatusLabel(value)}</option>)}</select></label>
      <label>开球排序<select aria-label="开球排序" value={sort} onChange={event => update({ sort: event.target.value === 'desc' ? 'desc' : 'asc', page: 1, selectedId: null })}><option value="asc">开球时间从早到晚</option><option value="desc">开球时间从晚到早</option></select></label>
      </details>
      <button type="button" onClick={resetFilters} disabled={!filteredActive}>重置筛选</button>
    </section>
    <div className="mc-fetch-status" role="status">
      <div>{list.error ? <span className="mc-error">{list.error}{data && ' · 保留上次成功数据；本次刷新未成功'}</span> : <span>{list.loading || !data ? '加载赛事…' : `本页 ${current.length} 场 · 筛选总数 ${data.total} 场`}</span>}
        {list.receivedAt !== null && <span> · 列表读取于 {new Date(list.receivedAt).toLocaleTimeString('zh-CN', { hour12: false })}</span>}
      </div><button type="button" onClick={() => void list.refresh()}>刷新赛事</button>
    </div>
    {state.warning && <p className="mc-target-notice" role="status">{state.warning}</p>}
    {data && selectedId !== null && !selected && <div className="mc-target-notice" role="status">
      <p>{targetExists ? `指定比赛被当前筛选隐藏：#${selectedId}` : `当前查询范围内未找到比赛 #${selectedId}，可切换历史档案或查看详情。`}</p>
      {targetExists && <button type="button" onClick={() => update({ query: '', league: '', status: '', sort: 'asc', upcoming: false, page: 1 })}>清除筛选查看该比赛</button>}
      <a href={detailHref(selectedId)}>查看指定比赛详情</a>
    </div>}
    <div className="mc-workbench">
      <section className="cc-panel mc-list" aria-label="赛事列表">
        <div className="cc-panel-heading"><strong>{scope === 'history' ? '历史比赛' : '比赛对阵'}</strong></div>
        {list.loading || (!data && !list.error) ? <Skeleton variant="card" height={100} count={5} /> : current.length ? <>
          <ul ref={rows} className="mc-rows" tabIndex={0} aria-label="赛事条目">{current.map(match => <li className={selected?.match_id === match.match_id ? 'is-selected' : ''} key={match.match_id}>
            <div className="mc-row-meta">
              <strong>{match.match_num_str || `#${match.match_id}`}</strong><span>{match.league_name}</span><span>{scope === 'history' && match.kickoff_time.slice(0, 4) + '/'}{formatTime(match.kickoff_time)}</span>
              <span>{match.status_note || matchStatusLabel(match.match_status)}</span>
              {scope === 'current' && match.sale_status && <span>销售记录 · {matchSaleStatusLabel(match.sale_status)}</span>}
              {scope === 'history' && match.result_status && <span>{matchResultStatusLabel(match.result_status)}</span>}
            </div>
            <div className="mc-teams"><TeamName name={match.home_team_name} /><span className="fqp-versus">{scope === 'history' && match.ft_home != null && match.ft_away != null ? `${match.ft_home} : ${match.ft_away}` : 'VS'}</span><TeamName name={match.away_team_name} /></div>
            <div className="mc-row-actions">
              <RoomLink official={match.match_id} />
              <button type="button" aria-pressed={selected?.match_id === match.match_id} aria-label={`快速预览 ${match.match_num_str || `#${match.match_id}`} ${match.home_team_name} VS ${match.away_team_name}`} onClick={() => selectMatch(match.match_id)}>{selected?.match_id === match.match_id ? '当前预览' : '快速预览'}</button>
              <a href={detailHref(match.match_id)} aria-label={`完整详情 ${match.match_num_str || `#${match.match_id}`}`}>完整详情</a>
              <a href={matchAnalysisHref(match.match_id, state)}>{scope === 'history' || kickoffValue(match.kickoff_time) <= Date.now() ? '回看赛前记录' : '查本场推荐'}</a>
            </div>
          </li>)}</ul>
          <nav className="mc-pagination" aria-label="赛事分页"><button type="button" disabled={currentPage === 1} onClick={() => changePage(currentPage - 1)}>上一页</button><span>第 {currentPage} / {pages} 页</span><button type="button" disabled={currentPage === pages} onClick={() => changePage(currentPage + 1)}>下一页</button></nav>
        </> : !list.error && <div className="mc-empty"><h2>{filteredActive ? '没有匹配的赛事' : scope === 'current' ? '暂无当前比赛' : '所选日期暂无历史档案'}</h2><p>{filteredActive ? '可修改搜索条件或重置筛选。' : '可切换查询范围或手动刷新。'}</p></div>}
      </section>
      {selected && <div className="mc-preview" ref={preview} tabIndex={-1}>
        <button className="mc-return" type="button" onClick={() => rows.current?.querySelector<HTMLButtonElement>('.is-selected button')?.focus()}>返回所选比赛</button>
        <MatchEvidence key={`${selected.match_id}:${selected.home_team_name}:${selected.away_team_name}`} match={selected} detailHref={detailHref(selected.match_id)} />
      </div>}
    </div>
  </div>;
}
