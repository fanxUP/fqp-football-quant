import { useEffect, useState } from 'react';
import { api } from '../../core/apiClient';
import { ApiError, type ShapEntry, type ShapExplanation } from '../../core/types';
import Card from '../../shared/components/Card';
import ErrorState from '../../shared/components/ErrorState';
import './MatchFactors.css';

export function ShapExplainTab({ initialMatchId, fixed }: { fixed?: boolean; initialMatchId?: number | null }) {
  const [input, setInput] = useState(String(initialMatchId ?? ''));
  const [query, setQuery] = useState({ id: initialMatchId });
  const [result, setResult] = useState<ShapExplanation>();
  const [error, setError] = useState('');
  useEffect(() => {
    if (!query.id) return;
    let active = true;
    setResult(undefined);
    setError('');
    api.analysis.shapExplanation(query.id, 15).then(data => {
      if (!active) return;
      if (data.status !== 'ok') setError(data.error || '暂无这场比赛的分析');
      else if (data.match_id !== query.id) setError('返回的比赛与所选比赛不一致');
      else setResult(data);
    }).catch(e => {
      if (active) setError(e instanceof ApiError ? e.message : '比赛分析读取失败');
    });
    return () => { active = false; };
  }, [query]);

  return <div className="match-factors">
    <Card title="哪些资料影响了胜平负判断？">
      <p>独立的解释模型用这场比赛开赛前最后一份可用资料重新计算胜平负。结果可能与当时的推荐不同，无法还原当时的推荐依据。</p>
      {!fixed && <><p>从 <a href="#/matches">比赛列表</a> 打开比赛详情，点击“查看胜平负影响因素”即可带入比赛。</p>
      <form onSubmit={event => {
        event.preventDefault();
        if (Number.isSafeInteger(Number(input)) && Number(input) > 0) setQuery({ id: Number(input) });
      }}>
        <label>比赛编号 <input type="text" required pattern="[1-9][0-9]{0,14}" inputMode="numeric" value={input}
          onChange={event => setInput(event.target.value)} /></label>
        <button className="fqp-btn fqp-btn-primary">查看分析</button>
      </form></>}
    </Card>
    {fixed && error.startsWith('训练数据不足') ? <p role="status">暂无影响因素解释。{error}</p> : error ? <ErrorState message={error} onRetry={() => setQuery({ ...query })} />
      : result ? <FactorResult data={result} /> : query.id ? <p aria-live="polite">正在读取比赛分析…</p> : null}
  </div>;
}

function factorText({ feature, label, feature_value: value }: ShapEntry) {
  if (value == null) return label;
  switch (feature) {
    case 'home_attack_strength_score': return `主队近期场均进 ${value} 球`;
    case 'away_attack_strength_score': return `客队近期场均进 ${value} 球`;
    case 'home_defense_strength_score': return `主队近期场均失 ${value} 球`;
    case 'away_defense_strength_score': return `客队近期场均失 ${value} 球`;
    case 'home_rest_days': return `主队休息 ${value} 天`;
    case 'away_rest_days': return `客队休息 ${value} 天`;
    case 'home_key_absence_count': return `主队有 ${value} 名关键球员缺阵`;
    case 'away_key_absence_count': return `客队有 ${value} 名关键球员缺阵`;
    case 'away_travel_distance_km': return `客队行程 ${value} 公里`;
    case 'temperature_2m': return `气温 ${value} ℃`;
    default: return label;
  }
}

const keys = ['home', 'draw', 'away'] as const;
type Outcome = typeof keys[number];
const labels = { home: '主胜', draw: '平局', away: '客胜' };

function readOutcomes(probs: ShapExplanation['predicted_probs']) {
  const values = keys.map(key => probs?.[key]);
  if (!values.every(p => Number.isFinite(p) && p >= 0 && p <= 1)
    || Math.abs(values.reduce((sum, p) => sum + p, 0) - 1) > 0.00015) return [];
  return keys.map(key => ({ key, label: labels[key], tenths: Math.round(probs[key] * 1000) }));
}

