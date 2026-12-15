"""Audit the exact prediction, price and feature references on recent simulated tickets."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from apps.backend.src.db import get_db
from scripts.agents.task_queue import finish_tracked_job, start_tracked_job
from scripts.business_time import business_now, utc_now_iso
from scripts.result_codes import odds_option_sql, recorded_handicap_matches_sql


def _now(value: datetime | None = None) -> str:
    return utc_now_iso(value)


def _run_impl(dry_run: bool = False) -> dict[str, Any]:
    # A ticket may reprice the prediction. Check the purchased option, not quote ID equality.
    query = f"""
        WITH checked AS (
            SELECT t.id AS ticket_id, i.id AS item_id, t.budget_plan_id,
                   i.odds_snapshot_id, i.model_prediction_id AS prediction_id,
                   p.model_version_id, p.feature_snapshot_id, v.id IS NOT NULL AS version_exists,
                   COALESCE(v.is_active, false) AS version_active,
                   o.snapshot_time, p.predict_time, f.snapshot_time AS feature_time,
                   CASE
                     WHEN i.odds_snapshot_id IS NULL THEN 'odds_snapshot'
                     WHEN o.snapshot_time IS NULL OR o.match_id <> i.match_id
                       OR o.play_type <> i.play_type
                       OR o.option_code IS DISTINCT FROM {odds_option_sql("i.play_type", "i.option_code")}
                       OR o.sp_value IS DISTINCT FROM i.sp_value THEN 'odds_snapshot_invalid'
                     WHEN i.model_prediction_id IS NULL THEN 'model_prediction'
                     WHEN p.id IS NULL OR p.match_id <> i.match_id OR p.play_type <> i.play_type
                       OR p.option_code <> i.option_code THEN 'model_prediction_invalid'
                     WHEN p.play_type='rqspf' AND (bound.id IS NULL OR o.handicap IS NULL
                       OR o.handicap IS DISTINCT FROM bound.handicap) THEN 'handicap_invalid'
                     WHEN v.id IS NULL THEN 'model_version_invalid'
                     WHEN f.snapshot_time IS NULL OR f.match_id <> i.match_id
                       OR f.snapshot_time > p.predict_time
                       OR i.feature_snapshot_id <> p.feature_snapshot_id THEN 'feature_snapshot_invalid'
                   END AS broken_link_at
            FROM simulation_ticket_items i JOIN simulation_tickets t ON t.id=i.ticket_id
            LEFT JOIN official_odds_snapshots o ON o.id=i.odds_snapshot_id
            LEFT JOIN model_predictions p ON p.id=i.model_prediction_id
            LEFT JOIN official_odds_snapshots bound ON p.play_type='rqspf' AND bound.id=p.odds_snapshot_id
              AND bound.match_id=p.match_id AND bound.play_type=p.play_type
              AND bound.snapshot_time <= p.predict_time AND ({recorded_handicap_matches_sql("p", "bound")})
            LEFT JOIN model_versions v ON v.id=p.model_version_id
            LEFT JOIN match_feature_snapshots f ON f.id=p.feature_snapshot_id
            WHERE t.created_at >= CURRENT_DATE - INTERVAL '7 days'
            ORDER BY t.created_at DESC, i.id DESC LIMIT 500
        )
    """
    if dry_run:
        query += "SELECT ticket_id, broken_link_at FROM checked"
    else:
        # Legacy is_current stores existence. Retired versions remain valid historical evidence.
        query += """
            INSERT INTO evidence_chain_audit_logs (
                audit_time, ticket_id, odds_snapshot_id, model_version_id, feature_snapshot_id,
                prediction_id, chain_complete, broken_link_at, chain_details,
                odds_snapshot_age_seconds, feature_snapshot_age_seconds, model_version_is_current
            )
            SELECT %s, ticket_id, odds_snapshot_id, model_version_id, feature_snapshot_id,
                   prediction_id, broken_link_at IS NULL, broken_link_at,
                   jsonb_build_object('ticket_id',ticket_id,'item_id',item_id,'batch_id',budget_plan_id,
                       'odds_snapshot_id',odds_snapshot_id,'model_prediction_id',prediction_id,
                       'model_version_id',model_version_id,'feature_snapshot_id',feature_snapshot_id,
                       'model_version_exists',version_exists,'model_version_is_active',version_active),
                   trunc(extract(epoch FROM (%s::timestamp - snapshot_time)))::int,
                   trunc(extract(epoch FROM (predict_time - feature_time)))::int, version_exists
            FROM checked RETURNING ticket_id, broken_link_at
        """
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(query, () if dry_run else (_now(), business_now().replace(tzinfo=None)))
            rows = cur.fetchall()
        if not dry_run:
            conn.commit()
    if not rows:
        return {
            "status": "ok",
            "total_audited": 0,
            "complete": 0,
            "broken": 0,
            "note": "no recent ticket items to audit",
        }
    details = [{"ticket_id": ticket, "broken_link": link} for ticket, link in rows if link]
    complete = len(rows) - len(details)
    return {
        "status": "dry_run" if dry_run else "ok",
        "total_audited": len(rows),
        "complete_chains": complete,
        "broken_chains": len(details),
        "completeness_rate": round(complete / len(rows), 4),
        "broken_details": details[:10],
    }


def run(dry_run: bool = False) -> dict[str, Any]:
    """Validate evidence chains and persist its QA execution record."""
    run_id = start_tracked_job("evidence_chain_validation", "qa_agent", {"dry_run": dry_run})
    try:
        result = _run_impl(dry_run=dry_run)
        finish_tracked_job(run_id, result.get("status", "completed"), {"result": result})
        return result
    except Exception as exc:
        finish_tracked_job(run_id, "failed", error=str(exc))
        raise


if __name__ == "__main__":
    import sys

    dry = "--dry-run" in sys.argv
    result = run(dry_run=dry)
    print(result)
