import { recentRead } from '../shared/recentRead';
import FeatureRanks from './models/FeatureRanks';
import { ShapExplainTab } from './models/MatchFactors';
export { ShapExplainTab };
import { useEffect, useState, useCallback, useRef } from 'react';
import { api } from '../core/apiClient';
import { ApiError } from '../core/types';
import type {
  FeatureRanking,
  FeatureModelInfo,
} from '../core/types';
import PageHeader from '../shared/components/PageHeader';
import Card from '../shared/components/Card';
import ErrorState from '../shared/components/ErrorState';
import RecommendationsPage, { type RecommendationMatchSelection } from './RecommendationsPage';
import TeamName from '../shared/components/TeamName';
import TodayCoverage from '../features/analysis/TodayCoverage';
import RecommendationHistory from './RecommendationHistory';
import RecommendationReasons from './RecommendationReasons';
import { formatMatchTime } from '../shared/utils';

// ---------------------------------------------------------------------------
// Tab definitions
// ---------------------------------------------------------------------------

type AnalysisSectionKey = 'pre_match' | 'features' | 'explanations' | 'importance' | 'history';

const ANALYSIS_SECTIONS: { key: AnalysisSectionKey; label: string }[] = [
  { key: 'pre_match', label: '赛前分析' },
  { key: 'features', label: '赛前资料完整度' },
  { key: 'history', label: '推荐历史' },
  { key: 'explanations', label: '单场胜平负分析' },
  { key: 'importance', label: '资料重要性' },
];

function readMatchParam(key: 'factorMatch' | 'match') {
  const id = Number(new URLSearchParams(window.location.hash.split('?')[1]).get(key));
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

function readInitialSection(): AnalysisSectionKey {
  const raw = window.location.hash.replace(/^#/, '');
  const query = raw.split('?')[1] ?? '';
  const value = new URLSearchParams(query).get('section');
  if (value === 'recommendations') return 'pre_match';
  if (value === 'history') return 'history';
  if (value === 'importance') return 'importance';
  if (value === 'models') return 'explanations';
  return value === 'pre_match' || value === 'features' || value === 'explanations'
    ? value
    : 'pre_match';
}

// ---------------------------------------------------------------------------
function AnalysisNavigation({
  activeSection,
  onSectionChange,
}: {
  activeSection: AnalysisSectionKey;
  onSectionChange: (section: AnalysisSectionKey) => void;
}) {
  return (
    <nav className="analysis-stage-rail" aria-label="查看分析内容">
      {ANALYSIS_SECTIONS.map(section => (
        <button
          key={section.key}
          type="button"
          className={`analysis-stage${activeSection === section.key ? ' active' : ''}`}
          aria-pressed={activeSection === section.key}
          onClick={() => onSectionChange(section.key)}
        >
          <strong>{section.label}</strong>
        </button>
      ))}
      <a className="analysis-stage" href="#/models">模型对比与诊断 →</a>
    </nav>
  );
}

function AnalysisMatchDrawer({
  selection,
  onClose,
  onExplain,
}: {
  selection: RecommendationMatchSelection;
  onClose: () => void;
  onExplain: () => void;
}) {
  const sortedOptions = [...selection.options].sort((a, b) => b.ev - a.ev);
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    panel.current?.focus({ preventScroll: true });
    panel.current?.scrollIntoView?.({ block: 'start' });
  }, [selection]);

  return (
    <aside ref={panel} tabIndex={-1} className="analysis-match-drawer rec-detail" aria-label="单场分析"
      onKeyDown={event => {
        if (event.key === 'Escape' && !event.defaultPrevented) onClose();
      }}>
      <div className="analysis-match-head">
        <div>
          <div className="analysis-match-meta">{selection.matchNum} · {selection.league}</div>
          <h2 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <TeamName name={selection.homeTeam} size={28} /><span className="fqp-versus">VS</span><TeamName name={selection.awayTeam} size={28} />
          </h2>
          <p>{selection.kickoffTime ? formatMatchTime(selection.kickoffTime) : '时间待定'} · {selection.scoreText ?? '赛前预测'}</p>
        </div>
        <button type="button" className="fqp-btn fqp-btn-sm" onClick={onClose}>关闭</button>
      </div>

      <RecommendationReasons key={sortedOptions[0].model_name} options={sortedOptions}
        alternatives={selection.alternatives} reviewOnly={selection.reviewOnly} />

      <button type="button" className="fqp-btn fqp-btn-primary analysis-match-action" onClick={onExplain}>
        查看胜平负影响因素
      </button>
    </aside>
  );
}

