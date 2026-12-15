import { useEffect, useRef, useState } from 'react';
import { api } from '../core/apiClient';
import type { BacktestResult, BacktestRun } from '../core/types';
import { modelNameLabel, playTypeLabel } from '../shared/constants';
import { validDay } from './BacktestPeriods';

export const CURRENT_METHODOLOGY_VERSION = 6;
const percent = (n: number) => `${Number((n * 100).toFixed(4))}%`;
const labels = (items: unknown, label: (code: string) => string) =>
  Array.isArray(items) ? items.filter(x => typeof x === 'string').map(label).join('、') : '';

export function runConditions(config: BacktestRun['config'] | null | undefined) {
  const c = config ?? {};
  const min = c.min_model_prob;
  const cutoff = c.signal_strength === 'strong' ? 0.4 : c.signal_strength === 'weak' ? 0.3 : 0;
  const known = ['strong', 'weak', 'all'].includes(String(c.signal_strength));
  const probability = known && typeof min === 'number' && min >= 0 && min <= 1
    ? (min > cutoff ? `概率至少 ${percent(min)}` : cutoff ? `概率超过 ${percent(cutoff)}` : '不限概率')
      + (c.signal_strength === 'weak' ? '，最高 40%' : '')
    : '概率条件未记全';
  const date = (value: unknown, fallback: string) => value === null ? fallback
    : typeof value === 'string' && validDay(value) ? value : '日期未知';
  return [
    labels(c.play_types, playTypeLabel) || (c.play_types === null ? '不限玩法' : '玩法未注明'),
    probability,
    c.time_start === null && c.time_end === null ? '不限日期'
      : date(c.time_start, '最早') + ' 至 ' + date(c.time_end, '最晚'),
    c.walk_forward === true ? '按时段检查' : c.walk_forward === false ? '整段合计' : '',
    typeof c.odds_min === 'number' && `最低赔率 ${c.odds_min}`,
    typeof c.odds_max === 'number' && `最高赔率 ${c.odds_max}`,
    typeof c.ev_min === 'number' && `最低预期收益率 ${percent(c.ev_min)}`,
    typeof c.ev_max === 'number' && `最高预期收益率 ${percent(c.ev_max)}`,
    labels(c.model_names, modelNameLabel) || '未指定模型名称',
  ].filter(Boolean).join(' · ');
}

type Detail = Awaited<ReturnType<typeof api.backtests.get>>;
function read(detail: Detail, id: number) {
  if (detail.run?.id !== id || detail.run.status !== 'completed' || !Array.isArray(detail.results))
    throw new Error('回测记录与所选编号不符或尚未完成。');
  const rows = detail.results.filter(r => r.window_index === null);
  if (rows.some(r => typeof r.model_name !== 'string' || !r.model_name || !Number.isSafeInteger(r.n_bets) || r.n_bets < 0)
    || new Set(rows.map(r => r.model_name)).size !== rows.length) throw new Error('模型汇总缺失或重复。');
  const windows = Array.isArray(detail.windows) ? detail.windows : [];
  const dates = windows.flatMap(w => w && validDay(w.test_start_date) && validDay(w.test_end_date)
    && w.test_start_date <= w.test_end_date ? [w.test_start_date + ' 至 ' + w.test_end_date] : []).sort();
  return {
    id, config: detail.run.config ?? {},
    dates: dates.length && dates.length === windows.length ? dates.join('、') : '',
    models: new Map(rows.map(r => [r.model_name, r])),
  };
}

const fields = {
  日期范围: ['time_start', 'time_end'], 玩法: ['play_types'], 模型: ['model_names', 'model_ids'],
  概率: ['signal_strength', 'min_model_prob'], 赔率: ['odds_min', 'odds_max'],
  预期收益率: ['ev_min', 'ev_max'], 分段方式: ['walk_forward', 'train_window_days', 'test_window_days', 'step_days'],
  每次投入: ['stake_per_bet'], 其他筛选: ['league_ids', 'risk_levels', 'confidence_min', 'vote_directions'],
};

