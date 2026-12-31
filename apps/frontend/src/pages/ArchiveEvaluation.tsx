import { api } from '../core/apiClient';
import useManualEvidence from './useManualEvidence';

export default function ArchiveEvaluation() {
  const { data, loading, error, refresh } = useManualEvidence(api.fixtureEvaluation);
  const pair = data?.paired;
  return <section aria-label="真实存档分阶段表现">
    <h2 className="models-page-section-title">真实存档分阶段表现</h2>
    {loading ? <p>正在读取复盘统计…</p> : error ?
      <p role="alert">复盘统计读取失败 <button onClick={() => void refresh()}>重试</button></p> :
      !data ? <p>暂无复盘统计</p> : <>
        <p>全部已复盘 {data.matches} 场 · 排除历史回放 · 各阶段可能包含同一场比赛，市场仅统计有报价的场次。</p>
        <div style={{overflowX:'auto'}}>
          <table style={{width:'100%', whiteSpace:'nowrap', textAlign:'right', fontVariantNumeric:'tabular-nums'}}>
            <thead><tr>{['预测阶段','样本','模型命中','综合命中','市场命中','市场样本','模型 Brier','购买决定'].map(label =>
              <th key={label} scope="col" style={{textAlign:'right', padding:8}}>{label}</th>)}</tr></thead>
            <tbody>{Object.entries(data.stages).map(([stage,x]) => <tr key={stage}>
              <th scope="row">{stage}</th>
              {[x.n,x.model_hits,x.decision_hits,x.market_n ? x.market_hits : '缺报价',x.market_n,x.brier.toFixed(3),x.purchases].map((v,i) =>
                <td key={i} style={{padding:8,borderTop:'1px solid var(--fqp-border)'}}>{v}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
        {pair && <p>提前赛前与确认首发同场对比 {pair.n} 场 · 综合改对 {pair.corrected} 场 · 改错 {pair.lost} 场 · 模型 Brier 变化 {pair.brier_delta?.toFixed(3) ?? '暂无'}（越低越好）</p>}
      </>}
  </section>;
}
