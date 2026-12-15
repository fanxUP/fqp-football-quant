"""Unified betting center aggregation endpoints.

Combines simulator, real-ticket and Agent records in one ledger.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from apps.backend.src.db import get_db
from apps.backend.src.services.ticket_calculation import BetItemRequest
from apps.backend.src.services.ticket_calculation import (
    calculate_ticket as _calculate_multi_pass_ticket,
)
from scripts.betting_ledger import read_ledger_page, read_recommendation_quality
from scripts.business_time import business_now
from scripts.real_ticket_storage import (
    TicketInputError,
    create_real_ticket_with_items,
    list_real_tickets,
)
from scripts.simulator_storage import list_simulator_tickets
from scripts.sporttery_sales import get_sporttery_sales_window

router = APIRouter(tags=["betting"])


class BettingTicketItemRequest(BetItemRequest):
    official_match_code: str | None = None


class CreateBettingTicketRequest(BaseModel):
    source: str = Field(..., description="simulator | real-user | real-agent")
    play_type: str = "spf"
    pass_type: str = "single"
    multiple: int = Field(1, ge=1, le=50)
    items: list[BettingTicketItemRequest]
    notes: str = ""
    ticket_no: str | None = None
    store_code: str | None = None
    ticket_image_url: str | None = None
    ocr_status: str | None = None


def _date_key(value: str | None) -> str:
    if not value:
        return "未归档"
    return value[:10]


def _settlement_status(status: str | None) -> str:
    if status in {"settled", "won", "lost"}:
        return str(status)
    if status in {"pending", "generated", "activated", "purchased"}:
        return "pending"
    return "cancelled"


def _ticket_number(value: str | None, purchase_date: str, legacy_id: int) -> str:
    """Return the persistent ledger number, with a migration-safe fallback."""
    if value:
        return value
    compact_date = purchase_date.replace("-", "") if purchase_date != "未归档" else "00000000"
    return f"{compact_date}{legacy_id:03d}"


def _map_simulator_ticket(ticket: dict) -> dict:
    stake = float(ticket.get("total_cost") or 0)
    purchase_date = _date_key(ticket.get("created_at"))
    legacy_id = int(ticket.get("id") or 0)
    return {
        "ticketUid": f"simulator:{ticket.get('id')}",
        "ticketNumber": _ticket_number(ticket.get("ledger_ticket_no"), purchase_date, legacy_id),
        "legacyId": ticket.get("id"),
        "owner": "me",
        "kind": "simulation",
        "source": "manual",
        "status": _settlement_status(ticket.get("status")),
        "date": purchase_date,
        "createdAt": ticket.get("created_at"),
        "title": f"模拟票 #{ticket.get('id')}",
        "playType": ticket.get("play_type") or "spf",
        "passType": ticket.get("pass_type") or "single",
        "multiple": int(ticket.get("multiple") or 1),
        "betCount": int(ticket.get("bet_count") or 0),
        "matchCount": int(ticket.get("match_count") or 0),
        "stake": stake,
        "maxPrize": float(ticket.get("max_prize") or 0),
        "settledAmount": None,
        "profitLoss": None,
        "roi": None,
        "itemCount": int(ticket.get("item_count") or 0),
        "notes": ticket.get("notes") or "",
        "route": f"/simulator/history/{ticket.get('id')}",
    }


def _map_real_ticket(ticket: dict) -> dict:
    source_type = ticket.get("source_type") or ""
    owner = "agent" if source_type in {"agent", "agent_real"} else "me"
    stake = float(ticket.get("total_amount") or 0)
    purchase_date = _date_key(ticket.get("purchase_time") or ticket.get("created_at"))
    legacy_id = int(ticket.get("id") or 0)
    return {
        "ticketUid": f"real:{ticket.get('id')}",
        "ticketNumber": _ticket_number(ticket.get("ledger_ticket_no"), purchase_date, legacy_id),
        "legacyId": ticket.get("id"),
        "owner": owner,
        "kind": "real",
        "source": (
            "time_machine"
            if source_type == "time_machine_manual"
            else "ocr"
            if ticket.get("ocr_status") == "recognized"
            else "manual"
        ),
        "status": _settlement_status(ticket.get("settlement_status")),
        "date": purchase_date,
        "createdAt": ticket.get("created_at"),
        "title": (
            f"时光机补录 #{ticket.get('id')}"
            if source_type == "time_machine_manual"
            else f"实票 #{ticket.get('id')}"
        ),
        "playType": "mixed",
        "passType": ticket.get("pass_type") or "single",
        "multiple": int(ticket.get("multiple") or 1),
        "betCount": None,
        "matchCount": int(ticket.get("item_count") or 0),
        "stake": stake,
        "maxPrize": ticket.get("theoretical_max_prize"),
        "settledAmount": None,
        "profitLoss": None,
        "roi": None,
        "itemCount": int(ticket.get("item_count") or 0),
        "route": f"/tickets/{ticket.get('id')}",
        "confirmStatus": ticket.get("confirm_status"),
        "linkedSimulationId": ticket.get("related_simulation_ticket_id"),
    }


def _map_agent_ticket(row: tuple) -> dict:
    ticket_id = row[0]
    stake = float(row[1] or 0)
    purchase_date = _date_key(row[6].isoformat() if row[6] else None)
    return {
        "ticketUid": f"agent:{ticket_id}",
        "ticketNumber": _ticket_number(
            row[12] if len(row) > 12 else None, purchase_date, int(ticket_id)
        ),
        "legacyId": ticket_id,
        "owner": "agent",
        "kind": "simulation",
        "source": "agent_recommendation",
        "status": _settlement_status(row[5]),
        "date": purchase_date,
        "createdAt": row[6].isoformat() if row[6] else None,
        "title": f"Agent 票 #{ticket_id}",
        "playType": "hhgg" if (row[7] or "single") != "single" else (row[8] or "spf"),
        "passType": row[7] or "single",
        "multiple": int(row[10] or 1) if len(row) > 10 else 1,
        "betCount": int(row[11] or 1) if len(row) > 11 else 1,
        "matchCount": int(row[9] or 0),
        "stake": stake,
        "maxPrize": float(row[13]) if len(row) > 13 and row[13] is not None else None,
        "settledAmount": None,
        "profitLoss": None,
        "roi": None,
        "itemCount": int(row[9] or 0),
        "route": "/competition",
        "expectedValue": float(row[2] or 0),
        "strategyPool": row[3],
        "riskLevel": row[4],
    }


def _item_summary(row: tuple) -> dict:
    return {
        "matchId": row[0],
        "matchCode": row[1] or (str(row[0]) if row[0] is not None else "—"),
        "homeTeam": row[2] or "主队未识别",
        "awayTeam": row[3] or "客队未识别",
        "playType": row[4] or "spf",
        "optionCode": row[5] or "",
        "optionName": row[6] or row[5] or "",
        "spValue": _float(row[7]) if row[7] is not None else None,
        "oddsSource": row[8] if len(row) > 8 and row[8] else "official",
    }


def _attach_ticket_items(conn, tickets: list[dict], limit_per_ticket: int | None = 4) -> None:
    """Attach compact match summaries for ledger cards."""
    ids_by_source: dict[str, list[int]] = {"simulator": [], "real": [], "agent": []}
    for ticket in tickets:
        source, _, raw_id = str(ticket.get("ticketUid", "")).partition(":")
        if source in ids_by_source and raw_id.isdigit():
            ids_by_source[source].append(int(raw_id))

    item_map: dict[str, list[dict]] = {ticket["ticketUid"]: [] for ticket in tickets}

    def add_items(source: str, rows: list[tuple]) -> None:
        for row in rows:
            ticket_uid = f"{source}:{row[0]}"
            if ticket_uid not in item_map:
                continue
            if limit_per_ticket is not None and len(item_map[ticket_uid]) >= limit_per_ticket:
                continue
            item = _item_summary(row[1:])
            if source == "real":
                odds_source, snapshot_id, snapshot_time = row[9:]
                item.update(
                    oddsSource=odds_source,
                    oddsSnapshotId=snapshot_id,
                    oddsSnapshotTime=_iso(snapshot_time),
                )
            if source == "agent" and len(row) >= 13:
                item["modelName"] = row[10]
                item["modelProbability"] = float(row[11]) if row[11] is not None else None
                item["handicap"] = float(row[12]) if row[12] is not None else None
            item_map[ticket_uid].append(item)

    with conn.cursor() as cur:
        if ids_by_source["simulator"]:
            cur.execute(
                """
                SELECT sti.ticket_id, sti.match_id,
                       COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text),
                       m.home_team_name, m.away_team_name,
                       sti.play_type, sti.option_code, sti.option_name, sti.sp_value
                FROM simulator_ticket_items sti
                LEFT JOIN official_matches m ON m.id = sti.match_id
                WHERE sti.ticket_id = ANY(%(ids)s)
                ORDER BY sti.ticket_id, sti.id
                """,
                {"ids": ids_by_source["simulator"]},
            )
            add_items("simulator", list(cur.fetchall()))

        if ids_by_source["real"]:
            cur.execute(
                """
                SELECT rti.real_ticket_id, rti.match_id,
                       COALESCE(rti.official_match_code, m.raw_json->>'matchNumStr', m.official_match_code::text),
                       m.home_team_name, m.away_team_name,
                       rti.play_type, rti.option_code, rti.option_name, rti.sp_value,
                       rti.odds_source, rti.odds_snapshot_id, rti.odds_snapshot_time
                FROM real_ticket_items rti
                LEFT JOIN official_matches m ON m.id = rti.match_id
                WHERE rti.real_ticket_id = ANY(%(ids)s)
                ORDER BY rti.real_ticket_id, rti.id
                """,
                {"ids": ids_by_source["real"]},
            )
            add_items("real", list(cur.fetchall()))

        if ids_by_source["agent"]:
            cur.execute(
                """
                SELECT sti.ticket_id, sti.match_id,
                       COALESCE(m.raw_json->>'matchNumStr', m.official_match_code::text),
                       m.home_team_name, m.away_team_name,
                       sti.play_type, sti.option_code, sti.option_name, sti.sp_value, sti.odds_source,
                       mv.model_name, sti.model_probability, odds.handicap
                FROM simulation_ticket_items sti
                LEFT JOIN model_predictions mp ON mp.id = sti.model_prediction_id
                LEFT JOIN model_versions mv ON mv.id = mp.model_version_id
                LEFT JOIN official_odds_snapshots odds ON odds.id = sti.odds_snapshot_id
                LEFT JOIN official_matches m ON m.id = sti.match_id
                WHERE sti.ticket_id = ANY(%(ids)s)
                ORDER BY sti.ticket_id, sti.id
                """,
                {"ids": ids_by_source["agent"]},
            )
            add_items("agent", list(cur.fetchall()))

    for ticket in tickets:
        ticket["items"] = item_map.get(ticket["ticketUid"], [])
        if ticket.get("source") != "agent_recommendation":
            continue
        item_play_types = {str(item.get("playType") or "") for item in ticket["items"]}
        if len(item_play_types) == 1:
            ticket["playType"] = item_play_types.pop()
        elif len(item_play_types) > 1:
            ticket["playType"] = "hhgg"


def _float(value, default: float = 0.0) -> float:
    if value is None:
        return default
    return float(value)


def _iso(value) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _settlement_ticket_uid(ticket_source: str, ticket_id: int) -> str | None:
    if ticket_source == "simulator":
        return f"simulator:{ticket_id}"
    if ticket_source == "simulation":
        return f"agent:{ticket_id}"
    if ticket_source == "real":
        return f"real:{ticket_id}"
    return None


def _apply_settlements(tickets: list[dict], settlement_rows: list[tuple]) -> None:
    """Mutate unified tickets with realized settlement amounts."""
    by_uid = {ticket["ticketUid"]: ticket for ticket in tickets}
    for row in settlement_rows:
        ticket_uid = _settlement_ticket_uid(str(row[0]), int(row[1]))
        if not ticket_uid or ticket_uid not in by_uid:
            continue

        ticket = by_uid[ticket_uid]
        settled_at = _iso(row[2])
        net_prize = _float(row[7])
        profit_loss = _float(row[8])
        roi = _float(row[9])
        ticket["status"] = "settled"
        ticket["settledAmount"] = net_prize
        ticket["profitLoss"] = profit_loss
        ticket["roi"] = roi
        ticket["settledAt"] = settled_at
        ticket["isWon"] = bool(row[3])
        if len(row) > 10:
            _attach_item_results(ticket, row[10])
        if len(row) > 11 and isinstance(row[11], (int, float)) and 0 <= row[11] <= net_prize:
            ticket["refundedStake"] = float(row[11])


def _attach_item_results(ticket: dict, results: list | None) -> None:
    """Use the recorded settlement, including the original code before normalization."""
    indexed = {}
    for result in results if isinstance(results, list) else []:
        if not isinstance(result, dict) or result.get("actual_result") is None:
            continue
        code = result.get("original_option_code", result.get("option_code"))
        key = (str(result.get("match_id")), result.get("play_type"), str(code))
        indexed[key] = result
    for item in ticket.get("items", []):
        key = (str(item["matchId"]), item["playType"], str(item["optionCode"]))
        result = indexed.get(key)
        if result:
            item["actualResult"] = str(result["actual_result"])
            item["hit"] = None if result.get("is_void") else result.get("is_won")
            if result.get("handicap") is not None:
                item["handicap"] = result["handicap"]


def _fetch_recent_settlements(conn, limit: int) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT ticket_source, ticket_id, settle_time, is_won,
                   stake_amount, prize_amount, tax_amount, net_prize,
                   profit_loss, roi
            FROM ticket_settlements
            WHERE ticket_source IN ('simulator', 'simulation', 'real')
            ORDER BY settle_time DESC
            LIMIT %(limit)s
            """,
            {"limit": max(limit * 4, 300)},
        )
        return list(cur.fetchall())


