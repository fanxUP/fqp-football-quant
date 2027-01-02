import { useEffect, useState } from 'react';
import { api } from '../core/apiClient';
import { modelNameLabel, playTypeLabel } from '../shared/constants';

type Groups = Awaited<ReturnType<typeof api.betting.recommendationQuality>>['groups'];

export default function RecommendationQuality({ date, load }: { date: string; load: (day: string) => ReturnType<typeof api.betting.recommendationQuality> }) {
  const [groups, setGroups] = useState<Groups | null>(null);
  const [play, setPlay] = useState('');
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    setFailed(false);
    load(date)
      .then(data => {
        if (!Array.isArray(data.groups)) throw new Error('Missing quality groups');
        if (active) setGroups(data.groups);
      })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [date, retry, load]);

  const plays = [...new Set(groups?.map(group => group.playType))];
  return (
    <section className="rec-quality" aria-label="单场推荐表现">
      <header>
        <h3>各模型推荐的选项，猜对了多少？</h3>
        {plays.length > 1 && <select aria-label="筛选玩法" value={play} onChange={e => setPlay(e.target.value)}>
          <option value="">全部玩法</option>
          {plays.map(code => <option value={code} key={code}>{playTypeLabel(code)}</option>)}
        </select>}
      </header>
      {failed ? <p role="alert">单场统计读取失败。<button className="fqp-btn" onClick={() => setRetry(n => n + 1)}>重试统计</button></p>
        : !groups ? <p role="status">正在统计已结算的选项…</p>
        : !groups.length ? <p>还没有可核对的单场结果，暂时无法计算命中率。</p>
        : <>
          <p>按{date || '全部日期'}的正式推荐统计。各模型选的比赛可能不同，命中率高也可能亏损。</p>
          {groups.filter(g => !play || g.playType === play).map(g => (
            <div className="rec-quality-row" key={JSON.stringify([g.playType, g.modelName])}>
              <div><b>{playTypeLabel(g.playType)} · {g.modelName ? modelNameLabel(g.modelName) : '模型未记录'}</b>
                <small>{g.firstDate}{g.firstDate !== g.lastDate && ' 至 ' + g.lastDate}</small>
              </div>
              <div>猜对 {g.hits} / {g.picks} 个选项
                <small>覆盖 {g.matches} 场{g.matches < 1000 && ' · 不足 1000 场，样本有限'}</small>
              </div>
              <strong>命中率 {(100 * g.hits / g.picks).toFixed(1)}%</strong>
            </div>
          ))}
          <details>
            <summary>为什么选项数和票数不同？</summary>
            <p>一张串关票包含多场比赛。同名模型各版本合并，同场、同玩法、同让球数的相同选项只算一次。未记录模型的选项合并列出。作废、缺少结果、结算冲突或缺失让球数的让球选项不参与统计。</p>
          </details>
        </>}
    </section>
  );
}
