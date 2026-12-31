"""Filter the complete ticket ledger before paging and loading ticket details."""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any

from scripts.daily_decision_storage import formal_recommendation_ticket_sql

_RECOMMENDATIONS = f"""
    SELECT 'simulation'::text AS source, st.id, 'agent'::text AS owner, st.created_at,
           COALESCE(plan.plan_date, (st.created_at AT TIME ZONE 'UTC'
                    AT TIME ZONE 'Asia/Shanghai')::date) AS purchase_date,
           COALESCE(st.suggested_stake, 0) AS stake, st.ticket_status AS original_status
    FROM simulation_tickets st
    LEFT JOIN daily_budget_plans plan ON plan.id = st.budget_plan_id
    WHERE ({formal_recommendation_ticket_sql("st")})
      AND st.ticket_status IN ('generated', 'activated', 'purchased', 'settled')
      AND EXISTS (SELECT 1 FROM simulation_ticket_items i WHERE i.ticket_id = st.id)
"""

_ALL_TICKETS = """
        SELECT 'simulator'::text AS source, id, 'me'::text AS owner,
               created_at, created_at::date AS purchase_date,
               COALESCE(total_cost, 0) AS stake, status AS original_status
        FROM simulator_tickets
        UNION ALL
        SELECT 'real', id,
               CASE WHEN source_type IN ('agent', 'agent_real') THEN 'agent' ELSE 'me' END,
               created_at, COALESCE(purchase_time, created_at)::date,
               COALESCE(total_amount, 0), settlement_status
        FROM real_tickets
        UNION ALL
        SELECT 'simulation', st.id, 'agent', st.created_at, st.created_at::date,
               COALESCE(st.suggested_stake, 0), st.ticket_status
        FROM simulation_tickets st
        WHERE st.ticket_status IN ('generated', 'activated', 'settled')
          AND EXISTS (SELECT 1 FROM simulation_ticket_items i WHERE i.ticket_id = st.id)
"""

_LEDGER_SQL = """
    WITH tickets AS ({tickets}), ledger AS (
        SELECT t.*, COALESCE(t.created_at, TIMESTAMP '1970-01-01') AS sort_time,
               CASE WHEN s.id IS NOT NULL THEN 'settled'
                    WHEN original_status IN ('settled', 'won', 'lost') THEN original_status
                    WHEN original_status IN ('pending', 'generated', 'activated', 'purchased') THEN 'pending'
                    ELSE 'cancelled' END AS status,
               s.profit_loss AS recorded_profit, s.is_won, COALESCE(s.profit_loss, 0) AS profit_loss
        FROM tickets t
        LEFT JOIN LATERAL (
            SELECT id, is_won, profit_loss FROM ticket_settlements
            WHERE ticket_source = t.source AND ticket_id = t.id
            ORDER BY id DESC LIMIT 1
        ) s ON TRUE
    ), filtered AS (
        SELECT * FROM ledger
        WHERE (%(owner)s IS NULL OR owner = %(owner)s)
          AND (%(kind)s IS NULL OR CASE WHEN source = 'real' THEN 'real' ELSE 'simulation' END = %(kind)s)
          AND (%(date)s IS NULL OR purchase_date = %(date)s::date)
          AND (%(status)s IS NULL OR status = %(status)s
               OR (%(status)s = 'won' AND status = 'settled' AND is_won = TRUE)
               OR (%(status)s = 'lost' AND status = 'settled' AND is_won = FALSE))
    )
"""


def _encode_cursor(row: tuple) -> str:
    return base64.urlsafe_b64encode(
        json.dumps([row[2].isoformat(), row[1], row[0]]).encode()
    ).decode()


