import { useState } from 'react';
import { api } from '../core/apiClient';
import type { EnglishGroup, DetailProgress } from '../core/types';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';
import Card from '../shared/components/Card';
import './EnglishBackfill.css';

const fmt = (n: number) => n.toLocaleString('zh-CN');
const stamp = (v: string) => new Date(v).toLocaleString('zh-CN', {timeZone: 'Asia/Shanghai', hour12: false});

function Meter({ label, value, max }: {label: string; value: number; max: number}) {
  return <div>
    <span>{label}</span>
    <strong>{fmt(value)} / {fmt(max)}</strong>
    {max > 0 && <><progress aria-label={label} value={value} max={max} /> {(100 * value / max).toFixed(1)}%</>}
  </div>;
}

function Odds({ groups }: { groups: EnglishGroup[] }) {
  const sum = (key: Exclude<keyof EnglishGroup,'issues'|'league'|'season'>) =>
    groups.reduce((n,g) => n + (g[key] ?? 0), 0);
  const target = sum('target');
  const issues = groups.flatMap(g => g.issues.map(i => ({ ...i, league:g.league, season:g.season })));
  const rows = issues.map(i => [i.league,i.season,i.mid,i.kickoff,i.errors.join(' / ')]);
  const csv = [['联赛','赛季','球探比赛ID','开赛时间（北京）','异常原因'],...rows]
    .map(row => row.map(s => '"' + s.replace(/"/g,'""') + '"').join(',')).join('\r\n');
  return <>
    <div className="bf-grid">
      <Meter label="页面下载" value={sum('pages')} max={target*9}/>
      <Meter label="整场下载齐全" value={sum('downloaded')} max={target}/>
      <Meter label="已核验" value={sum('checked')} max={target}/>
      <Meter label="全部 17 组通过" value={sum('passed')} max={target}/>
    </div>
    <p>待下载齐全 {fmt(target-sum('downloaded'))} 场 · 等待核验 {fmt(sum('downloaded')-sum('checked'))} 场 ·
      正式赔率库 {groups.some(g => g.published == null) ? '暂无法核实' : '完整 ' + fmt(sum('published')) + ' 场'} ·
      {groups.every(g => g.partial != null && g.publishedGroups != null) &&
        <>部分入库 {fmt(sum('partial'))} 场 · 已入库 {fmt(sum('publishedGroups'))} / {fmt(target * 17)} 组 · </>}
      有时间证据 {fmt(sum('evidence'))} 场</p>
    <p>已解析 {fmt(sum('parsed'))} 组 · 通过核验的组合含 {fmt(sum('quotes'))} 条按来源开球时间统计的赛前报价，跨来源时间冲突另核。正式库按公司和玩法统计快照，17 组齐全才计入完整场次。时间证据来自历史批次 3，仍需检查预测时点。</p>
    <details>
      <summary>按赛季查看覆盖 · 欧赔 / 让球 / 大小球</summary>
      <div className="bf-scroll" tabIndex={0}>
        <table><caption>有效组合数 / 目标组合数，每场分别核验 9、4、4 家公司</caption>
          <thead><tr>{['赛事','比分 / 赛程','完整通过 / 目标','欧赔','让球','大小球','异常场次'].map(x => <th key={x}>{x}</th>)}</tr></thead>
          <tbody>{groups.map(g => <tr key={g.league+g.season}>
            <th>{g.league} {g.season}</th><td>{g.scores} / {g.fixtures}</td><td>{g.passed} / {g.target}</td>
            <td>{g.europe} / {g.target*9}</td><td>{g.asian} / {g.target*4}</td><td>{g.overunder} / {g.target*4}</td><td>{g.issues.length}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details>
    {issues.length > 0 ? <details>
      <summary>异常明细 · {issues.length} 场需复核，通过核验的公司与玩法可独立入库</summary>
      <a download="赔率异常.csv" href={'data:text/csv;charset=utf-8,'+encodeURIComponent('\uFEFF'+csv)}>导出当前异常 CSV</a>
      {issues.map(i => <article className="monitor-row" key={i.mid}>
        <b>{i.league} {i.season} · 球探 #{i.mid} · {i.kickoff}（北京）</b>
        <span>{i.errors.join(' / ')}</span>
      </article>)}
    </details> : <p>所选范围已核验部分暂无异常。</p>}
  </>;
}

const sections = {stats:'技术统计',lineups:'首发阵容',appearances:'出场分钟',injuries:'伤停记录',events:'比赛事件'};

function DetailCoverage({data:d}: {data: DetailProgress}) {
  return <section aria-label="跨赛事明细">
    <h3>跨赛事比赛明细 · 全部 {fmt(d.target)} 场</h3>
    <div className="bf-grid">{Object.entries(sections).map(([key,label]) =>
      <Meter key={key} label={label} value={d.counts[key]} max={d.target}/>)}</div>
    <p>正式库按场去重 · 赛季文件贡献 {fmt(d.bulk)} 场基础统计 · 出场分钟 {fmt(d.counts.appearances)} 场。伤停只计有记录的比赛。</p>
    {d.espn != null && <p>ESPN 补充统计 {d.espn} 场，其中 {d.reconstructed} 场按常规时间射门事件汇总。球探页缺项可由其他来源补齐。</p>}
    {d.report && <>
      <p>阵容与分钟均已入库 {fmt(d.target-d.report.pending)} / {fmt(d.target)} 场 · 待补 {fmt(d.report.pending)} 场</p>
      <p>ESPN 每小时增量 · {stamp(d.report.at)}（北京） · 本轮{d.report.status} · 已请求 {d.report.requests} 次</p>
      <details><summary>阵容回填异常与待核对 · {fmt(d.report.issues.length)} 场</summary>
        {[...new Set(d.report.issues.map(i=>i.reason))].map(reason=>{
          const list=d.report!.issues.filter(i=>i.reason===reason);
          return <details key={reason}><summary>{reason} · {list.length} 场</summary>
            {list.map(i=><p key={i.mid}>{i.title} · 球探 #{i.mid}</p>)}</details>;
        })}
      </details>
    </>}
    {d.performance != null && <p>球员个人技术表现 · {fmt(d.performance)} / {fmt(d.target)} 场，待补 {fmt(d.target - d.performance)} 场</p>}
    {d.live?.map(r => <p key={r.source}>{r.source} · {stamp(r.at)}（北京） · {r.status === 'error' ? '本次采集失败' : r.source === 'FPL' ? `英超可用性已核对 ${r.teams} 队` : `英超、英冠、英甲赛前 90 分钟内 ${r.window} 场，取得首发 ${r.teams} 队`}{r.status === 'partial' && '，部分数据未通过检查'}</p>)}
    {!!d.statsPending?.length && <details>
      <summary>技术统计待补 · {fmt(d.statsPending.length)} 场</summary>
      {d.statsPending.map(item => <p key={item.mid}>{item.title} #{item.mid}{item.partial?.length ? ` · 已核实 ${item.partial.join("、")}，总射门待补` : ""}</p>)}
    </details>}
    {d.feeds?.map(f => <p key={f.name} role={f.error || f.failed ? 'alert' : undefined}>
      {f.name} 批量更新 · {stamp(f.at)}（北京） · {f.error ? `远端更新失败（${f.error}），尝试使用本地文件` : `更新 ${f.changed} 个文件`}
      {' · '}{f.failed ? `${f.failed} 项导入失败` : f.complete ? '导入检查完成' : '尚无完整导入回执'}
    </p>)}
    {d.minuteSources && <p>分钟来源 · Opta {fmt(d.minuteSources.opta_reported ?? 0)} 场 · FPL {fmt(d.minuteSources.fpl_reported ?? 0)} 场 · Transfermarkt {fmt(d.minuteSources.tm_reported ?? 0)} 场 · 多来源核实 {fmt(d.minuteSources.mixed_reported ?? 0)} 场 · 常规时间估算 {fmt(d.minuteSources.estimated_regulation_90 ?? 0)} 场</p>}
    {d.seasonUpdate && <><p>当季更新 {stamp(d.seasonUpdate.at)}（北京） · FPL 已结束 {d.seasonUpdate.weeks.length} 轮
      {d.seasonUpdate.status.i != null && <> · 当前快照含伤病 {d.seasonUpdate.status.i} 人、出战存疑 {d.seasonUpdate.status.d ?? 0} 人、停赛 {d.seasonUpdate.status.s ?? 0} 人，未计入历史伤停。</>}</p>
      {d.seasonUpdate.errors.map(([key,msg])=><p role="alert" key={key}>更新异常 · {key} · {msg}</p>)}</>}
    <p>球探已处理 {fmt(d.pages)} / {fmt(d.target*2)} 页 · 当日请求 {d.used ?? '未知'} / {d.budget}
      {d.used === d.budget && ' · 额度已用完，北京时间 08:00 重置'}
      {d.latest && <> · 最近入库 {stamp(d.latest)}（北京）</>}</p>
    {d.incomplete && <p role="alert">部分日志无法读取，页面进度可能不完整。</p>}
    {d.gaps && <details><summary>赛季批量范围内仍缺数据 · {d.gaps.length} 场</summary>
      <p>统计核对英超、英冠、英甲 2024/25 至 2026/27，首发和分钟核对这三个赛季英超。包含附加赛、更新延迟及未匹配场次，仍由逐场队列补充。</p>
      {d.gaps.map(i=><article key={i.mid} className="monitor-row"><b>{i.title} · #{i.mid}</b><span>缺 {i.errors.join('、')}</span></article>)}
    </details>}
    <details><summary>球探页面异常与缺项 · {d.issues.length} 场</summary>
      {d.issues.map(i=><article key={i.mid} className="monitor-row"><b>{i.title} · #{i.mid}</b><span>{i.errors.join(' / ')}</span></article>)}
    </details>
  </section>;
}

export default function EnglishBackfill() {
  const resource = useReadOnlyResource(() => api.ops.englishBackfill(), 60_000);
  const [league, setLeague] = useState('');
  const [season, setSeason] = useState('');
  const data = resource.data;
  const matches = (g: {league:string; season:string}) => (!league || g.league === league) && (!season || g.season === season);
  const groups = data?.groups.filter(matches) ?? [];
  const total = (k: 'fixtures'|'scores'|'eligible') => groups.reduce((n,g) => n+g[k],0);
  return <Card title="数据采集与回填中心" className="bf-panel" subtitle="英格兰球队历史数据 · 只读，每分钟刷新"
    action={<button type="button" className="fqp-btn" disabled={resource.refreshing} onClick={() => void resource.refresh()}>刷新进度</button>}>
    {resource.error && <p role="alert">回填进度读取失败。{data && '以下保留上次成功读取的快照。'}</p>}
    {!data && resource.loading && <p role="status">正在读取回填进度…</p>}
    {data && <>
      {data.details ? <DetailCoverage data={data.details}/> : data.details === null && <p>跨赛事队列或日志暂不可读。</p>}
      <h3>英超与英冠 · 比分和赔率</h3>
      <div className="bf-filters">
        <label>联赛 <select value={league} onChange={e => setLeague(e.target.value)}>
          <option value="">全部联赛</option>{[...new Set(data.groups.map(g=>g.league))].map(v=><option key={v}>{v}</option>)}
        </select></label>
        <label>赛季 <select value={season} onChange={e => setSeason(e.target.value)}>
          <option value="">全部赛季</option>{[...new Set(data.groups.map(g=>g.season))].sort().map(v=><option key={v}>{v}</option>)}
        </select></label>
      </div>
      <p>赛程 <b>{fmt(total('fixtures'))}</b> 场 · 有比分 <b>{fmt(total('scores'))}</b> 场 · 符合比分模拟训练条件 <b>{fmt(total('eligible'))}</b> 场</p>
      {data.available ? <>
        <Odds groups={data.groups.filter(matches)}/>
        <p>北京时间 · 全批下载目录 {stamp(data.downloadAt)} · 核验报表 {stamp(data.auditAt)}
          {data.stale ? ' · 下载目录超过 5 分钟未更新，请检查任务' : data.etaMinutes != null ? ' · 按近期速度全批下载还需约 '+Math.max(1,data.etaMinutes)+' 分钟' : ''}</p>
      </> : <p role="alert">赔率报表缺失或正在更新，暂无法核实进度。比分取自已发布的联赛数据。</p>}
    </>}
  </Card>;
}
