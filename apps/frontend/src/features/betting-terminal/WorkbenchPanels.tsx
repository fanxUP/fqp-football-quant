import TicketBreakdown from './TicketBreakdown';
import TicketRisk from './TicketRisk';
import type { BetSlipItem, CalculationResult, LiveRecommendation } from '../../core/types';
import { MAX_TICKET_COST } from '../../core/bettingRules';
import { optionLabel, playTypeLabel } from '../../shared/constants';
import { balanceNote, formatPassTypes, slipOption, type SaveMode } from './model';
import { useLanguage } from '../../app/LanguageContext';

interface RecommendationPanelProps {
  recommendations: LiveRecommendation[];
  loading: boolean;
  error: string;
  officialPicks: Map<number, BetSlipItem>;
  requested: string | null;
  onAdd: (recommendation: LiveRecommendation) => void;
}

interface TicketPreviewProps extends SaveMode {
  onReal: () => void;
  selections: BetSlipItem[];
  selectedMatchCount: number;
  selectedPassTypes: string[];
  multiple: number;
  calculation: CalculationResult | null;
  calculating: boolean;
  submitting: boolean;
  warning: string;
  onRemove: (item: BetSlipItem) => void;
  onConfirm: () => void;
}

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

export function RecommendationPanel(props: RecommendationPanelProps) {
  const { translate } = useLanguage();
  return (
    <aside data-requested={!!props.requested} className="betting-recommendations" aria-label={translate('推荐投注')}>
      <div className="betting-slip-head">
        <div><h3>{translate('模型预测')}</h3><span>{translate('按当前官方赔率模拟。命中概率是模型估计，可能出错。')}</span></div>
      </div>
      {props.requested && !props.loading && !props.error && <p className="slip-note" role="status">
        {props.recommendations.some(r => String(r.prediction_id) === props.requested)
          ? '已置顶你查看的预测。核对赔率后再加入。' : '未找到原预测，请返回分析页核对。'}
      </p>}
      {props.error ? (
        <div className="betting-slip-empty"><strong>{translate('推荐加载失败')}</strong><span>{props.error}</span></div>
      ) : props.loading ? (
        <div className="betting-slip-empty"><strong>{translate('正在读取推荐')}</strong><span>{translate('正在同步模型与官方在售赔率…')}</span></div>
      ) : props.recommendations.length === 0 ? (
        <div className="betting-slip-empty"><strong>{translate('暂无推荐')}</strong><span>{translate('可信模型与官方赔率准备完成后会显示在这里。')}</span></div>
      ) : (
        <div className="betting-recommendation-list">
          {props.recommendations.map((recommendation) => {
            const pick = props.officialPicks.get(recommendation.prediction_id);
            const available = !!pick;
            const optionName = recommendation.option_name || optionLabel(recommendation.play_type, recommendation.option_code);
            const actionTitle = available
              ? translate('使用当前官方固定奖金加入投注器')
              : translate('当前官方投注器没有对应的可售选项');
            return (
              <article key={recommendation.prediction_id} className="betting-recommendation-card">
                <div className="betting-recommendation-head">
                  <span>{recommendation.match_num_str || recommendation.league}</span>
                  <strong>{recommendation.home_team} VS {recommendation.away_team}</strong>
                </div>
                <div className="betting-recommendation-pick">
                  <span>{playTypeLabel(recommendation.play_type)}</span>
                  <strong>{optionName} @{(pick?.sp_value ?? recommendation.sp_value).toFixed(2)}</strong>
                </div>
                <div className="betting-recommendation-metrics">
                  <span>预计命中 {percent(recommendation.model_probability)}</span>
                  <span>可能未中 {percent(1 - recommendation.model_probability)}</span>
                  {pick && <span>保本需命中 {percent(1 / pick.sp_value)}</span>}
                  {pick && pick.sp_value !== recommendation.sp_value && <strong>赔率已变，原为 {recommendation.sp_value.toFixed(2)}</strong>}
                  {!pick && <span>未核实相同选项及让球条件，显示推荐记录中的赔率。</span>}
                </div>
                <button
                  type="button"
                  className="fqp-btn fqp-btn-primary"
                  disabled={!available}
                  title={actionTitle}
                  onClick={() => props.onAdd(recommendation)}
                >
                  {available ? `${translate('加入')} ${optionName}` : translate('当前不可投')}
                </button>
              </article>
            );
          })}
        </div>
      )}
    </aside>
  );
}

