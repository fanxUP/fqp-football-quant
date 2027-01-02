import RoomLink from '../features/war-room/RoomLink';
import { originLabel } from '../shared/modelOrigin';
import { matchAnalysisHref } from './useMatchCenterState';
import { kickoffValue } from '../features/command-center/activeMatches';
import { dimensionNotes } from '../features/analysis/assessMatch';
import MatchForm, { useOverview } from './MatchForm';
import { useState } from 'react';
import { modelReading, predictionBatch, PredictionComparison } from './MatchContext';
import './BusinessEvidence.css';
import { api } from '../core/apiClient';
import type { FeatureSnapshot, Prediction } from '../core/types';
import PageHeader from '../shared/components/PageHeader';
import Card from '../shared/components/Card';
import LoadingSpinner from '../shared/components/LoadingSpinner';
import EmptyState from '../shared/components/EmptyState';
import DataTable, { type Column } from '../shared/components/DataTable';
import { formatExpectedReturn, formatMatchTime, preciseMatchTime } from '../shared/utils';
import { matchCenterHash, readMatchCenterState } from './useMatchCenterState';
import { latestOdds, percent } from '../features/command-center/presentation';
import { matchResultStatusLabel, matchStatusLabel, optionLabel, playTypeLabel, modelNameLabel } from '../shared/constants';
import useManualEvidence from './useManualEvidence';
import ReadEvidenceStatus from './ReadEvidenceStatus';
import RosterEvidencePanel from '../features/tactics/RosterEvidencePanel';
import HistoryReferencePanel from '../shared/components/HistoryReferencePanel';

interface MatchDetailPageProps {
  matchId: number;
}

type TabKey = 'odds' | 'features' | 'predictions' | 'roster' | 'history';

function timing(value?: string, kickoff?: string) {
  const time = formatMatchTime(value);
  const start = formatMatchTime(kickoff);
  return time === '—' || start === '—' ? '时间待核实' : time < start ? '赛前' : '开赛时或之后';
}

export function OfficialOdds({ matchId, kickoff }: MatchDetailPageProps & { kickoff?: string }) {
  const odds = useManualEvidence(async () => {
    const result = await api.official.oddsSnapshots(matchId);
    if (!Array.isArray(result.snapshots)) throw new Error('赔率记录格式异常');
    const current = latestOdds(result.snapshots, matchId);
    const first = current[0];
    const previous = first ? latestOdds(result.snapshots.filter(row =>
      row.play_type === first.play_type && row.handicap === first.handicap && row.snapshot_time < first.snapshot_time
    ), matchId) : [];
    return current.map(row => ({
      ...row,
      prior: previous.find(other => other.option_code === row.option_code)?.sp_value,
      priorTime: previous[0]?.snapshot_time,
    }));
  });
  return <Card title="官方胜平负赔率">
    <ReadEvidenceStatus resource={odds} label="刷新赔率" note="取最近 200 条记录中最新一组胜平负赔率" />
    {odds.data && (odds.data.length ? <>
      <p>记录时间 {preciseMatchTime(odds.data[0].snapshot_time)}（北京时间 · {timing(odds.data[0].snapshot_time, kickoff)}）。预测生成时的赔率可能不同。</p>
      {odds.data.length < 3 && <p>最新时刻的胜平负赔率不全，仅展示同一时刻的选项。</p>}
      <p>{odds.data[0].priorTime ? `与上一组（${preciseMatchTime(odds.data[0].priorTime)}）比较。缺少同一选项时不计算变化。` : '没有可对照的上一组赔率。'}</p>
      <DataTable columns={[
        { key: 'option_code', title: '结果', render: v => optionLabel('spf', String(v)) },
        { key: 'sp_value', title: '赔率', render: v => typeof v === 'number' && Number.isFinite(v) && v > 0 ? v.toFixed(2) : '—' },
        { key: 'prior', title: '比上一组', render: (_, row) => {
          const value = row.sp_value;
          const prior = row.prior;
          if (value == null || prior == null || !Number.isFinite(value) || !Number.isFinite(prior) || value <= 0 || prior <= 0) return '—';
          const delta = Math.round(value * 100) - Math.round(prior * 100);
          return delta === 0 ? '持平' : `${delta > 0 ? '升' : '降'} ${(Math.abs(delta) / 100).toFixed(2)}`;
        } },
        { key: 'is_open', title: '记录时状态', render: v => v === true ? '开盘' : v === false ? '关闭' : '—' },
      ]} rows={odds.data} rowKey={row => String(row.id)} />
    </> : <p>未查到这场比赛的官方胜平负赔率。</p>)}
  </Card>;
}