def _fetch_settled_betting_tickets(conn) -> list[dict]:
    """Return realized tickets that still have auditable betting items."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT ts.ticket_source, ts.ticket_id,
                   timezone('Asia/Shanghai', ts.settle_time AT TIME ZONE 'UTC') AS settle_time,
                   ts.is_won,
                   ts.stake_amount, ts.net_prize, ts.profit_loss, ts.roi,
                   rt.source_type, rt.ocr_status,
                   CASE WHEN COUNT(i.play_type) <> COUNT(*) THEN 'unknown'
                        WHEN MIN(i.play_type) = MAX(i.play_type) THEN MIN(i.play_type)
                        ELSE 'mixed' END
            FROM ticket_settlements ts
            LEFT JOIN real_tickets rt
              ON ts.ticket_source = 'real' AND rt.id = ts.ticket_id
            JOIN (
                SELECT 'simulator' AS source, ticket_id, play_type FROM simulator_ticket_items
                UNION ALL
                SELECT 'simulation', ticket_id, play_type FROM simulation_ticket_items
                UNION ALL
                SELECT 'real', real_ticket_id, play_type FROM real_ticket_items
            ) i ON i.source = ts.ticket_source AND i.ticket_id = ts.ticket_id
            GROUP BY ts.id, rt.source_type, rt.ocr_status
            ORDER BY ts.settle_time, ts.id
            """
        )
        rows = cur.fetchall()

    tickets: list[dict] = []
    for row in rows:
        ticket_source = str(row[0])
        ticket_id = int(row[1])
        is_real_agent = ticket_source == "real" and row[8] in {"agent", "agent_real"}
        owner = "agent" if ticket_source == "simulation" or is_real_agent else "me"
        source = "manual"
        if ticket_source == "simulation":
            source = "agent_recommendation"
        elif ticket_source == "real" and row[9] == "recognized":
            source = "ocr"
        settled_at = _iso(row[2])
        tickets.append(
            {
                "ticketUid": _settlement_ticket_uid(ticket_source, ticket_id),
                "owner": owner,
                "kind": "real" if ticket_source == "real" else "simulation",
                "source": source,
                "status": "settled",
                "date": _date_key(settled_at),
                "playType": row[10] if len(row) > 10 else "unknown",
                "stake": _float(row[4]),
                "settledAmount": _float(row[5]),
                "profitLoss": _float(row[6]),
                "roi": _float(row[7]),
                "settledAt": settled_at,
                "isWon": bool(row[3]),
            }
        )
    return tickets


