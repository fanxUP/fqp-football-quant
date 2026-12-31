import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import SimilarForecasts from './SimilarForecasts';
import type { Match } from './forecastEvidence';

it('三项都在五个百分点内才算相似，排除并列、首选不同、同日和后来的比赛', () => {
  const match: Match = { match_id: 1, date: '2026-12-10', result: '3', model: .56, market: .56,
    home: null, away: null, model_vector: { '3': .4, '1': .35, '0': .25 } };
  const earlier = { ...match, date: '2026-12-09' };
  const history: Match[] = [
    { ...earlier, match_id: 2, model_vector: { '3': .45, '1': .30, '0': .25 } },
    { ...earlier, match_id: 3, result: '1' },
    { ...earlier, match_id: 4, model_vector: { '3': .44, '1': .36, '0': .2 } },
    { ...earlier, match_id: 5, model_vector: { '3': .4, '1': .29, '0': .31 } },
    { ...earlier, match_id: 6, model_vector: { '3': .37, '1': .37, '0': .26 } },
    { ...earlier, match_id: 7, model_vector: { '3': .36, '1': .39, '0': .25 } },
    { ...match, match_id: 8 }, { ...match, match_id: 9, date: '2026-12-11' },
  ];
  const { rerender } = render(<SimilarForecasts match={match} history={history} en={false} />);
  const details = screen.getByText('过去有 3 场预测相似，猜对 2 场').closest('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
  expect(screen.getAllByRole('link').map(a => a.getAttribute('href'))).toEqual(['#/war-room/4', '#/war-room/3', '#/war-room/2']);
  rerender(<SimilarForecasts match={history[4]} history={history} en={false} />);
  expect(screen.getByText(/本场首选并列/)).toBeVisible();
});
