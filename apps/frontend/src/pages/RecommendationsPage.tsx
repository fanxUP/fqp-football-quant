import FixtureReport, { Summary } from '../features/command-center/FixtureReport';
import { matchFilters } from './useMatchCenterState';
import { predictionBatch, PredictionComparison, modelReading } from './MatchContext';
import SelectionArchive from './SelectionArchive';
import { completenessIssue, recommendationReading } from './recommendationEvidence';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../core/apiClient';
import type { LiveRecommendation, SportterySalesWindow } from '../core/types';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';
import './BusinessEvidence.css';
import PageHeader from '../shared/components/PageHeader';
import Card from '../shared/components/Card';
import TeamLogo from '../shared/components/TeamLogo';
import TeamName from '../shared/components/TeamName';
import { normalizeWinDrawLossLabel, optionLabel, playTypeLabel, modelNameLabel } from '../shared/constants';
import { formatExpectedReturn, formatMatchTime, formatTimestamp } from '../shared/utils';

export interface RecommendationMatchSelection {
  matchId: number;
  matchNum: string;
  homeTeam: string;
  awayTeam: string;
  league: string;
  kickoffTime: string | null;
  matchStatus: string;
  playType: string;
  playTypeName: string;
  scoreText: string | null;
  alternatives: LiveRecommendation[];
  reviewOnly: string | null;
  options: LiveRecommendation[];
}

export interface RecommendationInsightItem {
  matchId: number;
  matchNum: string;
  homeTeam: string;
  awayTeam: string;
  league: string;
  kickoffTime: string | null;
  matchStatus: string;
  bestOptionName: string;
  bestPlayTypeName: string;
  bestEv: number;
  bestEdge: number;
  bestConfidence: number | null;
  directionCount: number;
  options: LiveRecommendation[];
}

export interface RecommendationInsightSummary {
  strongSignals: RecommendationInsightItem[];
  conflictSignals: RecommendationInsightItem[];
}

type RecommendationOptionTone = 'home' | 'away' | 'draw';
type RecommendationOptionOutcome = 'win' | 'lose' | null;

interface RecommendationsPageProps {
  embedded?: boolean;
  focusId?: number | null;
  onMatchSelect?: (selection: RecommendationMatchSelection) => void;
}

function RecommendationTeamStack({ homeTeam, awayTeam }: { homeTeam: string; awayTeam: string }) {
  return (
    <div className="recommendation-team-stack" aria-label={`${homeTeam} VS ${awayTeam}`}>
      <div className="recommendation-team-row">
        <TeamLogo nameCn={homeTeam} size={24} showFallbackInitials={false} />
        <span>{homeTeam}</span>
      </div>
      <div className="recommendation-team-row away">
        <TeamLogo nameCn={awayTeam} size={24} showFallbackInitials={false} />
        <span>{awayTeam}</span>
      </div>
    </div>
  );
}

const DOW_MAP: Record<string, string> = { '1': '周一', '2': '周二', '3': '周三', '4': '周四', '5': '周五', '6': '周六', '7': '周日' };

function fmtMatchNum(code: string | null) {
  if (!code) return '—';
  const dow = DOW_MAP[code[0]] || code[0];
  return `${dow}${code.slice(1).padStart(3, '0')}`;
}

function recommendationDirection(option: LiveRecommendation): 'home' | 'draw' | 'away' | 'other' {
  if (option.option_code === '3' || option.option_name.includes('主胜') || option.option_name.includes('让胜')) return 'home';
  if (option.option_code === '1' || option.option_name.includes('平')) return 'draw';
  if (option.option_code === '0' || option.option_name.includes('客胜') || option.option_name.includes('主负') || option.option_name.includes('让负')) return 'away';
  return 'other';
}

function recommendationOptionTone(option: LiveRecommendation): RecommendationOptionTone {
  const direction = recommendationDirection(option);
  if (direction === 'home') return 'home';
  if (direction === 'away') return 'away';
  return 'draw';
}

export function formatRecommendationOptionDisplay(
  option: Pick<LiveRecommendation, 'option_name' | 'sp_value'> & Partial<Pick<LiveRecommendation, 'play_type' | 'option_code'>>,
  outcome: RecommendationOptionOutcome,
) {
  const optionName = option.play_type && option.option_code
    ? optionLabel(option.play_type, option.option_code)
    : normalizeWinDrawLossLabel(option.option_name);
  const base = `${optionName}@${option.sp_value}`;
  if (outcome === 'win') return `${base}/胜利`;
  if (outcome === 'lose') return `${base}/失败`;
  return base;
}

// The live endpoint includes the handicap only in the option label.
function marketKey(rec: LiveRecommendation) {
  const handicap = rec.play_type === 'rqspf'
    ? rec.option_name.match(/\(([+-]?\d+(?:\.\d+)?)\)$/)?.[1] ?? rec.prediction_id
    : null;
  return JSON.stringify([rec.match_id, rec.play_type, handicap]);
}

export function buildRecommendationInsightSummary(recommendations: LiveRecommendation[]): RecommendationInsightSummary {
  const groups = new Map<string, LiveRecommendation[]>();
  for (const rec of recommendations) {
    const key = marketKey(rec);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(rec);
  }

  const strongSignals: RecommendationInsightItem[] = [];
  const conflictSignals: RecommendationInsightItem[] = [];
  for (const group of groups.values()) {
    const options = group.sort((a, b) => b.ev - a.ev);
    const directionCount = new Set(options.map(o => o.option_code)).size;
    const describe = (best: LiveRecommendation): RecommendationInsightItem => ({
      matchId: best.match_id,
      matchNum: fmtMatchNum(best.match_num_str),
      homeTeam: best.home_team,
      awayTeam: best.away_team,
      league: best.league,
      kickoffTime: best.kickoff_time,
      matchStatus: best.match_status,
      bestOptionName: best.play_type === 'rqspf' ? best.option_name : optionLabel(best.play_type, best.option_code),
      bestPlayTypeName: playTypeLabel(best.play_type),
      bestEv: best.ev,
      bestEdge: best.edge,
      bestConfidence: best.confidence,
      directionCount,
      options: [best, ...options.filter(o => o !== best)],
    });
    const strong = options.find(o => !completenessIssue(o) && o.ev >= 0.05 && o.market_probability > 0 && o.edge >= 0.05
      && o.confidence !== null && o.confidence >= 0.55);
    if (strong) strongSignals.push(describe(strong));
    if (directionCount > 1) conflictSignals.push(describe(options[0]));
  }

  const topMatches = (items: RecommendationInsightItem[]) => {
    const seen = new Set<number>();
    return items.sort((a, b) => b.bestEv - a.bestEv || (b.bestConfidence ?? -1) - (a.bestConfidence ?? -1) || b.bestEdge - a.bestEdge)
      .filter(item => {
        if (seen.has(item.matchId)) return false;
        seen.add(item.matchId);
        return true;
      }).slice(0, 4);
  };
  return { strongSignals: topMatches(strongSignals), conflictSignals: topMatches(conflictSignals) };
}

