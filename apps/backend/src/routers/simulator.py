"""Simulator endpoints — 体彩官方投注模拟器 (virtual betting with bankroll)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from apps.backend.src.db import get_db
from apps.backend.src.services.ticket_calculation import BetItemRequest, calculate_ticket
from scripts.real_ticket_storage import create_bankroll_transaction
from scripts.result_codes import normalize_result
from scripts.simulator_calculator import get_available_pass_types
from scripts.simulator_storage import (
    create_simulator_items_batch,
    create_simulator_ticket,
    ensure_simulator_bankroll,
    get_bankroll_summary,
    get_simulator_ticket,
)
from scripts.sporttery_sales import (
    LIVE_STATUS_MAX_AGE,
    SportterySalesWindow,
    fixture_quote_identity_sql,
    fresh_official_quote_sql,
    get_sporttery_sales_window,
    live_match_quote_sql,
    live_match_sale_sql,
)

router = APIRouter(tags=["simulator"])

POOL_PLAY_TYPES = {
    "HAD": "spf",
    "HHAD": "rqspf",
    "TTG": "zjq",
    "CRS": "bf",
    "HAFU": "bqc",
}
PLAY_TYPE_ALIASES = {"total_goals": "zjq", "score": "bf", "half_full": "bqc"}
_LIVE_MATCH_SALE = live_match_sale_sql("%(now)s", "%(status_since)s", "%(utc_now)s")


def _live_sales_params(window: SportterySalesWindow) -> dict[str, datetime]:
    utc_now = window.current_time.astimezone(UTC).replace(tzinfo=None)
    return {
        "now": window.current_time.replace(tzinfo=None),
        "utc_now": utc_now,
        "status_since": utc_now - LIVE_STATUS_MAX_AGE,
    }


def _load_live_odds(
    cur: Any, match_ids: list[int], window: SportterySalesWindow, *, lock_matches: bool = False
) -> list[tuple]:
    """Read the latest quote for each option before filtering to eligible quotes."""
    cur.execute(
        f"""
        SELECT m.id, s.play_type, s.option_code, s.option_name,
               s.sp_value, s.handicap, s.is_single_allowed
        FROM official_matches m
        CROSS JOIN LATERAL (
            SELECT DISTINCT ON (odds.play_type, odds.option_code)
                   odds.play_type, odds.option_code, odds.option_name,
                   odds.sp_value, odds.handicap, odds.is_single_allowed, odds.is_open,
                   odds.snapshot_time, odds.raw_json
            FROM official_odds_snapshots odds
            WHERE odds.match_id = m.id
              AND ({fresh_official_quote_sql("odds", "%(now)s")})
            ORDER BY odds.play_type, odds.option_code, odds.snapshot_time DESC, odds.id DESC
        ) s
        WHERE m.id = ANY(%(match_ids)s) AND ({_LIVE_MATCH_SALE})
          AND ({live_match_quote_sql("s", "%(now)s")})
        ORDER BY m.id, s.play_type, s.option_code
        {"FOR SHARE OF m" if lock_matches else ""}
        """,
        {"match_ids": match_ids, **_live_sales_params(window)},
    )
    return cur.fetchall()


def _selection_key(match_id: int, play: str, option: str, price: float, handicap: float | None):
    play = PLAY_TYPE_ALIASES.get(play, play)
    return (
        match_id,
        play,
        normalize_result(play, option),
        price,
        handicap if play == "rqspf" else None,
    )


def _require_live_selections(conn: Any, items: list[dict], window: SportterySalesWindow) -> None:
    with conn.cursor() as cur:
        rows = _load_live_odds(
            cur, sorted({item["match_id"] for item in items}), window, lock_matches=True
        )
    available = {
        _selection_key(
            mid, play, option, float(price), float(handicap) if handicap is not None else None
        )
        for mid, play, option, _, price, handicap, _ in rows
    }
    for item in items:
        key = _selection_key(
            item["match_id"],
            item["play_type"],
            item["option_code"],
            item["sp_value"],
            item["handicap"],
        )
        if key not in available:
            raise HTTPException(
                status_code=409,
                detail=f"比赛 {item['match_id']} 已停售、选项不可售或赔率已变动，请刷新后重新选择",
            )


def _pool_capabilities(raw_json: dict | None) -> dict[str, dict[str, bool]]:
    capabilities: dict[str, dict[str, bool]] = {}
    for pool in (raw_json or {}).get("poolList", []):
        play_type = POOL_PLAY_TYPES.get(pool.get("poolCode", ""))
        if not play_type:
            continue
        capabilities[play_type] = {
            "single": any(
                pool.get(field, 0) == 1
                for field in ("single", "bettingSingle", "cbtSingle", "intSingle")
            ),
            "pass": any(
                pool.get(field, 0) == 1
                for field in ("allUp", "bettingAllup", "cbtAllUp", "intAllUp")
            ),
        }
    return capabilities


# ---- Request models ----


class CalculateRequest(BaseModel):
    items: list[BetItemRequest]
    pass_type: str = "single"
    multiple: int = 1


class SubmitTicketRequest(CalculateRequest):
    play_type: str = "spf"
    notes: str = ""


# ---- Match browsing ----


@router.get("/api/simulator/matches")
def list_matches(
    date: str | None = Query(None, description="Business date (YYYY-MM-DD), optional"),
    league_name: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    """List sellable matches when open and preview upcoming fixtures during rest."""
    sales_window = get_sporttery_sales_window()
    local_now = sales_window.current_time.replace(tzinfo=None)
    with get_db() as conn:
        with conn.cursor() as cur:
            params: dict = {
                "limit": limit,
                "now": local_now,
            }
            if sales_window.is_open:
                where_parts = [_LIVE_MATCH_SALE]
                params.update(_live_sales_params(sales_window))
            else:
                where_parts = [
                    "LOWER(COALESCE(m.match_status, '')) IN ('scheduled', 'selling', 'not_started')",
                    "m.kickoff_time > %(now)s",
                    "m.sale_status IN ('selling', 'not_started', 'paused')",
                ]

            if date:
                where_parts.append("m.business_date = %(date)s")
                params["date"] = date

            if league_name:
                where_parts.append("m.league_name = %(league_name)s")
                params["league_name"] = league_name

            where_clause = " AND ".join(where_parts)

            sql_matches = f"""
                SELECT m.id, m.business_date, m.league_name,
                       m.home_team_name, m.away_team_name,
                       m.kickoff_time, m.match_status,
                       COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text) AS match_num_str,
                       m.raw_json, m.sale_stop_time IS NULL AS cutoff_missing
                FROM official_matches m
                WHERE {where_clause}
                ORDER BY m.kickoff_time ASC
                LIMIT %(limit)s
            """
            cur.execute(sql_matches, params)
            match_rows = cur.fetchall()

            if not match_rows:
                return {"matches": [], "total": 0, "sales_window": sales_window.as_dict()}

            match_ids = [r[0] for r in match_rows]

            if sales_window.is_open:
                odds_rows = _load_live_odds(cur, match_ids, sales_window)
            else:
                # Preview quotes may be older, with evidence tying them to this fixture.
                cur.execute(
                    f"""
                    SELECT DISTINCT ON (s.match_id, s.play_type, s.option_code)
                        s.match_id, s.play_type, s.option_code, s.option_name,
                        s.sp_value, s.handicap, s.is_single_allowed
                    FROM official_odds_snapshots s
                    JOIN official_matches m ON m.id = s.match_id
                    WHERE s.match_id = ANY(%(match_ids)s)
                      AND s.is_open = true
                      AND s.snapshot_time <= LEAST(%(now)s, m.sale_stop_time)
                      AND ({fixture_quote_identity_sql("s")})
                    ORDER BY s.match_id, s.play_type, s.option_code, s.snapshot_time DESC, s.id DESC
                    """,
                    {"match_ids": match_ids, "now": local_now},
                )
                odds_rows = cur.fetchall()

    # Build response — group odds by match and play_type
    matches_map: dict[int, dict] = {}
    matches_with_odds = {row[0] for row in odds_rows}
    for mr in match_rows:
        if sales_window.is_open and mr[9] and mr[0] not in matches_with_odds:
            continue
        capabilities = _pool_capabilities(
            mr[8] if len(mr) > 8 and isinstance(mr[8], dict) else None
        )
        matches_map[mr[0]] = {
            "match_id": mr[0],
            "business_date": str(mr[1]),
            "league_name": mr[2],
            "home_team_name": mr[3],
            "away_team_name": mr[4],
            "kickoff_time": mr[5].isoformat() if hasattr(mr[5], "isoformat") else str(mr[5]),
            "match_status": mr[6],
            "match_num_str": mr[7] if len(mr) > 7 else "",
            "_pool_capabilities": capabilities,
            "odds": {},
        }

    # Pre-fill empty odds groups for all 5 play types
    for mid in matches_map:
        capabilities = matches_map[mid]["_pool_capabilities"]
        matches_map[mid]["odds"] = {
            "spf": {
                "is_single_allowed": capabilities.get("spf", {}).get("single", False),
                "is_pass_allowed": capabilities.get("spf", {}).get("pass", False),
                "options": [],
            },
            "rqspf": {
                "handicap": None,
                "is_single_allowed": capabilities.get("rqspf", {}).get("single", False),
                "is_pass_allowed": capabilities.get("rqspf", {}).get("pass", False),
                "options": [],
            },
            "zjq": {
                "is_single_allowed": capabilities.get("zjq", {}).get("single", False),
                "is_pass_allowed": capabilities.get("zjq", {}).get("pass", False),
                "options": [],
            },
            "bf": {
                "is_single_allowed": capabilities.get("bf", {}).get("single", False),
                "is_pass_allowed": capabilities.get("bf", {}).get("pass", False),
                "options": [],
            },
            "bqc": {
                "is_single_allowed": capabilities.get("bqc", {}).get("single", False),
                "is_pass_allowed": capabilities.get("bqc", {}).get("pass", False),
                "options": [],
            },
        }

    for orow in odds_rows:
        mid = orow[0]
        play_type = PLAY_TYPE_ALIASES.get(orow[1], orow[1])
        option_code = orow[2]
        option_name = orow[3]
        sp_value = float(orow[4]) if orow[4] else 0.0
        handicap = float(orow[5]) if orow[5] else None
        is_single = orow[6] if len(orow) > 6 else False

        if mid not in matches_map:
            continue

        odds = matches_map[mid]["odds"]
        if play_type == "spf":
            odds["spf"]["is_single_allowed"] = odds["spf"]["is_single_allowed"] or is_single
            odds["spf"]["options"].append(
                {
                    "option_code": option_code,
                    "option_name": option_name,
                    "sp_value": sp_value,
                }
            )
        elif play_type == "rqspf":
            if handicap is not None:
                odds["rqspf"]["handicap"] = handicap
            odds["rqspf"]["is_single_allowed"] = odds["rqspf"]["is_single_allowed"] or is_single
            odds["rqspf"]["options"].append(
                {
                    "option_code": option_code,
                    "option_name": option_name,
                    "sp_value": sp_value,
                }
            )
        elif play_type == "zjq":
            odds["zjq"]["is_single_allowed"] = odds["zjq"]["is_single_allowed"] or is_single
            odds["zjq"]["options"].append(
                {
                    "option_code": option_code,
                    "option_name": option_name,
                    "sp_value": sp_value,
                }
            )
        elif play_type == "bf":
            odds["bf"]["is_single_allowed"] = odds["bf"]["is_single_allowed"] or is_single
            odds["bf"]["options"].append(
                {
                    "option_code": option_code,
                    "option_name": option_name,
                    "sp_value": sp_value,
                }
            )
        elif play_type == "bqc":
            odds["bqc"]["is_single_allowed"] = odds["bqc"]["is_single_allowed"] or is_single
            odds["bqc"]["options"].append(
                {
                    "option_code": option_code,
                    "option_name": option_name,
                    "sp_value": sp_value,
                }
            )

    # Sort options for each play type (SPF: 3→1→0, ZJQ: 0→7+, BF: by code, BQC: 33→00)
    for m in matches_map.values():
        m.pop("_pool_capabilities", None)
        for pt in m["odds"]:
            opts = m["odds"][pt].get("options", [])
            if pt == "spf" or pt == "rqspf":
                order = {"3": 0, "h": 0, "1": 1, "d": 1, "0": 2, "a": 2}
                opts.sort(key=lambda o: order.get(o["option_code"], 99))
            elif pt == "zjq":
                order = {"0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7+": 7}
                opts.sort(key=lambda o: order.get(o["option_code"], 99))
            elif pt == "bqc":
                order = {
                    "33": 0,
                    "31": 1,
                    "30": 2,
                    "13": 3,
                    "11": 4,
                    "10": 5,
                    "03": 6,
                    "01": 7,
                    "00": 8,
                }
                opts.sort(key=lambda o: order.get(o["option_code"], 99))

    result = sorted(matches_map.values(), key=lambda m: m["kickoff_time"])
    return {
        "matches": result,
        "total": len(result),
        "sales_window": sales_window.as_dict(),
    }


# ---- Calculation ----


@router.post("/api/simulator/calculate")
def calculate(req: CalculateRequest):
    """Calculate bet count, total cost, and max prize without submitting."""
    items = [item.model_dump() for item in req.items]

    result = calculate_ticket(items, req.pass_type, req.multiple)
    # Add available pass types for the frontend dropdown
    result["available_pass_types"] = get_available_pass_types(items)

    return result


# ---- Ticket CRUD ----


@router.post("/api/simulator/tickets")
def submit_ticket(req: SubmitTicketRequest):
    """Submit a simulated bet: validate, deduct bankroll, store ticket."""
    sales_window = get_sporttery_sales_window()
    if not sales_window.is_open:
        raise HTTPException(status_code=409, detail=sales_window.message)

    items = [item.model_dump() for item in req.items]

    calc = calculate_ticket(items, req.pass_type, req.multiple)
    total_cost = calc["total_cost"]

    with get_db() as conn, conn:
        balance = ensure_simulator_bankroll(conn)
        sales_window = get_sporttery_sales_window()
        if not sales_window.is_open:
            raise HTTPException(status_code=409, detail=sales_window.message)
        _require_live_selections(conn, items, sales_window)

        if balance < total_cost:
            raise HTTPException(
                status_code=400,
                detail=f"虚拟余额不足！当前余额 ¥{balance:,.2f}，需要 ¥{total_cost:,.2f}",
            )

        # Determine overall play_type
        play_types: set[str] = {it.get("play_type", "spf") for it in items}
        overall_play_type = req.play_type if len(play_types) == 1 else "hhgg"

        # Create ticket
        ticket_id = create_simulator_ticket(
            conn,
            {
                "play_type": overall_play_type,
                "pass_type": req.pass_type,
                "multiple": req.multiple,
                "total_cost": total_cost,
                "bet_count": calc["bet_count"],
                "max_prize": calc["max_prize"],
                "match_count": len({item.get("match_id") for item in items}),
                "status": "pending",
                "notes": req.notes,
            },
        )

        if not ticket_id:
            raise HTTPException(status_code=500, detail="创建票单失败")

        # Create items
        item_ids = create_simulator_items_batch(conn, ticket_id, items)
        if len(item_ids) != len(items):
            raise HTTPException(status_code=500, detail="保存票项失败")

        # Deduct bankroll (negative amount = deduction)
        transaction_id = create_bankroll_transaction(
            conn,
            {
                "account_type": "simulator",
                "transaction_type": "stake",
                "amount": -total_cost,
                "related_ticket_id": ticket_id,
                "remark": f"模拟投注 #{ticket_id} ({req.pass_type} {req.multiple}倍)",
            },
            commit=False,
        )
        if transaction_id is None:
            raise HTTPException(status_code=500, detail="虚拟扣款失败")

        ticket = get_simulator_ticket(conn, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=500, detail="读取票单失败")

    return {"status": "ok", "ticket": ticket}


@router.delete("/api/simulator/tickets/{ticket_id}")
def cancel_ticket(ticket_id: int):
    """Cancel a pending simulator ticket and refund bankroll."""
    with get_db() as conn, conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, total_cost FROM simulator_tickets WHERE id = %s FOR UPDATE",
                (ticket_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="票单不存在")
            if row[0] != "pending":
                raise HTTPException(status_code=400, detail="只能取消待结算的票单")
            cur.execute(
                "SELECT 1 FROM ticket_settlements WHERE ticket_source='simulator' AND ticket_id=%s",
                (ticket_id,),
            )
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="票单已有结算记录")
            total_cost = float(row[1])
            cur.execute("DELETE FROM simulator_tickets WHERE id = %s", (ticket_id,))
            refund = create_bankroll_transaction(
                conn,
                {
                    "account_type": "simulator",
                    "transaction_type": "refund",
                    "amount": total_cost,
                    "related_ticket_id": ticket_id,
                    "remark": f"取消模拟投注 #{ticket_id}（退款）",
                },
                commit=False,
            )
            if refund is None:
                raise HTTPException(status_code=500, detail="虚拟退款失败")

    return {"status": "ok", "refunded": total_cost}


# ---- Bankroll ----


@router.get("/api/simulator/bankroll")
def bankroll_summary():
    """Get simulator bankroll summary."""
    with get_db() as conn:
        return get_bankroll_summary(conn)
