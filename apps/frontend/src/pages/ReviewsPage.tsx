import { useCallback, useState } from 'react';
import { api } from '../core/apiClient';
import type { Settlement, PlayTypeWinRate } from '../core/types';
import PageHeader from '../shared/components/PageHeader';
import Card from '../shared/components/Card';
import ChartCard from '../shared/components/ChartCard';
import DataTable, { type Column } from '../shared/components/DataTable';
import EmptyState from '../shared/components/EmptyState';
import StatusBadge from '../shared/components/StatusBadge';
import { formatTimestamp } from '../shared/utils';
import { playTypeLabel } from '../shared/constants';
import PlayTypeWinRateChart from './reviews/PlayTypeWinRateChart';
import RealProfitLossChart from './reviews/RealProfitLossChart';
import AutomaticReportArchivePanel from './reviews/AutomaticReportArchivePanel';
import ReportResearchSummary from './reviews/ReportResearchSummary';
import useReadOnlyResource from '../features/command-center/useReadOnlyResource';
import ReadEvidenceStatus from './ReadEvidenceStatus';
import './BusinessEvidence.css';
import MatchReview from './reviews/MatchReview';
import ReviewDateIndex from './reviews/ReviewDateIndex';

type TabKey = 'daily' | 'weekly' | 'monthly' | 'settlements';

interface ReviewsPageProps {
  embedded?: boolean;
}

export default function ReviewsPage({ embedded = false }: ReviewsPageProps) {
  const [date, setDate] = useState(shanghaiToday);
  const [activeTab, setActiveTab] = useState<TabKey>('daily');

  return (
    <div className="be-page">
      {!embedded && <PageHeader title="复盘与报告" subtitle="在日报看实票盈亏，按结算日期查每张票，或用周报和月报回顾更长时间。" />}
      <div className="fqp-tabs" aria-label="报告类型">
        {([
          ['daily', '日报'],
          ['weekly', '周报'],
          ['monthly', '月报'],
          ['settlements', '结算记录'],
        ] as [TabKey, string][]).map(([key, label]) => (
          <button
            key={key}
            className={`fqp-tab${activeTab === key ? ' active' : ''}`}
            aria-pressed={activeTab === key}
            onClick={() => setActiveTab(key)}
          >
            {label}
          </button>
        ))}
      </div>

      <div key={activeTab} >
        {activeTab === 'daily' && <MatchReview initialDate={shanghaiToday()} />}
        {activeTab === 'daily' && <DailyReviewsTab onInspect={day => {
          setDate(day);
          setActiveTab('settlements');
        }} />}
        {activeTab === 'weekly' && <ArchivedReviewsTab key="weekly" weekly />}
        {activeTab === 'monthly' && <ArchivedReviewsTab key="monthly" weekly={false} />}
        {activeTab === 'settlements' && <SettlementsTab date={date} setDate={setDate} />}
      </div>
    </div>
  );
}

function checkedRows<T>(rows: T[], limit: number, key: (row: T) => string | number): T[] {
  if (!Array.isArray(rows) || rows.length > limit || rows.some(row => !row || key(row) == null)
    || new Set(rows.map(key)).size !== rows.length) throw new Error('复盘数据格式不正确');
  return rows;
}

function shanghaiToday(): string {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date());
  return ['year', 'month', 'day'].map(type => parts.find(part => part.type === type)?.value).join('-');
}

// ---- Daily Reviews Tab ----
function PlayTypeSummary({ rows }: { rows: PlayTypeWinRate[] }) {
  const totals = new Map<string, { wins: number; total: number }>();
  for (const row of rows) {
    if (!row.total) continue;
    const entry = totals.get(row.play_type) ?? { wins: 0, total: 0 };
    entry.wins += row.wins;
    entry.total += row.total;
    totals.set(row.play_type, entry);
  }
  if (!totals.size) return null;
  return <Card title="实票选项命中率">
    <dl className="be-totals">
      {[...totals].sort((a, b) => b[1].total - a[1].total).map(([play, { wins, total }]) =>
        <div key={play}>
          <dt>{playTypeLabel(play)}</dt>
          <dd>{(100 * wins / total).toFixed(1)}%</dd>
          <span className="be-note">{total} 项里命中 {wins} 项，未中 {total - wins} 项</span>
        </div>)}
    </dl>
    <div className="be-note">按有效选项数从多到少排列，作废项不计。同一张票可能包含多个选项，命中一项不代表整张票盈利。</div>
  </Card>;
}

