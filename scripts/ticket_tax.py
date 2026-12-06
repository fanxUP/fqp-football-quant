"""Income tax for Sporttery football ticket settlements."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from scripts.real_ticket_storage import create_bankroll_transaction

_EXEMPT_AMOUNT = Decimal("10000")
_TAX_RATE = Decimal("0.20")
_CENT = Decimal("0.01")


def _tax_share(prize: Decimal) -> Decimal:
    return (prize * _TAX_RATE).quantize(_CENT, rounding=ROUND_HALF_UP)


def calculate_lottery_tax(prize: float | Decimal) -> Decimal:
    amount = Decimal(str(prize)).quantize(_CENT, rounding=ROUND_HALF_UP)
    return _tax_share(amount) if amount > _EXEMPT_AMOUNT else Decimal(0)


def lock_real_tax_ledger(conn: Any) -> None:
    """Serialize real settlements and repairs before either changes a ledger row."""
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(1179734099, 140)")


def reconcile_real_period_tax(
    conn: Any, ticket_id: int, *, uncredited_ticket_id: int | None = None
) -> Decimal | None:
    """Re-rate saved winnings for the same owner and latest official match-number date."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(ticket.user_id, 1), MAX(match.business_date)
            FROM real_tickets ticket
            JOIN real_ticket_items item ON item.real_ticket_id = ticket.id
            LEFT JOIN official_matches match ON match.id = item.match_id
                                             AND match.sport_type = 'football'
            WHERE ticket.id = %s
            GROUP BY ticket.id
            HAVING COUNT(*) = COUNT(match.business_date)
            """,
            (ticket_id,),
        )
        period = cur.fetchone()
        if period is None:
            return None
        owner_id, issue_date = period
        cur.execute(
            """
            SELECT settlement.id, ticket.id, settlement.prize_amount, settlement.stake_amount,
                   settlement.net_prize, COALESCE(settlement.tax_amount, 0),
                   CASE WHEN jsonb_typeof(
                                 settlement.settlement_detail_json->'refunded_stake'
                             ) = 'number'
                        THEN (settlement.settlement_detail_json->>'refunded_stake')::numeric
                        ELSE CASE WHEN jsonb_path_exists(
                                      settlement.settlement_detail_json, '$.items[*].is_void'
                                  ) AND NOT jsonb_path_exists(
                                      settlement.settlement_detail_json,
                                      '$.items[*] ? (!exists(@.is_void) || @.is_void != true)'
                                  ) THEN settlement.prize_amount ELSE 0 END
                        END AS refunded_stake
            FROM ticket_settlements settlement
            JOIN real_tickets ticket ON ticket.id = settlement.ticket_id
            JOIN LATERAL (
                SELECT MAX(match.business_date) AS issue_date
                FROM real_ticket_items item
                LEFT JOIN official_matches match ON match.id = item.match_id
                                                 AND match.sport_type = 'football'
                WHERE item.real_ticket_id = ticket.id
                HAVING COUNT(*) = COUNT(match.business_date)
            ) period ON period.issue_date = %s
            WHERE settlement.ticket_source = 'real'
              AND COALESCE(ticket.user_id, 1) = %s
              AND settlement.prize_amount > 0
              AND settlement.is_won IS TRUE
            ORDER BY ticket.id
            """,
            (issue_date, owner_id),
        )
        rows = cur.fetchall()
        period_prize = sum((row[2] - row[6] for row in rows), Decimal(0))
        taxable = period_prize > _EXEMPT_AMOUNT
        cumulative_prize = Decimal(0)
        current_net = None
        for settlement_id, row_ticket_id, prize, stake, old_net, old_tax, refunded_stake in rows:
            # Allocate rounding cumulatively so the ticket taxes sum to the exact period tax.
            tax = Decimal(0)
            if taxable:
                prior_tax_share = _tax_share(cumulative_prize)
                cumulative_prize += prize - refunded_stake
                tax = _tax_share(cumulative_prize) - prior_tax_share
            net = prize - tax
            if row_ticket_id == ticket_id:
                current_net = net
            if old_tax == tax and old_net == net:
                continue
            profit = net - (stake or 0)
            cur.execute(
                """
                UPDATE ticket_settlements
                SET tax_amount = %s, net_prize = %s, profit_loss = %s, roi = %s
                WHERE id = %s
                """,
                (tax, net, profit, profit / stake if stake else 0, settlement_id),
            )
            if row_ticket_id != uncredited_ticket_id and old_net is not None and net != old_net:
                cur.execute(
                    """
                    SELECT 1 FROM bankroll_transactions txn
                    JOIN bankroll_accounts account ON account.id = txn.account_id
                    WHERE txn.related_ticket_id = %s AND account.account_type = 'real'
                      AND txn.transaction_type IN ('prize', 'settlement_adjustment')
                    LIMIT 1
                    """,
                    (row_ticket_id,),
                )
                if cur.fetchone():
                    create_bankroll_transaction(
                        conn,
                        {
                            "account_type": "real",
                            "transaction_type": "settlement_adjustment",
                            "amount": net - old_net,
                            "related_ticket_id": row_ticket_id,
                            "remark": f"实票 #{row_ticket_id} 竞彩 {issue_date} 同期中奖税额调整",
                        },
                        commit=False,
                    )
    return current_net