function HistoricalForecast({ matchId, kickoff }: {matchId:number; kickoff:string}) {
  const resource = useReadOnlyResource(async () => {
    const result = await api.predictions({match_id:matchId, limit:200, include_summary:false});
    if (result.predictions.some(row => row.match_id !== matchId)) throw new Error('场次不一致');
    return predictionBatch(result.predictions, kickoff);
  }, 60_000, false, String(matchId));
  if (resource.error) return <p role="alert">赛前存档读取失败。<button onClick={() => void resource.refresh()}>重试</button></p>;
  if (!resource.data) return <p role="status">正在读取赛前存档…</p>;
  return <><p>{modelReading(resource.data)}</p>
    {resource.data.latest && <PredictionComparison analysis={resource.data} confirmed={false}/>}</>;
}

export default function RecommendationsPage({ embedded = false, focusId, onMatchSelect }: RecommendationsPageProps) {
  const previous = useRef<{ recommendations: LiveRecommendation[]; baseline: boolean; evidenceAt: number } | null>(null);
  const fetchRecommendations = useCallback(async () => {
    const validate = (value: Awaited<ReturnType<typeof api.liveRecommendations>>) => {
      if (!value || !Array.isArray(value.recommendations) || value.recommendations.length > 500
        || value.recommendations.some(rec => !Number.isSafeInteger(rec.match_id) || rec.match_id <= 0
          || !Number.isSafeInteger(rec.prediction_id) || rec.prediction_id <= 0
          || [rec.home_team, rec.away_team, rec.league, rec.play_type, rec.option_code, rec.option_name, rec.model_name, rec.predict_time, rec.odds_snapshot_time].some(field => typeof field !== 'string')
          || [rec.model_probability, rec.market_probability].some(prob => !Number.isFinite(prob) || prob < 0 || prob > 1)
          || (rec.confidence !== null && (!Number.isFinite(rec.confidence) || rec.confidence < 0 || rec.confidence > 1))
          || !Number.isFinite(rec.ev) || !Number.isFinite(rec.edge) || !Number.isFinite(rec.sp_value) || rec.sp_value <= 0)) throw new Error('预测数据格式不正确');
      return value;
    };
    let response = validate(await api.liveRecommendations({ limit: 500, min_ev: 0.01 }));
    let baseline = false;
    if (response.recommendations.length === 0 && response.sales_window?.is_open !== false) {
      response = validate(await api.liveRecommendations({ limit: 500, min_ev: -1, min_confidence: 0 }));
      baseline = response.recommendations.length > 0;
    }
    const retained = response.recommendations.length === 0 && response.sales_window?.is_open === false && (previous.current?.recommendations.length ?? 0) > 0;
    const evidence = retained ? previous.current! : { recommendations: response.recommendations, baseline, evidenceAt: Date.now() };
    previous.current = evidence;
    return { ...evidence, salesWindow: response.sales_window ?? null, retained };
  }, []);
  const [metrics, setMetrics] = useState(false);
  const candidateResource = useReadOnlyResource(async () => {
    const data = await api.recommendationCandidates(focusId || undefined);
    if (focusId) {
      const check = data?.match_check;
      if (!check || check.match_id !== focusId || !Number.isSafeInteger(check.total)
        || !Number.isSafeInteger(check.included) || check.included < 0 || check.total < check.included
        || typeof check.current !== 'string' || !check.current.trim() || !/^\d{4}-\d{2}-\d{2}$/.test(check.date)) {
        throw new Error('本场筛选记录不可用');
      }
      return data;
    }
    if (!data || !Array.isArray(data.candidates) || typeof data.note !== 'string'
      || !Number.isInteger(data.total) || data.total < data.candidates.length
      || data.candidates.some(candidate => !candidate || !Number.isFinite(candidate.model_probability)
        || !Number.isFinite(candidate.sp_value) || candidate.sp_value <= 0)) {
      throw new Error('候选数据格式不正确');
    }
    if (data.ticket_state && (!Number.isSafeInteger(data.ticket_state.total) || data.ticket_state.total < 0
      || typeof data.ticket_state.date !== 'string' || typeof data.ticket_state.reason !== 'string')) {
      throw new Error('今日出票状态格式不正确');
    }
    return data;
  }, 60_000, true, String(focusId ?? 'all'));
  const focused = candidateResource.data?.match_check;
  const skipLive = Boolean(focusId && !candidateResource.error &&
    (focused?.match_id === focusId ? focused.historical : !previous.current));
  const recResource = useReadOnlyResource(async () => {
    if (!skipLive) return fetchRecommendations();
    return { recommendations: [], baseline: false, evidenceAt: Date.now(), salesWindow: null, retained: false };
  }, 30_000, !skipLive, skipLive ? 'archive' : 'live');
  const todayTickets = candidateResource.error ? null : candidateResource.data?.ticket_state;
  const collectionAlerts = candidateResource.error ? [] : (candidateResource.data?.collection_issues ?? []).filter(issue => issue.alert);
  const liveRecs = recResource.data?.recommendations ?? [];
  const salesWindow: SportterySalesWindow | null = recResource.data?.salesWindow ?? null;
  const baselineOnly = recResource.data?.baseline ?? false;
  const loading = recResource.loading;
  const [activePlayTypeTab, setActivePlayTypeTab] = useState('spf_rqspf');
  const [search, setSearch] = useState('');
  const [league, setLeague] = useState('');
  const [page, setPage] = useState(1);

  // ---- Play type tabs for live recommendations ----
  const PLAY_TYPE_TABS = [
    { key: 'spf_rqspf', label: '胜平负/让球',        playTypes: ['spf', 'rqspf'] },
    { key: 'bf',        label: '比分',               playTypes: ['bf'] },
    { key: 'zjq',       label: '总进球数',            playTypes: ['zjq'] },
    { key: 'bqc',       label: '半全场',              playTypes: ['bqc'] },
  ];
  const query = search.trim().toLocaleLowerCase();
  const leagues = [...new Set([...liveRecs.map(rec => rec.league), ...(league ? [league] : [])])].sort();
  const filteredLiveRecs = liveRecs.filter(rec => focusId ? rec.match_id === focusId : (!league || rec.league === league)
    && (!query || [rec.match_id, rec.match_num_str, fmtMatchNum(rec.match_num_str), rec.home_team, rec.away_team, rec.league, rec.model_name, modelNameLabel(rec.model_name)].join(' ').toLocaleLowerCase().includes(query))
    && (PLAY_TYPE_TABS.find(tab => tab.key === activePlayTypeTab)?.playTypes.includes(rec.play_type) ?? true));
  const resetFilters = () => { setSearch(''); setLeague(''); setActivePlayTypeTab('spf_rqspf'); setPage(1); };
  const evidenceKey = (rec: LiveRecommendation) => JSON.stringify([marketKey(rec), rec.model_name, rec.predict_time, rec.odds_snapshot_time]);

  // ---- Group all play type options by match+playtype (side-by-side display) ----
  interface GroupedRecRow {
    type: 'grouped';
    key: string;
    home_team: string;
    away_team: string;
    league: string;
    play_type: string;
    play_type_name: string;
    kickoff_time: string | null;
    match_status: string;
    match_num_str: string | null;
    ht_home_goals: number | null;
    ht_away_goals: number | null;
    ft_home_goals: number | null;
    ft_away_goals: number | null;
    et_home_goals: number | null;
    et_away_goals: number | null;
    pk_home_goals: number | null;
    pk_away_goals: number | null;
    spf_result: string | null;
    rqspf_result: string | null;
    total_goals_result: string | null;
    score_result: string | null;
    half_full_result: string | null;
    options: LiveRecommendation[];
  }
  interface DateIndexRow {
    type: 'date_index';
    key: string;
    label: string;
  }
  type DisplayRow = GroupedRecRow | DateIndexRow;

  const DOW_NAMES = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
  const COMPLETED_STATUSES = new Set(['Settled', 'Finished']);

  const groupedRows: DisplayRow[] = (() => {
    const groups = new Map<string, LiveRecommendation[]>();
    for (const rec of filteredLiveRecs) {
      const k = evidenceKey(rec);
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k)!.push(rec);
    }
    const used = new Set<string>();
    const allRows: GroupedRecRow[] = [];
    for (const rec of filteredLiveRecs) {
      const k = evidenceKey(rec);
      if (!used.has(k)) {
        used.add(k);
        const g = groups.get(k)!;
        g.sort((a, b) => b.ev - a.ev);
        allRows.push({ type: 'grouped', key: k, home_team: g[0].home_team, away_team: g[0].away_team, league: g[0].league, play_type: g[0].play_type, play_type_name: g[0].play_type_name, kickoff_time: g[0].kickoff_time, match_status: g[0].match_status, match_num_str: g[0].match_num_str, ht_home_goals: g[0].ht_home_goals, ht_away_goals: g[0].ht_away_goals, ft_home_goals: g[0].ft_home_goals, ft_away_goals: g[0].ft_away_goals, et_home_goals: g[0].et_home_goals, et_away_goals: g[0].et_away_goals, pk_home_goals: g[0].pk_home_goals, pk_away_goals: g[0].pk_away_goals, spf_result: g[0].spf_result, rqspf_result: g[0].rqspf_result, total_goals_result: g[0].total_goals_result, score_result: g[0].score_result, half_full_result: g[0].half_full_result, options: g });
      }
    }

    // Separate upcoming vs completed
    const upcoming: GroupedRecRow[] = [];
    const completed: GroupedRecRow[] = [];
    for (const row of allRows) {
      if (COMPLETED_STATUSES.has(row.match_status)) {
        completed.push(row);
      } else {
        upcoming.push(row);
      }
    }

    // Completed: group by kickoff date
    const dateGroups = new Map<string, GroupedRecRow[]>();
    for (const row of completed) {
      const date = row.kickoff_time ? formatMatchTime(row.kickoff_time).slice(0, 10) : 'unknown';
      if (!dateGroups.has(date)) dateGroups.set(date, []);
      dateGroups.get(date)!.push(row);
    }
    // Sort dates descending (most recent first)
    const sortedDates = [...dateGroups.keys()].sort((a, b) => b.localeCompare(a));

    // Build result: upcoming first, then completed by date index
    const result: DisplayRow[] = [...upcoming];

    for (const date of sortedDates) {
      const d = new Date(date + 'T00:00:00');
      const label = `${d.getMonth() + 1}月${d.getDate()}日（${DOW_NAMES[d.getDay()]}）`;
      result.push({ type: 'date_index', key: `date_${date}`, label });
      result.push(...dateGroups.get(date)!);
    }

    return result;
  })();

  const groupCount = groupedRows.filter(row => row.type === 'grouped').length;
  const pageCount = Math.max(1, Math.ceil(groupCount / 25));
  const currentPage = Math.min(page, pageCount);
  useEffect(() => { if (page > pageCount) setPage(pageCount); }, [page, pageCount]);
  const displayRows: DisplayRow[] = [];
  let groupIndex = 0;
  let dateHeader: DateIndexRow | null = null;
  let includedDate = '';
  for (const row of groupedRows) {
    if (row.type === 'date_index') { dateHeader = row; continue; }
    const index = groupIndex++;
    if (index < (currentPage - 1) * 25 || index >= currentPage * 25) continue;
    if (dateHeader && includedDate !== dateHeader.key) { displayRows.push(dateHeader); includedDate = dateHeader.key; }
    displayRows.push(row);
  }

  // Map play_type to result field and check correctness
  const RESULT_KEY: Record<string, keyof GroupedRecRow> = {
    spf: 'spf_result',
    rqspf: 'rqspf_result',
    bf: 'score_result',
    zjq: 'total_goals_result',
    bqc: 'half_full_result',
  };

  const isOptionCorrect = (row: GroupedRecRow, optionCode: string): boolean | null => {
    const resultKey = RESULT_KEY[row.play_type];
    if (!resultKey) return null;
    const actual = row[resultKey] as string | null;
    if (actual == null) return null; // no result yet
    return actual === optionCode;
  };

  const renderOptionOutcome = (row: GroupedRecRow, option: LiveRecommendation): RecommendationOptionOutcome => {
    const correct = isOptionCorrect(row, option.option_code);
    if (correct === true) return 'win';
    if (correct === false) return 'lose';
    return null;
  };

  const reviewOnly = recResource.error ? '刷新失败，当前显示上次读取的记录。'
    : salesWindow?.is_open === false ? '当前休市，赔率仅供回看。'
    : baselineOnly ? '没有符合默认条件的推荐，当前展示的是放宽条件后的预测。' : null;
  const directions = new Map<string, Set<string>>();
  for (const option of liveRecs) {
    const key = marketKey(option);
    if (!directions.has(key)) directions.set(key, new Set());
    directions.get(key)!.add(option.option_code);
  }
  const selectGroupedRow = (row: GroupedRecRow) => {
    if (!onMatchSelect) return;
    const fullTimeScore =
      row.ft_home_goals != null && row.ft_away_goals != null
        ? `${row.ft_home_goals}:${row.ft_away_goals}`
        : null;

    onMatchSelect({
      matchId: row.options[0].match_id,
      matchNum: fmtMatchNum(row.match_num_str),
      homeTeam: row.home_team,
      awayTeam: row.away_team,
      league: row.league,
      kickoffTime: row.kickoff_time,
      matchStatus: row.match_status,
      playType: row.play_type,
      playTypeName: row.play_type_name,
      scoreText: fullTimeScore,
      reviewOnly,
      alternatives: liveRecs.filter(o => marketKey(o) === marketKey(row.options[0])
        && !row.options.some(selected => selected.option_code === o.option_code)),
      options: row.options,
    });
  };

  const selectInsightItem = (item: RecommendationInsightItem) => {
    if (!onMatchSelect || item.options.length === 0) return;
    const best = item.options[0];
    const row = groupedRows.find(r => r.type === 'grouped' && r.key === evidenceKey(best));
    if (row?.type === 'grouped') selectGroupedRow(row);
  };

  if (focusId) {
    const first = filteredLiveRecs[0];
    const result = candidateResource.data?.match_check;
    const check = !candidateResource.error && result?.match_id === focusId ? result : null;
    const state = candidateResource.data?.ticket_state;
    return <div className="be-page">
      <Card title={check?.home && check.away ? `${check.home} VS ${check.away}` : first ? `${first.home_team} VS ${first.away_team}` : `比赛 #${focusId}`}>
        <div className="be-status">
          <a target="_blank" rel="noopener" title="在新标签页打开作战室" href={'#/war-room/'+focusId}>进入作战室</a>
          <a href={`#/matches/${focusId}${matchFilters()}`}>查看比赛详情</a>
          {!check?.historical && <button type="button" onClick={() => { void recResource.refresh(); void candidateResource.refresh(); }}>刷新预测</button>}
        </div>
        <Summary key={'summary-'+focusId} id={focusId} />
        <FixtureReport key={focusId} id={focusId} />
        <section className="match-selection" aria-label="本场筛选结果">
          {check ? <>
            <strong>{check.historical ? `当日正式模拟票 ${check.total} 张 · 包含本场 ${check.included} 张` : check.included > 0 ? `今天有 ${check.included} 张 AI 模拟推荐票选了本场`
              : check.total ? `今天的 ${check.total} 张 AI 模拟推荐票都没选本场` : '今天还没查到 AI 模拟推荐票'}</strong>
            <p>{check.business && check.business !== check.date && `业务日 ${check.business} · `}{check.date}（北京） · 只统计正式推荐，排除训练观察票。</p>
            {!check.total && state?.date === check.date && state.reason && state.reason !== check.current &&
              <p>当天进度：{state.reason}</p>}
            {!check.historical && <><p><b>按现在的条件看</b>　{check.current}</p>
            <details>
              <summary>为什么现在的结果可能和票单不同？</summary>
              <p>赔率、在售玩法和预测会变化。这里用最新数据重新检查，不会修改票单。当时的原因以存档为准。</p>
              <p>只选单关。每种玩法先看模型认为最可能的结果，仅保留预计回报率大于零的方向。每场只选一个方向，每场模拟 2 元，每天最多 5 场，也可能不出票。按预计回报率从高到低排序，相同时优先概率高的选项。</p>
            </details></>}
            <SelectionArchive archives={check.archives} key={focusId + '/' + check.date} day={check.date} matchId={focusId} />
          </> : candidateResource.error ? <p role="alert">暂时无法核对本场是否入选，请刷新预测。</p>
            : <p role="status">正在核对本场的模拟推荐票…</p>}
        </section>
        {!check && !candidateResource.error ? null : check?.historical ? check.kickoff
          ? <HistoricalForecast key={focusId} matchId={focusId} kickoff={check.kickoff}/>
          : <p>开赛时间待核，暂无法区分赛前预测。</p>
          : <>
        {loading && <p role="status">正在查找本场推荐…</p>}
        {recResource.error && <p role="alert" className="be-error">读取推荐失败，请刷新预测。</p>}
        {reviewOnly && first && <p className="be-error">{reviewOnly}</p>}
        {!first && recResource.data && !recResource.error && <p role="status">
          {salesWindow?.is_open === false ? '当前休市。' : ''}
          当前读取的 {liveRecs.length} 条记录中未找到本场推荐（最多读取 500 条）。未入选仍可查看上方独立判断和单场报告。
        </p>}</>}
      </Card>
      {!skipLive && groupedRows.map(row => row.type === 'grouped' && <Card key={row.key}
        title={`${row.play_type_name} · ${modelNameLabel(row.options[0].model_name)}`}
        subtitle={`预测时间（北京） ${formatMatchTime(row.options[0].predict_time)}`}>
        {row.options.map(option => <p key={option.prediction_id}>
          <strong>{option.option_name}</strong> · 模型概率 {(option.model_probability * 100).toFixed(1)}% · 赔率 {option.sp_value.toFixed(2)}（北京 {formatMatchTime(option.odds_snapshot_time)}）
        </p>)}
        <button type="button" className="fqp-btn fqp-btn-primary" onClick={() => selectGroupedRow(row)}>查看推荐理由</button>
      </Card>)}
    </div>;
  }

  const insightSummary = buildRecommendationInsightSummary(filteredLiveRecs);
  if (reviewOnly) insightSummary.strongSignals = [];

  return (
    <div className="be-page">
      {!embedded && (
        <PageHeader
          title="推荐票单"
          lastUpdated={recResource.data ? formatTimestamp(new Date(recResource.data.evidenceAt).toISOString()) : undefined}
        />
      )}

      <Card className="prediction-state">
        <a href="#/">全日比赛 · 含未入选预测与复盘</a>
        {todayTickets && (
          <div role="status">
            <strong>今日模拟票 {todayTickets.total} 张</strong>
            <span className="be-note"> · {todayTickets.date}　</span>
            <a href="#/analysis?section=history">查看正式推荐票</a>
            {todayTickets.reason && <div className="be-note">{todayTickets.reason}</div>}
          </div>
        )}
        {collectionAlerts.length > 0 && (
          <div className="be-error" role="alert">
            <strong>体彩采集告警</strong>
            <ul>{collectionAlerts.map(issue => <li key={issue.code}>{issue.message}</li>)}</ul>
            <a href="#/data-health">查看数据健康</a>
          </div>
        )}
        {candidateResource.error && <p className="be-error">今日出票状态未知，请在下方刷新候选。</p>}
        <div className="prediction-controls">
          <details>
            <summary>搜索球队、联赛或模型{[search, league].filter(Boolean).length > 0 && ` · ${[search, league].filter(Boolean).join(' / ')}`}</summary>
            <div className="be-toolbar">
              <label>搜索预测<input type="search" aria-label="搜索预测赛事" value={search} placeholder="球队、编号、联赛、模型" onChange={event => { setSearch(event.target.value); setPage(1); }} /></label>
              <label>联赛<select aria-label="预测联赛" value={league} onChange={event => { setLeague(event.target.value); setPage(1); }}><option value="">全部联赛</option>{leagues.map(item => <option value={item} key={item}>{item}</option>)}</select></label>
              <button type="button" onClick={resetFilters} disabled={!search && !league && activePlayTypeTab === 'spf_rqspf'}>清空预测筛选</button>
            </div>
          </details>
          <div className="be-status" role="status">
            <span className={recResource.error ? 'be-error' : ''}>{recResource.error ? `${recResource.error}${recResource.data ? '，保留上次成功预测' : ''}` : recResource.data ? `读取于 ${formatTimestamp(new Date(recResource.data.evidenceAt).toISOString())}` : '正在加载模型推荐...'}</span>
            <button type="button" onClick={() => void recResource.refresh()}>刷新预测</button>
          </div>
          {recResource.data?.retained && <p className="be-error">休市保留上次推荐，仅供查看旧证据。</p>}
        </div>
      </Card>
      {!loading && !recResource.error && liveRecs.length === 0 && <Card><p>暂无模型推荐</p></Card>}
      {!loading && liveRecs.length > 0 && filteredLiveRecs.length === 0 && <Card><p>预测筛选无结果</p><p className="be-note">调整玩法或清空筛选。</p></Card>}
      {/* Live recommendations panel */}
      {!loading && salesWindow?.is_open === false && (
        <Card style={{ marginBottom: 16, borderColor: 'rgba(245,165,36,0.45)' }}>
          <div style={{ color: 'var(--fqp-warning)', fontSize: 13 }}>
            {salesWindow.message}
          </div>
          {liveRecs.length > 0 && !recResource.data?.retained && (
            <p className="be-note">休市期间展示最近一次可用赔率及对应 EV，仅供回看。</p>
          )}
        </Card>
      )}
      {baselineOnly && (
        <Card style={{ marginBottom: 16, borderColor: 'rgba(245,165,36,0.45)' }}>
          <div style={{ color: 'var(--fqp-warning)', fontSize: 13 }}>
            未查到符合默认筛选条件的推荐（预期回报率超过 1% 等）。以下展示放宽条件后的预测，仅供分析。
          </div>
        </Card>
      )}
      {!loading && liveRecs.length > 0 && (
        <Card style={{ marginBottom: 20 }}>
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
            <span style={{ fontWeight: 700, fontSize: 15, color: 'var(--fqp-text)' }}>
              比赛预测
            </span>
            <span style={{ fontSize: 11, color: 'var(--fqp-text-muted)', marginLeft: 4 }}>
              {baselineOnly ? '放宽条件' : '预测不代表已入选'} · 已读取 {liveRecs.length} 条，筛选后 {filteredLiveRecs.length} 条
            </span>
          </div>

          {/* 玩法导航标签 */}
          <div style={{ display: 'flex', gap: 6, marginBottom: 12, flexWrap: 'wrap' }}>
            {PLAY_TYPE_TABS.map((tab) => {
              const count = liveRecs.filter((r) => tab.playTypes.includes(r.play_type)).length;
              return (
                <button
                  key={tab.key}
                  className={activePlayTypeTab === tab.key ? 'fqp-btn fqp-btn-sm fqp-btn-primary' : 'fqp-btn fqp-btn-sm'}
                  style={{ padding: '4px 14px', fontSize: 12 }}
                  aria-pressed={activePlayTypeTab === tab.key}
                  onClick={() => { setActivePlayTypeTab(tab.key); setPage(1); }}
                >
                  {tab.label}（{count}）
                </button>
              );
            })}
          </div>

          {groupCount > 0 && <div className="prediction-mode">
            <strong>{metrics ? '专业指标' : '预测与风险'} · {groupCount} 组</strong>
            <button type="button" onClick={() => setMetrics(value => !value)}>{metrics ? '返回简明列表' : '查看专业指标'}</button>
          </div>}
          {!metrics ? displayRows.map(row => {
            if (row.type === 'date_index') return <h4 key={row.key}>{row.label} 赛果</h4>;
            const first = row.options[0];
            const conflict = (directions.get(marketKey(first))?.size ?? 0) > 1;
            const kickoff = formatMatchTime(row.kickoff_time);
            return <article className="prediction-brief" key={row.key}>
              <div>
                <small>{fmtMatchNum(row.match_num_str)} · {row.league} · {kickoff === '—' ? '开赛时间未知' : kickoff.slice(5, 16)}</small>
                <RecommendationTeamStack homeTeam={row.home_team} awayTeam={row.away_team} />
                <small>{modelNameLabel(first.model_name)} · 预测于 {formatMatchTime(first.predict_time)}</small>
              </div>
              <div>
                {row.options.map(option => {
                  const outcome = renderOptionOutcome(row, option);
                  const reading = recommendationReading(option, conflict, reviewOnly);
                  const pick = option.play_type === 'spf' && option.option_code === '0' ? '客胜'
                    : option.play_type === 'rqspf' ? option.option_name : optionLabel(option.play_type, option.option_code);
                  return <div key={option.prediction_id} className="prediction-pick">
                    <strong>{playTypeLabel(option.play_type)} · {pick}　赔率 {option.sp_value.toFixed(2)}</strong>
                    {outcome ? <span>{outcome === 'win' ? '已命中' : '未命中'}</span> : <>
                      <span>模型估计命中 {(100 * option.model_probability).toFixed(1)}%，按这份赔率需约 {(100 / option.sp_value).toFixed(1)}% 才能保本。</span>
                      <span>未命中可能性 {((1 - option.model_probability) * 100).toFixed(1)}%</span>
                      {reading.reasons.length > 0 && <span className="prediction-caution">{reading.reasons.join('')}</span>}
                    </>}
                  </div>;
                })}
              </div>
              {onMatchSelect && <button type="button" onClick={() => selectGroupedRow(row)}>查看理由与历史</button>}
            </article>;
          }) : <>
          <p className="be-note">点击比赛查看推荐依据、主要风险和历史对照。左右滚动可查看预测和赔率时间（北京时间）。</p>
          <div className="fqp-table-wrapper" role="region" aria-label="预测证据明细" tabIndex={0}>
            <table className="fqp-table recommendation-table" style={{ fontSize: 13 }}>
              <colgroup>
                <col className="recommendation-table-col-code" />
                <col className="recommendation-table-col-match" />
                <col className="recommendation-table-col-league" />
                <col className="recommendation-table-col-time" />
                <col className="recommendation-table-col-score" />
                <col className="recommendation-table-col-play" />
                <col className="recommendation-table-col-pick" />
                <col className="recommendation-table-col-metric" />
                <col className="recommendation-table-col-metric" />
                <col className="recommendation-table-col-comparison" />
                <col className="recommendation-table-col-comparison" />
                <col className="recommendation-table-col-small" />
                <col className="recommendation-table-col-model" />
              </colgroup>
              <thead>
                <tr>
                  <th>编号</th>
                  <th>比赛</th>
                  <th>联赛</th>
                  <th>开赛时间</th>
                  <th>比分</th>
                  <th>玩法</th>
                  <th>推荐</th>
                  <th>模型概率</th>
                  <th>市场概率</th>
                  <th>概率差（百分点）</th>
                  <th>预期回报率（EV）</th>
                  <th>置信度</th>
                  <th>模型</th>
                </tr>
              </thead>
              <tbody>
                {displayRows.map((row) => {
                  if (row.type === 'date_index') {
                    return (
                      <tr key={row.key} style={{ background: 'rgba(229,9,20,0.06)' }}>
                        <td colSpan={13} style={{ padding: '10px 14px', fontWeight: 700, fontSize: 13, color: 'var(--fqp-accent)', borderBottom: '1px solid var(--fqp-border)', letterSpacing: 0.5 }}>
                          📅 {row.label} 赛果
                        </td>
                      </tr>
                    );
                  }

                  const opts = row.options;
                  const best = opts[0];
                  return (
                    <tr
                      key={row.key}
                      className={onMatchSelect ? 'clickable' : undefined}
                      role={onMatchSelect ? 'button' : undefined}
                      tabIndex={onMatchSelect ? 0 : undefined}
                      onClick={event => { if (onMatchSelect) event.currentTarget.focus(); selectGroupedRow(row); }}
                      onKeyDown={(event) => {
                        if (!onMatchSelect) return;
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault();
                          selectGroupedRow(row);
                        }
                      }}
                    >
                      <td className="fqp-mono" style={{ fontSize: 12, color: 'var(--fqp-text-muted)' }}>
                        {fmtMatchNum(row.match_num_str)}
                      </td>
                      <td>
                        <RecommendationTeamStack homeTeam={row.home_team} awayTeam={row.away_team} />
                      </td>
                      <td style={{ fontSize: 12, color: 'var(--fqp-text-muted)' }}>{row.league}</td>
                      <td style={{ fontSize: 12, color: 'var(--fqp-text-muted)', whiteSpace: 'nowrap' }}>
                        {formatMatchTime(row.kickoff_time).slice(5, 16) || '—'}
                      </td>
                      <td className="fqp-mono" style={{ fontSize: 11, lineHeight: 1.5, whiteSpace: 'nowrap' }}>
                        {row.ft_home_goals != null && row.ft_away_goals != null ? (
                          <>
                            <div style={{ color: 'var(--fqp-text-muted)' }}>
                              半场 {row.ht_home_goals ?? '?'}:{row.ht_away_goals ?? '?'}
                            </div>
                            <div style={{ fontWeight: 700, color: 'var(--fqp-accent)' }}>
                              全场 {row.ft_home_goals}:{row.ft_away_goals}
                            </div>
                            {(row.et_home_goals != null && row.et_away_goals != null) || (row.pk_home_goals != null && row.pk_away_goals != null) ? (
                              <div style={{ color: 'var(--fqp-warning)', fontSize: 10 }}>
                                120分钟[{row.et_home_goals ?? '-'}:{row.et_away_goals ?? '-'}] 点球[{row.pk_home_goals ?? '-'}:{row.pk_away_goals ?? '-'}]
                              </div>
                            ) : null}
                          </>
                        ) : (
                          <span style={{ color: 'var(--fqp-text-muted)' }}>—</span>
                        )}
                      </td>
                      <td>
                        <span style={{ padding: '2px 8px', borderRadius: 4, fontSize: 11, fontWeight: 600, background: 'rgba(59,130,246,0.12)', color: 'var(--fqp-info)' }}>
                          {playTypeLabel(row.play_type)}
                        </span>
                      </td>
                      <td>
                        <div className="recommendation-option-stack">
                          {opts.map((o) => {
                            const outcome = renderOptionOutcome(row, o);
                            return (
                              <div key={`${o.prediction_id}:${o.option_code}`} className="recommendation-option-line" title={formatRecommendationOptionDisplay(o, outcome)}>
                                <span className={`recommendation-option-name ${recommendationOptionTone(o)}`}>
                                  {o.play_type === 'rqspf' ? o.option_name : optionLabel(o.play_type, o.option_code)}
                                </span>
                                <span className="recommendation-option-odds">@{o.sp_value}</span>
                                {outcome ? (
                                  <>
                                    <span className="recommendation-option-separator">/</span>
                                    <span className={`recommendation-option-result ${outcome}`}>
                                      {outcome === 'win' ? '胜利' : '失败'}
                                    </span>
                                  </>
                                ) : null}
                              </div>
                            );
                          })}
                        </div>
                      </td>
                      <td className="fqp-mono">
                        <div className="recommendation-metric-stack success">
                          {opts.map((o) => (
                            <span key={`${o.prediction_id}:${o.option_code}`} className="recommendation-metric-line">
                              {(o.model_probability * 100).toFixed(1)}%
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="fqp-mono">
                        <div className="recommendation-metric-stack muted">
                          {opts.map((o) => (
                            <span key={`${o.prediction_id}:${o.option_code}`} className="recommendation-metric-line">
                              {o.market_probability > 0 ? (o.market_probability * 100).toFixed(1) + '%' : '—'}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="fqp-mono">
                        <div className="recommendation-metric-stack">
                          {opts.map((o) => (
                            <span key={`${o.prediction_id}:${o.option_code}`} style={{ color: o.edge > 0 ? 'var(--fqp-success)' : 'var(--fqp-red-neon)' }}>
                              {o.market_probability > 0 ? (o.edge > 0 ? '+' : '') + (o.edge * 100).toFixed(1) : '—'}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="fqp-mono">
                        <div className="recommendation-metric-stack">
                          {opts.map((o) => (
                            <span key={`${o.prediction_id}:${o.option_code}`} style={{ fontWeight: 700, color: o.ev > 0.05 ? 'var(--fqp-success)' : o.ev > 0.02 ? 'var(--fqp-warning)' : 'var(--fqp-text-muted)' }}>
                              {formatExpectedReturn(o.ev)}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td>
                        {best.confidence === null ? <span style={{ fontSize: 11, color: 'var(--fqp-text-muted)' }}>未校准</span> : <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <div style={{ width: 40, height: 4, borderRadius: 2, background: 'var(--fqp-panel)', overflow: 'hidden' }}>
                            <div style={{ height: '100%', width: `${Math.round(best.confidence * 100)}%`, background: best.confidence > 0.6 ? 'var(--fqp-success)' : best.confidence > 0.4 ? 'var(--fqp-warning)' : 'var(--fqp-red-neon)', borderRadius: 2 }} />
                          </div>
                          <span style={{ fontSize: 11, color: 'var(--fqp-text-muted)' }}>
                            {(best.confidence * 100).toFixed(0)}%
                          </span>
                        </div>}
                      </td>
                      <td style={{ fontSize: 11, color: 'var(--fqp-text-muted)', maxWidth: 200, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        <div>{modelNameLabel(best.model_name)}</div>
                        <div title={best.predict_time}>预测 {formatMatchTime(best.predict_time)}</div>
                        <div title={best.odds_snapshot_time}>赔率 {formatMatchTime(best.odds_snapshot_time)}</div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          </>}
          {(insightSummary.strongSignals.length > 0 || insightSummary.conflictSignals.length > 0) && (
            <details className="prediction-shortlist">
              <summary>查看达到筛选条件或预测有分歧的比赛</summary>
            <div className="recommendation-insights">
              <section className="recommendation-insight-column" aria-label="强信号队列">
                <div className="recommendation-insight-head">
                  <strong>资料达标且符合三项条件</strong>
                  <span>{insightSummary.strongSignals.length} 场</span>
                </div>
                <div className="recommendation-insight-list">
                  <span className="be-note">{reviewOnly || '资料完整度至少 80 分，预期回报率至少 5%，比市场高至少 5 个百分点，模型信心至少 55%。'}</span>
                  {insightSummary.strongSignals.map((item) => (
                    <button
                      key={`strong-${item.matchId}`}
                      type="button"
                      className="recommendation-insight-item"
                      onClick={() => selectInsightItem(item)}
                    >
                      <span className="recommendation-insight-match" style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                        <span>{item.matchNum}</span><TeamName name={item.homeTeam} size={16} /><span className="fqp-versus">VS</span><TeamName name={item.awayTeam} size={16} />
                      </span>
                      <span className="recommendation-insight-meta">
                        {item.bestPlayTypeName} · {item.bestOptionName}
                      </span>
                      <span className="recommendation-insight-stats">
                        <b>预期回报率 {formatExpectedReturn(item.bestEv)}</b>
                        <i>{item.bestConfidence === null ? '置信 未校准' : `置信 ${(item.bestConfidence * 100).toFixed(0)}%`}</i>
                      </span>
                    </button>
                  ))}
                </div>
              </section>

              <section className="recommendation-insight-column" aria-label="冲突场次">
                <div className="recommendation-insight-head">
                  <strong>同场有不同结果</strong>
                  <span>{insightSummary.conflictSignals.length} 场</span>
                </div>
                <div className="recommendation-insight-list">
                  <span className="be-note">同一玩法和让球数下最多只能命中一个结果。</span>
                  {insightSummary.conflictSignals.map((item) => (
                    <button
                      key={`conflict-${item.matchId}`}
                      type="button"
                      className="recommendation-insight-item warning"
                      onClick={() => selectInsightItem(item)}
                    >
                      <span className="recommendation-insight-match" style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                        <span>{item.matchNum}</span><TeamName name={item.homeTeam} size={16} /><span className="fqp-versus">VS</span><TeamName name={item.awayTeam} size={16} />
                      </span>
                      <span className="recommendation-insight-meta">
                        {item.directionCount} 个互斥结果 · {item.bestPlayTypeName}
                      </span>
                      <span className="recommendation-insight-stats">
                        <b>最高预期回报率 {formatExpectedReturn(item.bestEv)}</b>
                        <i>概率差 {(item.bestEdge * 100).toFixed(1)} 个百分点</i>
                      </span>
                    </button>
                  ))}
                </div>
              </section>
            </div>
            </details>
          )}

        </Card>
      )}

      {groupCount > 0 && <nav className="be-pagination" aria-label="预测分页">
        <button type="button" aria-label="上一页预测" disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>上一页</button>
        <span>第 {currentPage} / {pageCount} 页 · {groupCount} 组</span>
        <button type="button" aria-label="下一页预测" disabled={currentPage === pageCount} onClick={() => setPage(currentPage + 1)}>下一页</button>
      </nav>}
      <Card className="prediction-state" title="候选比赛与筛选规则">
        <div className="be-status" role="status" aria-busy={candidateResource.loading}>
          <span className={candidateResource.error ? 'be-error' : ''}>
            {candidateResource.error
              ? '候选和今日出票状态读取失败，请刷新候选'
              : (candidateResource.data?.note !== todayTickets?.reason && candidateResource.data?.note) || (candidateResource.data
                ? candidateResource.data.total === 0 ? '暂无可展示候选' : `候选 ${candidateResource.data.total} 场${candidateResource.data.total > candidateResource.data.candidates.length
                  ? `，显示前 ${candidateResource.data.candidates.length} 场` : ''}`
                : '正在加载赛前候选…')}
          </span>
          <button type="button" onClick={() => void candidateResource.refresh()}>刷新候选</button>
        </div>
        {!candidateResource.error && !!candidateResource.data?.value_candidates?.length && (
          <details className="metric-guide" open>
            <summary>价值候选池（共 {candidateResource.data.value_total} 场，展示 {candidateResource.data.value_candidates.length} 场）</summary>
            <p>每场展示预计回报率最高的正期望首选。单关资格按玩法判断，入池不代表已出票。</p>
            {candidateResource.data.value_candidates.map(item => (
              <p key={item.match_id}>
                <b>{item.home_team} vs {item.away_team}</b> · {playTypeLabel(item.play_type)}
                {item.handicap != null && item.play_type === 'rqspf' && ` (${item.handicap})`}
                {' · '}{optionLabel(item.play_type, item.option_code)} · 模型 {(item.model_probability * 100).toFixed(1)}%
                {' · '}赔率 {item.sp_value.toFixed(2)} · 预计回报率 +{(item.ev * 100).toFixed(1)}%
                {' · '}{item.single_allowed ? '可参与单关筛选' : '该玩法无单关资格，仅保留观察，不自动串关'}
              </p>
            ))}
          </details>
        )}
        {!candidateResource.error && !!candidateResource.data?.candidates.length && (
          <details className="metric-guide">
            <summary>查看单关候选比赛与官方赔率（{candidateResource.data.candidates.length} 场）</summary>
          <div role="region" aria-label="赛前推荐候选列表" tabIndex={0} style={{ maxHeight: 320, overflow: 'auto' }}>
            <table className="fqp-table">
              <thead><tr><th>比赛</th><th>预测方向</th><th>模型概率</th><th>当前官方赔率</th></tr></thead>
              <tbody>
                {candidateResource.data.candidates.map((candidate) => (
                  <tr key={candidate.match_id}>
                    <td>{candidate.home_team} vs {candidate.away_team}</td>
                    <td>
                      {playTypeLabel(candidate.play_type)} · {optionLabel(candidate.play_type, candidate.option_code)}
                      {candidate.play_type === 'rqspf' && candidate.handicap != null && ` (${candidate.handicap > 0 ? '+' : ''}${candidate.handicap})`}
                    </td>
                    <td className="fqp-mono">{(candidate.model_probability * 100).toFixed(1)}%</td>
                    <td className="fqp-mono">{candidate.sp_value.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </details>
        )}
        <details className="metric-guide">
          <summary>如何筛选和分组？</summary>
          <p>最多读取 500 条，只在已读取的推荐中筛选，每页显示 25 组。比赛、玩法、让球数、模型、预测时间和赔率时间都相同才会归入同一组。</p>
          <p>获取时间是这次读取的时间。查看预测和赔率的新旧，请核对各自的记录时间。</p>
          <p>时间均为北京时间。模型概率 55%、市场概率 50% 时，概率差为 +5 个百分点。预期回报率按模型概率和赔率估算，不能保证实际收益。</p>
          <p>先排除预测资料完整度未知或不足 80 分的记录。三项条件要求同一选项的预期回报率至少 5%、概率差至少 +5 个百分点、模型信心至少 55%。摘要每类最多列出 4 场。</p>
          <p>只比较筛选后同一场、同一玩法、相同让球数的结果。点击摘要可查看该类别下预期回报率最高的一组。</p>
        </details>
      </Card>
      <a className="fqp-btn fqp-btn-secondary" href="#/tickets">查看票单记录</a>
    </div>
  );
}
