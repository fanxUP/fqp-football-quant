import PageHeader from '../shared/components/PageHeader';
import AgentWorkspace from './agent-workspace/AgentWorkspace';

/** Manual workspace for bounded model-assisted research tasks. */
export default function AgentWorkspacePage() {
  return (
    <div className="settings-page">
      <PageHeader
        title="AI 分析助手"
        subtitle="粘贴比赛资料、预测或赛后记录，让 AI 帮你整理。提交的材料和结果会保存在下方。"
      />
      <AgentWorkspace />
    </div>
  );
}
