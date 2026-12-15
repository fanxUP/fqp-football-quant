import { render, screen, fireEvent } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { BacktestResult } from '../core/types';
import BacktestMisses from './BacktestMisses';

const home = { key: '3', n_bets: 5, n_hits: 2, outcomes: { '3': 2, '1': 2, '0': 1 }, mean_probability: .6 };
const draw = { ...home, key: '1', outcomes: { '3': 1, '1': 2, '0': 2 } };
function show(options: unknown[], n_bets = 11, n_wins = 5) {
  const row = { n_bets, n_wins, market_comparison: { segments: { option: options } } } as BacktestResult;
  return render(<BacktestMisses row={row} />);
}

it('只统计普通胜平负，列出并列情况及各自的命中率', () => {
  show([home, draw]);
  fireEvent.click(screen.getByText('胜平负复盘 · 10 笔中有 6 笔未中'));
  expect(screen.getByText(/选主胜，实际平局（2 笔）、选平局，实际客胜（2 笔）/)).toBeVisible();
  expect(screen.getAllByText('模型平均估计 60.0%，实际命中 40.0%')).toHaveLength(2);
  expect(screen.getByText(/单次回测无法确定失误原因/)).toBeVisible();
});

it.each([[], [home, home], [{ ...home, outcomes: undefined }], [{ ...home, n_hits: 3 }],
  [{ ...home, n_bets: 4 }], [{ ...home, mean_probability: NaN }]])('隐藏缺失或矛盾记录 %#', (...items) => {
  expect(show(items).container).toBeEmptyDOMElement();
});

it('分组未中数超过总未中数时隐藏', () => {
  expect(show([home], 5, 3).container).toBeEmptyDOMElement();
});

it('全中时不显示未中类型', () => {
  show([{ ...home, n_hits: 5, outcomes: { '3': 5, '1': 0, '0': 0 } }], 5, 5);
  expect(screen.getByText('胜平负复盘 · 5 笔中有 0 笔未中')).toBeVisible();
  expect(screen.queryByText('最常见的未中情况')).toBeNull();
});