export function TicketPreview(props: TicketPreviewProps) {
  const { translate } = useLanguage();
  const recommended = props.selections.filter(item => item.basis?.source === 'recommendation').length;
  const source = !recommended ? translate('手工选号') : recommended === props.selections.length ? translate('推荐投注') : '推荐和手选';
  const canConfirm = Boolean(
    !props.blocked && props.selections.length > 0 &&
    props.selectedPassTypes.length > 0 &&
    props.calculation &&
    !props.calculating &&
    !props.submitting &&
    !props.warning &&
    (props.calculation?.total_cost ?? 0) <= MAX_TICKET_COST,
  );
  return (
    <aside className={`betting-slip ${props.selections.length > 0 ? 'has-selections' : 'is-empty'}`} aria-label={translate('票面预览')}>
      <div className="betting-slip-head">
        <div><h3>{translate('票面预览')}</h3><span>{props.selectedMatchCount} {translate('场')} / {props.selections.length} {translate('项')}</span></div>
      </div>
      {props.selections.length === 0 ? (
        <div className="betting-slip-empty"><strong>{translate('还没有选比赛')}</strong><span>{translate('选择比赛结果后，在这里核对金额。')}</span></div>
      ) : (
        <div className="betting-slip-items">
          {props.selections.map((item) => (
            <article key={`${item.match_id}:${item.play_type}:${item.option_code}`} className="betting-slip-item">
              <span>{playTypeLabel(item.play_type)}</span>
              <strong>{item.home_team} VS {item.away_team}</strong>
              <div className="betting-slip-pick"><span>{slipOption(item)}</span><strong>@ {item.sp_value.toFixed(2)}</strong></div>
              <div className="betting-slip-basis">
                <div><span>{translate('来源')}</span><strong>{item.basis?.source === 'recommendation' ? translate('推荐投注') : translate('手工选号')}</strong></div>
                <button type="button" className="fqp-btn fqp-btn-sm" onClick={() => props.onRemove(item)}>{translate('移除')}</button>
              </div>
            </article>
          ))}
        </div>
      )}
      <div className="betting-summary">
        <h4>{translate(props.historical ? '实票核对' : '模拟票核对')}</h4>
        <div><span>{translate('来源')}</span><strong>{source}</strong></div>
        <div><span>{translate('过关方式')}</span><strong>{formatPassTypes(props.selectedPassTypes)}</strong></div>
        <div><span>{translate('倍数')}</span><strong>{props.multiple} {translate('倍')}</strong></div>
        <div><span>{translate('注数')}</span><strong>{props.calculation?.bet_count ?? '—'} {translate('注')}</strong></div>
        <div><span>{translate(props.historical ? '实票金额' : '模拟金额')}</span><strong>{props.calculation ? '¥' + props.calculation.total_cost.toFixed(2) : '—'}</strong></div>
        <div><span>{translate('理论最高奖金')}</span><strong>{props.calculation ? '¥' + props.calculation.max_prize.toFixed(2) : '—'}</strong></div>
      </div>
      {props.calculation && !props.calculating && !props.warning && <TicketBreakdown result={props.calculation} />}
      {!props.historical && props.calculation && !props.calculating && !props.warning && (
        <TicketRisk selections={props.selections} result={props.calculation} />
      )}
      {props.warning && <div className="betting-warnings" role="alert">{props.warning}</div>}
      <p className="slip-note">{balanceNote(props, props.calculation?.total_cost)}</p>
      <button type="button" className="betting-submit" disabled={!canConfirm || (!props.historical && props.balance !== null && (props.calculation?.total_cost ?? 0) > props.balance)} onClick={props.onConfirm}>
        {props.submitting ? translate('保存中…') : props.calculating ? translate('计算中…') : translate(props.historical ? '补录实票' : '保存模拟票')}
      </button>
      {!props.historical && props.selections.length > 0 && <button type="button" className="fqp-btn fqp-btn-secondary" disabled={!canConfirm} onClick={props.onReal}>已线下购买，记录实票</button>}
    </aside>
  );
}