function score(home?: number | null, away?: number | null) {
  return home != null && away != null ? `${home} : ${away}` : '—';
}

function MatchQuery({ matchId }: MatchDetailPageProps) {
  const [activeTab, setActiveTab] = useState<TabKey>('features');
  const [visited, setVisited] = useState<Set<TabKey>>(new Set());
  function select(tab: TabKey) {
    setActiveTab(tab);
    setVisited(previous => new Set(previous).add(tab));
  }
  const schedule = useOverview(matchId);
  const match = schedule.data?.match;
  const finished = match?.match_status === 'finished' || match?.result_status === 'confirmed' || schedule.data?.scores?.result_status === 'confirmed';
  const scores = schedule.data?.scores;
  const featureResource = useFeatures(matchId);
  const predictionResource = usePredictions(matchId);
  const features: FeatureSnapshot[] = featureResource.data ?? [];
  const predictions: Prediction[] = predictionResource.data ?? [];
  const matchInfo = features[0] ?? null;
  const tabs: [TabKey, string][] = [
    ['features', `赛前资料 (${featureResource.data?.length ?? '—'})`],
    ['predictions', `模型预测 (${predictionResource.data?.length ?? '—'})`],
    ['odds', '官方赔率'], ['roster', '阵容与伤停'], ['history', '历史参考'],
  ];

  const kickoff = !schedule.error && !schedule.loading && match?.kickoff_time;
  const analysis = kickoff && !predictionResource.loading && !predictionResource.error
    ? predictionBatch(predictions, kickoff) : null;
  const snapshot = kickoff && !featureResource.error && !featureResource.loading
    ? features.find(row => timing(row.snapshot_time, kickoff) === '赛前') : null;
  const unavailable = schedule.error ? '赛程读取失败，请先刷新赛程。'
    : !kickoff || formatMatchTime(kickoff) === '—' ? '等待核实开赛时间。' : '';
  const teams = match ?? matchInfo;
  const back = matchCenterHash({ ...readMatchCenterState(), selectedId: matchId });
  return (
    <div className="be-page">
      <PageHeader
        title={teams?.home_team_name && teams.away_team_name ? `${teams.home_team_name} VS ${teams.away_team_name}` : `比赛 #${matchId}`}
        subtitle={match ? `${match.league_name || '赛事待补'} · 北京时间 ${formatMatchTime(match.kickoff_time)} · ${match.status_note || matchStatusLabel(match.match_status ?? '')}` : matchInfo ? '对阵信息来自赛前存档' : undefined}
        actions={<a className="fqp-btn fqp-btn-secondary" href={back}>返回比赛列表</a>}
      />
      <Card>
        {match && <div style={{ display: 'flex', gap: '12px 32px', flexWrap: 'wrap', alignItems: 'center' }}>
          <strong>全场 {score(scores?.ft_home, scores?.ft_away)}</strong>
          <span>半场 {score(scores?.ht_home, scores?.ht_away)}</span>
          <span>{matchResultStatusLabel(scores?.result_status ?? match.result_status ?? '')}</span>
        </div>}
        <ReadEvidenceStatus resource={schedule} label="刷新赛程、比分与战绩" note={`官方赛程 #${matchId}`} />
      </Card>

      <Card title="预测与资料核对">
        <div className="match-brief">
          <div>
            <strong>模型看好谁？</strong>
            <p>{unavailable || (predictionResource.error ? '预测读取失败，请在“模型预测”中重试。'
              : analysis ? modelReading(analysis) : '正在读取预测…')}</p>
            {analysis?.latest && <span className="be-note">同一时间的胜平负预测 · {analysis.latest}（北京）</span>}
          </div>
          <div>
            <strong>赛前资料缺什么？</strong>
            <p>{unavailable || (featureResource.error ? '资料读取失败，请在“赛前资料”中重试。'
              : featureResource.loading ? '正在读取资料…'
              : snapshot ? dimensionNotes(snapshot.dimension_status).join('') || '各类资料均有记录，仍需核对临场变化。'
              : '最近 10 条存档中未找到可核实的赛前资料。')}</p>
            {snapshot && <span className="be-note">赛前存档 · {formatMatchTime(snapshot.snapshot_time)}（北京）</span>}
          </div>
        </div>
      </Card>
      <div className="be-toolbar">
        {match && !schedule.error && (
          <a className="fqp-btn fqp-btn-secondary" href={matchAnalysisHref(matchId)}>{finished || (match.kickoff_time && kickoffValue(match.kickoff_time) <= Date.now()) ? '回看赛前记录' : '查看本场推荐'}</a>
        )}
        <RoomLink official={matchId} className="fqp-btn fqp-btn-primary" />
        <a className="fqp-btn" href={`#/analysis?section=explanations&factorMatch=${matchId}`}>查看胜平负影响因素</a>
      </div>
      {schedule.data && <MatchForm data={schedule.data.stats} />}
      {match && analysis && analysis.latest && <PredictionComparison analysis={analysis}
        scores={scores} confirmed={(scores?.result_status ?? match.result_status) === 'confirmed'} />}
      {match && features.some(row => timing(row.snapshot_time, match.kickoff_time) === '开赛时或之后') &&
        <p className="be-error">部分存档在开赛时或之后生成，不能作为赛前依据。</p>}
      <div className="fqp-tabs" style={{ flexWrap: 'wrap' }}>
        {tabs.map(([key, label]) => (
          <button key={key} type="button" className={`fqp-tab${activeTab === key ? ' active' : ''}`}
            aria-pressed={activeTab === key} onClick={() => select(key)}>{label}</button>
        ))}
      </div>

      {visited.has('odds') && <div hidden={activeTab !== 'odds'}><OfficialOdds matchId={matchId} kickoff={match?.kickoff_time} /></div>}
      {visited.has('roster') && <div hidden={activeTab !== 'roster'}><RosterEvidencePanel matchId={matchId} /></div>}
      {visited.has('history') && <div hidden={activeTab !== 'history'}><HistoryReferencePanel matchId={matchId} /></div>}
      <div key={activeTab} className="fqp-anim-fadeIn">
        {activeTab === 'features' && (
          <FeatureRecords featureResource={featureResource} match={match} />
        )}

        {activeTab === 'predictions' && (
          <PredictionRecords predictionResource={predictionResource} match={match} />
        )}
      </div>
    </div>
  );
}

