import { api, type AgentWorkspaceTask } from '../../core/apiClient';
import { formatTimestamp } from '../../shared/utils';
import useManualEvidence from '../useManualEvidence';
import ReadEvidenceStatus from '../ReadEvidenceStatus';
import '../BusinessEvidence.css';
import './AutomaticReportArchivePanel.css';

type ReportSourceType = 'post_daily' | 'post_weekly' | 'post_monthly';

export default function AutomaticReportArchivePanel(props: { sourceType: ReportSourceType; sourceRef: string }) {
  return <ArchiveQuery key={`${props.sourceType}:${props.sourceRef}`} {...props} />;
}

function checkedArchive(task: AgentWorkspaceTask | null, sourceType: ReportSourceType, sourceRef: string) {
  if (task === null) return { task };
  if (!task || !Number.isSafeInteger(task.id) || task.id <= 0 || typeof task.response !== 'string') throw new Error('报告归档格式不正确');
  if ((task.sourceType != null && task.sourceType !== sourceType) || (task.sourceRef != null && task.sourceRef !== sourceRef)) throw new Error('报告归档与所选期间不一致');
  return { task };
}
const sections = [
  ['一、已确认事实', '本期有哪些记录'],
  ['二、模型与市场', '模型和市场怎么看'],
  ['三、结果与盈亏', '本期赚了还是亏了'],
  ['四、异常与证据缺口', '哪些资料有问题或缺失'],
  ['五、待人工核验', '接下来核对什么'],
] as const;

function ArchiveText({ text }: { text: string }) {
  // Only rearrange complete reports following the five-heading archive format.
  const parts = text.replace(/\r\n/g, '\n').split(/^##[ \t]+(.+?)\s*$/gm);
  if (parts.length !== 11 || parts[0].trim() || sections.some(([heading], i) =>
    parts[2 * i + 1] !== heading || !parts[2 * i + 2].trim())) {
    return <pre>{text.trim() ? text : '归档中没有报告正文。'}</pre>;
  }

  return <div className="archive-reading">
    {[2, 4, 3, 0, 1].map(i => {
      const title = sections[i][1];
      const body = <pre>{parts[2 * i + 2].trim()}</pre>;
      return i === 2 || i === 4
        ? <section key={title}><h4>{title}</h4>{body}</section>
        : <details key={title}><summary>{title}</summary>{body}</details>;
    })}
    <details><summary>查看 AI 报告原文</summary><pre>{text}</pre></details>
  </div>;
}

function ArchiveQuery({ sourceType, sourceRef }: { sourceType: ReportSourceType; sourceRef: string }) {
  const resource = useManualEvidence(async () => checkedArchive((await api.reportAutomation.archive(sourceType, sourceRef)).task, sourceType, sourceRef));
  const task = resource.data?.task;
  const status = <ReadEvidenceStatus resource={resource} label="刷新自动报告归档" note={`${{ post_daily: '日报', post_weekly: '周报', post_monthly: '月报' }[sourceType]} · ${sourceRef} · 刷新只读取归档，不会重新生成`} />;
  if (!resource.data) return <div className="be-page">{status}</div>;
  if (!task) return <div className="be-page">{status}<p className="automatic-report-archive-status">本期暂无自动赛后报告</p></div>;

  return <section className="automatic-report-archive be-page" aria-labelledby={`automatic-report-${task.id}`}>
    {status}
    {(!task.sourceType || !task.sourceRef) && <p role="note" className="automatic-report-archive-status">历史归档缺少来源字段，无法完整核对报告日期。</p>}
    <div className="automatic-report-archive-heading">
      <div>
        <h3 id={`automatic-report-${task.id}`}>自动赛后报告</h3>
        <p>AI 分析助手 #{task.id} · {task.providerCode} · {task.model}</p>
        <p>{task.reviewedAt ? '已人工核验 · ' + formatTimestamp(task.reviewedAt) : '待人工核验'}</p>
      </div>
      <a className="fqp-btn fqp-btn-secondary" href="#/agent-workspace">前往AI 分析助手核验</a>
    </div>
    <p className="automatic-report-archive-safety">模型输出仅供人工核验</p>
    {task.reviewedAt && task.reviewNote && <p className="archive-note">核验备注 · {task.reviewNote}</p>}
    {task.prompt?.includes('材料因长度限制已截断') && <p className="archive-note">生成这份报告时只提供了部分材料，请对照本期数据核实。</p>}
    {task.response.length >= 12000 && <p className="archive-note">正文达到归档长度上限，结尾可能不完整。</p>}
    <ArchiveText key={task.id} text={task.response} />
  </section>;
}
