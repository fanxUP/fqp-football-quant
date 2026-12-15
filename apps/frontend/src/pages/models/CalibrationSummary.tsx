import { useLanguage } from '../../app/LanguageContext';
import type { CalibrationBin, CalibrationData } from '../../core/types';

const tenths = (value: number) => Math.round(value * 1000);
const percent = (value: number) => (tenths(value) / 10).toFixed(1) + '%';
const difference = (bin: CalibrationBin) => tenths(bin.pred_mean) - tenths(bin.actual_freq);

export default function CalibrationSummary({ data, onCompare }: { data: CalibrationData; onCompare: () => void }) {
  const en = useLanguage().language === 'en';
  const { bins, n_predictions: count } = data;
  if (!bins.length) return <p className="model-panel-state">{en
    ? `Only ${count} settled outcomes. At least 10 are needed to form groups.`
    : `目前有 ${count} 条已结算的胜平负选项记录，至少需要 10 条才能分组比较。`}</p>;

  const gapLabel = (bin: CalibrationBin) => {
    const gap = difference(bin);
    if (!gap) return en ? 'Equal' : '持平';
    const amount = (Math.abs(gap) / 10).toFixed(1);
    return en ? `${gap > 0 ? 'High' : 'Low'} by ${amount} pp` : `${gap > 0 ? '高估' : '低估'} ${amount} 个百分点`;
  };
  if (bins.some(bin => !Number.isInteger(bin.count) || bin.count <= 0 ||
    ![bin.pred_mean, bin.actual_freq].every(n => Number.isFinite(n) && n >= 0 && n <= 1)) ||
    bins.reduce((sum, bin) => sum + bin.count, 0) !== count) {
    return <p role="alert">{en ? 'Incomplete groups. Cannot compare forecasts.' : '分组数据不完整，暂时无法比较预测偏差。'}</p>;
  }
  const rows = [...bins].reverse();
  const largest = Math.max(...rows.map(bin => Math.abs(difference(bin))));
  const leaders = rows.filter(bin => Math.abs(difference(bin)) === largest);
  const first = leaders[0];
  return <section className="model-calibration-result">
    {!largest ? <p><b>{en ? 'Forecast and observed rates match in every group at the precision shown.' : '按表中显示的精度，各组平均预测与实际发生比例都持平。'}</b></p>
      : leaders.length > 1 ? <p><b>{en
        ? `${leaders.length} groups tie for the largest gap at ${(largest / 10).toFixed(1)} pp.`
        : `有 ${leaders.length} 组偏差并列最大，都相差 ${(largest / 10).toFixed(1)} 个百分点。`}</b></p>
      : <>
        <strong>{en ? 'Largest forecast gap' : '预测偏差最大的一组'}</strong>
        <p>{en
          ? `Across ${first.count} options, the average forecast was ${percent(first.pred_mean)}. The observed rate was ${percent(first.actual_freq)}. `
          : `这 ${first.count} 个选项平均预测为 ${percent(first.pred_mean)}，实际发生比例为 ${percent(first.actual_freq)}。`}<b>{gapLabel(first)}</b></p>
      </>}
    <button type="button" className="fqp-btn fqp-btn-secondary" onClick={onCompare}>
      {en ? 'Compare this model across leagues' : '查看这个模型在各联赛的误差'}
    </button>
    <p>{en ? 'League results cover whole matches across all probability groups.' : '联赛对比按整场比赛统计，覆盖各个概率组。'}</p>
    <p>{en
      ? `Latest ${count} settled win/draw/loss options (up to 2,000), sorted by forecast and split into similar-sized groups. A match can contribute three options. Small groups can fluctuate widely. This does not measure returns.`
      : `取最近 ${count} 条已结算的胜平负选项记录（最多 2,000 条），按预测概率排序后分成数量相近的组。一场最多计三个选项。每组记录越少，结果越容易波动。这里不衡量盈亏。`}</p>
    <table>
      <thead><tr>{(en ? ['Avg. forecast', 'Observed', 'Forecast error', 'Options'] : ['平均预测', '实际发生', '预测偏差', '选项数']).map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{rows.map((bin, index) => <tr key={index} className={largest && leaders.includes(bin) ? 'largest-gap' : undefined}>
        <th scope="row">{percent(bin.pred_mean)}</th><td>{percent(bin.actual_freq)}</td>
        <td>{!!largest && leaders.includes(bin) && <small>{en ? 'Largest · ' : '最大 · '}</small>}{gapLabel(bin)}</td><td>{bin.count}</td>
      </tr>)}</tbody>
    </table>
    <details><summary>{en ? 'How large were the errors overall?' : '各组的偏差总体有多大？'}</summary>
      <p>{en ? 'Absolute gaps, weighted by group size (ECE)' : '按选项数加权的平均绝对偏差（ECE）'} {(data.ece * 100).toFixed(2)} {en ? 'pp' : '个百分点'}</p>
      <p>{en ? 'Largest absolute gap (MCE)' : '单组最大绝对偏差（MCE）'} {(data.mce * 100).toFixed(2)} {en ? 'pp' : '个百分点'}</p>
    </details>
  </section>;
}
