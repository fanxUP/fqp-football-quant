"""Simulator ticket storage layer.

Follows the same psycopg2 CRUD pattern as real_ticket_storage.py.
Ticket and bankroll writes can participate in a caller-owned transaction.
"""

from __future__ import annotations

from typing import Any

INITIAL_SIMULATOR_BALANCE = 100_000.00  # 初始虚拟资金 10万元

# ---- Row dict helpers ----


def _ticket_row(trow: tuple, irows: list) -> dict:
    return {
        "id": trow[0],
        "play_type": trow[1],
        "pass_type": trow[2],
        "multiple": trow[3],
        "total_cost": float(trow[4]) if trow[4] else 0.0,
        "bet_count": trow[5],
        "max_prize": float(trow[6]) if trow[6] else 0.0,
        "match_count": trow[7],
        "status": trow[8],
        "notes": trow[9],
        "created_at": _iso(trow[10]),
        "updated_at": _iso(trow[11]),
        "ledger_ticket_no": trow[12],
        "items": [_item_row(r) for r in irows],
    }


def _item_row(r: tuple) -> dict:
    return {
        "id": r[0],
        "ticket_id": r[1],
        "match_id": r[2],
        "play_type": r[3],
        "option_code": r[4],
        "option_name": r[5],
        "sp_value": float(r[6]) if r[6] else 0.0,
        "handicap": float(r[7]) if r[7] else None,
        "is_dan": r[8],
        "created_at": _iso(r[9]),
        "home_team_name": r[10] if len(r) > 10 else None,
        "away_team_name": r[11] if len(r) > 11 else None,
        "league_name": r[12] if len(r) > 12 else None,
        "kickoff_time": _iso(r[13]) if len(r) > 13 else None,
    }


def _summary_row(r: tuple) -> dict:
    return {
        "id": r[0],
        "play_type": r[1],
        "pass_type": r[2],
        "multiple": r[3],
        "total_cost": float(r[4]) if r[4] else 0.0,
        "bet_count": r[5],
        "max_prize": float(r[6]) if r[6] else 0.0,
        "match_count": r[7],
        "status": r[8],
        "notes": r[9],
        "created_at": _iso(r[10]),
        "updated_at": _iso(r[11]),
        "item_count": r[12],
        "ledger_ticket_no": r[13],
    }


def _iso(val) -> str | None:
    if val is None:
        return None
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return str(val)


# ---- Bankroll (account_type = 'simulator') ----


def ensure_simulator_bankroll(conn: Any) -> float:
    """Lock the balance until the caller finishes the purchase."""
    sql_select = """
        SELECT current_balance
        FROM bankroll_accounts
        WHERE account_type = 'simulator'
        ORDER BY id LIMIT 1 FOR UPDATE
    """
    sql_insert = """
        INSERT INTO bankroll_accounts
            (user_id, account_type, initial_balance, current_balance,
             daily_budget, weekly_budget, monthly_budget, created_at, updated_at)
        VALUES (1, 'simulator', %(balance)s, %(balance)s,
                NULL, NULL, NULL, now(), now())
    """
    with conn.cursor() as cur:
        cur.execute(sql_select)
        row = cur.fetchone()
        if row is None:
            # A row lock cannot serialize creation when the account does not exist yet.
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('fqp.simulator_bankroll', 0))"
            )
            cur.execute(sql_select)
            row = cur.fetchone()
            if row is None:
                cur.execute(sql_insert, {"balance": INITIAL_SIMULATOR_BALANCE})
                cur.execute(sql_select)
                row = cur.fetchone()

    return float(row[0])


def get_bankroll_summary(conn: Any) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT current_balance FROM bankroll_accounts WHERE account_type='simulator' ORDER BY id LIMIT 1"
        )
        row = cur.fetchone()
    return {"current_balance": float(row[0]) if row else INITIAL_SIMULATOR_BALANCE}


def create_simulator_ticket(conn: Any, ticket: dict) -> int | None:
    """Insert a simulator ticket. Returns the new ticket id."""
    sql = """
        INSERT INTO simulator_tickets (
            play_type, pass_type, multiple, total_cost, bet_count,
            max_prize, match_count, status, notes, created_at, updated_at
        ) VALUES (
            %(play_type)s, %(pass_type)s, %(multiple)s, %(total_cost)s,
            %(bet_count)s, %(max_prize)s, %(match_count)s, %(status)s,
            %(notes)s, now(), now()
        )
        RETURNING id
    """
    with conn.cursor() as cur:
        cur.execute(sql, ticket)
        row = cur.fetchone()
    return row[0] if row else None


def create_simulator_items_batch(conn: Any, ticket_id: int, items: list[dict]) -> list[int]:
    """Batch-insert items for a simulator ticket. Returns list of new item ids."""
    sql = """
        INSERT INTO simulator_ticket_items (
            ticket_id, match_id, play_type, option_code, option_name,
            sp_value, handicap, is_dan, created_at
        ) VALUES (
            %(ticket_id)s, %(match_id)s, %(play_type)s, %(option_code)s,
            %(option_name)s, %(sp_value)s, %(handicap)s, %(is_dan)s, now()
        )
        RETURNING id
    """
    ids = []
    with conn.cursor() as cur:
        for item in items:
            cur.execute(sql, {**item, "ticket_id": ticket_id})
            row = cur.fetchone()
            if row:
                ids.append(row[0])
    return ids


def get_simulator_ticket(conn: Any, ticket_id: int) -> dict | None:
    """Get a single simulator ticket with its items (joined with match info)."""
    sql_ticket = """
        SELECT id, play_type, pass_type, multiple, total_cost, bet_count,
               max_prize, match_count, status, notes, created_at, updated_at,
               ledger_ticket_no
        FROM simulator_tickets WHERE id = %(id)s
    """
    sql_items = """
        SELECT sti.id, sti.ticket_id, sti.match_id, sti.play_type,
               sti.option_code, sti.option_name, sti.sp_value,
               sti.handicap, sti.is_dan, sti.created_at,
               m.home_team_name, m.away_team_name,
               m.league_name, m.kickoff_time
        FROM simulator_ticket_items sti
        JOIN official_matches m ON m.id = sti.match_id
        WHERE sti.ticket_id = %(ticket_id)s
        ORDER BY sti.id
    """
    with conn.cursor() as cur:
        cur.execute(sql_ticket, {"id": ticket_id})
        trow = cur.fetchone()
        if not trow:
            return None
        cur.execute(sql_items, {"ticket_id": ticket_id})
        irows = cur.fetchall()
    return _ticket_row(trow, irows)


def list_simulator_tickets(conn: Any, limit: int = 20) -> list[dict]:
    sql = """
        SELECT st.id, st.play_type, st.pass_type, st.multiple, st.total_cost,
               st.bet_count, st.max_prize, st.match_count, st.status,
               st.notes, st.created_at, st.updated_at,
               COUNT(sti.id) AS item_count, st.ledger_ticket_no
        FROM simulator_tickets st
        LEFT JOIN simulator_ticket_items sti ON sti.ticket_id = st.id
        GROUP BY st.id
        ORDER BY st.created_at DESC
        LIMIT %(limit)s
    """
    with conn.cursor() as cur:
        cur.execute(sql, {"limit": limit})
        return [_summary_row(r) for r in cur.fetchall()]
