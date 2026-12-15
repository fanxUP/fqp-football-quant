import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import TicketRisk from './TicketRisk';

const selections = ['甲', '乙', '丙'].map((home_team, match_id) => ({ match_id, home_team, away_team: '客队' }));
const result = {
  multiple: 3, bet_count: 3, total_cost: 18, match_count: 3, pass_type: '2x1', available_pass_types: [], max_prize: 72,
  combinations: [[0,1],[0,1],[0,2]].map(ids => ({
    items: ids.map(match_id => ({ match_id, option_code: '3', sp_value: 2 })), combo_sp: 4, max_prize: 24,
  })),
};

it('按实际注数计算各场涉及的金额，重复选择同场不重复计费', () => {
  render(<TicketRisk selections={[...selections, selections[0]]} result={result} />);
  expect(screen.getByText('亏损上限 18.00 元')).toBeVisible();
  expect(screen.getByText('甲 对 客队，涉及 3/3 注，共 18.00 元。')).toBeVisible();
  expect(screen.getByText('乙 对 客队 · 2 注 · 12.00 元')).toBeInTheDocument();
  expect(screen.getByText(/不能相加/)).toBeInTheDocument();
});

it('并列时不突出任意一场', () => {
  render(<TicketRisk selections={selections.slice(0,2)} result={{ ...result, combinations: result.combinations.slice(0,2), bet_count: 2, total_cost: 12 }} />);
  expect(screen.getByText(/2 场并列最多，每场涉及 2\/2 注/)).toBeVisible();
});

it('缺注时保留总额但不估算分场金额', () => {
  render(<TicketRisk selections={selections} result={{ ...result, combinations: [] }} />);
  expect(screen.getByText(/注单明细不完整/)).toBeVisible();
  expect(screen.queryByText(/甲 对/)).toBeNull();
});