def _merge_result_tickets(current: list[dict], settled: list[dict]) -> list[dict]:
    """Combine current pending tickets with the authoritative settled history."""
    return [ticket for ticket in current if ticket.get("status") == "pending"] + settled


def _empty_result_bucket() -> dict:
    return {
        "ticketCount": 0,
        "stake": 0.0,
        "settledAmount": 0.0,
        "profitLoss": 0.0,
        "settledStake": 0.0,
        "settled": 0,
        "pending": 0,
        "hitCount": 0,
    }


def _add_result_bucket(bucket: dict, ticket: dict) -> None:
    bucket["ticketCount"] += 1
    # 投入在出票时已经发生，不能等到结算后才进入彩票汇总。
    bucket["stake"] += _float(ticket.get("stake"))
    if ticket.get("status") != "settled":
        bucket["pending"] += 1
        return

    profit_loss = _float(ticket.get("profitLoss"))
    settled_amount = _float(ticket.get("settledAmount"))
    bucket["settledAmount"] += settled_amount
    bucket["profitLoss"] += profit_loss
    bucket["settledStake"] += _float(ticket.get("stake"))
    bucket["settled"] += 1
    if profit_loss > 0:
        bucket["hitCount"] += 1


def _round_result_bucket(bucket: dict) -> dict:
    settled_stake = bucket.pop("settledStake")
    profit_loss = _float(bucket.get("profitLoss"))
    return {
        **bucket,
        "stake": round(bucket["stake"], 2),
        "settledAmount": round(bucket["settledAmount"], 2),
        "profitLoss": round(profit_loss, 2),
        "roi": round(profit_loss / settled_stake, 4) if settled_stake else 0.0,
    }


