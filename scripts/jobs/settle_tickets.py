"""Ticket settlement job.

Checks pending Agent, simulator and confirmed real tickets against official
results and settles each complete ticket with its bankroll update.
"""

from __future__ import annotations

from itertools import groupby
from operator import itemgetter
from typing import Any

from psycopg2.extras import RealDictCursor

from apps.backend.src.db import get_db
from scripts.business_time import utc_now_iso
from scripts.jobs.settlement_repairs import (
    reopen_orphaned_settled_real_tickets,
    repair_legacy_real_settlements,
)
from scripts.play_type_registry import result_column
from scripts.result_codes import normalize_result as _normalize_result
from scripts.result_codes import official_result_option
from scripts.result_status import VOID_STATUSES
from scripts.result_status import is_void_official_result as _is_void_result
from scripts.simulator_calculator import calculate_refunded_stake, calculate_winning_prize
from scripts.ticket_settlement import settle_ticket_atomically
from scripts.ticket_tax import calculate_lottery_tax


def _derive_rqspf_result(handicap: Any, full_home_goals: Any, full_away_goals: Any) -> str | None:
    """Derive the ticket-specific handicap result from its locked handicap."""
    if handicap is None or full_home_goals is None or full_away_goals is None:
        return None
    adjusted_home = float(full_home_goals) + float(handicap)
    away = float(full_away_goals)
    if adjusted_home > away:
        return "3"
    if adjusted_home == away:
        return "1"
    return "0"


