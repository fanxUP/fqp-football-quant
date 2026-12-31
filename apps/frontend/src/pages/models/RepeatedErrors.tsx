import { validPeriodScores, verifiedWindow } from './trendHistory';
import PickConfidence from './PickConfidence';
import PickDisagreements from './PickDisagreements';
import { useLanguage } from '../../app/LanguageContext';
import CommonTraits, { type LeagueMatch } from './CommonTraits';
import type { EvalModelSummary } from '../../core/types';
import { forecastEvidence, outcomeLabels, percent, type Match } from './forecastEvidence';

type Trend = NonNullable<EvalModelSummary['paired_trend']>;
type Example = { match: LeagueMatch; model: number; market: number };

function extra(match: Match) {
  return Math.max(0, match.model - match.market);
}

function total(group: Example[]) {
  return group.reduce((sum, item) => sum + extra(item.match), 0);
}

function score(value: number) {
  return value > 0 && value < .0001 ? '<0.0001' : value.toFixed(4);
}

function WithoutLargest({ ordered, en }: { ordered: Example[]; en: boolean }) {
  if (ordered.length < 2) return null;
  const largest = extra(ordered[0].match);
  const tied = largest === extra(ordered[1].match);
  const remaining = ordered.length - 1;
  const share = percent(largest / total(ordered));
  const rest = score(total(ordered.slice(1)));
  return <p className="model-error-remainder">
    {en
      ? `The first match accounts for ${share} of this group's extra error${tied ? ' (tied for highest)' : ''}.`
      : `第一场占这类额外误差的 ${share}${tied ? '（并列最高）' : ''}。`}
    <strong>{en
      ? ` Excluding it leaves ${remaining} ${remaining === 1 ? 'match' : 'matches'} with ${rest} extra error.`
      : `去掉这一场，还剩 ${remaining} 场，额外误差合计 ${rest}。`}</strong>
  </p>;
}

function summarize(matches: LeagueMatch[], trend: Trend, period: 'recent' | 'previous', en: boolean) {
  const labels = outcomeLabels(en);
  if (!validPeriodScores(matches, trend, period)) return null;
  let verified = 0;
  const groups = new Map<string, Example[]>();
  for (const match of matches) {
    const evidence = forecastEvidence(match);
    if (!evidence?.market) continue;
    verified++;
    const { largest, model, market } = evidence;
    if (!largest) continue;
    const higher = model[largest] > market[largest];
    const label = en
      ? labels[largest] + (higher ? ' above market' : ' below market')
      : labels[largest] + (higher ? '概率高于市场' : '概率低于市场');
    const group = groups.get(label) ?? [];
    group.push({ match, model: model[largest], market: market[largest] });
    groups.set(label, group);
  }
  return { verified, groups };
}