function DailyReviewsTab({ onInspect }: { onInspect: (day: string) => void }) {
  const fetchReviews = useCallback(async () => {
    const response = await api.reviews.daily(30);
    const rows = checkedRows(response.reviews, 30, row => row.review_date);
    if (rows.some(row => !/^\d{4}-\d{2}-\d{2}$/.test(row.review_date)
      || [row.real_profit_loss, row.actual_stake].some(value => !Number.isFinite(value)))) throw new Error('日报金额或日期格式不正确');
    return rows;
  }, []);
  const fetchPlayTypes = useCallback(async () => {
    const response = await api.reviews.playTypeWinRate(30);
    if (!Array.isArray(response.data) || response.data.some(row => !row || typeof row.play_type !== 'string' || typeof row.settle_date !== 'string'
      || !Number.isFinite(row.win_rate) || row.win_rate < 0 || row.win_rate > 1
      || !Number.isSafeInteger(row.total) || row.total < 0 || !Number.isSafeInteger(row.wins) || row.wins < 0 || row.wins > row.total)) throw new Error('玩法统计格式不正确');
    return response.data;
  }, []);
  const reviewResource = useReadOnlyResource(fetchReviews, 30_000, false);
  const playResource = useReadOnlyResource(fetchPlayTypes, 30_000, false);
  const reviews = reviewResource.data ?? [];
  const playTypeData = playResource.data ?? [];
  const loading = reviewResource.loading;
  const [expandedDate, setExpandedDate] = useState<string | null>(null);

  const dates = reviews.map(row => row.review_date).sort();
  const profit = reviews.reduce((sum, row) => sum + Math.round(row.real_profit_loss * 100), 0) / 100;
  const stake = reviews.reduce((sum, row) => sum + Math.round(row.actual_stake * 100), 0) / 100;
  const worstDay = reviews.filter(row => row.real_profit_loss < 0)
    .sort((a, b) => a.real_profit_loss - b.real_profit_loss || b.review_date.localeCompare(a.review_date))[0];
  const errorDistOption = (() => {
    // Count matches with losses (negative profit) vs wins
    const lossDays = reviews.filter((r) => r.real_profit_loss < 0).length;
    const winDays = reviews.filter((r) => r.real_profit_loss > 0).length;
    const flatDays = reviews.filter((r) => r.real_profit_loss === 0).length;
    if (lossDays + winDays + flatDays === 0) return null;

    return {
      tooltip: {
        trigger: 'item' as const,
        formatter: '{b}: {c} 天 ({d}%)',
      },
      series: [
        {
          type: 'pie',
          radius: ['50%', '75%'],
          center: ['50%', '50%'],
          avoidLabelOverlap: true,
          label: {
            show: true,
            position: 'outside',
            formatter: '{b}\n{d}%',
            fontSize: 12,
            lineHeight: 17,
            fontWeight: 600,
          },
          labelLine: {
            length: 22,
            length2: 36,
            lineStyle: { opacity: 0.4 },
          },
          data: [
            { value: winDays, name: '盈利日', itemStyle: { color: '#22c55e' } },
            { value: flatDays, name: '净盈亏为零', itemStyle: { color: '#6b7280' } },
            { value: lossDays, name: '亏损日', itemStyle: { color: '#ef4444' } },
          ],
        },
      ],
    };
  })();


  return (
    <div>
      <ReadEvidenceStatus resource={reviewResource} label="刷新日报" note="最近 30 份日报，按需刷新" />
      {reviews.length > 0 && (
        <Card>
          <strong>{dates[0]}{dates.length > 1 && ` 至 ${dates[dates.length - 1]}`} · {dates.length} 份日报</strong>
          <dl className="be-totals">
            <div><dt>实票净盈亏 · 按结算日</dt><dd>{signedAmount(profit)}</dd></div>
            <div><dt>实票投入 · 按购票日</dt><dd>¥{stake.toFixed(2)}</dd></div>
          </dl>
          {worstDay && <div className="be-actions">
            <strong>亏损最多的结算日 · {worstDay.review_date} · {signedAmount(worstDay.real_profit_loss)}</strong>
            <button type="button" onClick={() => onInspect(worstDay.review_date)}>查看当天结算</button>
          </div>}
          <div className="be-note">只合计已归档的日报。当天结算的票可能是前几天买的，因此这两项不能直接相除算收益率。</div>
        </Card>
      )}
      {reviews.length > 0 && (
        <div className="fqp-grid-2" style={{ marginBottom: '16px' }}>
          <RealProfitLossChart reviews={reviews} loading={loading} />
          {errorDistOption ? (
            <ChartCard
              title="盈亏天数分布"
              subtitle="按日报统计，零盈亏也可能是当天没有实票结算"
              option={errorDistOption}
              height={300}
              variant="trading"
            />
          ) : (
            <Card title="盈亏天数分布">
              <div style={{ padding: '40px 0', textAlign: 'center', color: 'var(--fqp-text-muted)' }}>暂无数据</div>
            </Card>
          )}
        </div>
      )}

      <ReadEvidenceStatus resource={playResource} label="刷新玩法统计" note="从 30 天前到今天，按实票结算日统计" />
      <PlayTypeSummary rows={playTypeData} />
      {playResource.data !== null && <PlayTypeWinRateChart data={playTypeData} loading={playResource.loading} />}

      {reviewResource.data !== null && (reviews.length ? (
        <Card style={{ marginTop: '16px' }}>
          <ReviewDateIndex
            dates={reviews.map((review) => review.review_date)}
            selectedDate={expandedDate}
            onSelect={setExpandedDate}
          />
        </Card>
      ) : (
        <EmptyState title="暂无日报数据" description="官方赛果与相关票据结算完成后将自动生成。" />
      ))}
      {expandedDate && reviews.some(review => review.review_date === expandedDate) && (
        <Card key={expandedDate} title={`${expandedDate} 日报详情`} style={{ marginTop: '16px' }}>
          {(() => {
            const review = reviews.find((r) => r.review_date === expandedDate);
            if (!review) return null;
            return (
              <div style={{ fontSize: '14px', lineHeight: '2', whiteSpace: 'pre-wrap' }}>
                <div style={{ marginTop: '16px', display: 'flex', gap: '24px', flexWrap: 'wrap', fontSize: '13px', color: 'var(--fqp-text-muted)' }}>
                  <div>当日结算的实票净盈亏 {signedAmount(review.real_profit_loss)}</div>
                  <div>当日购票投入 ¥{review.actual_stake.toFixed(2)}</div>
                </div>
                <ReportResearchSummary sourceType="post_daily" sourceRef={review.review_date} />
                <AutomaticReportArchivePanel sourceType="post_daily" sourceRef={review.review_date} />
              </div>
            );
          })()}
        </Card>
      )}
    </div>
  );
}