export default function MatchDetailPage({ matchId }: MatchDetailPageProps) { return <MatchQuery key={matchId} matchId={matchId} />; }

function useFeatures(matchId: number) {
  return useManualEvidence(async () => {
    const result = await api.features({ match_id: matchId, limit: 10 });
    if (!Array.isArray(result.snapshots) || result.snapshots.length > 10 || result.snapshots.some(row => row.match_id !== matchId)) throw new Error('特征快照与所选比赛不一致');
    return result.snapshots;
  });
}

function FeatureRecords({ featureResource, match }: { featureResource: ReturnType<typeof useFeatures>; match?: { kickoff_time: string } }) {
  const features = featureResource.data ?? [];
  return <Card>
            <ReadEvidenceStatus resource={featureResource} label="刷新赛前资料" note="最多显示 10 次存档" />
            {featureResource.data === null ? (featureResource.loading ? <LoadingSpinner text="读取赛前资料" /> : null) : <>
            {features.length > 0 ? (
              <DataTable
                columns={[
                  { key: 'snapshot_time', title: '存档时间（北京）', render: v => <>{formatMatchTime(String(v))}<div className="be-note">{timing(String(v), match?.kickoff_time)}</div></> },
                  { key: 'feature_version', title: '版本' },
                  {
                    key: 'data_completeness_score',
                    title: '完整度',
                    render: (v) => (typeof v === 'number' && Number.isFinite(v) ? `${Math.round(v)}%` : '—'),
                  },
                  {
                    key: 'uncertainty_score',
                    title: '不确定度',
                    render: (v) => (typeof v === 'number' && Number.isFinite(v) ? `${Math.round(v)}%` : '—'),
                  },
                  { key: 'home_rest_days', title: '主队休息天数', render: (_, r) => r.home_rest_days ?? '—' },
                  { key: 'away_rest_days', title: '客队休息天数', render: (_, r) => r.away_rest_days ?? '—' },
                ]}
                rows={features}
                rowKey={(r) => String(r.id)}
              />
            ) : (
              <EmptyState icon="📊" title="暂无赛前资料存档" description="可以切换到“历史参考”或“模型预测”查看其他记录。" />
            )}
            </>}
          </Card>;
}

