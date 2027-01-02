import RoomLink from '../war-room/RoomLink';
import { useEffect, useRef, useState } from 'react';
import type { TodayMatch, SportterySalesWindow } from '../../core/types';
import { matchSaleStatusLabel, matchStatusLabel } from '../../shared/constants';
import { kickoffValue, loadActiveMatches, useCatalogReader } from './activeMatches';
import DailyGuide from '../../pages/DailyGuide';
import { Summary } from './FixtureReport';
import { formatTime } from './presentation';
import useReadOnlyResource from './useReadOnlyResource';

export async function dailyMatches(day: string, read: ReturnType<typeof useCatalogReader> = params => loadActiveMatches(params), manual = false) {
  const rows = new Map<number, TodayMatch>();
  let offset = 0;
  do {
    const page = await read({ scope: 'day', offset, date_from: day, date_to: day }, manual);
    if (page.scope !== 'day' || page.offset !== offset) throw Error('赛事分页已变化，请刷新');
    for (const match of page.matches) {
      if (match.business_date !== day) throw Error('比赛业务日不符');
      rows.set(match.match_id, match);
    }
    offset += page.matches.length;
    if (offset >= page.total) break;
    if (!page.matches.length) throw Error('赛事分页已变化，请刷新');
  } while (true);
  return [...rows.values()].sort((a,b) => (a.match_num_str || '').localeCompare(b.match_num_str || ''));
}

export function BusinessDay({ today, windowData }: { today: string; windowData?: Pick<SportterySalesWindow, 'is_open' | 'closes_at'> }) {
  const [date, setDate] = useState('');
  const day = date || today;
  const read = useCatalogReader();
  const list = useReadOnlyResource(manual => dailyMatches(day, read, manual), 60000, !!day, day);
  const open = windowData?.is_open && kickoffValue(windowData.closes_at) <= Date.now()
    ? false : windowData?.is_open;
  return <>
    <DailyGuide total={list.error || !list.data ? '—' : list.data.length} day={day} />
    <section id="business-day" tabIndex={-1} className="cc-panel day-list" aria-label="体彩全日比赛">
    <div className="cc-panel-heading"><h3>全日比赛 · {list.data?.length ?? '—'} 场</h3>
      <label>体彩业务日 <input type="date" value={day} onChange={e => setDate(e.target.value)} /></label>
      {date && <button onClick={() => setDate('')}>回到今天</button>}
    </div>
    <p>{open === false ? '当前休市 · 不可购买' : open ? '销售时段内 · 具体玩法以投注中心为准' : '销售时段待核实'}　<a href="#/betting">投注中心</a></p>
    <p className="cc-muted"><a href="#/matches">搜索全部赛程</a>　北京时间 · 主胜 / 平局 / 客胜。购买评价保留当时判断，临场变化和赛后复盘见各场报告。</p>
    {list.error && <p role="alert">清单刷新失败，已有内容可能过期。<button onClick={() => void list.refresh()}>重试</button></p>}
    {list.loading && <p>读取赛事…</p>}
    {list.data?.length === 0 && <p>该业务日暂无已采集比赛</p>}
    {list.data?.map(m => {
      const id = m.match_id;
      const finished = m.ft_home != null && m.ft_away != null;
      const future = kickoffValue(m.kickoff_time) > Date.now();
      return <article key={id} className="day-game">
        <small>{m.match_num_str} · {m.league_name} · {formatTime(m.kickoff_time)} · {finished ? '已完赛' : matchStatusLabel(m.match_status)}
          {future && !finished && (open === false ? ' · 休市' : open && m.sale_status ? ' · '+(m.sale_status === 'selling' ? '场次开售，玩法待核' : matchSaleStatusLabel(m.sale_status)) : ' · 销售待核实')}</small>
        <h3>{m.home_team_name}　{finished ? m.ft_home+' : '+m.ft_away : 'VS'}　{m.away_team_name}</h3>
        <DaySummary id={id} />
        <nav><RoomLink official={id} />　<a href={'#/matches/'+id}>比赛详情</a>　<a href={'#/analysis?section=pre_match&match='+id}>推荐与赔率</a></nav>
      </article>;
    })}
  </section></>;
}

function DaySummary({ id }: { id: number }) {
  const target = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState<boolean | null>(typeof IntersectionObserver === 'undefined' ? true : null);
  useEffect(() => {
    if (!target.current || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(entries => {
      const visible = entries[entries.length - 1].isIntersecting;
      setNear(previous => visible || (previous === null ? null : false));
    }, { rootMargin: '300px' });
    observer.observe(target.current);
    return () => observer.disconnect();
  }, []);
  return <div ref={target}>{near === null ? <p>待加载比赛判断</p> : <Summary id={id} polling={near} />}</div>;
}
