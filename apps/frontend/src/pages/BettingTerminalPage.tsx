import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../core/apiClient';
import { MAX_TICKET_COST, getAvailablePassTypes, getTicketPlayType, type SportteryPlayType } from '../core/bettingRules';
import { navigate } from '../core/router';
import type { BetSlipItem, BettingMatch, BettingOddsOption, CalculationResult, LiveRecommendation, SportterySalesWindow } from '../core/types';
import { ApiError } from '../core/types';
import BetSlip from '../features/betting-terminal/BetSlip';
import {
  AllGamesDialog,
  ConfirmationDialog,
  FilterDialog,
  RulesDialog,
} from '../features/betting-terminal/Dialogs';
import MatchCard from '../features/betting-terminal/MatchCard';
import {
  PLAY_TYPES,
  createSlipItem,
  findMatchingOption,
  selectionNotes,
  selectedMatchCount,
  selectionKey,
  toCalculateItems,
} from '../features/betting-terminal/model';
import {
  RecommendationPanel,
  TicketPreview,
} from '../features/betting-terminal/WorkbenchPanels';
import { useToast } from '../shared/components/Toast';
import { useLanguage } from '../app/LanguageContext';
import '../features/betting-terminal/SportteryBettingTerminal.css';

interface ConfirmationState {
  real: boolean;
  ticketUid: string;
  calculation: CalculationResult;
  selections: BetSlipItem[];
  passTypes: string[];
  multiple: number;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : error instanceof Error ? error.message : fallback;
}

function initialDetailsOpen() {
  return !window.matchMedia?.('(max-width: 760px)').matches;
}

function autoPassTypes(availablePassTypes: string[]): string[] {
  const straightPasses = availablePassTypes.filter((passType) => /^\d+x1$/.test(passType));
  if (straightPasses.length > 0) {
    return [straightPasses.reduce((largest, current) => Number(current.split('x')[0]) > Number(largest.split('x')[0]) ? current : largest)];
  }
  return availablePassTypes.includes('single') ? ['single'] : [];
}

