import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import MatchForecast from './MatchForecast';

const match = {
  match_id: 9, home: '南城', away: '北城', date: '2026-12-10', result: '3' as const,
  model: 1.46, market: .375,
  model_vector: { '3': .1, '1': .1, '0': .8 },
  market_vector: { '3': .5, '1': .25, '0': .25 },
};

it('找出多出的误差中影响最大的选项，也能解释首选猜对但误差更高的情况', () => {
  const { rerender } = render(<MatchForecast match={match} />);
  screen.getByText('首选猜错 · 客胜 80.0%').click();
  expect(screen.getByText(/实际打出 主胜 · 模型 10.0% · 市场 50.0%/)).toBeVisible();
  expect(screen.getByText(/影响最大的是 客胜（模型给得更高）/)).toBeVisible();
  rerender(<MatchForecast match={{ ...match, model: .54, model_vector: { '3': .4, '1': .3, '0': .3 } }} />);
  expect(screen.getByText('首选猜对 · 主胜 40.0%')).toBeVisible();
  expect(screen.getByText(/影响最大的是 主胜（模型给得更低）/)).toBeVisible();
});

it('并列时不强行选出首选，缺少可核对的概率时不做归因', () => {
  const { rerender } = render(<MatchForecast match={{ ...match, market: .6, model: .56,
    model_vector: { '3': .4, '1': .4, '0': .2 } }} />);
  screen.getByText('并列首选 · 主胜 / 平局 40.0%').click();
  expect(screen.getByText(/无法核对市场/)).toBeVisible();
  expect(screen.queryByText(/影响最大/)).toBeNull();
  for (const model_vector of [null, { '3': NaN, '1': .1, '0': .8 }, match.model_vector]) {
    rerender(<MatchForecast match={{ ...match, model: .2, model_vector }} />);
    expect(screen.queryByText(/首选/)).toBeNull();
  }
});
