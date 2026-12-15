import { useState } from 'react';
import type { BettingResults, SettledPlay } from '../core/types';
import { playTypeLabel } from '../shared/constants';
import ProfitLossTrendChart from '../visualization/ProfitLossTrendChart';

function amount(value: number) {
  return (value < 0 ? '−' : value > 0 ? '+' : '') + '¥' + Math.abs(value).toFixed(2);
}

function totals(rows: SettledPlay[]) {
  let stake = 0, profit = 0, count = 0;
  for (const row of rows) {
    stake += Math.round(row.stake * 100);
    profit += Math.round(row.profit * 100);
    count += row.count;
  }
  return { count, stake: stake / 100, profit: profit / 100 };
}

function group(rows: SettledPlay[], key: 'play' | 'date') {
  const groups = new Map<string, SettledPlay[]>();
  for (const row of rows) {
    const label = row[key];
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label)!.push(row);
  }
  return new Map([...groups].map(([label, items]) => [label, totals(items)]));
}

function playName(play: string) {
  return play === 'unknown' ? '玩法未知' : playTypeLabel(play);
}

function summarize(rows: SettledPlay[]) {
  const days = group(rows, 'date');
  const plays = [...group(rows, 'play')].sort((a, b) => a[1].profit - b[1].profit);
  const ranked = [...days].sort((a, b) => a[1].profit - b[1].profit || a[0].localeCompare(b[0]));
  const worst = ranked[0];
  const losses = ranked.filter(([, day]) => day.profit < 0).length;
  const wins = ranked.filter(([, day]) => day.profit > 0).length;
  const breakdown = [...group(rows.filter(row => row.date === worst?.[0]), 'play')]
    .sort((a, b) => a[1].profit - b[1].profit);
  return { ...totals(rows), plays, days, worst, losses, wins, breakdown };
}

function OwnerReading({ title, rows }: { title: string; rows: SettledPlay[] }) {
  const { count, stake, profit, plays, worst, days, losses, wins, breakdown } = summarize(rows);
  return <article>
    <strong>{title} · {count ? amount(profit) : '暂无结算'}</strong>
    {count > 0 && <>
      <p>结算 {count} 张 · 投入 ¥{stake.toFixed(2)} · 税后返还 ¥{(stake + profit).toFixed(2)}</p>
      <p>收益率 {stake > 0 ? (profit / stake * 100).toFixed(2) + '%' : '—'} · 有结算的 {days.size} 天里，赚 {wins} 天、亏 {losses} 天、持平 {days.size - wins - losses} 天</p>
      {worst[1].profit < 0 && <details className="settlement-worst">
        <summary>单日净亏最多 · {worst[0]} · {amount(worst[1].profit)}</summary>
        <p>当天结算 {worst[1].count} 张，按玩法查看当天净盈亏</p>
        <ul>{breakdown.map(([play, item]) => <li key={play}>
          <span>{playName(play)} · {item.count} 张</span><b>{amount(item.profit)}</b>
        </li>)}</ul>
      </details>}
      <h4>所选时段各玩法合计</h4>
      <ul>{plays.map(([play, item]) => {
        const daily = group(rows.filter(row => row.play === play), 'date');
        const losing = [...daily.values()].filter(day => day.profit < 0).length;
        return <li key={play}>
          <span>{playName(play)} · {item.count} 张</span>
          <b>{amount(item.profit)}</b>
          <small>投入 ¥{item.stake.toFixed(2)} · {daily.size} 个结算日中有 {losing} 天亏损</small>
        </li>;
      })}</ul>
    </>}
  </article>;
}

export default function SettlementTrends({ results }: { results: BettingResults }) {
  const [kind, setKind] = useState('simulation');
  const [period, setPeriod] = useState('30');
  const date = results.updatedAt?.slice(0, 10);
  const end = date && /^\d{4}-\d{2}-\d{2}$/.test(date) && Number.isFinite(Date.parse(date)) ? date : '';
  const start = end && period !== 'all'
    ? new Date(Date.parse(end) - (Number(period) - 1) * 86400000).toISOString().slice(0, 10) : '';
  const rows = (results.settledByPlay ?? []).filter(row => row.kind === kind && row.date >= start && (!end || row.date <= end));
  const mineRows = rows.filter(row => row.owner === 'me');
  const aiRows = rows.filter(row => row.owner === 'agent');
  const me = group(mineRows, 'date');
  const agent = group(aiRows, 'date');
  const dates = [...new Set([...me.keys(), ...agent.keys()])].sort();
  let myProfit = 0, aiProfit = 0;
  const trend = dates.map(date => {
    const meDailyProfitLoss = me.get(date)?.profit ?? 0;
    const agentDailyProfitLoss = agent.get(date)?.profit ?? 0;
    myProfit += Math.round(meDailyProfitLoss * 100);
    aiProfit += Math.round(agentDailyProfitLoss * 100);
    return {
      date, meDailyProfitLoss, agentDailyProfitLoss,
      meCumulativeProfitLoss: myProfit / 100, agentCumulativeProfitLoss: aiProfit / 100,
    };
  });
  return <section className="settlement-trends">
    <div className="fqp-card">
      <div className="settlement-filters">
        <h3>哪些玩法赚了，哪些亏了？</h3>
        <select aria-label="趋势票种" value={kind} onChange={event => setKind(event.target.value)}>
          <option value="simulation">模拟票</option><option value="real">实票</option>
        </select>
        <select aria-label="结算时段" value={end ? period : 'all'} onChange={event => setPeriod(event.target.value)}>
          <option value="all">全部时间</option><option value="30" disabled={!end}>近 30 天</option><option value="7" disabled={!end}>近 7 天</option>
        </select>
      </div>
      {results.settledByPlay ? <>
        <p>按北京时间结算日统计{end && '，' + (start ? start + ' 至 ' : '截至 ') + end}。不同玩法放在同一张票时，整票计入混合过关。</p>
        <div className="settlement-owners" key={kind + period}>
          <OwnerReading title="我" rows={mineRows} />
          <OwnerReading title="智能代理" rows={aiRows} />
        </div>
        <p>玩法按净盈亏从低到高排列。趋势图只显示所选票种有结算的日期。票数少时，几张票就可能改变结果。</p>
      </> : <p>缺少按票种拆分的结算记录，暂时无法显示分项和趋势。</p>}
    </div>
    {results.settledByPlay && <ProfitLossTrendChart data={trend} updatedAt={results.updatedAt?.replace('T', ' ').slice(0, 16)} />}
  </section>;
}
