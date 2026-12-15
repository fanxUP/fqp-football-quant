import SimilarForecasts from './SimilarForecasts';
import { useLanguage } from '../../app/LanguageContext';
import { forecastEvidence, options, outcomeLabels, percent, type Match } from './forecastEvidence';

export default function MatchForecast({ match, history = [] }: { match: Match; history?: Match[] }) {
  const { language } = useLanguage();
  const en = language === 'en';
  const labels = outcomeLabels(en);
  const { result } = match;
  const evidence = forecastEvidence(match);
  if (!evidence) return null;
  const { model, market, largest } = evidence;
  const top = Math.max(...options.map(code => model[code]));
  const picks = options.filter(code => model[code] === top);
  const favorite = picks.map(code => labels[code]).join(' / ');
  const verdict = picks.length > 1 ? (en ? 'Joint favorites' : '并列首选')
    : picks[0] === result ? (en ? 'Correct pick' : '首选猜对') : (en ? 'Missed pick' : '首选猜错');

  return <details className="model-match-forecast">
    <summary>{verdict} · {favorite} {percent(top)}</summary>
    <p>{en ? 'Actual outcome' : '实际打出'} {labels[result]} · {en ? 'Model' : '模型'} {percent(model[result])}
      {market && <> · {en ? 'Market' : '市场'} {percent(market[result])}</>}</p>
    {largest && <p>{en ? 'Largest source of excess error' : '比市场多出的误差中，影响最大的是'} {labels[largest]}
      {en ? (largest === result ? ' (lower probability)' : ' (higher probability)')
        : (largest === result ? '（模型给得更低）' : '（模型给得更高）')}</p>}
    <div className="forecast-grid">
      <span>{en ? 'Pre-match' : '赛前概率'}</span>
      {options.map(code => <span key={code}>{labels[code]}</span>)}
      <span>{en ? 'Model' : '模型'}</span>
      {options.map(code => <span key={code}>{percent(model[code])}</span>)}
      {market && <><span>{en ? 'Market' : '市场'}</span>
        {options.map(code => <span key={code}>{percent(market[code])}</span>)}</>}
    </div>
    {history.length > 0 && <SimilarForecasts match={match} history={history} en={en} />}
    <p>{market ? (en ? 'Forecast times may differ. The score cannot explain why the model chose these probabilities.'
      : '双方预测时间可能不同。误差只能说明偏在哪一项，无法说明模型为何这样判断。')
      : (en ? 'No verified market breakdown available.' : '无法核对市场三项概率，暂不拆分误差。')}</p>
  </details>;
}
