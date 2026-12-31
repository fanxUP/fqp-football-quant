import type {
  ReportPerformanceBreakdownRow,
  ReportResearchSnapshot,
} from '../../core/apiClient';
import { modelNameLabel, playTypeLabel } from '../../shared/constants';

function percent(value: number | null | undefined, signed = false): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `${signed && value > 0 ? '+' : ''}${(value * 100).toFixed(2)}%`;
}

function decimal(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? '—' : value.toFixed(4);
}

function count(value: number | undefined) {
  return Number.isSafeInteger(value) && value! >= 0 ? String(value) : '—';
}

function breakdownLabel(kind: 'model' | 'play' | 'league', key: string): string {
  if (kind === 'model') return modelNameLabel(key);
  if (kind === 'play') return playTypeLabel(key);
  return key;
}

function PerformanceBreakdown({
  title,
  kind,
  rows,
}: {
  title: string;
  kind: 'model' | 'play' | 'league';
  rows: ReportPerformanceBreakdownRow[];
}) {
  if (!rows.length) return null;
  return <section className="automatic-report-breakdown" aria-label={title}>
    <h4>{title}</h4>
    <ul>
      {rows.slice(0, 8).map((row) => <li key={row.key}>
        <strong>{breakdownLabel(kind, row.key)}</strong>
        <span>{count(row.correctCount)}/{count(row.sampleCount)} 命中 · {percent(row.hitRate)}</span>
        <span>CLV {percent(row.averageClv, true)} · 等额理论 ROI {percent(row.unitStakeRoi, true)}</span>
        <span>Brier {decimal(row.brierScore)} · Log Loss {decimal(row.logLoss)}</span>
      </li>)}
    </ul>
  </section>;
}

export default function ReportPerformanceSummary({ report }: { report: ReportResearchSnapshot }) {
  const metrics = report.performanceMetrics;
  if (!metrics) {
    return <p className="automatic-report-archive-status">该历史报告未包含真实赛果评价。</p>;
  }
  const cards = [
    ['可评估选择', `${count(metrics.sampleCount)} 个`],
    ['命中率', percent(metrics.hitRate)],
    ['Brier Score', decimal(metrics.brierScore)],
    ['Log Loss', decimal(metrics.logLoss)],
    ['概率校准 ECE', percent(metrics.calibrationError)],
    ['平均 CLV', percent(metrics.averageClv, true)],
    ['停售前模型 Edge', percent(metrics.averageClosingEdge, true)],
    ['等额理论 ROI', percent(metrics.unitStakeRoi, true)],
    ['最大连续失误', `${count(metrics.maxLosingStreak)} 次`],
  ] as const;
  const evidence = report.evidenceSummary;

  return <section className="automatic-report-performance" aria-label="真实赛果评价">
    <div className="automatic-report-subheading">
      <h4>真实赛果评价</h4>
      <p>按模型最高概率选择评估 · CLV 比较推荐时与停售前末次完整观测的去水概率，缺少停售时间或有效报价时留空</p>
    </div>
    <dl className="automatic-report-research-grid">
      {cards.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
    {report.performanceBreakdowns && <div className="automatic-report-breakdowns">
      <PerformanceBreakdown title="模型真实表现" kind="model" rows={report.performanceBreakdowns.models} />
      <PerformanceBreakdown title="玩法真实表现" kind="play" rows={report.performanceBreakdowns.playTypes} />
      <PerformanceBreakdown title="联赛真实表现" kind="league" rows={report.performanceBreakdowns.leagues} />
    </div>}
    {evidence && <div className="automatic-report-evidence-summary" role="note">
      <strong>证据完整度</strong>
      <span>赛前 {evidence.preMatchCount} 条 · 赛后 {evidence.postMatchCount} 条</span>
      <span>可靠新闻证据：{evidence.newsEvidenceCount} 条</span>
      <span>缺少外部资料：{evidence.missingMatchCount} 场</span>
    </div>}
  </section>;
}