function usePredictions(matchId: number) {
  return useManualEvidence(async () => {
    const result = await api.predictions({ match_id: matchId, limit: 200, include_summary: false });
    if (!Array.isArray(result.predictions) || result.predictions.length > 200 || result.predictions.some(row => row.match_id !== matchId)) throw new Error('预测与所选比赛不一致');
    return result.predictions;
  });
}

function PredictionRecords({ predictionResource, match }: { predictionResource: ReturnType<typeof usePredictions>; match?: { kickoff_time: string } }) {
  const predictions = predictionResource.data ?? [];
  const predColumns: Column<Prediction>[] = [
    { key: 'predict_time', title: '预测时间（北京）', render: v => <>{formatMatchTime(String(v))}<div className="be-note">{timing(String(v), match?.kickoff_time)}</div></> },
    { key: 'model_name', title: '模型', render: v => modelNameLabel(String(v)) },
    { key: 'play_type', title: '玩法', render: (v) => playTypeLabel(String(v)) },
    { key: 'research_evidence', title: '来源与当时赔率', render: (_, row) => {
      const evidence = row.research_evidence;
      const source = originLabel([row]);
      return <>{source}<div className="be-note">
        {evidence?.bound_sp != null && evidence.odds_snapshot_time
          ? <>赔率 {evidence.bound_sp.toFixed(2)}{row.play_type === 'rqspf' && ` · 让球 ${evidence.bound_handicap ?? '待核'}`}
            <br />{formatMatchTime(evidence.odds_snapshot_time)}（北京）</>
          : '绑定报价待核'}
      </div></>;
    } },
    { key: 'option_code', title: '选项', render: (v, row) => <span className="fqp-mono">{optionLabel(row.play_type, String(v))}</span> },
    {
      key: 'model_probability',
      title: '模型概率',
      render: v => percent(v as number | null),
    },
    {
      key: 'market_probability',
      title: '市场概率',
      render: v => percent(v as number | null),
    },
    {
      key: 'ev',
      title: '预期回报率（EV）',
      render: (v) => {
        const val = v as number | null;
        if (typeof val !== 'number' || !Number.isFinite(val)) return '—';
        const color = val > 0 ? 'var(--fqp-success)' : val < 0 ? 'var(--fqp-red-neon)' : 'var(--fqp-text-muted)';
        return <span style={{ color }}>{formatExpectedReturn(val)}</span>;
      },
    },
    {
      key: 'confidence',
      title: '模型信心',
      render: (v) => {
        const val = v as number | null;
        return typeof val === 'number' && Number.isFinite(val) ? `${(val * 100).toFixed(0)}%` : '—';
      },
    },
  ];

  return <Card>
            <p>按比赛读取各模型最新记录，与报告版本选择无关。市场基线由当时赔率换算。市场派生、比分推算和回退均不代表独立判断。后续赔率见官方赔率，缺少精确停售证据时无法核实收盘价。</p>
            <ReadEvidenceStatus resource={predictionResource} label="刷新模型预测" note="最多 200 条预测" />
            {predictionResource.data === null ? (predictionResource.loading ? <LoadingSpinner text="读取模型预测" /> : null) : <>
            {predictions.length > 0 ? (
              <DataTable
                columns={predColumns}
                rows={predictions}
                rowKey={(r) => String(r.id)}
              />
            ) : (
              <EmptyState icon="🧠" title="暂无模型预测" description="没有查到这场比赛的预测记录。可切换到“赛前资料”核对存档。" />
            )}
            </>}
          </Card>;
}

export function RoomFeatures({ matchId, kickoff }: MatchDetailPageProps & { kickoff: string }) {
  const resource = useFeatures(matchId);
  return <FeatureRecords featureResource={resource} match={{ kickoff_time: kickoff }} />;
}

export function RoomPredictions({ matchId, kickoff, scores }: MatchDetailPageProps & {
  kickoff: string; scores?: import('../core/types').MatchDetailScores | null;
}) {
  const resource = usePredictions(matchId);
  const batch = predictionBatch(resource.data ?? [], kickoff);
  return <>
    {batch.latest && !resource.error && <PredictionComparison analysis={batch} scores={scores} confirmed={scores?.result_status === 'confirmed'} />}
    <PredictionRecords predictionResource={resource} match={{ kickoff_time: kickoff }} />
  </>;
}
