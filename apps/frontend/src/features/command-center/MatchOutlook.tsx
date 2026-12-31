import { originLabel } from '../../shared/modelOrigin';
import type { OfficialOddsSnapshot } from '../../core/apiClient';
import { optionLabel, modelNameLabel } from '../../shared/constants';
import { kickoffValue } from './activeMatches';
import { formatTime, percent, type predictionGroups } from './presentation';

type Group = ReturnType<typeof predictionGroups>[number];
const labels = ['主胜', '平', '主负'];
const outcomes = ['主队胜', '平局', '客队胜'];

function leaders(values: number[], best: number) {
  return outcomes.filter((_, i) => values[i] === best);
}

export default function MatchOutlook({ group, odds, kickoff, predictionError, oddsError }: {
  group?: Group;
  odds: OfficialOddsSnapshot[];
  kickoff: string;
  predictionError: boolean;
  oddsError: boolean;
}) {
  const start = kickoffValue(kickoff);
  const probabilities = labels.map(label =>
    group?.rows.find(row => optionLabel('spf', row.option_code) === label)?.model_probability ?? NaN);
  const prices = labels.map(label =>
    odds.find(row => optionLabel('spf', row.option_code) === label)?.sp_value ?? NaN);
  const modelIssue = predictionError ? '预测读取失败'
    : !group ? '暂无模型预测'
    : group.play !== 'spf' ? '请选择胜平负预测来比较'
    : !group.time || !(kickoffValue(group.time) < start) ? '无法确认预测生成于赛前'
    : group.rows.length !== 3 || probabilities.some(p => percent(p) === '—') ? '同一时间的三项预测不全或异常'
    : Math.abs(probabilities.reduce((a, b) => a + b, 0) - 1) > 0.005 ? '三项概率合计异常'
    : '';
  const oddsIssue = oddsError ? '赔率读取失败'
    : !odds.length ? '暂无官方赔率快照'
    : !(kickoffValue(odds[0].snapshot_time) < start) ? '无法确认赔率记录于赛前'
    : odds.length !== 3 || prices.some(p => !Number.isFinite(p) || p <= 1) ? '同一时间的三项赔率不全或异常'
    : '';
  const model = modelIssue ? [] : leaders(probabilities, Math.max(...probabilities));
  const market = oddsIssue ? [] : leaders(prices, Math.min(...prices));
  const source = group ? originLabel(group.rows) : '';
  const title = !modelIssue && source !== '独立判断' ? source + ' · 无法作独立对照' : !model.length || !market.length ? '暂时无法比较'
    : model.length > 1 || market.length > 1 ? '有并列结果'
    : model[0] === market[0] ? `两边都更看好${model[0]}` : '模型和赔率看法不同';
  return <section className="cc-outlook" aria-label="赛前胜平负对照">
    <h4>{title}</h4>
    <p>{modelIssue || `${modelNameLabel(group?.model ?? "")} · ${source} · ${model.join('、')}的概率最高（${percent(Math.max(...probabilities))}）`}</p>
    <p>{oddsIssue || `官方赔率最低的是${market.join('、')}（${Math.min(...prices).toFixed(2)}）`}</p>
    <small>北京时间 · 预测 {formatTime(group?.time)} · 赔率 {formatTime(odds[0]?.snapshot_time)}</small>
    {!oddsIssue && odds.some(row => !row.is_open) && <small>有选项已记录为关闭，仅供回看。</small>}
    {model.length > 0 && market.length > 0 && <small>赔率越低，通常表示市场越看好该结果。两边的记录时间可能不同。</small>}
  </section>;
}