def read_ledger_page(
    conn: Any,
    *,
    owner: str | None,
    kind: str | None = None,
    date: str | None,
    status: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    formal = kind == "recommendation"
    ledger = _LEDGER_SQL.format(tickets=_RECOMMENDATIONS if formal else _ALL_TICKETS)
    params: dict[str, Any] = {
        "owner": owner,
        "kind": None if formal else kind,
        "date": date,
        "status": status,
        "limit": limit + 1,
        "cursor_time": None,
        "cursor_id": None,
        "cursor_source": None,
    }
    if cursor:
        try:
            timestamp, ticket_id, source = json.loads(base64.urlsafe_b64decode(cursor))
            parsed_time = datetime.fromisoformat(timestamp)
            if parsed_time.tzinfo is not None or not isinstance(ticket_id, int) or ticket_id < 1:
                raise ValueError("Invalid cursor fields")
            if source not in {"real", "simulator", "simulation"}:
                raise ValueError("Invalid cursor source")
            params.update(cursor_time=parsed_time, cursor_id=ticket_id, cursor_source=source)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid ticket page cursor") from exc

    with conn.cursor() as cur:
        cur.execute(
            ledger
            + """
            SELECT owner, COUNT(*), COALESCE(SUM(stake), 0),
                   COUNT(*) FILTER (WHERE status IN ('settled', 'won', 'lost')),
                   COUNT(*) FILTER (WHERE status = 'pending'),
                   COALESCE(SUM(profit_loss), 0),
                   COUNT(recorded_profit), COUNT(*) FILTER (WHERE recorded_profit > 0),
                   COUNT(*) FILTER (WHERE recorded_profit < 0)
            FROM filtered GROUP BY owner
            """,
            params,
        )
        by_owner = {
            row[0]: {
                "total": int(row[1]),
                "stake": float(row[2]),
                "settled": int(row[3]),
                "pending": int(row[4]),
                "profitLoss": float(row[5]),
                **({"recorded": row[6], "profitable": row[7], "losing": row[8]} if formal else {}),
            }
            for row in cur.fetchall()
        }
        summary = {
            key: sum(value[key] for value in by_owner.values())
            for key in ("total", "stake", "settled", "pending", "profitLoss")
        }
        if formal:
            for key in ("recorded", "profitable", "losing"):
                summary[key] = by_owner.get("agent", {}).get(key, 0)
        cur.execute(
            ledger
            + """
            SELECT source, id, sort_time, purchase_date FROM filtered
            WHERE %(cursor_time)s IS NULL
               OR (sort_time, id, source) <
                  (%(cursor_time)s::timestamp, %(cursor_id)s::bigint, %(cursor_source)s::text)
            ORDER BY sort_time DESC, id DESC, source DESC LIMIT %(limit)s
            """,
            params,
        )
        rows = cur.fetchall()
        has_more = len(rows) > limit
        page = rows[:limit]
        records: dict[tuple[str, int], dict] = {}
        for source, table, item_table, item_fk in (
            ("simulator", "simulator_tickets", "simulator_ticket_items", "ticket_id"),
            ("real", "real_tickets", "real_ticket_items", "real_ticket_id"),
            ("simulation", "simulation_tickets", "simulation_ticket_items", "ticket_id"),
        ):
            ids = [row[1] for row in page if row[0] == source]
            if not ids:
                continue
            cur.execute(
                f"SELECT t.id, to_jsonb(t), "
                f"(SELECT COUNT(*) FROM {item_table} i WHERE i.{item_fk} = t.id) "
                f"FROM {table} t WHERE t.id = ANY(%s)",
                (ids,),
            )
            for ticket_id, raw, item_count in cur.fetchall():
                records[(source, ticket_id)] = {**raw, "item_count": item_count}
        cur.execute(
            """
            SELECT ticket_source, ticket_id, settle_time, is_won, stake_amount,
                   prize_amount, tax_amount, net_prize, profit_loss, roi, settlement_detail_json->'items',
                   settlement_detail_json->'refunded_stake'
            FROM ticket_settlements
            WHERE (ticket_source = 'real' AND ticket_id = ANY(%s))
               OR (ticket_source = 'simulation' AND ticket_id = ANY(%s))
               OR (ticket_source = 'simulator' AND ticket_id = ANY(%s))
            ORDER BY id
            """,
            tuple(
                [row[1] for row in page if row[0] == source]
                for source in ("real", "simulation", "simulator")
            ),
        )
        settlements = list(cur.fetchall())
        if formal:
            for source, ticket_id, _, day in page:
                if (source, ticket_id) in records and day:
                    records[source, ticket_id]["recommendation_date"] = day.isoformat()
    return {
        "records": [
            (row[0], records[(row[0], row[1])]) for row in page if (row[0], row[1]) in records
        ],
        "settlements": settlements,
        "summary": summary,
        "byOwner": by_owner,
        "nextCursor": _encode_cursor(page[-1]) if has_more and page else None,
    }


def recommendation_ticket_days(conn, match_id):
    with conn.cursor() as cur:
        cur.execute(
            f"""WITH formal AS ({_RECOMMENDATIONS})
                SELECT DISTINCT f.purchase_date FROM formal f
                JOIN simulation_ticket_items i ON i.ticket_id = f.id
                WHERE i.match_id = %s ORDER BY f.purchase_date DESC""",
            (match_id,),
        )
        return [row[0] for row in cur.fetchall()]


def read_match_recommendation_counts(conn, day, match_id: int) -> tuple[int, int]:
    """Use exactly the same formal tickets and day as the recommendation archive."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH formal AS ({_RECOMMENDATIONS})
            SELECT count(*), count(*) FILTER (WHERE EXISTS (
                SELECT 1 FROM simulation_ticket_items i
                WHERE i.ticket_id = f.id AND i.match_id = %s
            ))
            FROM formal f WHERE f.purchase_date = %s
            """,
            (match_id, day),
        )
        total, included = cur.fetchone()
        return int(total), int(included)


