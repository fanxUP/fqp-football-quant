import type { AgentWorkspaceTask } from '../../core/apiClient';
import AgentWorkspaceArchiveItem from './AgentWorkspaceArchiveItem';

interface Props {
  tasks: AgentWorkspaceTask[];
  totalItems: number;
  hasMore: boolean;
  loadingMore: boolean;
  reviewFilter: 'all' | 'reviewed' | 'pending';
  query: string;
  activeQuery: string;
  busyTaskId: number | null;
  onQueryChange: (query: string) => void;
  onSearch: () => void;
  onReviewFilterChange: (reviewFilter: 'all' | 'reviewed' | 'pending') => void;
  onLoadMore: () => void;
  onSetReviewed: (task: AgentWorkspaceTask, reviewNote?: string) => void;
  onRemove: (task: AgentWorkspaceTask) => void;
}

export default function AgentWorkspaceArchive({
  tasks, totalItems, hasMore, loadingMore, reviewFilter, query, activeQuery, busyTaskId,
  onQueryChange, onSearch, onReviewFilterChange, onLoadMore, onSetReviewed, onRemove,
}: Props) {
  const showFilters = tasks.length > 0 || totalItems > 0 || Boolean(activeQuery) || reviewFilter !== 'all';

  return <section className="agent-workspace-archive" aria-labelledby="agent-workspace-archive-title">
    <div><h3 id="agent-workspace-archive-title">历史分析</h3><p>这里可以查找你发起的分析和自动生成的赛后报告。请核对原始资料后再确认结论。</p></div>
    {!showFilters ? <p className="agent-workspace-archive-empty" role="status">暂时没有历史分析。完成分析或生成赛后报告后会显示在这里。</p> : <>
      <form className="agent-workspace-archive-filters" onSubmit={(event) => { event.preventDefault(); onSearch(); }}>
        <div><label className="fqp-label" htmlFor="workspace-archive-search">搜索历史分析</label>
          <input id="workspace-archive-search" className="fqp-input" maxLength={120} value={query} onChange={(event) => onQueryChange(event.target.value)} placeholder="标题、智能代理、材料、结果或备注" /></div>
        <div><label className="fqp-label" htmlFor="workspace-archive-review">核验状态</label>
          <select id="workspace-archive-review" className="fqp-input" value={reviewFilter} onChange={(event) => onReviewFilterChange(event.target.value as typeof reviewFilter)}>
            <option value="all">全部状态</option><option value="pending">待人工确认</option><option value="reviewed">已人工确认</option>
          </select></div>
        <button type="submit" className="fqp-btn" disabled={loadingMore}>查询</button>
      </form>
      <p className="agent-workspace-archive-count" role="status">已载入 {tasks.length} / {totalItems} 条{activeQuery ? `，当前关键词：${activeQuery}` : ''}</p>
      {tasks.length === 0 ? <p className="agent-workspace-archive-empty" role="status">没有符合条件的分析或报告。</p> : <div className="agent-workspace-archive-list">
      {tasks.map((task) => <AgentWorkspaceArchiveItem key={task.id} task={task} busy={busyTaskId === task.id}
        onSetReviewed={onSetReviewed} onRemove={onRemove} />)}</div>}
      {hasMore && <button type="button" className="fqp-btn agent-workspace-load-more" disabled={loadingMore} onClick={onLoadMore}>{loadingMore ? '正在加载…' : '加载更多归档任务'}</button>}
    </>}
  </section>;
}