function ArchivedReviewsTab({ weekly }: { weekly: boolean }) {
  const label = weekly ? '周报' : '月报';
  const sourceType = weekly ? 'post_weekly' : 'post_monthly';
  const fetchReviews = useCallback(async () => {
    if (weekly) {
      const rows = checkedRows((await api.reviews.weekly(12)).reviews, 12, row => row.id);
      return rows.map(row => {
        if (!Number.isSafeInteger(row.id) || row.id <= 0 || typeof row.week_start !== 'string' || typeof row.week_end !== 'string') throw new Error('周报日期格式不正确');
        return { ...row, ref: row.week_start, period: row.week_start + ' 至 ' + row.week_end };
      });
    }
    const rows = checkedRows((await api.reviews.monthly(12)).reviews, 12, row => row.id);
    return rows.map(row => {
      const month = row.month ?? row.review_month;
      if (!Number.isSafeInteger(row.id) || row.id <= 0 || typeof month !== 'string' || !/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) throw new Error('月报日期格式不正确');
      return { ...row, ref: month, period: month };
    });
  }, [weekly]);
  const resource = useReadOnlyResource(fetchReviews, 30_000, false);
  const [expandedId, setExpandedId] = useState<number | null>(null);

  return <div className="be-page">
    <ReadEvidenceStatus resource={resource} label={'刷新' + label} note="最近最多 12 份归档" />
    {resource.data === null ? null : !resource.data.length ? <p>暂无{label}数据</p> : <>
      <p className="be-note">实票盈亏按结算日统计，投入按购票日统计。跨期结算时，两项可能来自不同的票。</p>
      {resource.data.map(row => {
        const open = row.id === expandedId;
        const profit = row.profit_loss;
        const stake = row.total_stake;
        return <section className="period-review" key={row.id}>
          <div className="period-row">
            <strong>{row.period}</strong>
            <strong>{typeof profit !== 'number' || !Number.isFinite(profit) ? '盈亏未知'
              : profit === 0 ? '净盈亏 ¥0.00' : (profit > 0 ? '净赚 ' : '净亏 ') + '¥' + Math.abs(profit).toFixed(2)}</strong>
            <span>购票投入 {typeof stake === 'number' && Number.isFinite(stake) ? '¥' + stake.toFixed(2) : '—'}</span>
            <button type="button" aria-expanded={open} aria-label={(open ? '收起' : '查看') + label + ' ' + row.ref}
              onClick={() => setExpandedId(open ? null : row.id)}>{open ? '收起' : '查看'}{label}</button>
          </div>
          {open && <>
            <div className="be-note">生成时间 {formatTimestamp(row.created_at)}</div>
            <ReportResearchSummary sourceType={sourceType} sourceRef={row.ref} />
            <AutomaticReportArchivePanel sourceType={sourceType} sourceRef={row.ref} />
          </>}
        </section>;
      })}
    </>}
  </div>;
}