export default function RepeatedErrors({ matches, previous, trend }: {
  matches: LeagueMatch[]; previous: LeagueMatch[]; trend: Trend;
}) {
  const { language, translate } = useLanguage();
  const en = language === 'en';
  const labels = outcomeLabels(en);
  const recent = summarize(matches, trend, 'recent', en);
  if (!recent || recent.verified < 2) return null;
  const { verified, groups } = recent;
  const prior = summarize(previous, trend, 'previous', en);
  const compare = verifiedWindow(matches, previous, trend).length === 40;
  const before = compare && prior ? prior.groups : new Map<string, Example[]>();
  // Include singletons and tied drivers in the denominator, even when they have no row.
  const allExtra = matches.reduce((sum, match) => sum + extra(match), 0);
  const repeats = [...new Set([...groups.keys(), ...before.keys()])]
    .map(label => ({ label, now: groups.get(label) ?? [], then: before.get(label) ?? [] }))
    .filter(({ now, then }) => Math.max(now.length, then.length) >= 2)
    .map(row => ({ ...row, impact: total(row.now), oldImpact: total(row.then) }))
    .sort((a, b) => b.impact - a.impact || b.now.length - a.now.length || b.oldImpact - a.oldImpact);

  function examples(group: Example[], period: string, all: LeagueMatch[]) {
    if (!group.length) return null;
    const ordered = [...group].sort((a, b) => extra(b.match) - extra(a.match)
      || b.match.date.localeCompare(a.match.date) || a.match.match_id - b.match.match_id);
    return <>
      {compare && <strong>{period}</strong>}
      {verified === 20 && <WithoutLargest ordered={ordered} en={en} />}
      {verified === 20 && <CommonTraits group={ordered.map(item => item.match)} period={all} en={en} />}
      {ordered.map(({ match, model, market }) =>
        <div key={match.match_id}>
          <a href={`#/war-room/${match.match_id}`}>{match.home?.trim() && match.away?.trim()
            ? `${match.home.trim()} vs ${match.away.trim()}` : `${translate('查看本场详情')} #${match.match_id}`}</a>
          <div>{match.league && `${match.league} · `}{match.date} · {en ? 'Result' : '赛果'} {labels[match.result]}</div>
          <div>{translate('模型')} {percent(model)} · {translate('市场')} {percent(market)}</div>
          <div>{en ? 'Extra error' : '本场多出误差'} {score(extra(match))}</div>
        </div>)}
    </>;
  }

  return <>
    {verified === 20 && <PickConfidence matches={compare ? [...matches, ...previous] : matches} en={en} />}
    {verified === 20 && <PickDisagreements recent={matches} previous={compare ? previous : []} en={en} />}
    <details className="model-repeats">
      <summary>{en ? 'Which errors repeated?' : '哪些偏差反复出现？'} · {compare
        ? (en ? 'Previous 20 → latest 20' : '前 20 场 → 最近 20 场')
        : (en ? `${verified}/20 verified` : `可核对 ${verified}/20 场`)}</summary>
      <p>{en ? 'Only the largest extra error per match counts when the model did worse than the market. Ties are excluded.'
        : '只看误差高于市场的比赛。每场只记影响最大的一项，并列时不计。'}</p>
      {!compare && <p>{en ? 'Incomplete evidence for 40 matches. Showing recent matches only.'
        : '两组比赛的资料未能全部核对，只列出近期偏差。'}</p>}
      {!repeats.length && <p>{en ? 'No pattern repeated within a group.' :
        compare ? '两组比赛中都没有同一偏差出现两次。' : '可核对的比赛中，没有同一偏差出现两次。'}</p>}
      {repeats.length > 0 && <p>{en
        ? 'Sorted by total extra error in recent verified matches. Each match counts its full error above market.'
        : '按近期影响从大到小排列。把同类比赛中模型比市场多出的误差加起来，数值越大，影响越大。'}</p>}
      {repeats.length > 0 && verified === 20 && allExtra > 0 && <p>{en
        ? 'Shares include all extra error in the latest 20, even from unlisted matches.'
        : '占比按最近 20 场的全部额外误差计算，含未列出的比赛。'}</p>}
      {repeats.map(({ label, now, then, impact, oldImpact }) => {
        const delta = now.length - then.length;
        const change = en ? (delta > 0 ? 'more' : delta < 0 ? 'fewer' : 'unchanged')
          : (delta > 0 ? '变多' : delta < 0 ? '变少' : '持平');
        return <details key={label}>
          <summary>
            <span>{label} · {compare && `${then.length} → `}{now.length} {en ? 'matches' : '场'}{compare && `（${change}）`}</span>
            <span className="model-error-impact">
              {en ? 'Extra error' : '累计多出误差'} {compare && `${score(oldImpact)} → `}{score(impact)}
              {verified === 20 && allExtra > 0 && (en
                ? ` · ${percent(impact / allExtra)} of recent total`
                : ` · 近期占 ${percent(impact / allExtra)}`)}
            </span>
          </summary>
          {examples(now, en ? 'Latest 20' : '最近 20 场', matches)}
          {examples(then, en ? 'Previous 20' : '前 20 场', previous)}
        </details>;
      })}
      <p>{en ? 'Shown if repeated within a group. Match mix and forecast times may differ. Frequency alone cannot establish model quality.'
        : '同一组里出现至少两次才列出。比赛难度和预测时间可能不同，次数变化不能说明模型整体变好或变差。'}</p>
    </details>
  </>;
}
