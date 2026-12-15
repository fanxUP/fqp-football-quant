import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, type AgentModelBinding, type AgentWorkspaceTask } from '../../core/apiClient';
import { toast } from '../../shared/components/Toast';
import AgentWorkspaceArchive from './AgentWorkspaceArchive';

const taskTemplates: Record<string, { label: string; prompt: string; output: string }[]> = {
  orchestrator_agent: [
    { label: '拆解工作项', prompt: '请将以下工作拆解为可审计的执行步骤，列出依赖、风险和验收标准：\n\n', output: '执行步骤、依赖关系、风险及验收标准' },
    { label: '评估风险', prompt: '请评估以下工作项的执行风险，按高、中、低分级，并给出不涉及实际操作的缓解建议：\n\n', output: '风险分级与人工可执行的缓解建议' },
  ],
  review_agent: [
    { label: '结构化复盘', prompt: '请基于以下材料复盘，分别列出已知事实、合理假设、数据缺口和待验证项：\n\n', output: '事实、假设、数据缺口和待验证项' },
    { label: '检查证据', prompt: '请检查以下结论的证据缺口或逻辑跳跃，并列出需要补充验证的信息：\n\n', output: '证据缺口与验证清单' },
  ],
  doc_agent: [
    { label: '整理说明', prompt: '请将以下内容整理为中文说明文档，包含标题、摘要、要点和待确认事项：\n\n', output: '可直接审阅的中文说明' },
    { label: '生成摘要', prompt: '请将以下内容压缩为面向项目使用者的简明摘要，保留事实与不确定性：\n\n', output: '事实优先的简明摘要' },
  ],
};

