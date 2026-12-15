"""Real tickets, settlements and reviews endpoints (Stage 5)."""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime as _dt
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from PIL import Image

from apps.backend.src.db import get_db
from apps.backend.src.services.match_review import build_match_review_cards
from scripts.ocr_ticket_parser import (
    TicketParseResult,
    process_ticket_image,
    result_to_dict,
)
from scripts.real_ticket_storage import (
    TicketInputError,
    create_real_ticket_with_items,
    get_settlement_summary,
    get_settlements_by_date,
    list_real_ticket_items,
)
from scripts.real_ticket_storage import (
    delete_real_ticket as _delete_ticket,
)
from scripts.real_ticket_storage import (
    get_daily_review as _get_daily_review,
)
from scripts.real_ticket_storage import (
    get_play_type_win_rate as _get_play_type_win_rate,
)
from scripts.real_ticket_storage import (
    get_real_ticket as _get_ticket,
)
from scripts.real_ticket_storage import (
    list_daily_reviews as _list_daily_reviews,
)
from scripts.real_ticket_storage import (
    list_monthly_reviews as _list_monthly_reviews,
)
from scripts.real_ticket_storage import (
    list_real_tickets as _list_tickets,
)
from scripts.real_ticket_storage import (
    list_weekly_reviews as _list_weekly_reviews,
)
from scripts.real_ticket_storage import (
    update_real_ticket as _update_ticket,
)

router = APIRouter(tags=["tickets"])
logger = logging.getLogger(__name__)

UPLOAD_ROOT = Path(os.getenv("FQP_UPLOAD_DIR", "data/uploads")).resolve()
_UPLOAD_IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


def _detected_image_type(contents: bytes) -> str | None:
    try:
        with Image.open(BytesIO(contents), formats=list(_UPLOAD_IMAGE_TYPES)) as image:
            content_type = _UPLOAD_IMAGE_TYPES.get(image.format or "")
            image.verify()
            return content_type
    except OSError, SyntaxError, Image.DecompressionBombError:
        return None


def _safe_upload_name(filename: str | None, suffix: str) -> str:
    stem = Path(filename or "ticket.jpg").stem
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._") or "ticket"
    timestamp = _dt.now().strftime("%Y%m%d%H%M%S%f")
    return f"{timestamp}_{safe_stem}{suffix}"


def _save_ticket_upload(filename: str | None, contents: bytes, image_type: str) -> tuple[Path, str]:
    ticket_dir = UPLOAD_ROOT / "tickets"
    ticket_dir.mkdir(parents=True, exist_ok=True)
    suffix = "." + image_type.removeprefix("image/")
    path = ticket_dir / _safe_upload_name(filename, suffix)
    path.write_bytes(contents)
    return path, f"/uploads/tickets/{path.name}"


@router.get("/api/real-tickets")
def list_real_tickets(
    status: str | None = Query(None),
    limit: int = Query(20),
):
    """List real tickets, optionally filtered by settlement_status."""
    with get_db() as conn:
        tickets = _list_tickets(conn, status=status, limit=limit)
    return {"tickets": tickets, "total": len(tickets)}


@router.post("/api/real-tickets")
def create_real_ticket(body: dict):
    """Create a real ticket with items. Manual entry (no OCR).

    Body: {"ticket": {...}, "items": [{...}, ...]}
    """
    with get_db() as conn:
        try:
            ticket_id, item_ids = create_real_ticket_with_items(
                conn, body.get("ticket", {}), body.get("items", [])
            )
        except TicketInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "ok", "ticket_id": ticket_id, "item_count": len(item_ids)}


@router.get("/api/real-tickets/{ticket_id}")
def get_real_ticket(ticket_id: int):
    """Get a single real ticket with its items."""
    with get_db() as conn:
        ticket = _get_ticket(conn, ticket_id)
        if not ticket:
            return {"status": "error", "error": "not found"}
        items = list_real_ticket_items(conn, ticket_id)
    return {"ticket": ticket, "items": items}


@router.put("/api/real-tickets/{ticket_id}")
def update_real_ticket(ticket_id: int, body: dict):
    """Update a real ticket (link to simulation, change status, etc.)."""
    with get_db() as conn:
        try:
            ok = _update_ticket(conn, ticket_id, body)
        except TicketInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "ok" if ok else "error"}


@router.delete("/api/real-tickets/{ticket_id}")
def delete_real_ticket(ticket_id: int):
    """Delete a real ticket and its items."""
    with get_db() as conn:
        ok = _delete_ticket(conn, ticket_id)
    return {"status": "ok" if ok else "error"}


@router.get("/api/settlements")
def list_settlements(
    date: str | None = Query(None),
    source: str | None = Query(None),
    limit: int = Query(50),
):
    """List ticket settlements, optionally filtered by date and source."""
    with get_db() as conn:
        d = date or _dt.now().strftime("%Y-%m-%d")
        settlements = get_settlements_by_date(conn, d, source)
    return {"settlements": settlements, "total": len(settlements)}


@router.get("/api/settlements/summary")
def settlement_summary(date: str = Query(...)):
    """Get settlement summary for a specific date."""
    with get_db() as conn:
        summary = get_settlement_summary(conn, date)
    return summary


@router.get("/api/reviews/daily")
def list_daily_reviews(limit: int = Query(30)):
    """List daily reviews, newest first."""
    with get_db() as conn:
        reviews = _list_daily_reviews(conn, limit=limit)
    return {"reviews": reviews, "total": len(reviews)}


