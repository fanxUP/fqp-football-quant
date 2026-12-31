import { useState } from 'react';
import { api } from '../core/apiClient';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';
import { modelNameLabel, optionLabel, playTypeLabel } from '../shared/constants';
import './RecommendationHistory.css';

interface Props { day: string; matchId?: number; initial?: number; archives?: {day: string; run: number | null}[] }

function Attempts({ day, matchId, initial }: Props) {
  const [run, setRun] = useState<number | undefined>(initial);
  const [missed, setMissed] = useState(false);
  const [hitsOnly, setHitsOnly] = useState(false);
  const resource = useReadOnlyResource(async () => {
    const page = await api.recommendationChecks(day, run);
    if (!Array.isArray(page.runs) || (page.runs.length && (!page.check
      || page.check.id !== (run ?? page.runs[0].id) || !Array.isArray(page.check.matches)))) {
      throw new Error('存档格式不完整');
    }
    return page;
  }, 60_000, false, String(run ?? 'latest'));
  if (resource.error) return <p role="alert">筛选记录读取失败。<button type="button" onClick={() => void resource.refresh()}>重新读取</button></p>;
  const data = resource.data;
  if (!data || (run != null && data.check?.id !== run)) return <p role="status">正在读取当时的筛选记录…</p>;
  if (!data.available) return <p>逐场存档尚未启用。</p>;
  const check = data.check;
  if (!check) return <p>当天没有保存筛选记录，无法还原逐场原因。</p>;
  const rows = check.matches;
  const included = rows.filter(row => row.selected).length;
  const rejectedHits = rows.filter(row => !row.selected && row.review?.status === 'hit');
  const visible = matchId ? rows.filter(row => row.matchId === matchId)
    : hitsOnly ? rejectedHits : rows.filter(row => !missed || !row.selected);
  function tally(selected: boolean) {
    const group = rows.filter(row => row.selected === selected);
    const hits = group.filter(row => row.review?.status === 'hit').length;
    const misses = group.filter(row => row.review?.status === 'miss').length;
    const excluded = group.length - hits - misses;
    return <p><b>{selected ? '已选中' : '未选中'}</b> · {hits + misses
      ? `猜对 ${hits} 场，猜错 ${misses} 场` : '暂无可核对的场次'}
      {excluded > 0 && `，另有 ${excluded} 场未计入`}</p>;
  }
  return <>
    {matchId && <p>{day} 共 {data.runs.length} 次检查 · {initial ? '默认定位本场最近一次记录' : '未找到本场明细，无法判断筛选原因'}</p>}
    <label>检查时间（北京）
      <select value={check.id} onChange={event => { setRun(Number(event.target.value)); setMissed(false); setHitsOnly(false); }}>
        {data.runs.map((item, i) => <option key={item.id} value={item.id}>
          {item.time} · {item.tickets ? '生成 ' + item.tickets + ' 张模拟票' : '未出票'}{i === 0 ? '（最新）' : ''}
        </option>)}
      </select>
    </label>
    <p>{check.note}</p>
    {!matchId && rows.length > 0 && <header>
      <b>本次筛选 {rows.length} 场，选中 {included} 场</b>
      <label><input type="checkbox" checked={missed} onChange={event => { setMissed(event.target.checked); setHitsOnly(false); }} /> 只看未选中</label>
    </header>}
    {!matchId && rows.some(row => row.review) && <section className="screening-review">
      <h3>这次筛选错过了哪些比赛？</h3>
      {included > 0 && tally(true)}
      {included < rows.length && tally(false)}
      <small>只核对当时保存的选项。没有选项、赛果待确认、资料不全或比赛作废的场次均未计入。猜对单场不代表整张票能盈利。</small>
      {rejectedHits.length > 0 && <button type="button" className="fqp-btn fqp-btn-secondary"
        aria-pressed={hitsOnly} onClick={() => { setHitsOnly(!hitsOnly); setMissed(!hitsOnly); }}>
        {hitsOnly ? '显示全部比赛' : `只看落选但猜对的 ${rejectedHits.length} 场`}</button>}
    </section>}
    {!rows.length ? <p>这次检查没有保存逐场证据，具体原因不详。</p>
      : !visible.length && <p>{matchId ? '这次没有记录本场，无法确认原因。' : '本次记录的比赛全部入选。'}</p>}
    {visible.map(({ matchId: id, home, away, selected, reason, pick, review }) => <article key={id}>
      <header><b>{selected ? '已选中' : '未选中'}</b><a href={'#/war-room/' + id}>{home} 对 {away}</a></header>
      <p>{reason}</p>
      {pick && <small>{modelNameLabel(pick.model_name)} · {playTypeLabel(pick.play_type)}
        {pick.play_type === 'rqspf' && (pick.handicap == null ? '（让球数未知）' : '（主队 ' + (pick.handicap > 0 ? '+' : '') + pick.handicap + '）')}
        {' · '}{optionLabel(pick.play_type, pick.option_code)} · 当时估计 {(pick.model_probability * 100).toFixed(1)}% · 赔率 {pick.sp_value.toFixed(2)}
        {' · 预计回报率 '}{(pick.ev * 100).toFixed(1)}%</small>}
      {!pick ? <p>当时没有保存具体选项，无法核对。</p> : review && <p>
        {'actual' in review ? <><b>{review.status === 'hit' ? '猜对了' : '猜错了'}</b> · 实际结果为{optionLabel(pick.play_type, review.actual)}</>
          : { pending: '等待官方确认赛果', void: '比赛作废，未计入', incomplete: '核对所需的资料不全，未计入' }[review.status]}
      </p>}
    </article>)}
    <small>只记录进入筛选的预测。未列出的比赛可能在此前就缺少可用数据。未出票的检查不代表全天放弃。</small>
  </>;
}

export default function SelectionArchive(props: Props) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState('');
  const day = selected || props.day;
  const initial = props.archives?.find(a => a.day === day)?.run ?? undefined;
  return <div className="rec-history screening-history">
    <button type="button" className="fqp-btn fqp-btn-secondary" aria-expanded={open}
      onClick={() => setOpen(!open)}>{open ? '收起筛选记录' : props.matchId ? '查看本场当时的筛选记录' : '查看当天逐场筛选记录'}</button>
    {open && props.archives && props.archives.length > 1 && <label>筛选日期
      <select value={day} onChange={e => setSelected(e.target.value)}>
        {props.archives.map(a => <option key={a.day} value={a.day}>{a.day}{a.run ? ' · 有本场记录' : ' · 无本场明细'}</option>)}
      </select></label>}
    {open && <Attempts key={day + '/' + props.matchId + '/' + initial} {...props} day={day} initial={initial} />}
  </div>;
}