function signedAmount(value: number) {
  return `${value > 0 ? '+' : value < 0 ? '-' : ''}¥${Math.abs(value).toFixed(2)}`;
}

function settlementSource(source: string) {
  const names: Record<string, string> = { real: '实票', simulator: '我的模拟票', simulation: '智能代理模拟票' };
  return names[source] ?? (source || '来源未知');
}

// ---- Settlements Tab ----
function SettlementsTab({ date, setDate }: { date: string; setDate: (date: string) => void }) {
  return <div>
    <div className="be-toolbar">
      <label>结算日期<input type="date" value={date} onChange={e => setDate(e.target.value)} /></label>
    </div>
    <SettlementQuery key={date} date={date} />
  </div>;
}

function SettlementQuery({ date }: { date: string }) {
  const fetchSettlements = useCallback(async () => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error('请选择有效结算日期');
    const response = await api.settlements.list({ date, limit: 100 });
    const rows = checkedRows(response.settlements, 100, row => row.id);
    if (rows.some(row => !Number.isSafeInteger(row.id) || row.id <= 0 || [row.stake_amount, row.prize_amount, row.profit_loss].some(value => !Number.isFinite(value)))) throw new Error('结算金额格式不正确');
    return rows;
  }, [date]);
  const resource = useReadOnlyResource(fetchSettlements, 30_000, false);
  const settlements = resource.data ?? [];


  const groups = Array.from(new Set(settlements.map(row => row.ticket_source))).map(source => {
    const rows = settlements.filter(row => row.ticket_source === source);
    const sum = (key: 'stake_amount' | 'profit_loss') =>
      rows.reduce((total, row) => total + Math.round(row[key] * 100), 0) / 100;
    const losses = rows.filter(row => row.profit_loss < 0).sort((a, b) => a.profit_loss - b.profit_loss);
    return { source, worst: losses[0], lossCount: losses.length, count: rows.length, stake: sum('stake_amount'), profit: sum('profit_loss') };
  });

  const columns: Column<Settlement>[] = [
    { key: 'ticket_source', title: '来源', render: (_, row) => settlementSource(row.ticket_source) },
    { key: 'ticket_id', title: '票号', render: (v) => <span className="fqp-mono">#{String(v)}</span> },
    {
      key: 'is_won',
      title: '结果',
      render: (v) => <StatusBadge status={v ? 'ok' : 'error'} label={v ? '中奖' : '未中'} />,
    },
    { key: 'stake_amount', title: '投注', render: (v) => <span className="fqp-mono">¥{Number(v).toFixed(2)}</span> },
    { key: 'prize_amount', title: '税前奖金', render: (v) => <span className="fqp-mono">¥{Number(v).toFixed(2)}</span> },
    {
      key: 'profit_loss',
      title: '盈亏',
      render: (v) => {
        const val = Number(v);
        const color = val > 0 ? 'var(--fqp-success)' : val < 0 ? 'var(--fqp-red-neon)' : 'var(--fqp-text-muted)';
        return <span className="fqp-mono" style={{ color }}>{signedAmount(val)}</span>;
      },
    },
    { key: 'settle_time', title: '结算时间', render: (v) => formatTimestamp(v) },
  ];


  return (
    <div>
      <ReadEvidenceStatus resource={resource} label="刷新结算记录" note={resource.data === null ? date : `${date} · 仅合计下方 ${settlements.length} 笔，最多 100 笔，可能不含当天全部结算`} />
      {groups.map(group => (
        <Card key={group.source} style={{ marginBottom: 16 }}>
          <strong>{settlementSource(group.source)} · 已结算 {group.count} 张</strong>
          <dl className="be-totals">
            <div><dt>投入</dt><dd>¥{group.stake.toFixed(2)}</dd></div>
            <div><dt>净盈亏</dt><dd>{signedAmount(group.profit)}</dd></div>
            <div><dt>收益率</dt><dd>{group.stake > 0 ? `${(100 * group.profit / group.stake).toFixed(2)}%` : '—'}</dd></div>
          </dl>
          {group.worst && <div className="be-note">其中 {group.lossCount} 张亏损，单张亏损最多的是 #{group.worst.ticket_id}（{signedAmount(group.worst.profit_loss)}）</div>}
        </Card>
      ))}
      {resource.data !== null && <Card style={{ padding: 0, overflow: 'hidden' }}>
        <DataTable
          columns={columns}
          rows={settlements}
          emptyText={ `${date} 暂无结算记录`}
          rowKey={(r) => String(r.id)}
        />
      </Card>}
    </div>
  );
}
