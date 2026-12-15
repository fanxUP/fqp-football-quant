import { api, type ReportResearchSnapshot } from '../../core/apiClient';
import useManualEvidence from '../useManualEvidence';

function previousPeriod(report: ReportResearchSnapshot) {
  const weekly = report.sourceType === 'post_weekly';
  const date = new Date((weekly ? report.sourceRef : report.sourceRef + '-01') + 'T00:00:00Z');
  if (!Number.isFinite(date.getTime())) return null;
  if (weekly) date.setUTCDate(date.getUTCDate() - 7);
  else date.setUTCMonth(date.getUTCMonth() - 1);
  return date.toISOString().slice(0, weekly ? 10 : 7);
}

function score(report: ReportResearchSnapshot | null) {
  const data = report?.performanceMetrics;
  if (!data) return null;
  const { sampleCount: total, correctCount: hits } = data;
  if (!Number.isSafeInteger(total) || total <= 0 || !Number.isSafeInteger(hits) || hits < 0 || hits > total) return null;
  return { total, hits, rate: Math.round(hits / total * 1000) / 10 };
}

function Comparison({ report, previous, rate }: { report: ReportResearchSnapshot; previous: string; rate: number }) {
  const resource = useManualEvidence(async () => {
    const result = (await api.reportAutomation.snapshot(report.sourceType, previous)).report;
    if (result && (result.sourceRef !== previous || result.sourceType !== report.sourceType)) throw new Error('上期日期不匹配');
    return score(result);
  });
  if (resource.loading) return <p>正在读取上期结果…</p>;
  if (resource.error) return <p>上期读取失败。 <button type="button" onClick={() => void resource.refresh()}>重试上期对比</button></p>;
  const last = resource.data;
  if (!last) return <p>上期（{previous}）没有可对比的记录。</p>;
  const change = Math.round((rate - last.rate) * 10) / 10;
  return <p>上期（{previous}）猜对 {last.hits}/{last.total} 个，命中率 {last.rate.toFixed(1)}%。本期{change === 0 ? '与上期持平' : (change > 0 ? '提高' : '下降') + Math.abs(change).toFixed(1) + ' 个百分点'}。</p>;
}

export default function PeriodReading({ report }: { report: ReportResearchSnapshot }) {
  const current = score(report);
  const previous = previousPeriod(report);
  return <section className="period-reading" aria-label="本期预测回顾">
    {current ? <>
      <strong>模型首选猜对 {current.hits}/{current.total} 个，命中率 {current.rate.toFixed(1)}%</strong>
      {previous && <Comparison report={report} previous={previous} rate={current.rate} />}
      <p className="be-note">每个模型和玩法取概率最高的选项，同一场可能计多次。比赛和模型组合会变，单期涨跌不能证明预测能力变化。</p>
    </> : <strong>本期没有可核对的预测结果。</strong>}
  </section>;
}
