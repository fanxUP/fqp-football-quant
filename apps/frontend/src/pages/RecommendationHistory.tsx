import { recentRead } from '../shared/recentRead';
import ScreeningSummaryPanel from './ScreeningSummaryPanel';
import SelectionArchive from './SelectionArchive';
import { useCallback, useEffect, useState } from 'react';
import { api } from '../core/apiClient';
import type { BettingTicket, BettingTicketItemSummary } from '../core/types';
import { modelNameLabel, optionLabel, passTypeLabel, playTypeLabel } from '../shared/constants';
import RecommendationQuality from './RecommendationQuality';
import './RecommendationHistory.css';

type HistoryPage = Awaited<ReturnType<typeof api.betting.tickets>>;

function net(value: number) {
  return value === 0 ? '持平' : (value > 0 ? '盈利 ' : '亏损 ') + Math.abs(value).toFixed(2) + ' 元';
}

function Selection({ item, settled }: { item: BettingTicketItemSummary; settled: boolean }) {
  const teams = item.homeTeam + ' 对 ' + item.awayTeam;
  const result = item.actualResult;
  return (
    <div className="rec-history-pick">
      <div>
        {item.matchId ? <a href={'#/war-room/' + item.matchId}>{teams}</a> : teams}
        <small>{item.modelName ? modelNameLabel(item.modelName) : '模型未记录'}
          {item.modelProbability != null && ' · 当时估计 ' + (100 * item.modelProbability).toFixed(1) + '%'}
        </small>
      </div>
      <div>
        {playTypeLabel(item.playType)}
        {item.playType === 'rqspf' && (item.handicap == null ? '（让球数未知）' : '（主队 ' + (item.handicap > 0 ? '+' : '') + item.handicap + '）')}
        {' · 推荐'}{optionLabel(item.playType, item.optionCode || item.optionName)}
        <small>当时赔率 {item.spValue ?? '未记录'}</small>
      </div>
      <strong>{result === 'void' ? '该场作废' : result
        ? '赛果 ' + optionLabel(item.playType, result) + (item.hit == null ? '' : item.hit ? ' · 猜对' : ' · 猜错')
        : settled ? '缺少单场赛果' : '待结算'}</strong>
    </div>
  );
}

function RecordCard({ ticket }: { ticket: BettingTicket }) {
  const settled = ticket.status === 'settled';
  return (
    <article>
      <header>
        <b>{ticket.date} · {passTypeLabel(ticket.passType)}</b>
        <span>模拟投入 {ticket.stake.toFixed(2)} 元</span>
        <strong>{ticket.profitLoss != null ? net(ticket.profitLoss) : settled ? '缺少结算金额' : '待结算'}</strong>
      </header>
      {ticket.items?.map((item, i) => <Selection key={i} item={item} settled={settled} />)}
    </article>
  );
}

export default function RecommendationHistory({ fixedDate }: { fixedDate?: string } = {}) {
  const [selectedDate, setDate] = useState('');
  const date = fixedDate ?? selectedDate;
  const [pages, setPages] = useState<string[]>([]);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState<HistoryPage | null>(null);
  const [failed, setFailed] = useState(false);
  const [quality] = useState(() => recentRead<Awaited<ReturnType<typeof api.betting.recommendationQuality>>>());
  const [read] = useState(() => recentRead<HistoryPage>());
  const loadQuality = useCallback((day: string) => quality(day,
    () => api.betting.recommendationQuality(day || undefined), result => Array.isArray(result?.groups)), [quality]);
  const cursor = pages[pages.length - 1];

  useEffect(() => {
    let active = true;
    setData(null);
    setFailed(false);
    read(JSON.stringify([date,cursor]), () =>
      api.betting.tickets({ kind: 'recommendation', date: date || undefined, limit: 10, cursor }),
      page => page?.summary?.recorded != null)
      .then(page => {
        if (page.summary.recorded == null) throw new Error('Missing recommendation totals');
        if (active) setData(page);
      })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [date, cursor, retry, read]);

  function filter(day: string) {
    setPages([]);
    setDate(day);
  }

  const summary = data?.summary;
  const recorded = summary?.recorded ?? 0;
  const profitable = summary?.profitable ?? 0;
  const losing = summary?.losing ?? 0;
  const next = data?.nextCursor;

  return (
    <section className="rec-history" aria-label="正式推荐">
      {!fixedDate && <header>
        <h2>过去推荐了什么？</h2>
        <label>推荐日期 <input type="date" value={date} onChange={e => filter(e.target.value)} /></label>
        <button className="fqp-btn fqp-btn-secondary" disabled={!date} onClick={() => filter('')}>全部日期</button>
      </header>}
      {!fixedDate && <ScreeningSummaryPanel day={date} />}
      {date ? <SelectionArchive key={date} day={date} /> : <p>选择推荐日期，可查看当天每次筛选及未选中原因。</p>}
      <p>只看系统正式生成且未作废的模拟票。候选、训练记录和个人票单不计入。每张票算一次，同一场比赛可能出现多次。</p>
      {failed ? <div role="alert">推荐历史读取失败。<button className="fqp-btn" onClick={() => setRetry(n => n + 1)}>重试</button></div>
        : !data ? <p role="status">正在读取推荐历史…</p>
        : !data.total ? <p role="status">{fixedDate ? '这一天没有查到有效的正式推荐票。' : date ? '这一天没有正式推荐，可查看全部日期。' : '还没有正式推荐票。'}</p>
        : summary && <>
          <div className="rec-history-summary">
            <div>正式推荐<strong>{data.total} 张</strong></div>
            <div>待结算<strong>{summary.pending} 张</strong></div>
            <div>有结算金额<strong>{recorded} 张</strong></div>
            <div>模拟净盈亏<strong>{recorded && summary.profitLoss != null ? net(summary.profitLoss) : '暂无结果'}</strong></div>
          </div>
          {recorded > 0 && <p>盈利 {profitable} 张，亏损 {losing} 张，持平 {recorded - profitable - losing} 张。串关要看整张票的结算，猜对一场也可能亏损。</p>}
          {summary.settled > recorded && <p>另有 {summary.settled - recorded} 张已结算但缺少金额，未计入盈亏。</p>}
          {!fixedDate && <RecommendationQuality load={loadQuality} key={date} date={date} />}
          <h3>逐票查看</h3>
          {data.tickets.map(ticket => <RecordCard key={ticket.ticketUid} ticket={ticket} />)}
        </>}
      {(pages.length > 0 || next) && <footer>
        <button className="fqp-btn fqp-btn-secondary" disabled={!pages.length} onClick={() => setPages(pages.slice(0, -1))}>上一页</button>
        第 {pages.length + 1} 页
        <button className="fqp-btn fqp-btn-secondary" disabled={!next} onClick={() => next && setPages([...pages, next])}>下一页</button>
      </footer>}
    </section>
  );
}