// ---------------------------------------------------------------------------
// Tab: 特征重要性
// ---------------------------------------------------------------------------

export function FeatureImportanceTab() {
  const [rankings, setRankings] = useState<FeatureRanking[]>([]);
  const [modelInfo, setModelInfo] = useState<FeatureModelInfo | null>(null);
  const [method, setMethod] = useState<'permutation' | 'gain'>('permutation');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);

  const [read] = useState(() => recentRead<Awaited<ReturnType<typeof api.analysis.featureImportance>>>(2));
  const fetchData = useCallback((m: 'permutation' | 'gain') => {
    const current = ++requestId.current;
    setLoading(true);
    setError(null);
    read(m, () => api.analysis.featureImportance({ method: m, top_n: 20 }), result => result?.status === 'ok' && Array.isArray(result.rankings))
      .then((result) => {
        if (current !== requestId.current) return;
        if (result.status !== 'ok') {
          setError(result.error || '解释模型尚未就绪，等待后台训练任务生成结果');
          setRankings([]);
          setModelInfo(null);
          return;
        }
        const rows = Array.isArray(result.rankings) ? result.rankings : [];
        setRankings(rows.filter(row => row?.feature && Number.isFinite(row.importance)
          && (m === 'permutation' ? Math.abs(row.importance) <= 1 : row.importance >= 0))
          .sort((a, b) => b.importance - a.importance));
        setModelInfo(result.model_info ?? null);
      })
      .catch((e) => {
        if (current === requestId.current) setError(e instanceof ApiError ? e.message : '加载失败');
      })
      .finally(() => {
        if (current === requestId.current) setLoading(false);
      });
  }, [read]);

  useEffect(() => {
    fetchData(method);
    return () => { requestId.current += 1; };
  }, [method, fetchData]);

  if (error) return <ErrorState message={error} onRetry={() => fetchData(method)} />;

  const permutation = method === 'permutation';
  return (
    <div>
      <Card title="解释模型主要看哪些资料？">
        <p>这个独立模型用{!loading && modelInfo?.n_samples ? ` ${modelInfo.n_samples} 场` : ''}已结束的比赛学习判断胜平负。排名只描述它在这批比赛中的表现，不能代表其他模型或未来命中率。</p>
        {!loading && modelInfo?.warning && (
          <p role="status" style={{ color: 'var(--fqp-warning)' }}>
            最近更新未成功，当前显示上一份有效结果：{modelInfo.warning}
          </p>
        )}

        {loading ? <p>读取特征重要性...</p> : <>
          <FeatureRanks rows={rankings} permutation={permutation} />
          {rankings.length > 0 && <>
            <p>{permutation
              ? '每次只打乱一项资料，其他资料保持原样。猜对比例下降越多，说明模型越依赖这一项。各项降幅不能相加。'
              : '模型在训练时会把比赛分组。分组得分越高，说明按这项资料分组时平均能减少更多误差。这个分数不能换算成命中率。'}</p>
            <p>排名看不出哪支球队更有利。想了解某场比赛中哪些因素拉高或拉低了各项分数，请看“单场胜平负分析”。</p>
          </>}
        </>}
        <details>
          <summary>查看排名、切换算法或查看训练记录</summary>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBlock: 12 }}>
            {(['permutation', 'gain'] as const).map(m => (
              <button className={method === m ? 'fqp-btn fqp-btn-primary' : 'fqp-btn'} type="button"
                key={m} aria-pressed={method === m} onClick={() => setMethod(m)}>
                {m === 'permutation' ? '排列重要性' : '增益重要性'}
              </button>
            ))}
          </div>
          {!loading && modelInfo && modelInfo.status === 'ok' && (
            <Card title="训练记录">
              <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', fontSize: 13 }}>
                <div>
                  <span style={{ color: 'var(--fqp-text-muted)' }}>训练样本：</span>
                  <strong>{modelInfo.n_samples ?? '—'}</strong>
                </div>
                <div>
                  <span style={{ color: 'var(--fqp-text-muted)' }}>特征数：</span>
                  <strong>{modelInfo.n_features ?? '—'}</strong>
                </div>
                <div>
                  <span style={{ color: 'var(--fqp-text-muted)' }}>在训练比赛中猜对的比例：</span>
                  <strong style={{ color: 'var(--fqp-success)' }}>
                    {typeof modelInfo.train_accuracy === 'number' && modelInfo.train_accuracy >= 0 && modelInfo.train_accuracy <= 1 ? `${(modelInfo.train_accuracy * 100).toFixed(1)}%` : '—'}
                  </strong>
                </div>
                {modelInfo.trained_at && (
                  <div>
                    <span style={{ color: 'var(--fqp-text-muted)' }}>训练时间：</span>
                    <time dateTime={modelInfo.trained_at}>{new Date(modelInfo.trained_at).toLocaleString('zh-CN')}</time>
                  </div>
                )}
                {modelInfo.class_distribution && (
                  <div>
                    <span style={{ color: 'var(--fqp-text-muted)' }}>类别分布：</span>
                    <span className="fqp-mono" style={{ fontSize: 12 }}>
                      主胜 {modelInfo.class_distribution.home_win} / 平 {modelInfo.class_distribution.draw} / 主负 {modelInfo.class_distribution.away_win}
                    </span>
                  </div>
                )}
              </div>
            </Card>
          )}

          {!loading && rankings.length > 0 && <FeatureRanks rows={rankings} permutation={permutation} full />}
        </details>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------

