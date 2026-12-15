import TicketBreakdown from './TicketBreakdown';
import { playTypeLabel } from '../../shared/constants';
import TicketRisk from './TicketRisk';
import type { BetSlipItem, CalculationResult } from '../../core/types';
import { MAX_TICKET_COST } from '../../core/bettingRules';
import { balanceNote, formatPassTypes, slipOption, type SaveMode } from './model';
import { useLanguage } from '../../app/LanguageContext';

interface BetSlipProps extends SaveMode {
  selections: BetSlipItem[];
  selectedMatchCount: number;
  selectedPassTypes: string[];
  availablePassTypes: string[];
  multiple: number;
  calculation: CalculationResult | null;
  calculating: boolean;
  submitting: boolean;
  warning: string;
  detailsOpen: boolean;
  onRemove: (item: BetSlipItem) => void;
  onTogglePassType: (passType: string) => void;
  onMultiple: (multiple: number) => void;
  onToggleDetails: () => void;
  onConfirm: () => void;
}

function passLabel(k: number, language: 'zh-CN' | 'en', translate: (text: string) => string): string {
  return k === 1 ? translate('单场') : language === 'en' ? `${k} ${translate('关')}` : `${k}${translate('关')}`;
}

export default function BetSlip(props: BetSlipProps) {
  const { language, translate } = useLanguage();
  if (props.selections.length === 0) return null;
  const result = !props.calculating && !props.warning ? props.calculation : null;
  const cost = result?.total_cost ?? 0;
  const overLimit = cost > MAX_TICKET_COST;
  return (
    <aside className="sporttery-bet-slip" role="complementary" aria-label={translate('投注单')}>
      <div className="sporttery-slip-summary">
        <div className="selected-count"><strong>{props.selectedMatchCount}</strong><span>{translate('场')}</span></div>
        <div className="sporttery-summary-copy">
          <div>{props.historical ? '实票补录' : '模拟票'} · {props.selections.length} 项</div>
          {result ? <><div>{translate('共计')}: <strong>{result.bet_count}</strong> {translate('注')} <strong>{cost.toFixed(2)}</strong> {translate('元')}</div>
            {!props.historical && !props.detailsOpen && <small>最多亏 {cost.toFixed(2)} 元虚拟资金</small>}</>
            : props.calculating ? translate('计算中…') : <small>{!props.detailsOpen && props.warning ? props.warning : '暂未算出金额'}</small>}
        </div>
        <button type="button" className="sporttery-detail-button" aria-expanded={props.detailsOpen} onClick={props.onToggleDetails}>{props.detailsOpen ? '收起明细' : '核对票单'}</button>
      </div>
      {props.detailsOpen && (
        <div className="sporttery-slip-details">
          <div className="sporttery-selected-details">
            {props.selections.map((item) => (
              <div className="slip-choice" key={`${item.match_id}:${item.play_type}:${item.option_code}`}>
                <div><strong>{item.home_team} 对 {item.away_team}</strong>
                  <div>{playTypeLabel(item.play_type)} · {slipOption(item)} · 赔率 {item.sp_value.toFixed(2)}</div>
                </div>
                <button type="button" className="fqp-btn fqp-btn-sm" disabled={props.submitting}
                  aria-label={`移除 ${item.home_team} 对 ${item.away_team} ${playTypeLabel(item.play_type)} ${slipOption(item)}`}
                  onClick={() => props.onRemove(item)}>{translate('移除')}</button>
              </div>
            ))}
          </div>
          {props.availablePassTypes.length > 0 && <div className="slip-pass-title">{props.availablePassTypes.length === 1 ? '当前只支持以下方式' : '每注选几场？可多选'}</div>}
          <div className="sporttery-pass-grid" role="group" aria-label={translate('过关方式')}>
            {props.availablePassTypes.map(passType => {
              const k = passType === 'single' ? 1 : Number(passType.split('x')[0]);
              const selected = props.selectedPassTypes.includes(passType);
              return (
                <button
                  key={passType}
                  type="button"
                  className={selected ? 'is-selected' : ''}
                  aria-pressed={selected}
                  onClick={() => props.onTogglePassType(passType)}
                >{passLabel(k, language, translate)}</button>
              );
            })}
          </div>
        </div>
      )}
      {result && props.detailsOpen && <TicketBreakdown result={result} />}
      {!props.historical && result && (
        <TicketRisk selections={props.selections} result={result} />
      )}
      {result && props.detailsOpen && <div className="slip-prize">{translate('理论最高奖金')}: {result.max_prize.toFixed(2)}{translate('元')}</div>}
      <div className="slip-note" role="status">{balanceNote(props, result?.total_cost)}</div>
      <div className="sporttery-slip-footer">
        <span className="sporttery-current-pass">{props.selectedPassTypes.length > 0 ? `${formatPassTypes(props.selectedPassTypes)}` : translate('请选择过关')}</span>
        <span className="sporttery-multiple-label">{translate('倍数')}</span>
        <button type="button" aria-label={translate('减少倍数')} onClick={() => props.onMultiple(Math.max(1, props.multiple - 1))} disabled={props.multiple <= 1}>−</button>
        <input
          type="number"
          min={1}
          max={50}
          value={props.multiple}
          aria-label={translate('当前倍数')}
          onChange={(event) => {
            const next = Number.parseInt(event.target.value, 10);
            if (Number.isFinite(next)) props.onMultiple(Math.min(50, Math.max(1, next)));
          }}
        />
        <button type="button" aria-label={translate('增加倍数')} onClick={() => props.onMultiple(Math.min(50, props.multiple + 1))} disabled={props.multiple >= 50}>＋</button>
        <button
          type="button"
          className="sporttery-confirm-button"
          onClick={props.onConfirm}
          disabled={props.blocked || (!props.historical && props.balance !== null && cost > props.balance) || props.selectedPassTypes.length === 0 || !props.calculation || props.calculating || props.submitting || overLimit || Boolean(props.warning)}
        >{props.submitting ? translate('保存中') : translate(props.historical ? '补录实票' : '保存模拟票')}</button>
      </div>
      {(props.warning || overLimit) && <div className="sporttery-warning" role="alert">{overLimit ? translate('单票金额不能超过6,000元') : props.warning}</div>}
    </aside>
  );
}