export default function BettingTerminalPage() {
  const { translate } = useLanguage();
  const toast = useToast();
  const [requested] = useState(() => new URLSearchParams(window.location.hash.split('?')[1]).get('prediction'));
  const [balance, setBalance] = useState<number | null>(null);
  const [matches, setMatches] = useState<BettingMatch[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [salesWindow, setSalesWindow] = useState<SportterySalesWindow | null>(null);
  const [timeMachineMode, setTimeMachineMode] = useState(false);
  const [timeMachineDates, setTimeMachineDates] = useState<Array<{ businessDate: string; matchCount: number }>>([]);
  const [timeMachineDate, setTimeMachineDate] = useState('');
  const [timeMachineMatches, setTimeMachineMatches] = useState<BettingMatch[]>([]);
  const [timeMachineLoading, setTimeMachineLoading] = useState(false);
  const [timeMachineError, setTimeMachineError] = useState('');
  const [timeMachineRefreshToken, setTimeMachineRefreshToken] = useState(0);
  const [recommendations, setRecommendations] = useState<LiveRecommendation[]>([]);
  const [recommendationsLoading, setRecommendationsLoading] = useState(true);
  const [recommendationsError, setRecommendationsError] = useState('');
  const [selections, setSelections] = useState<BetSlipItem[]>([]);
  const [selectedPassTypes, setSelectedPassTypes] = useState<string[]>([]);
  const [passTouched, setPassTouched] = useState(false);
  const [multiple, setMultiple] = useState(1);
  const [calculation, setCalculation] = useState<CalculationResult | null>(null);
  const [calculating, setCalculating] = useState(false);
  const [calculationWarning, setCalculationWarning] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(initialDetailsOpen);
  const [activeMatchId, setActiveMatchId] = useState<number | null>(null);
  const [showRules, setShowRules] = useState(false);
  const [showFilter, setShowFilter] = useState(false);
  const [league, setLeague] = useState('');
  const [singleOnly, setSingleOnly] = useState(false);
  const [confirmation, setConfirmation] = useState<ConfirmationState | null>(null);
  const calculateRequestRef = useRef(0);
  const matchRequestRef = useRef(0);

  useEffect(() => {
    let active = true;
    setBalance(null);
    api.simulator.bankroll.summary().then(data => {
      if (active && Number.isFinite(data.current_balance)) setBalance(data.current_balance);
    }).catch(() => { /* Submission still validates the balance on the server. */ });
    return () => { active = false; };
  }, [confirmation, loading]);

  const resetBetSlip = useCallback(() => {
    calculateRequestRef.current += 1;
    setSelections([]);
    setSelectedPassTypes([]);
    setPassTouched(false);
    setMultiple(1);
    setCalculation(null);
    setCalculating(false);
    setCalculationWarning('');
    setDetailsOpen(initialDetailsOpen());
  }, []);

  const fetchMatches = useCallback(() => {
    const requestId = ++matchRequestRef.current;
    setLoading(true);
    setLoadError('');
    api.bettingTerminal.matches({ limit: 100 })
      .then((response) => {
        if (requestId !== matchRequestRef.current) return;
        setMatches(response.matches || []);
        setSalesWindow(response.sales_window ?? null);
      })
      .catch((error) => {
        if (requestId === matchRequestRef.current) setLoadError(errorMessage(error, translate('官方比赛加载失败')));
      })
      .finally(() => {
        if (requestId === matchRequestRef.current) setLoading(false);
      });
  }, [translate]);

  useEffect(() => { fetchMatches(); }, [fetchMatches]);

  useEffect(() => {
    if (!salesWindow || loading || loadError) return;
    const nextChange = salesWindow.is_open ? salesWindow.closes_at : salesWindow.next_opens_at;
    const delay = Date.parse(nextChange) - Date.parse(salesWindow.current_time);
    if (!Number.isFinite(delay) || delay <= 0) return;
    const timer = window.setTimeout(fetchMatches, delay);
    return () => window.clearTimeout(timer);
  }, [fetchMatches, loadError, loading, salesWindow]);

  useEffect(() => {
    if (!timeMachineMode) return;
    let active = true;
    setTimeMachineMatches([]);
    setTimeMachineLoading(true);
    setTimeMachineError('');
    async function loadHistorical() {
      try {
        if (!timeMachineDate) {
          const { dates } = await api.betting.timeMachineDates();
          if (!active) return;
          setTimeMachineDates(dates);
          setTimeMachineDate(dates[0]?.businessDate ?? '');
        } else {
          const response = await api.betting.timeMachineMatches(timeMachineDate);
          if (active) setTimeMachineMatches(response.matches || []);
        }
      } catch (error) {
        if (active) setTimeMachineError(errorMessage(error, translate('历史官方比赛加载失败')));
      } finally {
        if (active) setTimeMachineLoading(false);
      }
    }
    void loadHistorical();
    return () => { active = false; };
  }, [timeMachineDate, timeMachineMode, timeMachineRefreshToken]);

  useEffect(() => {
    if (!timeMachineMode && salesWindow?.is_open === false) resetBetSlip();
  }, [resetBetSlip, salesWindow?.is_open, timeMachineMode]);

  useEffect(() => {
    setRecommendationsLoading(true);
    setRecommendationsError('');
    api.liveRecommendations({ limit: requested ? 500 : 12, min_ev: -1, min_confidence: 0 })
      .then((response) => setRecommendations(response.recommendations || []))
      .catch((error) => setRecommendationsError(errorMessage(error, translate('推荐投注加载失败'))))
      .finally(() => setRecommendationsLoading(false));
  }, [requested]);

  const focused = recommendations.find(item => String(item.prediction_id) === requested);
  const visibleRecommendations = focused
    ? [focused, ...recommendations.filter(item => item !== focused)].slice(0, 12)
    : recommendations.slice(0, 12);
  const activeMatches = timeMachineMode ? timeMachineMatches : matches;
  const activeMatch = activeMatches.find((match) => match.match_id === activeMatchId);
  const isResting = !timeMachineMode && salesWindow?.is_open === false;
  const bettingClosed = submitting || !!confirmation || (timeMachineMode
    ? timeMachineLoading || !!timeMachineError || !timeMachineDate
    : isResting || loading || !!loadError);

  const leagues = useMemo(
    () => [...new Set(activeMatches.map((match) => match.league_name).filter(Boolean))].sort(),
    [activeMatches],
  );

  const filteredMatches = useMemo(
    () => activeMatches.filter((match) => {
      if (league && match.league_name !== league) return false;
      if (!singleOnly) return true;
      return Object.values(match.odds).some((market) => market.options.length > 0 && market.is_single_allowed === true);
    }),
    [activeMatches, league, singleOnly],
  );

  const availablePassTypes = useMemo(
    () => getAvailablePassTypes(selections).filter((item) => item === 'single' || /^\d+x1$/.test(item)),
    [selections],
  );
  const hasPublishedOdds = useMemo(
    () => activeMatches.some((match) => Object.values(match.odds).some((market) => market.options.length > 0)),
    [activeMatches],
  );
  const hasSelectableOfficialMarket = useMemo(
    () => activeMatches.some((match) => Object.values(match.odds).some(
      (market) => market.options.length > 0 && (market.is_single_allowed || market.is_pass_allowed),
    )),
    [activeMatches],
  );
  const matchCount = useMemo(() => selectedMatchCount(selections), [selections]);
  const encodedPassTypes = selectedPassTypes.join(',');
  const officialPicks = new Map<number, BetSlipItem>();
  if (!bettingClosed && !timeMachineMode) {
    for (const rec of visibleRecommendations) {
      const play = rec.play_type as SportteryPlayType;
      const match = matches.find(item => item.match_id === rec.match_id);
      if (!match || !PLAY_TYPES.includes(play)) continue;
      const market = match.odds[play];
      if (!market || !(market.is_single_allowed || market.is_pass_allowed)) continue;
      if (play === 'rqspf') {
        const line = rec.option_name.match(/\(([+-]?\d+(?:\.\d+)?)\)$/)?.[1];
        if (!line || Number(line) !== market.handicap) continue;
      }
      const option = findMatchingOption(play, market.options, rec.option_code);
      if (option && option.sp_value > 0) officialPicks.set(rec.prediction_id, createSlipItem(match, play, option));
    }
  }

  useEffect(() => {
    if (selections.length === 0) {
      if (selectedPassTypes.length > 0) setSelectedPassTypes([]);
      setPassTouched(false);
      return;
    }
    const validPassTypes = selectedPassTypes.filter((passType) => availablePassTypes.includes(passType));
    if (validPassTypes.length !== selectedPassTypes.length) {
      setSelectedPassTypes(validPassTypes);
      return;
    }
    if (validPassTypes.length === 0 && !passTouched) {
      const nextPassTypes = autoPassTypes(availablePassTypes);
      if (nextPassTypes.length > 0) setSelectedPassTypes(nextPassTypes);
    }
  }, [availablePassTypes, passTouched, selectedPassTypes, selections.length]);

  useEffect(() => {
    const requestId = ++calculateRequestRef.current;
    if (selectedPassTypes.length === 0 || selections.length === 0) {
      setCalculation(null);
      setCalculating(false);
      setCalculationWarning(!selections.length ? '' : availablePassTypes.length ? '请打开“核对票单”，选择每注的场数。'
        : matchCount === 1 ? '这场不能单独计算，请再选一场支持过关的比赛。' : '当前选项无法组合，请检查过关条件。');
      return;
    }
    setCalculation(null);
    setCalculating(true);
    setCalculationWarning('');
    api.bettingTerminal.calculate({ items: toCalculateItems(selections), pass_type: encodedPassTypes, multiple })
      .then((result) => {
        if (requestId === calculateRequestRef.current) setCalculation(result);
      })
      .catch((error) => {
        if (requestId !== calculateRequestRef.current) return;
        setCalculation(null);
        setCalculationWarning(errorMessage(error, '投注计算失败'));
      })
      .finally(() => {
        if (requestId === calculateRequestRef.current) setCalculating(false);
      });
  }, [availablePassTypes, encodedPassTypes, matchCount, multiple, selections, selectedPassTypes.length]);

  const toggleSelection = (match: BettingMatch, playType: SportteryPlayType, option: BettingOddsOption) => {
    if (bettingClosed) return;
    const key = selectionKey(match.match_id, playType, option.option_code);
    setSelections((current) => {
      const exists = current.some((item) => selectionKey(item.match_id, item.play_type, item.option_code) === key);
      return exists
        ? current.filter((item) => selectionKey(item.match_id, item.play_type, item.option_code) !== key)
        : [...current, createSlipItem(match, playType, option)];
    });
    if (!passTouched) setSelectedPassTypes([]);
  };

  const addRecommendation = (recommendation: LiveRecommendation) => {
    if (bettingClosed) return;
    const pick = officialPicks.get(recommendation.prediction_id);
    if (!pick) return;
    const nextItem: BetSlipItem = {
      ...pick,
      basis: {
        source: 'recommendation',
        modelName: recommendation.model_name,
        modelProbability: recommendation.model_probability,
        marketProbability: recommendation.market_probability,
        edge: recommendation.edge,
        ev: recommendation.ev,
        confidence: recommendation.confidence,
        summary: '推荐投注使用当前官方固定奖金入单',
      },
    };
    const key = selectionKey(nextItem.match_id, nextItem.play_type, nextItem.option_code);
    setSelections((current) => {
      const existingIndex = current.findIndex(
        (item) => selectionKey(item.match_id, item.play_type, item.option_code) === key,
      );
      if (existingIndex < 0) return [...current, nextItem];
      const next = [...current];
      next[existingIndex] = nextItem;
      return next;
    });
    if (!passTouched) setSelectedPassTypes([]);
  };

  const removeSelection = (target: BetSlipItem) => {
    const key = selectionKey(target.match_id, target.play_type, target.option_code);
    setSelections((current) => current.filter(
      (item) => selectionKey(item.match_id, item.play_type, item.option_code) !== key,
    ));
  };

  const refresh = () => {
    resetBetSlip();
    setConfirmation(null);
    fetchMatches();
  };

  const completeConfirmation = () => {
    setConfirmation(null);
    resetBetSlip();
  };

  const confirmTicket = async (real = timeMachineMode) => {
    if (bettingClosed || calculating || selectedPassTypes.length === 0 || !calculation || calculation.total_cost > MAX_TICKET_COST || calculationWarning) return;
    if (real && !window.confirm(`仅限已在线下购买的彩票。请核对票面，这笔 ${calculation.total_cost.toFixed(2)} 元将计入实票盈亏。确认记录实票？`)) return;
    setSubmitting(true);
    try {
      const body = {
        play_type: getTicketPlayType(selections),
        pass_type: encodedPassTypes,
        multiple,
        items: toCalculateItems(selections),
      };
      let ticketUid: string;
      if (timeMachineMode) {
        const result = await api.betting.createTimeMachineTicket({
          business_date: timeMachineDate,
          pass_type: encodedPassTypes,
          multiple,
          selections: selections.map(({ match_id, play_type, option_code }) => ({ match_id, play_type, option_code })),
        });
        ticketUid = result.ticketUid;
      } else if (real) {
        ticketUid = (await api.betting.createTicket({ ...body, source: 'real-user' })).ticketUid;
      } else {
        const { ticket } = await api.simulator.tickets.create({ ...body, notes: selectionNotes(selections) });
        ticketUid = `simulator:${ticket.id}`;
      }
      setConfirmation({ real, ticketUid, calculation, selections: [...selections], passTypes: [...selectedPassTypes], multiple });
      toast.success(real ? '已记录实票，计入实票盈亏。' : '已保存模拟票，仅扣除虚拟余额。');
    } catch (error) {
      toast.error(errorMessage(error, '投注保存失败'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="betting-terminal betting-desktop-workbench">
      <div className="betting-workbench" inert={submitting || !!confirmation}>
        {timeMachineMode ? (
          <aside className="fqp-card time-machine-guide" aria-label={translate('时光机补录说明')}>
            <h3>{translate('补录历史实票')}</h3>
            <p>{translate('使用体彩官方历史赔率。缺少停售时间时展示开球前快照，补录后请核对票面。')}</p>
          </aside>
        ) : (
          <RecommendationPanel
            recommendations={visibleRecommendations}
            requested={requested}
            loading={recommendationsLoading}
            error={recommendationsError}
            officialPicks={officialPicks}
            onAdd={addRecommendation}
          />
        )}

        <section className="betting-market sporttery-widget-column" aria-label={translate('投注器')}>
          <div className="betting-slip-head betting-market-head">
            <div><h3>{timeMachineMode ? translate('历史投注器') : translate('投注器')}</h3><span>{timeMachineMode ? translate('按官方历史赔率重新录入真实彩票') : translate('可手工选择或加入模型预测。保存模拟票只扣虚拟余额。')}</span></div>
          </div>
          <section className="sporttery-terminal" role="region" aria-label={translate('竞彩足球模拟试玩投注器')}>
      <div className="sporttery-main">
          <div className="sporttery-toolbar">
          <button type="button" className="sporttery-mode-button" aria-label={translate('混合过关')}>{translate('混合过关')} <span aria-hidden="true">▾</span></button>
          <div className="sporttery-toolbar-actions" aria-label={translate('投注器工具')}>
            <button
              type="button"
              className="sporttery-toolbar-action sporttery-time-machine-action"
              aria-pressed={timeMachineMode}
              onClick={() => { resetBetSlip(); setTimeMachineDate(''); setTimeMachineDates([]); setTimeMachineMode((value) => !value); }}
            >
              <span aria-hidden="true">◷</span> {translate(timeMachineMode ? '返回模拟选号' : '补录历史实票')}
            </button>
            <button
              type="button"
              className="sporttery-toolbar-action"
              aria-label={translate('刷新赔率')}
              aria-busy={timeMachineMode ? timeMachineLoading : loading}
              onClick={timeMachineMode ? () => { resetBetSlip(); setTimeMachineRefreshToken((value) => value + 1); } : refresh}
            >
              <span className={timeMachineMode ? timeMachineLoading ? 'is-spinning' : '' : loading ? 'is-spinning' : ''} aria-hidden="true">↻</span> {translate('刷新')}
            </button>
            <button type="button" className="sporttery-toolbar-action" aria-expanded={showRules} onClick={() => setShowRules(true)}><span aria-hidden="true">ⓘ</span> {translate('游戏规则')}</button>
            <button type="button" className="sporttery-toolbar-action" aria-expanded={showFilter} onClick={() => setShowFilter(true)}><span aria-hidden="true">⌕</span> {translate('筛选')}</button>
          </div>
        </div>

        {timeMachineMode && (
          <label className="sporttery-time-machine-date">
            <span>{translate('选择原投注业务日')}</span>
            <select aria-label={translate('选择原投注业务日')} value={timeMachineDate} onChange={(event) => { resetBetSlip(); setTimeMachineDate(event.target.value); }} disabled={timeMachineLoading}>
              {timeMachineDates.length === 0 && <option value="">{translate('暂无可补录日期')}</option>}
              {timeMachineDates.map((item) => <option key={item.businessDate} value={item.businessDate}>{item.businessDate} · {item.matchCount} {translate('场')}</option>)}
            </select>
          </label>
        )}

        <BetSlip
          selections={selections}
          selectedMatchCount={matchCount}
          selectedPassTypes={selectedPassTypes}
          availablePassTypes={availablePassTypes}
          multiple={multiple}
          calculation={calculation}
          calculating={calculating}
          submitting={submitting}
          warning={calculationWarning}
          onRemove={removeSelection}
          detailsOpen={detailsOpen}
          onTogglePassType={(value) => {
            setPassTouched(true);
            setSelectedPassTypes((current) => availablePassTypes.filter((passType) => (
              passType === value ? !current.includes(passType) : current.includes(passType)
            )));
          }}
          onMultiple={setMultiple}
          onToggleDetails={() => setDetailsOpen((current) => !current)}
          historical={timeMachineMode}
          balance={balance}
          blocked={bettingClosed}
          onConfirm={() => confirmTicket()}
        />

        {(timeMachineMode ? timeMachineLoading : loading) && <div className="sporttery-status" role="status">{timeMachineMode ? translate('正在读取历史官方比赛…') : translate('正在读取官方比赛与赔率…')}</div>}
        {(timeMachineMode ? timeMachineError : loadError) && <div className="sporttery-status is-error" role="alert">{timeMachineMode ? timeMachineError : loadError}<button type="button" onClick={timeMachineMode ? () => { resetBetSlip(); setTimeMachineRefreshToken((value) => value + 1); } : fetchMatches}>{translate('重试')}</button></div>}
        {!loading && !loadError && isResting && (
          <div className="sporttery-status" role="status"><div>{salesWindow.message}</div><div>{translate('休市期间，赛程和赔率仅供查看，暂不可选号。')}</div></div>
        )}
        {!(timeMachineMode ? timeMachineLoading : loading) && !(timeMachineMode ? timeMachineError : loadError) && filteredMatches.length === 0 && <div className="sporttery-status">{timeMachineMode ? translate('该日没有可补录的官方历史赔率') : isResting ? translate('当前筛选条件下没有待开赛的官方比赛') : translate('当前筛选条件下没有开售比赛')}</div>}
        {!timeMachineMode && !bettingClosed && activeMatches.length > 0 && hasPublishedOdds && !hasSelectableOfficialMarket && (
          <div className="sporttery-status" role="status">{translate('官方赔率已发布，但当前未开放单关或过关，请稍后刷新。')}</div>
        )}
        <section className="sporttery-match-list" aria-label={timeMachineMode ? translate('历史官方比赛') : isResting ? translate('待开赛的官方比赛') : translate('开售比赛')}>
          {filteredMatches.map((match) => (
            <MatchCard
              key={match.match_id}
              match={match}
              selections={selections}
              onToggle={toggleSelection}
              onAllGames={(item) => setActiveMatchId(item.match_id)}
              onAnalyse={(item) => navigate(`/war-room/${item.match_id}`)}
              bettingClosed={bettingClosed}
            />
          ))}
        </section>
        {!bettingClosed && activeMatches.some((match) => Object.values(match.odds).some((market) => market.is_single_allowed)) && (
          <aside className="sporttery-single-tip"><span aria-hidden="true">💡</span><span>{translate('有“单”标记的选项可投单场，其他至少选择2场比赛')}</span></aside>
        )}
        <p className="sporttery-disclaimer">{timeMachineMode ? translate('历史赔率来自停售前快照；停售时间未知的场次使用开球前快照。') : translate('比赛信息及固定奖金仅供参考，请以出票时刻为准。')}</p>
      </div>

          </section>
        </section>

        <TicketPreview
          selections={selections}
          selectedMatchCount={matchCount}
          selectedPassTypes={selectedPassTypes}
          multiple={multiple}
          calculation={calculation}
          calculating={calculating}
          submitting={submitting}
          warning={calculationWarning}
          onRemove={removeSelection}
          onReal={() => confirmTicket(true)}
          historical={timeMachineMode}
          balance={balance}
          blocked={bettingClosed}
          onConfirm={() => confirmTicket()}
        />
      </div>

      {activeMatch && <AllGamesDialog match={activeMatch} selections={selections} onToggle={toggleSelection} onClose={() => setActiveMatchId(null)} bettingClosed={bettingClosed} />}
      {showRules && <RulesDialog onClose={() => setShowRules(false)} />}
      {showFilter && <FilterDialog leagues={leagues} league={league} singleOnly={singleOnly} onLeague={setLeague} onSingleOnly={setSingleOnly} onClose={() => setShowFilter(false)} />}
      {confirmation && <ConfirmationDialog real={confirmation.real} selections={confirmation.selections} passTypes={confirmation.passTypes} multiple={confirmation.multiple} betCount={confirmation.calculation.bet_count} stake={confirmation.calculation.total_cost} prize={confirmation.calculation.max_prize} ticketUid={confirmation.ticketUid} onClose={completeConfirmation} />}
    </div>
  );
}