function differences(a: ReturnType<typeof read>, b: ReturnType<typeof read>) {
  const normalize = (v: unknown) => JSON.stringify(Array.isArray(v) ? [...v].sort() : v);
  const reasons: string[] = [];
  if (a.config.methodology_version !== CURRENT_METHODOLOGY_VERSION || b.config.methodology_version !== CURRENT_METHODOLOGY_VERSION) reasons.push('含旧版或未知计算口径');
  if (!a.dates || !b.dates) reasons.push('实际测试时段缺失');
  else if (a.dates !== b.dates) reasons.push('实际测试时段不同');
  if (Object.values(fields).flat().some(key => a.config[key] === undefined || b.config[key] === undefined))
    reasons.push('存档条件不完整');
  for (const [label, keys] of Object.entries(fields)) {
    if (label === '分段方式' && a.config.walk_forward === false && b.config.walk_forward === false) continue;
    if (keys.some(k => normalize(a.config[k]) !== normalize(b.config[k]))) reasons.push(label + '设置不同');
  }
  return reasons;
}

function risk(row: BacktestResult) {
  const drop = row.max_drawdown_pct;
  const streak = row.longest_losing_streak;
  return {
    drop: Number.isFinite(drop) && drop >= 0 ? drop : null,
    streak: Number.isSafeInteger(streak) && streak >= 0 && streak <= row.n_bets ? streak : null,
  };
}

function profit(row: BacktestResult) {
  return row.roi == null || !Number.isFinite(row.roi) ? null : Number((row.roi * 100).toFixed(2));
}

function earnings(a: number, b: number) {
  if (a === b) return b > 0 ? '盈利相同' : b < 0 ? '亏损相同' : '两次都持平';
  if (b === 0) return a < 0 ? '从亏损到持平' : '从盈利到持平';
  if (b > 0) return a < 0 ? '从亏损转为盈利' : a === 0 ? '从持平转为盈利' : b > a ? '赚得更多' : '仍有盈利，但赚得更少';
  return a > 0 ? '从盈利转为亏损' : a === 0 ? '从持平转为亏损' : b > a ? '亏得更少，仍未盈利' : '亏得更多';
}

function reading(before: BacktestResult, after: BacktestResult, pair: ReturnType<typeof read>[]) {
  const a = profit(before), b = profit(after);
  const oldRisk = risk(before), newRisk = risk(after);
  const short = Math.min(before.n_bets, after.n_bets) < 1000;
  if (!pair[0].dates || pair[0].dates !== pair[1].dates) {
    return '暂时无法直接比较。请先核对比赛日期，再用同一时段重测。';
  }
  if (a == null || b == null) return '缺少盈亏数据，暂时无法判断赚得更多还是更少。';
  const outcome = earnings(a, b);
  if (oldRisk.drop == null || newRisk.drop == null || oldRisk.streak == null || newRisk.streak == null)
    return outcome + '。跌幅或连亏记录不完整，暂时无法比较风险。';
  const drop = Number(newRisk.drop.toFixed(2)) - Number(oldRisk.drop.toFixed(2));
  const streak = newRisk.streak - oldRisk.streak;
  const drawdown = drop > 0 ? '资金从高点跌得更深' : drop < 0 ? '资金从高点的跌幅缩小' : '最大跌幅不变';
  const losses = streak > 0 ? '最长连亏增加' : streak < 0 ? '最长连亏缩短' : '最长连亏不变';
  const next = short ? '至少一组不足 1,000 次模拟，少数比赛就可能改变结果。'
    : b < 0 ? '先查看亏损集中在哪些时段。'
    : b === 0 ? '检查各时段的盈利和亏损是否相互抵消。'
    : drop > 0 || streak > 0 ? '建议换一段比赛，检查跌幅和连亏是否仍会加重。'
    : '可用未参与调参的另一段比赛，检查盈利能否保持。';
  return outcome + '。' + drawdown + '，' + losses + '。' + next;
}

