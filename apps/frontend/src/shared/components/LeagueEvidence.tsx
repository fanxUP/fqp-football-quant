import type { LeagueAnalysis } from '../../core/types';

const labels: Record<string,string> = {
  europe: '欧赔', asian: '亚洲让球', overunder: '大小球', spf: '体彩胜平负', rqspf: '体彩让球胜平负',
};

export default function LeagueEvidence({ value }: { value?: LeagueAnalysis | null }) {
  if (!value) return null;
  if (!value.verified) return <p>重赛时间待核实，暂不计算本场赛前数据。</p>;
  const quotes = [...value.official, ...(value.markets ?? [])];
  return <section aria-label="赛前分析">
    <h4>赛前分析 · 截至 {value.cutoff.slice(0,16).replace('T',' ')} 北京时间</h4>
    <div className="match-form">
      {([value.home,value.away]).map(({ details: d, recent, venue, standing, intervalHours, scheduled14, last14, windowComplete },i) =>
        <div key={i}>
          <strong>{i ? '客队' : '主队'} · {standing ? `第 ${standing.rank} 名，${standing.played} 场 ${standing.points} 分` : '本季暂无积分记录'}</strong>
          <p>{i ? '客场' : '主场'}{venue.n ? `近 ${venue.n} 场 · ${venue.wins}胜 ${venue.draws}平 ${venue.losses}负，进 ${venue.gf} 失 ${venue.ga}` : '暂无记录'}</p>
          <p>近 {recent.n} 场半全场 · {Object.entries(recent.halfFull).map(([k,v]) => k+' '+v+'次').join('，') || '暂无记录'}</p>
          <p>赛前 14 天已完赛 {last14} 场{!windowComplete && `，另有 ${scheduled14} 场计划比赛`}。{intervalHours == null ? '上场时间未知' : `两次开球间隔约 ${intervalHours} 小时`}</p>
          {d && <details>
            <summary>近 {recent.n} 场明细 · 技术统计 {d.stats} 场 · 首发 {d.lineups} 场</summary>
            {d.stats > 0 ? <p>场均射门 / 射正 {d.averages[0]} / {d.averages[1]} · 对手 {d.averages[2]} / {d.averages[3]}</p> : <p>暂无射门数据</p>}
            {d.lineups > 0 && <p>首发次数靠前 · {d.starters.join('、')}</p>}
            <p>出场时间 · {d.multipleSources ? `来源记录 ${d.reported} 场，常规时间估算 ${d.estimated} 场` : `已覆盖 ${d.reported + d.estimated} 场`}</p>
            {d.loads.length > 0 && <p>累计出场靠前 · {d.loads.join('、')}</p>}
            {d.squad && <>
              {d.squad.partialEvents?.map(line => <p key={line}>ESPN 部分事件（无完整个人统计） · {line}</p>)}
              {d.squad.live?.map(line => <p key={line}>{line}</p>)}
              <p>近 5 场至少 3 次首发 · {d.squad.regulars.join('、') || '暂无可识别主力'}</p>
              {!!d.squad.production?.length && <p>近 5 场进攻贡献（Opta 或 ESPN 有记录的场次） · {d.squad.production.join('、')}</p>}
              {!!d.squad.missingProduction?.length && <p>主力伤缺前 5 场中的表现（仅统计有记录的出场） · {d.squad.missingProduction.join('、')}</p>}
              {!!d.squad.replacements?.length && <p>缺阵时同位置新增首发（按历史阵容推断，按位置比较有记录的表现） · {d.squad.replacements.join('、')}</p>}
              {!!d.squad.summer?.length && <p>2026 夏窗新援（英超公告，近期已出场） · {d.squad.summer.join('、')}</p>}
              {!!d.squad.transfers?.length && <p>近 90 天转入记录（Transfermarkt，已有出场） · {d.squad.transfers.join('、')}</p>}
              {!!d.squad.suspensions?.length && <p>近 5 场主力停赛区间内未进英超名单 · {d.squad.suspensions.join('、')}。仅计已核实的英超缺席场次，不推算杯赛或欧战停赛。</p>}
              {!!d.squad.moves?.length && <p>近期换队记录（按出场推断，非转会日期） · {d.squad.moves.join('、')}</p>}
              {!!d.squad.returns?.length && <p>历史缺阵后已再次出场的主力 · {d.squad.returns.join('、')}</p>}
              <p>首发稳定性 · {d.squad.retained == null ? '缺少可比的相邻场次' :
                `平均保留 ${d.squad.retained} 人，近到远各轮换 ${d.squad.changes.join('、')} 人（仅相邻可比场次）`}</p>
              {d.squad.workload.map(w => <p key={w.days}>近 {w.days} 天 · 分钟覆盖 {w.covered}/{w.total} 场，含估算 {w.estimated} 场 · {w.leaders.join('、') || '暂无出场记录'}</p>)}
              {d.squad.heavy.length > 0 && <p>疲劳提示 · 7 天累计至少 180 分钟 · {d.squad.heavy.join('、')}</p>}
              <p>近 5 场伤病区间与未出场重合 {d.squad.linked} 场，可回看此前主力 {d.squad.assessed} 场
                {d.squad.impact.length > 0 && ` · 当时缺少的主力 ${d.squad.impact.join('、')}`}</p>
            </>}
            <p>有伤停记录 {d.injuries} 场{d.injuryMatch && <> · 最近一份 #{d.injuryMatch} {d.absences.join('、')}</>}</p>
            <small>仅统计已覆盖场次。已核对身份的球员跨来源累计，未匹配者分开统计。历史伤停不代表本场缺阵。</small>
          </details>}
        </div>)}
    </div>
    <p className="be-note">近况含跨赛事正式比赛，友谊赛除外。半全场按各队视角，缺半场比分时跳过。排名按常规赛积分、净胜球、进球重算，同值并列，未计行政扣分。未来间隔按现有赛程估算。</p>
    <p>历史交锋 · {value.meetings.n ? `本场主队在 ${value.meetings.n} 次交锋中进 ${value.meetings.gf} 失 ${value.meetings.ga}` : '无记录'}</p>
    {value.markets === null && <p>外部赔率库暂不可读</p>}
    {quotes.length ? <details>
      <summary>赛前赔率 · {quotes.length} 组中 {quotes.filter(q=>q.changes).length} 组有变化</summary>
      <p className="be-note">最早至最近记录。胜平负按主 / 平 / 客，让球按主 / 盘 / 客，大小球按大 / 盘 / 小。外部公司编号仅供研究。</p>
      {quotes.map(q => <p key={q.market+q.company}>
        <strong>{labels[q.market]} {q.company}</strong> · {q.count === 1 ? '单条，无法比较' : `变化 ${q.changes} 次`}<br/>
        {q.since.slice(5,16).replace('T',' ')}　{q.first.join(' / ')}
        {q.count > 1 && <> → {q.until.slice(5,16).replace('T',' ')}　{q.last.join(' / ')}</>}
      </p>)}
    </details> : <p>暂无可核实的赛前赔率</p>}
  </section>;
}