@router.get("/api/reviews/daily/{date}")
def get_daily_review(date: str):
    """Get a specific daily review by date (YYYY-MM-DD)."""
    with get_db() as conn:
        review = _get_daily_review(conn, date)
    if not review:
        return {"status": "not_found"}
    return review


@router.get("/api/reviews/match-cards")
def list_match_review_cards(date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$")):
    """Return read-only completed-match cards for one official business date."""
    with get_db() as conn:
        cards = build_match_review_cards(conn, date)
    return {"date": date, "cards": cards, "total": len(cards)}


@router.get("/api/reviews/play-type-winrate")
def get_play_type_winrate(days: int = Query(30)):
    """Get daily selection hit rates per play type from settled real tickets.

    Returns a list of {settle_date, play_type, total, wins, win_rate}
    ordered by date ASC, suitable for a line chart.
    """
    with get_db() as conn:
        rows = _get_play_type_win_rate(conn, days=days)
    return {"status": "ok", "data": rows}


@router.get("/api/reviews/weekly")
def list_weekly_reviews(limit: int = Query(12)):
    """List weekly reviews, newest first."""
    with get_db() as conn:
        reviews = _list_weekly_reviews(conn, limit=limit)
    return {"reviews": reviews, "total": len(reviews)}


@router.get("/api/reviews/monthly")
def list_monthly_reviews(limit: int = Query(12)):
    """List monthly reviews, newest first."""
    with get_db() as conn:
        reviews = _list_monthly_reviews(conn, limit=limit)
    return {"reviews": reviews, "total": len(reviews)}


# ---------------------------------------------------------------------------
# OCR ticket upload (Phase 8)
# ---------------------------------------------------------------------------


@router.post("/api/real-tickets/upload")
@router.post("/api/tickets/ocr")
def ocr_ticket_image(file: UploadFile = File(...)):  # noqa: B008
    """保存实票照片，返回图片回执及可供核对的 OCR 结果。

    支持格式：PNG、JPG、JPEG、WEBP（最大10MB）。
    识别不可用时可凭图片回执手工录入。
    """
    declared_type = "image/jpeg" if file.content_type == "image/jpg" else file.content_type
    if declared_type and declared_type not in _UPLOAD_IMAGE_TYPES.values():
        raise HTTPException(400, f"不支持的文件类型: {file.content_type}。支持: PNG, JPG, WEBP")

    # 校验文件大小
    contents = file.file.read()
    max_size = 10 * 1024 * 1024  # 10MB
    if len(contents) > max_size:
        raise HTTPException(400, f"文件过大 ({len(contents) / 1024 / 1024:.1f}MB)，最大 10MB")
    detected_type = _detected_image_type(contents)
    if detected_type is None:
        raise HTTPException(400, "文件内容不是有效的 PNG、JPG 或 WEBP 图片")
    if declared_type and detected_type != declared_type:
        raise HTTPException(400, "文件内容与声明的图片类型不一致")

    path, ticket_image_url = _save_ticket_upload(file.filename, contents, detected_type)
    try:
        result = process_ticket_image(str(path), engine="auto")
    except RuntimeError as exc:
        logger.warning("Ticket OCR unavailable: %s", exc)
        result = TicketParseResult(warnings=["图片已保存，暂时无法进行 OCR 识别，请手动录入。"])
    return {
        **result_to_dict(result),
        "filename": file.filename,
        "size_bytes": len(contents),
        "ticket_image_url": ticket_image_url,
    }


@router.post("/api/real-tickets/{ticket_id}/confirm")
def confirm_real_ticket(ticket_id: int, body: dict | None = None):
    """Confirm a real ticket after OCR/manual correction."""
    updates = {"confirm_status": "confirmed"}
    if body:
        updates.update(body)
    with get_db() as conn:
        try:
            ok = _update_ticket(conn, ticket_id, updates)
        except TicketInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "ok" if ok else "not_found", "ticket_id": ticket_id}


@router.post("/api/real-tickets/{ticket_id}/settle")
def settle_real_ticket(ticket_id: int, body: dict | None = None):
    """Queue or execute the audited automatic settlement path for a real ticket."""
    status = (body or {}).get("settlement_status", "settled")
    if status not in {"pending", "settled"}:
        raise HTTPException(400, "结算状态只能是 pending 或 settled")
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM real_tickets WHERE id = %s", (ticket_id,))
            if cur.fetchone() is None:
                raise HTTPException(404, "彩票不存在")
        if status == "pending":
            _update_ticket(conn, ticket_id, {"settlement_status": "pending"})
            return {"status": "ok", "ticket_id": ticket_id, "settlement_status": "pending"}

    # Only the idempotent settlement job may write the terminal state and ledger.
    from scripts.jobs.settle_tickets import run as run_settlement

    settlement_result = run_settlement()
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT ticket.settlement_status, settlement.id
            FROM real_tickets ticket
            LEFT JOIN ticket_settlements settlement
              ON settlement.ticket_source = 'real' AND settlement.ticket_id = ticket.id
            WHERE ticket.id = %s
            """,
            (ticket_id,),
        )
        row = cur.fetchone()
    if not row or row[0] != "settled" or row[1] is None:
        raise HTTPException(409, "官方赛果尚未齐全，彩票已保留在待结算队列")
    return {
        "status": "ok",
        "ticket_id": ticket_id,
        "settlement_status": "settled",
        "settlement_run": settlement_result,
    }
