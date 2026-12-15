import { useState } from 'react';
import { api } from '../core/apiClient';
import type { ScreeningSummary } from '../core/types';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';

type Group = ScreeningSummary['groups'][number];

function Reason({ group }: { group: Group }) {
  const { hit, miss, pending, void: invalid, incomplete, noPick } = group;
  const scored = hit + miss;
  const total = scored + pending + invalid + incomplete + noPick;
  const excluded = [
    noPick && `没有保存选项 ${noPick} 场`, pending && `等赛果 ${pending} 场`,
    invalid && `作废 ${invalid} 场`, incomplete && `资料不全 ${incomplete} 场`,
  ].filter(Boolean).join('，');
  return <article>
    <header><b>{group.reason}</b><span>落选 {total} 场</span></header>
    <p>{scored ? <>能核对 {scored} 场，<strong>猜对 {hit} 场</strong>，猜错 {miss} 场（猜对比例 {(hit / scored * 100).toFixed(1)}%）</>
      : '暂无可核对的比赛'}</p>
    {excluded && <small>{excluded}</small>}
  </article>;
}

function Summary({ day, days }: { day: string; days: number }) {
  const { data, error, refresh } = useReadOnlyResource(() => api.screeningSummary(day, days), 60000, false);
  if (error) return <p role="alert">落选统计读取失败。<button type="button" onClick={() => void refresh()}>重试</button></p>;
  if (!data) return <p role="status">正在统计落选原因…</p>;
  if (!data.available) return <p>逐场存档尚未启用。</p>;
  const hits = data.groups.reduce((sum, group) => sum + group.hit, 0);
  return <>
    <p>{data.start} 至 {data.end} · 有 {data.daysRecorded} 天保存了筛选记录</p>
    {!data.daysRecorded ? <p>这段时间没有筛选记录。</p>
      : !data.groups.length ? <p>这段时间没有记录到落选比赛。</p>
      : <>
        {hits > 0 && <h3>有 {hits} 场落选比赛猜对了</h3>}
        <small>每场只算一次。期间选中过的 {data.selected} 场已排除，其余按最后一次记录归类。按猜对场数排列，比例只计算能核对的比赛。</small>
        <small>样本少时比例容易波动。单场猜对不代表整票盈利，不能单凭这个比例放宽筛选规则。</small>
        {data.groups.map(group => <Reason key={group.reason} group={group} />)}
      </>}
  </>;
}

export default function ScreeningSummaryPanel({ day }: { day: string }) {
  const [open, setOpen] = useState(false);
  const [days, setDays] = useState(30);
  return <div className="screening-history">
    <button type="button" className="fqp-btn fqp-btn-secondary" aria-expanded={open}
      onClick={() => setOpen(!open)}>{open ? '收起落选原因' : '查看落选原因'}</button>
    {open && <>
      <label>截至{day || '今天'}，查看
        <select aria-label="落选统计范围" value={days} onChange={e => setDays(Number(e.target.value))}>
          {[7, 30, 90].map(n => <option key={n} value={n}>近 {n} 天</option>)}
        </select>
      </label>
      <Summary key={day + '/' + days} day={day} days={days} />
    </>}
  </div>;
}