def _resolve_ticket_items(
    items: list[dict[str, Any]], full_result_map: dict[int, dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """Resolve every selection against its own play result.

    A ticket must remain pending until every selected play has a confirmed
    result. Selections from the same match are alternatives and are preserved
    individually for the combination calculator.
    """
    detail: list[dict[str, Any]] = []
    for item in items:
        if item["match_id"] is None:
            return None
        match_id = int(item["match_id"])
        play_type = str(item["play_type"])
        result = full_result_map.get(match_id)
        if result is None:
            return None

        is_void = bool(result.get("is_void"))
        column = result_column(play_type)
        if not is_void and not column:
            return None

        actual_result = None
        if not is_void and play_type == "rqspf" and item.get("handicap") is not None:
            actual_result = _derive_rqspf_result(
                item.get("handicap"),
                result.get("full_home_goals"),
                result.get("full_away_goals"),
            )
        elif not is_void:
            actual_result = official_result_option(play_type, result.get(column))
        if not is_void and actual_result is None:
            return None

        original_option_code = str(item["option_code"])
        option_code = _normalize_result(play_type, original_option_code) or original_option_code
        original_sp_value = float(item.get("sp_value") or 0)
        detail.append(
            {
                "match_id": match_id,
                "play_type": play_type,
                "option_code": option_code,
                "sp_value": 1.0 if is_void else original_sp_value,
                "handicap": (float(item["handicap"]) if item.get("handicap") is not None else None),
                "is_dan": bool(item.get("is_dan", False)),
                "actual_result": "void" if is_void else actual_result,
                "is_won": True if is_void else option_code == actual_result,
                "is_void": is_void,
                **(
                    {"original_option_code": original_option_code}
                    if option_code != original_option_code
                    else {}
                ),
                **({"original_sp_value": original_sp_value} if is_void else {}),
            }
        )
    return detail


def _calculate_agent_prize(
    detail: list[dict[str, Any]],
    pass_type: str,
    multiple: int,
    bet_count: int,
    stake: float,
) -> float:
    """Scale the nominal 2-yuan combination payout to the committed stake."""
    nominal_cost = float(bet_count) * 2.0 * float(multiple)
    if nominal_cost <= 0 or stake <= 0:
        return 0.0
    nominal_prize = calculate_winning_prize(detail, pass_type, multiple)
    return round(nominal_prize * stake / nominal_cost, 2)


_PENDING_TICKET_ITEMS_SQL = """
    WITH pending AS (
        SELECT 'simulation' AS ticket_source, ticket.id AS ticket_id, item.id AS item_id,
               ticket.pass_type, ticket.multiple, ticket.suggested_stake AS stake,
               ticket.bet_count, item.match_id, item.play_type, item.option_code,
               item.sp_value, locked.handicap, false AS is_dan
        FROM simulation_tickets ticket
        JOIN simulation_ticket_items item ON item.ticket_id = ticket.id
        LEFT JOIN official_odds_snapshots locked ON locked.id = item.odds_snapshot_id
        WHERE ticket.ticket_status IN ('generated', 'activated')

        UNION ALL

        SELECT 'simulator', ticket.id, item.id, ticket.pass_type, ticket.multiple,
               ticket.total_cost, ticket.bet_count, item.match_id, item.play_type,
               item.option_code, item.sp_value, item.handicap, item.is_dan
        FROM simulator_tickets ticket
        JOIN simulator_ticket_items item ON item.ticket_id = ticket.id
        WHERE ticket.status = 'pending'

        UNION ALL

        SELECT 'real', ticket.id, item.id, ticket.pass_type, ticket.multiple,
               ticket.total_amount, NULL, item.match_id, item.play_type, item.option_code,
               item.sp_value, COALESCE(item.handicap, locked.handicap, (
                   SELECT snapshot.handicap
                   FROM official_odds_snapshots snapshot
                   WHERE snapshot.match_id = item.match_id
                     AND snapshot.play_type = item.play_type
                     AND snapshot.handicap IS NOT NULL
                     AND snapshot.snapshot_time <= COALESCE(
                         ticket.purchase_time + INTERVAL '8 hours', item.created_at
                     )
                   ORDER BY snapshot.snapshot_time DESC, snapshot.id DESC
                   LIMIT 1
               )), item.is_dan
        FROM real_tickets ticket
        JOIN real_ticket_items item ON item.real_ticket_id = ticket.id
        LEFT JOIN official_odds_snapshots locked ON locked.id = item.odds_snapshot_id
        WHERE ticket.confirm_status = 'confirmed' AND ticket.settlement_status = 'pending'
    )
    SELECT pending.*
    FROM pending
    WHERE NOT EXISTS (
        SELECT 1 FROM ticket_settlements settlement
        WHERE settlement.ticket_source = pending.ticket_source
          AND settlement.ticket_id = pending.ticket_id
    )
    ORDER BY array_position(ARRAY['simulation','simulator','real'], pending.ticket_source),
             pending.ticket_id, pending.item_id
"""

_PENDING_MATCH_RESULTS_SQL = """
    SELECT match_id, spf_result, rqspf_result, total_goals_result,
           score_result, half_full_result, full_home_goals, full_away_goals,
           result_status, raw_json
    FROM official_results
    WHERE match_id = ANY(%s::bigint[])
      AND LOWER(BTRIM(result_status)) = ANY(%s)
"""

_TICKET_REMARKS = {"simulation": "AI推荐", "simulator": "Simulator", "real": "实票"}


def _load_results(conn: Any, match_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not match_ids:
        return {}
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            _PENDING_MATCH_RESULTS_SQL,
            (match_ids, sorted(VOID_STATUSES | {"confirmed", "final", "payout"})),
        )
        rows = cur.fetchall()

    results = {}
    for row in rows:
        match_id = row.pop("match_id")
        is_void = _is_void_result(row.pop("raw_json"), row.pop("result_status"))
        if is_void or any(value is not None for value in row.values()):
            results[match_id] = {**row, "is_void": is_void}
    return results


def _settle_ready_ticket(
    conn: Any,
    ticket: dict[str, Any],
    detail: list[dict[str, Any]],
) -> float | None:
    source = ticket["ticket_source"]
    ticket_id = ticket["ticket_id"]
    pass_type = ticket["pass_type"]
    multiple = ticket["multiple"] or 1
    stake = float(ticket["stake"] or 0)

    if source == "simulation":
        prize = _calculate_agent_prize(detail, pass_type, multiple, ticket["bet_count"] or 1, stake)
    else:
        prize = calculate_winning_prize(detail, pass_type, multiple)

    is_won = prize > 0
    refunded_stake = calculate_refunded_stake(detail, pass_type, multiple)
    if source == "simulation" and refunded_stake:
        nominal_cost = (ticket["bet_count"] or 1) * 2.0 * multiple
        refunded_stake = round(refunded_stake * stake / nominal_cost, 2)
    tax = float(calculate_lottery_tax(prize - refunded_stake))
    net_prize = prize - tax
    profit_loss = net_prize - stake
    settled = settle_ticket_atomically(
        conn,
        {
            "ticket_source": source,
            "ticket_id": ticket_id,
            "settle_time": utc_now_iso(),
            "is_won": is_won,
            "stake_amount": stake,
            "prize_amount": prize,
            "tax_amount": tax,
            "net_prize": net_prize,
            "profit_loss": profit_loss,
            "roi": profit_loss / stake if stake > 0 else 0.0,
            "settlement_detail_json": {
                "source": source,
                "items": detail,
                "pass_type": pass_type,
                "multiple": multiple,
                "all_won": all(item["is_won"] for item in detail),
                "refunded_stake": refunded_stake,
                "has_winning_combination": is_won,
            },
        },
        remark=f"{_TICKET_REMARKS[source]} #{ticket_id} 中奖 {prize:.2f}, 税后 {net_prize:.2f}",
    )
    return prize if settled else None


def run(dry_run: bool = False) -> dict[str, Any]:
    """Settle pending tickets only when every selected play has an official outcome."""
    if dry_run:
        return {"status": "dry_run", "message": "settle tickets (dry run)"}

    with get_db() as conn:
        orphaned_real_reopened = reopen_orphaned_settled_real_tickets(conn)
        legacy_repairs = repair_legacy_real_settlements(conn)

        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(_PENDING_TICKET_ITEMS_SQL)
            pending_items = cur.fetchall()
        match_ids = sorted(
            {item["match_id"] for item in pending_items if item["match_id"] is not None}
        )
        results = _load_results(conn, match_ids)

        settled_by_source = dict.fromkeys(_TICKET_REMARKS, 0)
        total_prize = 0.0
        for (source, _), rows in groupby(
            pending_items, key=itemgetter("ticket_source", "ticket_id")
        ):
            items = list(rows)
            detail = _resolve_ticket_items(items, results)
            if detail is None:
                continue
            prize = _settle_ready_ticket(conn, items[0], detail)
            if prize is not None:
                settled_by_source[source] += 1
                total_prize += prize

        outcome = {
            "status": "ok",
            "settled": sum(settled_by_source.values()),
            "simulation_settled": settled_by_source["simulation"],
            "simulator_settled": settled_by_source["simulator"],
            "real_settled": settled_by_source["real"],
            "total_prize": round(total_prize, 2),
            "legacy_repairs": legacy_repairs,
            "orphaned_real_reopened": orphaned_real_reopened,
        }
        if not pending_items:
            outcome["note"] = "no pending ticket items"
        elif not results:
            outcome["note"] = "no actionable results for pending tickets"
        return outcome


if __name__ == "__main__":
    import sys

    dry = "--dry-run" in sys.argv
    result = run(dry_run=dry)
    print(result)
