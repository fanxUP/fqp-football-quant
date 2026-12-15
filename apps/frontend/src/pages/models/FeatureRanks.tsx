import type { FeatureRanking } from '../../core/types';
import './FeatureRanks.css';

function points(value: number) {
  const amount = Math.abs(value) * 100;
  return (amount > 0 && amount < 0.01 ? '不足 0.01' : amount.toFixed(2)) + ' 个百分点';
}

export default function FeatureRanks({ rows, permutation, full = false }: {
  rows: FeatureRanking[];
  permutation: boolean;
  full?: boolean;
}) {
  if (!rows.length) return <p>暂无可用排名，请稍后重试或切换计算方法。</p>;
  const visible = full ? rows : rows.filter(row => row.importance > 0).slice(0, 3);
  if (!visible.length) return <p>{permutation
    ? '在返回的资料中，逐项打乱后，猜对比例平均都没有下降。'
    : '返回的资料中，没有一项的分组得分高于零。'}</p>;
  const largest = Math.max(...rows.map(row => Math.abs(row.importance)));
  return (
    <section className="feature-ranks">
      <h3>{full ? `特征重要性排名（${permutation ? '排列重要性' : '增益重要性'}）`
        : permutation ? '逐项打乱后，胜平负猜对比例平均下降多少？' : '训练时，哪些资料最能帮模型区分比赛？'}</h3>
      <ul>
        {visible.map(({ feature, label, importance, std }) => (
          <li key={feature}>
            <strong>{label || feature}</strong>
            <b>{permutation
              ? importance === 0 ? '平均不变' : (importance > 0 ? '下降 ' : '上升 ') + points(importance)
              : '分组得分 ' + importance.toFixed(6)}</b>
            <i aria-hidden="true" style={{ width: largest ? Math.abs(importance) / largest * 100 + '%' : '0%',
              background: importance < 0 ? 'var(--fqp-text-muted)' : 'var(--fqp-accent)' }} />
            {full && permutation && typeof std === 'number' && Number.isFinite(std) && std >= 0 &&
              <span>多次打乱的波动（标准差）为 {points(std)}</span>}
          </li>
        ))}
      </ul>
      {full && permutation && <p>横条越长，变化幅度越大。灰条表示打乱后反而猜对得更多。标准差越大，几次打乱的结果差异越大。</p>}
    </section>
  );
}
