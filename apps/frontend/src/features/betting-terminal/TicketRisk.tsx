import type { BetSlipItem, CalculationResult } from '../../core/types';

type Match = Pick<BetSlipItem, 'match_id' | 'home_team' | 'away_team'>;

function matchStakes(selections: Match[], result: CalculationResult) {
  const { combinations, bet_count, total_cost } = result;
  if (!bet_count || combinations?.length !== bet_count) return null;
  const matches = new Map(selections.map(item => [item.match_id, { ...item, count: 0 }]));
  let shared = false;
  for (const combo of combinations) {
    if (!combo.items?.length) return null;
    const ids = new Set(combo.items.map(item => item.match_id));
    if (ids.size > 1) shared = true;
    for (const id of ids) {
      const match = matches.get(id);
      if (!match) return null;
      match.count++;
    }
  }
  // All bets on the same ticket use the same unit stake and multiplier.
  const rows = [...matches.values()].sort((a, b) => b.count - a.count)
    .map(match => ({ ...match, amount: (total_cost * match.count / bet_count).toFixed(2) }));
  return { rows, shared };
}

export default function TicketRisk({ selections, result }: { selections: Match[]; result: CalculationResult }) {
  const stakes = matchStakes(selections, result);
  const first = stakes?.rows[0];
  const leaders = stakes?.rows.filter(row => row.count === first?.count) ?? [];
  return (
    <section className="ticket-risk" aria-label="模拟票风险">
      <strong>亏损上限 {result.total_cost.toFixed(2)} 元</strong>
      {!first ? <p>注单明细不完整，暂时无法核对每场涉及的金额。</p> : <>
        <p>{leaders.length === 1 ? first.home_team + ' 对 ' + first.away_team : leaders.length + ' 场并列最多'}
          {leaders.length > 1 ? '，每场' : '，'}涉及 {first.count}/{result.bet_count} 注，共 {first.amount} 元。</p>
        {stakes.rows.length > 1 && <details>
          <summary>查看每场涉及的金额</summary>
          {stakes.rows.map(row => <p key={row.match_id}>{row.home_team} 对 {row.away_team} · {row.count} 注 · {row.amount} 元</p>)}
          {stakes.shared && <p>同一注串关会计入多场，金额不能相加。</p>}
        </details>}
      </>}
      <small>涉及金额指包含这场比赛的注金。理论最高奖金含本金，不代表预计收益。</small>
    </section>
  );
}
