import { STAKE_UNIT } from '../../core/bettingRules';
import type { CalculationResult } from '../../core/types';

export default function TicketBreakdown({ result }: { result: CalculationResult }) {
  const { bet_count, multiple, total_cost, pass_type } = result;
  const sizes = pass_type.split(',').map(type => type === 'single' ? 1 : Number(type.split('x')[0]));
  return <div className="ticket-breakdown">
    {total_cost === bet_count * multiple * STAKE_UNIT &&
      <strong>{bet_count} 注 × 每注 {STAKE_UNIT} 元 × {multiple} 倍 = {total_cost.toFixed(2)} 元</strong>}
    {sizes.includes(1) && <div>单场按每个选项分别算一注。</div>}
    {sizes.filter(k => k > 1).map(k => <div key={k}>{k}关每注包含 {k} 场，通常要全部猜对才中奖。</div>)}
    {sizes.length > 1 && <div>选了多种方式，注数合并计算。</div>}
  </div>;
}