def _build_betting_results(tickets: list[dict]) -> dict:
    by_source: dict[str, dict] = {}
    breakdown: dict[tuple, dict] = {}
    for ticket in tickets:
        owner = ticket.get("owner")
        kind = ticket.get("kind")
        source_key = f"{owner}:{kind}:{ticket.get('source')}"
        _add_result_bucket(by_source.setdefault(source_key, _empty_result_bucket()), ticket)

        if ticket.get("status") != "settled":
            continue

        day = str(ticket.get("settledAt") or ticket.get("date") or "未归档")[:10]
        play = ticket.get("playType") or "unknown"
        group = breakdown.setdefault(
            (day, owner, kind, play),
            {
                "date": day,
                "owner": owner,
                "kind": kind,
                "play": play,
                "count": 0,
                "stake": 0.0,
                "profit": 0.0,
            },
        )
        group["count"] += 1
        group["stake"] = round(group["stake"] + _float(ticket.get("stake")), 2)
        group["profit"] = round(group["profit"] + _float(ticket.get("profitLoss")), 2)

    return {
        "bySource": {key: _round_result_bucket(value) for key, value in by_source.items()},
        "settledByPlay": list(breakdown.values()),
        "updatedAt": _iso(business_now()),
    }


def _dump_items(items: list[BettingTicketItemRequest]) -> list[dict]:
    return [item.model_dump() for item in items]