export default function AnalysisPage({ standaloneSection }: { standaloneSection?: AnalysisSectionKey } = {}) {
  const [activeSection, setActiveSection] = useState<AnalysisSectionKey>(() => standaloneSection ?? readInitialSection());
  const [factorMatch, setFactorMatch] = useState(() => readMatchParam('factorMatch'));
  const [matchId, setMatchId] = useState(() => readMatchParam('match'));
  const returnTarget = useRef<HTMLElement | null>(null);
  const [selectedMatch, setSelectedMatch] = useState<RecommendationMatchSelection | null>(null);

  useEffect(() => {
    const syncSection = () => {
      setActiveSection(readInitialSection());
      setSelectedMatch(null);
      setMatchId(readMatchParam('match'));
      setFactorMatch(readMatchParam('factorMatch'));
    };
    window.addEventListener('hashchange', syncSection);
    return () => window.removeEventListener('hashchange', syncSection);
  }, []);

  const updateSection = (section: AnalysisSectionKey) => {
    if (standaloneSection || section === activeSection) return;
    setSelectedMatch(null);
    setMatchId(null);
    setFactorMatch(null);
    setActiveSection(section);
    window.history.replaceState(null, '', `#/analysis?section=${section}`);
  };

  if (standaloneSection === 'features') {
    return (
      <div>
        <PageHeader title="赛前资料完整度" subtitle="按比赛核对缺项。覆盖评分反映各类资料的加权得分，预测实际采用了哪些资料要看该次预测记录。" />
        <TodayCoverage />
      </div>
    );
  }

  return (
    <div>
      {activeSection === 'pre_match' && matchId ? (
        <PageHeader title="本场推荐" subtitle="核对赛前预测、模拟票和当时保存的筛选记录。"
          actions={<a className="fqp-btn fqp-btn-secondary" href="#/analysis?section=pre_match">查看全部推荐</a>} />
      ) : <>
      <PageHeader
        title="今日推荐与分析"
        subtitle="先看今天有哪些推荐，再核对赛前资料，或分析模型表现。"
        actions={activeSection === 'pre_match' && <a className="fqp-btn fqp-btn-secondary" href="#/betting?tab=bet-slip">去模拟选号</a>}
      />

      <AnalysisNavigation activeSection={activeSection} onSectionChange={updateSection} />
      </>}

      {selectedMatch && (
        <AnalysisMatchDrawer
          selection={selectedMatch}
          onClose={() => {
            setSelectedMatch(null);
            const target = returnTarget.current;
            if (target?.isConnected) {
              target.focus({ preventScroll: true });
              target.scrollIntoView?.({ block: 'center' });
            }
          }}
          onExplain={() => {
            window.location.hash = `#/analysis?section=explanations&factorMatch=${selectedMatch.matchId}`;
            setSelectedMatch(null);
          }}
        />
      )}

      <div key={activeSection} className="fqp-anim-fadeIn">
        {activeSection === 'pre_match' && <RecommendationsPage focusId={matchId} embedded onMatchSelect={selection => {
          returnTarget.current = document.activeElement as HTMLElement | null;
          setSelectedMatch(selection);
        }} />}
        {activeSection === 'history' && <RecommendationHistory />}
        {activeSection === 'features' && <TodayCoverage />}
        {activeSection === 'explanations' && <ShapExplainTab key={factorMatch} initialMatchId={factorMatch} />}
        {activeSection === 'importance' && <FeatureImportanceTab />}
      </div>
    </div>
  );
}