function OutcomeReading({ outcomes, selected, onSelect }: {
  outcomes: ReturnType<typeof readOutcomes>;
  selected: Outcome;
  onSelect?: (key: Outcome) => void;
}) {
  if (!outcomes.length) return <p>胜平负概率不完整或合计异常，暂时无法比较。</p>;
  const [first, second] = [...outcomes].sort((a, b) => b.tenths - a.tenths);
  const namesAt = (n: number) => outcomes.filter(o => o.tenths === n).map(o => o.label).join('、');
  return <>
    <h4>{first.tenths === second.tenths
      ? `按显示精度，${namesAt(first.tenths)}并列最高`
      : `${first.label}概率最高，比${namesAt(second.tenths)}高 ${((first.tenths - second.tenths) / 10).toFixed(1)} 个百分点`}</h4>
    {onSelect && <p>点击下方结果，查看哪些资料影响了它的分数。</p>}
    <div className="factor-grid factor-outcomes">
      {outcomes.map(({ key, label, tenths }) => {
        const content = <>{label} <strong>{(tenths / 10).toFixed(1)}%</strong></>;
        return onSelect
          ? <button type="button" key={key} aria-pressed={key === selected} onClick={() => onSelect(key)}>{content}</button>
          : <div key={key}>{content}</div>;
      })}
    </div>
  </>;
}