def _create_real_betting_ticket(conn, req: CreateBettingTicketRequest) -> dict:
    items = _dump_items(req.items)
    calc = _calculate_multi_pass_ticket(items, req.pass_type, req.multiple)

    source_type = "agent" if req.source == "real-agent" else "user_manual"
    ocr_status = req.ocr_status or ("recognized" if req.ticket_image_url else "not_applicable")
    try:
        ticket_id, _ = create_real_ticket_with_items(
            conn,
            {
                "ticket_image_url": req.ticket_image_url,
                "ticket_no": req.ticket_no,
                "store_code": req.store_code,
                "total_amount": calc["total_cost"],
                "multiple": req.multiple,
                "pass_type": calc["pass_type"],
                "theoretical_max_prize": calc["max_prize"],
                "source_type": source_type,
                "ocr_status": ocr_status,
                "confirm_status": "confirmed",
                "settlement_status": "pending",
            },
            items,
        )
    except TicketInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "status": "ok",
        "ticketUid": f"real:{ticket_id}",
        "legacyId": ticket_id,
        "owner": "agent" if req.source == "real-agent" else "me",
        "kind": "real",
        "source": "ocr" if ocr_status == "recognized" else "manual",
        "stake": calc["total_cost"],
        "maxPrize": calc["max_prize"],
        "betCount": calc["bet_count"],
        "route": f"/tickets/{ticket_id}",
    }


@router.post("/api/betting/tickets")
def create_betting_ticket(req: CreateBettingTicketRequest):
    """Create a betting-center ticket.

    Simulator tickets still use the legacy simulator endpoint for bankroll
    deduction. Real-user and real-agent tickets are persisted as real tickets
    and immediately appear in the unified lottery ledger.
    """
    if req.source not in {"simulator", "real-user", "real-agent"}:
        raise HTTPException(
            status_code=400, detail="source must be simulator, real-user, or real-agent"
        )
    if not req.items:
        raise HTTPException(status_code=400, detail="至少需要选择一场比赛")
    if req.source == "simulator":
        raise HTTPException(
            status_code=409, detail="模拟票请继续使用 /api/simulator/tickets 以完成虚拟余额扣款"
        )

    # OCR-confirmed physical tickets are historical records and may be entered
    # at any time. New manual and Agent decisions must respect official hours.
    is_historical_record = bool(req.ticket_image_url) or req.ocr_status == "recognized"
    sales_window = get_sporttery_sales_window()
    if not is_historical_record and not sales_window.is_open:
        raise HTTPException(status_code=409, detail=sales_window.message)

    with get_db() as conn:
        return _create_real_betting_ticket(conn, req)