function changes(before: BacktestResult, after: BacktestResult) {
  const oldRisk = risk(before), newRisk = risk(after);
  const delta = (a: number | null, b: number | null, unit: string, decimals = 0) => {
    if (a == null || b == null || !Number.isFinite(a) || !Number.isFinite(b)) return '缺少数据';
    const difference = Number((Number(b.toFixed(decimals)) - Number(a.toFixed(decimals))).toFixed(decimals));
    return difference === 0 ? '不变' : (difference > 0 ? '增加 ' : '减少 ') + Math.abs(difference).toFixed(decimals) + ' ' + unit;
  };
  return [
    '每投入 100 元，净收益' + delta(profit(before), profit(after), '元', 2),
    '模拟次数' + delta(before.n_bets, after.n_bets, '次'),
    '最大跌幅' + delta(oldRisk.drop, newRisk.drop, '个百分点', 2),
    '最长连亏' + delta(oldRisk.streak, newRisk.streak, '次'),
  ].join(' · ');
}

export default function BacktestComparison({ first, second, current }: { first: number; second: number; current?: Detail }) {
  const panel = useRef<HTMLDivElement>(null);
  const [pair, setPair] = useState<ReturnType<typeof read>[]>();
  const [error, setError] = useState('');
  const [attempt, retry] = useState(0);
  useEffect(() => {
    let active = true;
    if (!current) panel.current?.scrollIntoView?.({ block: 'start' });
    Promise.all([first, second].map(async id => read(id === second && current ? current : await api.backtests.get(id), id)))
      .then(data => { if (active) setPair(data); })
      .catch(() => { if (active) setError(current ? '暂时无法对照，需两次回测都已完成且有有效记录。新结果见下方。' : '无法核对两次回测，请重新读取。'); });
    return () => { active = false; };
  }, [first, second, attempt, current]);
  const reasons = pair ? differences(pair[0], pair[1]) : [];
  const names = pair ? [...new Set(pair.flatMap(r => [...r.models.keys()]))] : [];
  return <div ref={panel} className="period-reading bt-compare" aria-live="polite">
    <strong>{current ? `新回测 #${second} 与原回测 #${first} 相比` : `对照回测 #${first} 和 #${second}`}</strong>
    {error ? <p role="alert">{error} <button onClick={() => { setError(''); retry(n => n + 1); }}>重新读取</button></p>
      : !pair ? <p>正在核对条件和结果…</p> : <>
        <p>{reasons.length ? reasons.join('、') + '。不能把盈亏变化归因于某一项设置。' : '已记录的条件和测试时段一致。'}</p>
        <details>
          <summary>查看两次回测条件</summary>
          {pair.map(r => <div key={r.id}>#{r.id} · {runConditions(r.config)}</div>)}
        </details>
        <p className="be-note">按同名模型折算每投入 100 元的模拟盈亏。两次涉及的比赛和模型版本仍可能不同。同一场比赛可能模拟多次。</p>
        {!names.length && <p>两次均无模型汇总。</p>}
        {names.map(name => {
          const before = pair[0].models.get(name), after = pair[1].models.get(name);
          const comparable = !!before?.n_bets && !!after?.n_bets
            && pair.every(r => r.config.methodology_version === CURRENT_METHODOLOGY_VERSION);
          return <section key={name}>
            <div className="bt-reading">
              <strong>{modelNameLabel(name)}</strong>
              {comparable && <div>#{second} 相比 #{first}，{reading(before, after, pair)}</div>}
            </div>
            {pair.map(r => {
              const row = r.models.get(name);
              const values = row && risk(row);
              const amount = row ? profit(row) : null;
              return <div key={r.id}>#{r.id} · {!row ? '未找到该模型' : !row.n_bets ? '没有模拟记录'
                : `模拟 ${row.n_bets} 次 · ${amount == null ? '盈亏未知'
                  : amount === 0 ? '持平' : `${amount > 0 ? '赚' : '亏'} ${Math.abs(amount).toFixed(2)} 元`}`}
                {values && row?.n_bets ? <div>最大跌幅 {values.drop == null ? '未知' : values.drop.toFixed(2) + '%'} · 最长连亏 {values.streak == null ? '未知' : values.streak + ' 次'}</div> : null}
              </div>;
            })}
            {comparable ? <details className="bt-change">
              <summary>查看具体差额</summary>
              <div>{changes(before, after)}</div>
            </details> : null}
          </section>;
        })}
      </>}
  </div>;
}