function FactorResult({ data }: { data: ShapExplanation }) {
  const { predicted_probs: probs, base_values: base, shap_values: entries } = data;
  const outcomes = readOutcomes(probs);
  const rows = Array.isArray(entries) ? entries : [];
  const complete = rows.length > 0 && rows.every(e => e?.feature && keys.every(key => Number.isFinite(e.outcome_scores?.[key])));
  const [choice, setChoice] = useState<Outcome>();
  const leaders = outcomes.filter(o => o.tenths === Math.max(...outcomes.map(item => item.tenths)));
  const selected = complete ? choice ?? leaders[0]?.key ?? 'home' : 'home';
  const label = labels[selected];
  const [comparing, setComparing] = useState(false);
  const [other, setOther] = useState<Outcome>();
  const current = outcomes.find(o => o.key === selected);
  const alternatives = outcomes.filter(o => o.key !== selected);
  const closest = current && [...alternatives].sort((a, b) =>
    Math.abs(a.tenths - current.tenths) - Math.abs(b.tenths - current.tenths))[0];
  const rival = complete && comparing ? alternatives.find(o => o.key === other) ?? closest : undefined;
  const gap = current && rival ? current.tenths - rival.tenths : 0;
  const subject = rival ? `${label}与${rival.label}的分差` : `${label}分数`;
  const ordered = rows.map(e => {
    if (!complete) return e;
    const scores = e.outcome_scores!;
    // Each class contribution is returned to six decimal places.
    const value = rival ? Number((scores[selected] - scores[rival.key]).toFixed(6)) : scores[selected];
    return { ...e, shap_value: value };
  })
    .filter(e => e?.feature && Number.isFinite(e.shap_value))
    .sort((a, b) => Math.abs(b.shap_value) - Math.abs(a.shap_value));
  const observed = ordered.filter(e => Number.isFinite(e.feature_value) && e.shap_value !== 0);
  const missing = ordered.filter(e => !Number.isFinite(e.feature_value) && e.shap_value !== 0);
  const largest = Math.abs(observed[0]?.shap_value ?? 0);
  return <Card title={`${data.home_team} VS ${data.away_team} · #${data.match_id}`}>
    {data.warning && <p role="status" style={{ color: 'var(--fqp-warning)' }}>最近更新未成功，当前显示上一份有效结果：{data.warning}</p>}
    <OutcomeReading outcomes={outcomes} selected={selected} onSelect={complete ? key => {
      if (key !== selected) {
        setChoice(key);
        setOther(undefined);
      }
    } : undefined} />
    {!complete && !!ordered.length && <p>当前数据只提供主胜的影响因素，不能据此判断平局和客胜的影响因素。</p>}
    {complete && leaders.length > 1 && <p>并列时默认展示{leaders[0].label}，可切换查看其他结果。</p>}
    {complete && current && <div className="factor-compare">
      <button type="button" className="fqp-btn" aria-pressed={comparing}
        onClick={() => setComparing(!comparing)}>{comparing ? '返回单项分析' : '对比两个结果'}</button>
      {rival && <label>{label} 对比
        <select aria-label="对比结果" value={rival.key} onChange={e => setOther(e.target.value as Outcome)}>
          {alternatives.map(o => <option key={o.key} value={o.key}>{o.label}</option>)}
        </select>
      </label>}
    </div>}
    {rival && <p aria-live="polite"><strong>{gap === 0
      ? `按显示精度，${label}和${rival.label}概率相同`
      : `${label}概率比${rival.label}${gap > 0 ? '高' : '低'} ${(Math.abs(gap) / 10).toFixed(1)} 个百分点`}</strong></p>}
    {ordered.length ? <>
      {!!observed.length && <>
        <p>{rival
          ? '同一项资料可能同时推高两个分数。哪一项升得更多或降得更少，就更有利于哪一项。横条越长，影响差别越大。'
          : `横条越长，这项资料对${label}分数的影响越大。`}分数变化不能直接换算成概率变化。</p>
        <div className="factor-grid">
          {[1, -1].map(sign => {
            const group = observed.filter(e => e.shap_value * sign > 0).slice(0, 3);
            return <section key={sign}>
              <strong>{rival ? `更有利于${sign > 0 ? label : rival.label}` : `${sign > 0 ? '↑ 推高' : '↓ 压低'}${label}分数`}</strong>
              {group.length ? <ol>{group.map(e => <li key={e.feature}>{factorText(e)}
                <i aria-hidden="true" style={{ width: Math.abs(e.shap_value) / largest * 100 + '%' }} />
              </li>)}</ol> : <p>返回的已知资料中没有这类因素</p>}
            </section>;
          })}
        </div>
      </>}
      {!observed.length && <p>返回的资料中，没有已知数值能解释{subject}的变化。</p>}
      {!!missing.length && <p>有 {missing.length} 项缺失资料影响了{subject}。模型会对缺失本身打分，无法据此判断球队的实际情况。</p>}
      <p>模型按对胜平负三项的总影响选出最多 15 项。这里只列出已知资料中对{subject}影响最大的各三项，不能靠数条目判断哪边占优。</p>
    </> : <p>暂无可用的因素明细，无法判断哪些资料影响了胜平负分数。</p>}
    <details>
      <summary>查看原始分数与计算明细（SHAP）</summary>
      <p><strong>基准值（原始分数）</strong> · 主胜 / 平局 / 客胜</p>
      <div>{base?.length === 3 && base.every(Number.isFinite) ? [...base].reverse().map(v => v.toFixed(4)).join(' / ') : '—'}</div>
      {rival && <p>分差变化用{label}分数变化减去{rival.label}分数变化。正数偏向{label}，负数偏向{rival.label}。基准分数和未列出的因素也会影响最终结果。</p>}
      {!!ordered.length && <table>
        <thead><tr><th>因素</th><th>原始值</th><th>{rival ? '分差变化' : label + '分数变化'}</th></tr></thead>
        <tbody>{ordered.map(e => <tr key={e.feature}><td>{e.label}</td><td>{Number.isFinite(e.feature_value) ? e.feature_value : '缺失'}</td>
          <td>{rival && <small>{label} {e.outcome_scores![selected]}<br />{rival.label} {e.outcome_scores![rival.key]}<br /></small>}{e.shap_value > 0 ? '+' : ''}{e.shap_value}</td></tr>)}</tbody>
      </table>}
    </details>
  </Card>;
}