def _collect_betting_tickets(conn, limit: int) -> list[dict]:
    simulator = [_map_simulator_ticket(t) for t in list_simulator_tickets(conn, limit=limit)]
    real = [_map_real_ticket(t) for t in list_real_tickets(conn, limit=limit)]

    agent: list[dict] = []
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT st.id, st.suggested_stake, st.expected_value,
                   st.strategy_pool, st.risk_level, st.ticket_status,
                   st.created_at, st.pass_type, st.ticket_type,
                   COUNT(sti.id) AS item_count, st.multiple, st.bet_count,
                   st.ledger_ticket_no, st.max_return
            FROM simulation_tickets st
            JOIN simulation_ticket_items sti ON sti.ticket_id = st.id
            WHERE st.ticket_status IN ('generated', 'activated', 'settled')
            GROUP BY st.id
            ORDER BY st.created_at DESC
            LIMIT %(limit)s
            """,
            {"limit": limit},
        )
        agent = [_map_agent_ticket(row) for row in cur.fetchall()]

    tickets = [*simulator, *real, *agent]
    _apply_settlements(tickets, _fetch_recent_settlements(conn, limit))
    _attach_ticket_items(conn, tickets)
    return tickets


@router.get("/api/betting/recommendation-quality")
def recommendation_quality(day: date | None = None):
    with get_db() as conn:
        return {"groups": read_recommendation_quality(conn, day)}


@router.get("/api/betting/tickets")
def list_betting_tickets(
    kind: Literal["simulation", "real", "recommendation"] | None = None,
    owner: str | None = Query(None, pattern="^(me|agent)$"),
    date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    status: str | None = Query(None, pattern="^(pending|settled|won|lost|cancelled)$"),
    limit: int = Query(100, ge=1, le=300),
    cursor: str | None = Query(None, max_length=256),
):
    """Return a filtered page and totals over the entire matching ledger."""
    try:
        if date:
            datetime.strptime(date, "%Y-%m-%d")
        with get_db() as conn:
            page = read_ledger_page(
                conn,
                owner=owner,
                kind=kind,
                date=date,
                status=status,
                limit=limit,
                cursor=cursor,
            )
            tickets = []
            for source, raw in page["records"]:
                if source == "simulator":
                    ticket = _map_simulator_ticket(raw)
                elif source == "real":
                    ticket = _map_real_ticket(raw)
                else:
                    created = (
                        datetime.fromisoformat(raw["created_at"]) if raw.get("created_at") else None
                    )
                    ticket = _map_agent_ticket(
                        (
                            raw["id"],
                            raw.get("suggested_stake"),
                            raw.get("expected_value"),
                            raw.get("strategy_pool"),
                            raw.get("risk_level"),
                            raw.get("ticket_status"),
                            created,
                            raw.get("pass_type"),
                            raw.get("ticket_type"),
                            raw["item_count"],
                            raw.get("multiple"),
                            raw.get("bet_count"),
                            raw.get("ledger_ticket_no"),
                            raw.get("max_return"),
                        )
                    )
                    if raw.get("recommendation_date"):
                        ticket["date"] = raw["recommendation_date"]
                tickets.append(ticket)
            _attach_ticket_items(conn, tickets, None)
            _apply_settlements(tickets, page["settlements"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期或分页游标无效") from exc
    return {
        "tickets": tickets,
        "total": page["summary"]["total"],
        "summary": page["summary"],
        "byOwner": page["byOwner"],
        "nextCursor": page["nextCursor"],
    }


@router.get("/api/betting/results")
def get_betting_results(limit: int = Query(300, ge=1, le=500)):
    """Return P&L, ROI, hit counts, and trend across unified betting sources."""
    with get_db() as conn:
        current = _collect_betting_tickets(conn, limit)
        settled = _fetch_settled_betting_tickets(conn)
    return _build_betting_results(_merge_result_tickets(current, settled))