def read_recommendation_quality(conn, day) -> list[dict]:
    """Count distinct settled picks, even when a selection appears on several tickets."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH formal AS ({_RECOMMENDATIONS}), outcomes AS (
                SELECT mv.model_name, i.match_id, i.play_type, leg->>'option_code' AS pick,
                       CASE WHEN i.play_type = 'rqspf' THEN
                           CASE WHEN jsonb_typeof(leg->'handicap') = 'number'
                                THEN (leg->>'handicap')::numeric ELSE odds.handicap END END AS line,
                       leg->'is_won' = 'true'::jsonb AS hit,
                       f.purchase_date
                FROM formal f
                JOIN LATERAL (
                    SELECT settlement_detail_json->'items' AS items
                    FROM ticket_settlements WHERE ticket_source = f.source AND ticket_id = f.id
                    ORDER BY id DESC LIMIT 1
                ) s ON TRUE
                CROSS JOIN LATERAL jsonb_array_elements(
                    CASE WHEN jsonb_typeof(s.items) = 'array' THEN s.items ELSE '[]'::jsonb END
                ) leg
                JOIN simulation_ticket_items i ON i.ticket_id = f.id
                  AND i.match_id::text = leg->>'match_id' AND i.play_type = leg->>'play_type'
                  AND i.option_code = COALESCE(leg->>'original_option_code', leg->>'option_code')
                LEFT JOIN model_predictions mp ON mp.id = i.model_prediction_id
                LEFT JOIN model_versions mv ON mv.id = mp.model_version_id
                LEFT JOIN official_odds_snapshots odds ON odds.id = i.odds_snapshot_id
                WHERE (%(day)s::date IS NULL OR f.purchase_date = %(day)s::date)
                  AND leg->>'actual_result' NOT IN ('', 'void')
                  AND leg->>'option_code' <> ''
                  AND COALESCE(leg->>'is_void','false') = 'false'
                  AND jsonb_typeof(leg->'is_won') = 'boolean'
            ), picks AS (
                SELECT model_name, play_type, match_id, pick, line, bool_and(hit) AS hit,
                       min(purchase_date) AS first_day, max(purchase_date) AS last_day
                FROM outcomes WHERE play_type <> 'rqspf' OR line IS NOT NULL
                GROUP BY model_name, play_type, match_id, pick, line
                HAVING bool_and(hit) = bool_or(hit)
            )
            SELECT model_name, play_type, count(DISTINCT match_id), count(*),
                   count(*) FILTER (WHERE hit), min(first_day), max(last_day)
            FROM picks GROUP BY model_name, play_type ORDER BY play_type, 3 DESC, model_name
            """,
            {"day": day},
        )
        return [
            dict(
                modelName=model,
                playType=play,
                matches=matches,
                picks=picks,
                hits=hits,
                firstDate=first,
                lastDate=last,
            )
            for model, play, matches, picks, hits, first, last in cur.fetchall()
        ]