export default function AgentWorkspace() {
  const [bindingError, setBindingError] = useState(false);
  const [archiveLoading, setArchiveLoading] = useState(true);
  const [archiveError, setArchiveError] = useState(false);
  const [bindings, setBindings] = useState<AgentModelBinding[]>([]);
  const [loading, setLoading] = useState(true);
  const [agentCode, setAgentCode] = useState('');
  const [templateLabel, setTemplateLabel] = useState('');
  const [taskTitle, setTaskTitle] = useState('');
  const [material, setMaterial] = useState('');
  const [running, setRunning] = useState(false);
  const [tasks, setTasks] = useState<AgentWorkspaceTask[]>([]);
  const [reviewFilter, setReviewFilter] = useState<'all' | 'reviewed' | 'pending'>('all');
  const [archiveQuery, setArchiveQuery] = useState('');
  const [activeArchiveQuery, setActiveArchiveQuery] = useState('');
  const [taskTotal, setTaskTotal] = useState(0);
  const [hasMoreTasks, setHasMoreTasks] = useState(false);
  const [loadingMoreTasks, setLoadingMoreTasks] = useState(false);
  const [busyTaskId, setBusyTaskId] = useState<number | null>(null);

  const loadTasks = useCallback(async (nextReviewFilter: 'all' | 'reviewed' | 'pending', offset = 0, query = '') => {
    const result = await api.agentWorkspace.list({ limit: 20, offset, reviewStatus: nextReviewFilter, query });
    setArchiveError(false);
    setTasks((current) => offset === 0 ? result.tasks : [...current, ...result.tasks]);
    setTaskTotal(result.pagination.totalItems);
    setHasMoreTasks(result.pagination.hasMore);
  }, []);

  const refresh = useCallback(() => {
    setLoading(true);
    setBindingError(false);
    void api.modelProviders.bindings()
      .then((result) => setBindings(result.bindings))
      .catch(() => setBindingError(true))
      .finally(() => setLoading(false));
  }, []);

  useEffect(refresh, [refresh]);
  useEffect(() => {
    void loadTasks('all').catch(() => setArchiveError(true)).finally(() => setArchiveLoading(false));
  }, [loadTasks]);

  const availableBindings = useMemo(() => bindings.filter(
    (binding) => taskTemplates[binding.agentCode] && binding.enabled && binding.providerEnabled && binding.providerTestStatus === 'passed',
  ), [bindings]);
  const selected = availableBindings.find((binding) => binding.agentCode === agentCode) ?? availableBindings[0];
  const templates = selected ? taskTemplates[selected.agentCode] ?? [] : [];
  const selectedTemplate = templates.find((template) => template.label === templateLabel) ?? templates[0];
  const chooseTemplate = (label: string) => {
    const template = templates.find((item) => item.label === label);
    if (!template) return;
    setTemplateLabel(template.label);
  };

  const run = async () => {
    if (!selected || !selectedTemplate) {
      toast.error('请先在AI 服务配置中启用并测试一个智能代理');
      return;
    }
    const materialText = material.trim();
    if (!materialText) {
      toast.error('请补充需要分析的材料');
      return;
    }
    setRunning(true);
    try {
      const payload = {
        agentCode: selected.agentCode,
        title: taskTitle.trim() || selectedTemplate.label,
        prompt: `${selectedTemplate.prompt}${materialText}`,
      };
      await api.agentWorkspace.create(payload);
      toast.success('分析已归档，等待人工核验');
      setMaterial(current => current === material ? '' : current);
      setTaskTitle(current => current === taskTitle ? '' : current);
      setReviewFilter('all');
      setArchiveQuery('');
      setActiveArchiveQuery('');
      await loadTasks('all').catch(() => setArchiveError(true));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '模型任务执行失败');
    } finally {
      setRunning(false);
    }
  };

  const changeReviewFilter = async (nextReviewFilter: 'all' | 'reviewed' | 'pending') => {
    setReviewFilter(nextReviewFilter);
    setLoadingMoreTasks(true);
    try { await loadTasks(nextReviewFilter, 0, activeArchiveQuery); }
    catch (error) { toast.error(error instanceof Error ? error.message : '归档任务加载失败'); }
    finally { setLoadingMoreTasks(false); }
  };

  const loadMoreTasks = async () => {
    setLoadingMoreTasks(true);
    try { await loadTasks(reviewFilter, tasks.length, activeArchiveQuery); }
    catch (error) { toast.error(error instanceof Error ? error.message : '归档任务加载失败'); }
    finally { setLoadingMoreTasks(false); }
  };

  const setReviewed = async (task: AgentWorkspaceTask, reviewNote?: string) => {
    setBusyTaskId(task.id);
    try {
      await api.agentWorkspace.setReviewed(task.id, !task.reviewedAt, reviewNote);
      await loadTasks(reviewFilter, 0, activeArchiveQuery);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '更新确认状态失败');
    } finally { setBusyTaskId(null); }
  };

  const removeTask = async (task: AgentWorkspaceTask) => {
    if (!window.confirm(`确认删除“${task.title}”的归档任务吗？此操作无法恢复。`)) return;
    setBusyTaskId(task.id);
    try {
      await api.agentWorkspace.remove(task.id);
      await loadTasks(reviewFilter, 0, activeArchiveQuery);
      toast.success('归档任务已删除');
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '删除归档任务失败');
    } finally { setBusyTaskId(null); }
  };

  const searchArchive = async () => {
    const nextQuery = archiveQuery.trim();
    setLoadingMoreTasks(true);
    try {
      await loadTasks(reviewFilter, 0, nextQuery);
      setActiveArchiveQuery(nextQuery);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '归档任务检索失败');
    } finally { setLoadingMoreTasks(false); }
  };

  if (loading) return <section className="agent-workspace" aria-busy="true"><p>正在加载可用的智能代理…</p></section>;

  return <section className="agent-workspace" aria-labelledby="agent-workspace-title">
    <div className="agent-workspace-heading">
      <div><span className="appearance-eyebrow">选择分析方式，核对后提交</span><h2 id="agent-workspace-title">新建分析任务</h2></div>
      <span className="agent-workspace-safety">不会自动修改票单或预测</span>
    </div>
    {bindingError ? <div className="agent-workspace-empty" role="alert">
      <p>暂时无法读取 AI 服务配置，请重试。</p>
      <button type="button" className="fqp-btn" onClick={refresh}>重新读取</button>
    </div> : availableBindings.length === 0 ? <div className="agent-workspace-empty" role="status">
      <strong>暂无可用模型</strong><p>先添加服务商并测试连接，再为至少一个助手开启调用。</p>
      <a className="fqp-btn fqp-btn-primary" href="#/model-providers">前往 AI 服务配置</a>
    </div> : <div className="agent-workspace-grid">
      <div className="agent-workspace-form">
        <label className="fqp-label" htmlFor="workspace-agent">1. 选择助手</label>
        <select id="workspace-agent" className="fqp-input" value={selected?.agentCode ?? ''}
          onChange={(event) => { setAgentCode(event.target.value); setTemplateLabel(''); }}>
          {availableBindings.map((binding) => <option key={binding.agentCode} value={binding.agentCode}>
            {binding.agentName} · {binding.providerName} · {binding.model}
          </option>)}
        </select>
        <span className="fqp-label">2. 想让助手做什么？</span>
        <div className="agent-workspace-template-list" aria-label="任务模板">
          {templates.map((template) => <button type="button" key={template.label}
            className="agent-workspace-template" aria-pressed={selectedTemplate?.label === template.label} data-selected={(selectedTemplate?.label === template.label) || undefined}
            onClick={() => chooseTemplate(template.label)}>{template.label}</button>)}
        </div>
        <label className="fqp-label" htmlFor="workspace-title">保存时的标题（选填）</label>
        <input id="workspace-title" className="fqp-input" maxLength={120} value={taskTitle}
          onChange={(event) => setTaskTitle(event.target.value)} placeholder={`默认：${selectedTemplate?.label ?? '任务名称'}`} />
        <label className="fqp-label" htmlFor="workspace-material">3. 粘贴分析材料</label>
        <textarea id="workspace-material" className="fqp-input agent-workspace-input" maxLength={8000}
          value={material} onChange={(event) => setMaterial(event.target.value)}
          placeholder="例如，贴上赛前预测、实际比分和你想核对的判断。请勿填写密码或密钥。" />
        <div className="agent-workspace-actions"><span>{material.length}/8000</span><button type="button" className="fqp-btn fqp-btn-primary" disabled={running || !selectedTemplate || !material.trim()} onClick={() => void run()}>{running ? '分析中…' : '运行分析'}</button></div>
      </div>
      <aside className="agent-workspace-brief" aria-label="任务边界">
        <h3>本次任务</h3>
        <dl><div><dt>调用对象</dt><dd>{selected?.agentName}</dd></div><div><dt>预期产出</dt><dd>{selectedTemplate?.output}</dd></div><div><dt>处理方式</dt><dd>{'提交后调用一次模型'}</dd></div></dl>
        <p>模型输出可能出错。请人工核验后，再自行使用其中的结论。</p>
      </aside>
    </div>}
    {archiveLoading ? <p role="status">正在读取历史分析…</p> : archiveError ? <div role="alert" className="agent-workspace-empty">
      <p>历史分析暂时无法读取。</p>
      <button type="button" className="fqp-btn" onClick={() => void loadTasks('all').catch(() => setArchiveError(true))}>重试读取历史分析</button>
    </div> : <AgentWorkspaceArchive tasks={tasks} totalItems={taskTotal} hasMore={hasMoreTasks} loadingMore={loadingMoreTasks}
      reviewFilter={reviewFilter} query={archiveQuery} activeQuery={activeArchiveQuery} busyTaskId={busyTaskId}
      onQueryChange={setArchiveQuery} onSearch={() => void searchArchive()} onReviewFilterChange={(value) => void changeReviewFilter(value)} onLoadMore={() => void loadMoreTasks()}
      onSetReviewed={(task, reviewNote) => void setReviewed(task, reviewNote)} onRemove={(task) => void removeTask(task)} />}
  </section>;
}
