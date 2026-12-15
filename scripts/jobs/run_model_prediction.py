"""Model prediction job.

Orchestrates: load odds → run models → write predictions.

Stage 4: runs market_baseline + maher_poisson + dixon_coles for SPF play type.

Odds processing chain:
  market_baseline → simple proportional normalization
  maher_poisson   → Shin margin removal (+FLB correction) → lambda estimation → Poisson matrix
  dixon_coles     → Shin margin removal (+FLB correction) → lambda estimation → DC matrix
"""

from __future__ import annotations

import logging
import math
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from psycopg2.errors import LockNotAvailable

from apps.backend.src.deployment_version import RELEASE_ID
from scripts.agents.task_queue import finish_tracked_job, start_tracked_job
from scripts.business_time import business_now
from scripts.data_contracts import to_utc
from scripts.derived_play_predictions import (
    Distribution,
    PredictionWriter,
    store_derived_play_predictions,
)
from scripts.dixon_coles_model import dixon_coles_matrix
from scripts.elo_model import run_elo_1x2_prediction
from scripts.feature_batch_storage import load_latest_feature_batch_summary
from scripts.feature_schema import FEATURE_COLUMNS, FEATURE_SCHEMA_VERSION
from scripts.feature_storage import load_latest_match_feature_snapshot, store_match_feature_snapshot
from scripts.maher_goal_rate_runtime import (
    MIN_MAHER_MATCHES as _MIN_MAHER_MATCHES,
)
from scripts.maher_goal_rate_runtime import (
    load_trained_goal_rates as _load_trained_goal_rates,
)
from scripts.model_prediction_run_identity import (
    build_model_artifact_identity,
    fingerprint_runtime_sources,
)
from scripts.model_prediction_run_storage import (
    create_prediction_run,
    fail_prediction_run,
    finalize_prediction_run,
    update_prediction_run_manifest,
)
from scripts.model_signal_policy import (
    MODEL_MARKETS,
    supports_market,
)
from scripts.observed_feature_pipeline import BUILDER_VERSION as _OBSERVED_FEATURE_BUILDER_VERSION
from scripts.odds_conversion import (
    fallback_probabilities,
    normalize_probabilities,
)
from scripts.poisson_model import (
    derive_handicap,
    estimate_lambdas_from_odds,
    score_matrix,
)
from scripts.prediction_input_fence import InputUpdateSuperseded, capture_prediction_input_fence
from scripts.prediction_job_execution import EXECUTION_PROTOCOL, prediction_execution
from scripts.prematch_schedule import (
    PredictionTask,
    attach_prediction_tasks,
    complete_prediction_tasks,
    current_official_quote,
    due_prediction_tasks,
    fence_scheduled_match,
)

DEFAULT_RHO = -0.08
logger = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_PREDICTION_SOURCE_PATHS = (
    "scripts/jobs/run_model_prediction.py",
    "apps/backend/src/db.py",
    "apps/backend/src/deployment_version.py",
    "scripts/agents/task_queue.py",
    "scripts/prediction_job_execution.py",
    "scripts/prematch_schedule.py",
    "scripts/business_time.py",
    "scripts/data_contracts.py",
    "scripts/dixon_coles_model.py",
    "scripts/elo_model.py",
    "scripts/feature_batch_storage.py",
    "scripts/feature_schema.py",
    "scripts/feature_storage.py",
    "scripts/maher_goal_rate_runtime.py",
    "scripts/market_metric_validation.py",
    "scripts/model_signal_policy.py",
    "scripts/odds_conversion.py",
    "scripts/poisson_model.py",
    "scripts/model_storage.py",
    "scripts/derived_play_predictions.py",
    "scripts/model_prediction_run_identity.py",
    "scripts/model_prediction_run_storage.py",
    "scripts/model_prediction_run_loader.py",
    "scripts/observed_feature_pipeline.py",
    "scripts/prediction_input_fence.py",
)
MIN_ELO_MATCHES = 5
MIN_MAHER_MATCHES = _MIN_MAHER_MATCHES
# Option code mapping: odds_conversion uses "3"/"1"/"0", snapshots use "h"/"d"/"a"
OPTION_MAP = {"h": "3", "d": "1", "a": "0"}


def _now() -> str:
    return business_now().replace(tzinfo=None).isoformat()


def _latest_feature_snapshot(
    conn: Any, match_id: int, *, as_of: datetime | str
) -> dict[str, Any] | None:
    """Use the same complete snapshot schema as storage and training."""
    return load_latest_match_feature_snapshot(conn, match_id, as_of=as_of)


def _run_feature_inputs(
    conn: Any, match_id: int, predict_time: str
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Bind the legacy snapshot and eligible P104 batch without consuming P104 values."""
    snapshot = _latest_feature_snapshot(conn, match_id, as_of=predict_time)
    try:
        predict_cutoff = to_utc(
            datetime.fromisoformat(predict_time), naive_timezone="Asia/Shanghai"
        )
    except TypeError, ValueError, OverflowError:
        batch_state: dict[str, Any] = {
            "batch": None,
            "newest_attempt_id": None,
            "newest_attempt_status": None,
            "selection_reason": "read_failed",
        }
    else:
        savepoint = "fqp_p107_feature_context"
        use_savepoint = getattr(conn, "autocommit", False) is not True
        if use_savepoint:
            with conn.cursor() as cur:
                cur.execute(f"SAVEPOINT {savepoint}")
        try:
            batch_state = load_latest_feature_batch_summary(
                conn,
                match_id=match_id,
                builder_version=_OBSERVED_FEATURE_BUILDER_VERSION,
                required_fields=FEATURE_COLUMNS,
                feature_schema_version=FEATURE_SCHEMA_VERSION,
                as_of=predict_cutoff,
            )
        except Exception as exc:
            if use_savepoint:
                with conn.cursor() as cur:
                    cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            logger.warning(
                "P104 batch summary read failed at prediction cutoff %s for match %s (%s)",
                predict_time,
                match_id,
                type(exc).__name__,
            )
            batch_state = {
                "batch": None,
                "newest_attempt_id": None,
                "newest_attempt_status": None,
                "selection_reason": "read_failed",
            }
        else:
            if use_savepoint:
                with conn.cursor() as cur:
                    cur.execute(f"RELEASE SAVEPOINT {savepoint}")

    batch = batch_state.get("batch")
    if batch is None:
        selection_reason = batch_state.get("selection_reason")
        read_failed = selection_reason == "read_failed"
        batch_context = {
            "id": None,
            "cutoff_id": None,
            "cutoff_as_of": None,
            "builder_version": None,
            "feature_schema_version": None,
            "status": "read_failed" if read_failed else "no_complete_batch",
            "content_hash": None,
            "required_fields_count": 0,
            "feature_fields_count": 0,
            "value_fields_count": 0,
            "unknown_fields_count": 0,
            "newest_attempt_id": batch_state.get("newest_attempt_id"),
            "newest_attempt_status": batch_state.get("newest_attempt_status"),
            "selection_reason": "read_failed" if read_failed else "no_complete_batch",
            "metadata_integrity": "not_read" if read_failed else "not_applicable",
        }
    else:
        batch_context = {
            **batch,
            "cutoff_as_of": (
                batch["cutoff_as_of"].isoformat()
                if hasattr(batch["cutoff_as_of"], "isoformat")
                else str(batch["cutoff_as_of"])
            ),
            "newest_attempt_id": batch_state.get("newest_attempt_id"),
            "newest_attempt_status": batch_state.get("newest_attempt_status"),
            "selection_reason": batch_state["selection_reason"],
        }
    context = {
        "schema_version": "prediction-feature-context/v1",
        "match_id": int(match_id),
        "predict_time": predict_time,
        "legacy_feature_snapshot_id": snapshot.get("id") if snapshot else None,
        "observation_batch": batch_context,
        "consumption": "context_only_not_used_for_probability",
    }
    return snapshot, context


def _load_trained_elo_probabilities(
    conn: Any,
    feature_snapshot: dict[str, Any] | None,
) -> dict[str, float] | None:
    """Return an Elo signal only when both ordered teams have real history.

    A zero-match initial rating is a placeholder, not model evidence.  Team IDs
    come from the feature snapshot so home/away order cannot be changed by a
    name lookup or database sort order.
    """
    if not feature_snapshot:
        return None
    home_team_id = feature_snapshot.get("home_team_id")
    away_team_id = feature_snapshot.get("away_team_id")
    if not home_team_id or not away_team_id:
        return None

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT latest.elo_rating, latest.matches_played
            FROM (VALUES (%s, 1), (%s, 2)) AS requested(team_id, team_order)
            LEFT JOIN LATERAL (
                SELECT elo_rating, matches_played
                FROM team_elo_ratings
                WHERE team_id = requested.team_id
                ORDER BY season DESC NULLS LAST, updated_at DESC
                LIMIT 1
            ) latest ON true
            ORDER BY requested.team_order
            """,
            (home_team_id, away_team_id),
        )
        rows = cur.fetchall()

    if len(rows) != 2 or any(row[0] is None or int(row[1] or 0) < MIN_ELO_MATCHES for row in rows):
        return None
    return run_elo_1x2_prediction(float(rows[0][0]), float(rows[1][0]))


def _run_impl(
    match_id: int | None = None,
    *,
    prediction_run_id: uuid.UUID | str,
    execution_conn: Any,
    scheduled_tasks: list[PredictionTask] | None = None,
    schedule_manifest: list[dict] | None = None,
) -> dict[str, Any]:
    """Run model predictions for active matches."""

    predict_time = _now()

    conn = execution_conn
    # 1. Get active model version IDs
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, model_name, parameters_json FROM model_versions WHERE is_active = true"
        )
        model_rows = [row for row in cur.fetchall() if row[1] in MODEL_MARKETS]
        active_models = {row[1]: row[0] for row in model_rows}
        model_parameters = {
            row[1]: row[2] for row in model_rows if len(row) > 2 and isinstance(row[2], dict)
        }

    if not active_models:
        return {"status": "error", "error": "no active model versions"}

    model_artifact_identities = {}
    for model_name, model_version_id in active_models.items():
        try:
            training_manifest = None
            if model_name == "maher_poisson":
                from scripts.model_training_manifest_storage import load_training_manifest

                try:
                    training_manifest = load_training_manifest(conn, model_version_id)
                except ValueError:
                    # Invalid persisted audit data remains incomplete, but must not
                    # suppress ordinary predictions for this legacy-safe path.
                    training_manifest = {}
            model_artifact_identities[model_name] = build_model_artifact_identity(
                model_version_id,
                model_name,
                model_parameters.get(model_name, {}),
                artifact_root=_PROJECT_ROOT,
                training_manifest=training_manifest,
            )
        except Exception:
            model_artifact_identities[model_name] = {
                "model_version_id": int(model_version_id),
                "model_name": model_name,
                "provenance_status": "incomplete",
                "parameters_sha256": None,
                "artifact": None,
                "reason": "artifact_identity_unavailable",
            }
    model_manifest = [model_artifact_identities[name] for name in sorted(model_artifact_identities)]
    run_provenance_status = (
        "complete"
        if model_manifest
        and all(item["provenance_status"] == "complete" for item in model_manifest)
        else "incomplete"
    )
    # Use the same version for scoring and for the persisted model identity.
    active_rho = model_parameters.get("dixon_coles", {}).get("rho")
    mle_rho = float(active_rho) if active_rho is not None else None
    rho = mle_rho if mle_rho is not None else DEFAULT_RHO

    scheduled_markets = {(t.match_id, t.play_type): t for t in scheduled_tasks or []}
    if scheduled_tasks is not None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, home_team_name, away_team_name FROM official_matches "
                "WHERE id=ANY(%s) ORDER BY kickoff_time, id",
                (sorted({t.match_id for t in scheduled_tasks}),),
            )
            match_rows = cur.fetchall()
    else:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT id, home_team_name, away_team_name
                   FROM official_matches
                   WHERE (%s::bigint IS NULL OR id = %s)
                     AND sale_status = 'selling'
                     AND LOWER(COALESCE(match_status, '')) IN ('scheduled', 'selling', 'not_started')
                     AND kickoff_time > timezone('Asia/Shanghai', NOW())
                     AND (sale_stop_time IS NULL OR sale_stop_time > timezone('Asia/Shanghai', NOW()))""",
                (match_id, match_id),
            )
            match_rows = cur.fetchall()

    total_predictions = 0
    input_updates_skipped = 0
    output_groups_expected = 0
    output_groups_completed = 0
    output_group_skips: list[dict[str, Any]] = []

    # Scheduled research forecasts use observed odds; ticket eligibility is separate.
    match_ids = [int(row[0]) for row in match_rows]
    market_rows = list(scheduled_markets)
    if scheduled_tasks is None and match_ids:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT match_id, play_type FROM official_markets
                WHERE match_id = ANY(%s) AND is_open = true
                  AND play_type IN ('spf', 'rqspf')
                """,
                (match_ids,),
            )
            market_rows = cur.fetchall()

    available_markets: dict[int, list[str]] = {}
    for mid, play in market_rows:
        available_markets.setdefault(mid, []).append(play)

    update_prediction_run_manifest(
        conn,
        run_id=prediction_run_id,
        model_manifest=model_manifest,
        input_manifest={
            "match_id_filter": match_id,
            "match_ids": sorted(match_ids),
            "markets": sorted(market_rows),
            "predict_time": predict_time,
            **({"prematch_schedule": schedule_manifest} if schedule_manifest else {}),
        },
        provenance_status=run_provenance_status,
    )

    if not match_rows or not available_markets:
        return {
            "status": "ok",
            "predictions": 0,
            **({"matches_processed": 0} if match_rows else {}),
            "note": "no matches with open official markets"
            if match_rows
            else "no matches to predict",
            "completion_reason": "no_open_markets" if match_rows else "no_matches",
            "output_groups_expected": 0,
            "output_groups_completed": 0,
            "output_groups_skipped": 0,
            "output_group_skips": [],
        }

    for mid, home_team_name, away_team_name in match_rows:
        play_types = available_markets.get(mid, [])
        run_feature_inputs = (
            _run_feature_inputs(conn, int(mid), predict_time) if play_types else None
        )
        if (
            scheduled_tasks is not None
            and run_feature_inputs is not None
            and run_feature_inputs[0] is None
        ):
            try:
                fence_scheduled_match(conn, scheduled_markets[(mid, play_types[0])])
                store_match_feature_snapshot(
                    conn,
                    {
                        "match_id": mid,
                        "snapshot_time": predict_time,
                        "feature_version": "prematch_market_only/v1",
                        "raw_feature_refs": {
                            "availability": "odds_only",
                            "reason": "no_prematch_feature_snapshot",
                        },
                    },
                )
                run_feature_inputs = _run_feature_inputs(conn, int(mid), predict_time)
            except InputUpdateSuperseded, LockNotAvailable:
                conn.rollback()
                input_updates_skipped += 1
                continue
        matrix_cache: dict[tuple[float, float, float | None], dict[str, float]] = {}
        for play_type in play_types:
            output_group_counts: dict[str, Any] = {}
            try:
                p = _predict_match_play_type(
                    conn,
                    mid,
                    home_team_name,
                    away_team_name,
                    play_type,
                    active_models,
                    rho,
                    mle_rho,
                    predict_time,
                    model_parameters,
                    prediction_run_id=prediction_run_id,
                    model_artifact_identities=model_artifact_identities,
                    output_group_counts=output_group_counts,
                    run_feature_inputs=run_feature_inputs,
                    matrix_cache=matrix_cache,
                    **(
                        {"schedule_task": scheduled_markets[(mid, play_type)]}
                        if scheduled_tasks is not None
                        else {}
                    ),
                )
            except InputUpdateSuperseded, LockNotAvailable:
                # Other matches remain available. Any already committed
                # options from this calculation are invalidated on reads.
                conn.rollback()
                input_updates_skipped += 1
                skipped_models = output_group_counts.get("expected_models")
                if skipped_models is None:
                    # If the failure happened before the handicap was
                    # observed, only count models eligible without it.
                    skipped_models = [
                        (model_name, model_version_id)
                        for model_name, model_version_id in active_models.items()
                        if supports_market(model_name, play_type, None)
                    ]
                derived_counts = output_group_counts.get("derived", {})
                expected_groups = [
                    (str(play_type), str(model_name), int(model_version_id))
                    for model_name, model_version_id in skipped_models
                ]
                expected_groups.extend(
                    (str(derived_play_type), str(model_name), int(model_version_id))
                    for model_name, model_version_id, derived_play_type in derived_counts.get(
                        "expected_models", []
                    )
                )
                completed_groups = {
                    (str(play_type), int(model_version_id))
                    for model_version_id in output_group_counts.get(
                        "completed_model_version_ids", []
                    )
                }
                completed_groups.update(
                    (str(derived_play_type), int(model_version_id))
                    for _model_name, model_version_id, derived_play_type in derived_counts.get(
                        "completed_groups", []
                    )
                )
                existing_skips = output_group_counts.get("skipped", []) + derived_counts.get(
                    "skipped", []
                )
                skips_by_key = {
                    (str(item["play_type"]), int(item["model_version_id"])): item
                    for item in existing_skips
                }
                output_groups_expected += len(expected_groups)
                output_groups_completed += len(completed_groups)
                for expected_play_type, model_name, model_version_id in expected_groups:
                    key = (expected_play_type, model_version_id)
                    if key in completed_groups:
                        continue
                    output_group_skips.append(
                        skips_by_key.get(
                            key,
                            {
                                "match_id": int(mid),
                                "model_version_id": model_version_id,
                                "model_name": model_name,
                                "play_type": expected_play_type,
                                "reason": "input_update_unavailable",
                            },
                        )
                    )
                continue
            total_predictions += p
            output_groups_expected += output_group_counts.get("expected", 0)
            output_groups_completed += output_group_counts.get("completed", 0)
            output_group_skips.extend(output_group_counts.get("skipped", []))
            derived_counts = output_group_counts.get("derived", {})
            output_groups_expected += derived_counts.get("expected", 0)
            output_groups_completed += derived_counts.get("completed", 0)
            output_group_skips.extend(derived_counts.get("skipped", []))

    output_group_skips.sort(
        key=lambda item: (
            int(item.get("match_id", 0)),
            str(item.get("play_type", "")),
            int(item.get("model_version_id", 0)),
        )
    )
    output_groups_skipped = max(0, output_groups_expected - output_groups_completed)
    completion_reason = (
        "no_supported_models_for_open_markets"
        if output_groups_expected == 0
        else "expected_output_groups_missing"
        if output_groups_skipped
        else "predictions_completed"
    )

    return {
        "status": "ok",
        "predictions": total_predictions,
        "matches_processed": len(match_rows),
        "output_groups_expected": output_groups_expected,
        "output_groups_completed": output_groups_completed,
        "output_groups_skipped": output_groups_skipped,
        "output_group_skips": output_group_skips,
        "completion_reason": completion_reason,
        **({"input_updates_skipped": input_updates_skipped} if input_updates_skipped else {}),
    }


def run(match_id: int | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Serialize executions before recovering or creating audit/run records."""
    with prediction_execution() as conn:
        if conn is None:
            return {"status": "skipped", "reason": "prediction_execution_in_progress"}
        return _run_owned(conn, match_id=match_id, dry_run=dry_run)


def run_due(*, fixture_date: date | None = None) -> dict[str, Any]:
    """Run only the due Beijing schedule, including newly confirmed late additions."""
    with prediction_execution() as conn:
        if conn is None:
            return {"status": "skipped", "reason": "prediction_execution_in_progress"}
        tasks, manifest = due_prediction_tasks(conn, business_now(), fixture_date=fixture_date)
        if not tasks:
            return {"status": "ok", "predictions": 0, "due": 0}
        return _run_owned(
            conn, match_id=None, dry_run=False, scheduled_tasks=tasks, schedule_manifest=manifest
        )


def _run_owned(
    conn: Any,
    *,
    match_id: int | None,
    dry_run: bool,
    scheduled_tasks: list[PredictionTask] | None = None,
    schedule_manifest: list[dict] | None = None,
) -> dict[str, Any]:
    run_id = start_tracked_job(
        "model_prediction",
        "model_agent",
        {"dry_run": dry_run, "match_id": match_id, "execution_protocol": EXECUTION_PROTOCOL},
        dependencies=[]
        if dry_run or scheduled_tasks
        else ["official_odds_snapshot", "feature_snapshot_build"],
    )
    if dry_run:
        try:
            result = {"status": "dry_run", "message": "model prediction run (dry run)"}
            finish_tracked_job(run_id, result.get("status", "completed"), {"result": result})
            return result
        except Exception as exc:
            finish_tracked_job(run_id, "failed", error=str(exc))
            raise

    prediction_run_id = uuid.uuid4()
    prediction_run_created = False
    prediction_run_finalized = False
    try:
        try:
            code_fingerprint = fingerprint_runtime_sources(_PROJECT_ROOT, _PREDICTION_SOURCE_PATHS)
        except Exception:
            code_fingerprint = {
                "files": {},
                "sha256": None,
                "provenance_status": "incomplete",
                "reason": "runtime_source_fingerprint_unavailable",
            }
        create_prediction_run(
            conn,
            run_id=prediction_run_id,
            ai_job_run_id=run_id,
            release_id=RELEASE_ID,
            code_fingerprint=code_fingerprint,
            model_manifest=[],
            input_manifest={"match_id_filter": match_id},
            provenance_status="incomplete",
        )
        prediction_run_created = True
        if scheduled_tasks:
            attach_prediction_tasks(conn, scheduled_tasks, prediction_run_id)
        result = _run_impl(
            match_id=match_id,
            prediction_run_id=prediction_run_id,
            execution_conn=conn,
            scheduled_tasks=scheduled_tasks,
            schedule_manifest=schedule_manifest,
        )
        run_status = (
            "failed"
            if result.get("status") == "error"
            else "partial"
            if result.get("input_updates_skipped") or result.get("output_groups_skipped")
            else "completed"
        )
        output_summary = {
            "expected_groups": int(result.get("output_groups_expected", 0)),
            "completed_groups": int(result.get("output_groups_completed", 0)),
            "skipped_groups": int(result.get("output_groups_skipped", 0)),
            "missing_groups": list(result.get("output_group_skips", [])),
            "input_updates_skipped": int(result.get("input_updates_skipped", 0)),
            "completion_reason": str(
                result.get("completion_reason")
                or ("prediction_job_error" if run_status == "failed" else "predictions_completed")
            ),
        }
        finalize_prediction_run(
            conn,
            run_id=prediction_run_id,
            run_status=run_status,
            error_message=result.get("error") if run_status == "failed" else None,
            output_summary=output_summary,
            **({"commit": False} if scheduled_tasks else {}),
        )
        if scheduled_tasks:
            complete_prediction_tasks(conn, prediction_run_id)
            conn.commit()
        prediction_run_finalized = True
        finish_tracked_job(run_id, result.get("status", "completed"), {"result": result})
        return result
    except Exception as exc:
        if prediction_run_finalized:
            logger.exception("Prediction output finalized but audit completion failed: %s", run_id)
            raise
        try:
            conn.rollback()
            if prediction_run_created:
                fail_prediction_run(conn, prediction_run_id, str(exc))
        except Exception:
            # Leave the audit running when the business terminal state is
            # unknown (including a lost successful COMMIT acknowledgement).
            # The next owner reconciles both records from persisted facts.
            logger.exception("Prediction run failure finalization failed: %s", prediction_run_id)
        else:
            try:
                finish_tracked_job(run_id, "failed", error=str(exc))
            except Exception:
                logger.exception("Prediction job failure finalization failed: %s", run_id)
        raise


def _predict_match_play_type(
    conn: Any,
    mid: int,
    home_team_name: str,
    away_team_name: str,
    play_type: str,
    active_models: dict[str, int],
    rho: float,
    mle_rho: float | None,
    predict_time: str,
    model_parameters: dict[str, dict[str, Any]] | None = None,
    *,
    prediction_run_id: uuid.UUID | str,
    model_artifact_identities: dict[str, dict[str, Any]] | None = None,
    output_group_counts: dict[str, Any] | None = None,
    run_feature_inputs: tuple[dict[str, Any] | None, dict[str, Any]] | None = None,
    schedule_task: PredictionTask | None = None,
    matrix_cache: dict[tuple[float, float, float | None], dict[str, float]] | None = None,
) -> int:
    """Publish a match market and return the number of stored option rows."""
    input_fence = capture_prediction_input_fence(conn, mid)
    if output_group_counts is None:
        output_group_counts = {}
    feature_snapshot, run_feature_context = run_feature_inputs or _run_feature_inputs(
        conn, mid, predict_time
    )
    feature_snapshot_id = feature_snapshot.get("id") if feature_snapshot else None
    model_parameters = model_parameters or {}
    model_artifact_identities = model_artifact_identities or {}

    def record_expected_groups(
        handicap_value: float | None, *, skipped_reason: str | None = None
    ) -> None:
        expected_models = [
            (name, int(model_version_id))
            for name, model_version_id in active_models.items()
            if supports_market(name, play_type, handicap_value)
        ]
        output_group_counts["expected"] = len(expected_models)
        output_group_counts["completed"] = 0
        output_group_counts["expected_models"] = expected_models
        output_group_counts["completed_model_version_ids"] = []
        output_group_counts["skipped"] = (
            [
                {
                    "match_id": int(mid),
                    "model_version_id": model_version_id,
                    "model_name": model_name,
                    "play_type": str(play_type),
                    "reason": skipped_reason,
                }
                for model_name, model_version_id in expected_models
            ]
            if skipped_reason
            else []
        )

    # Scheduled forecasts must share a single complete price capture and handicap.
    handicap: float | None = None
    if schedule_task is not None:
        quote_rows = current_official_quote(conn, mid, play_type, predict_time)
        odds_rows = [row[:4] for row in quote_rows]
        if quote_rows and quote_rows[0][4] is not None:
            handicap = float(quote_rows[0][4])
    else:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, option_code, sp_value, snapshot_time
                FROM official_odds_snapshots
                WHERE match_id = %s AND play_type = %s
                  AND is_open = true
                  AND snapshot_time <= %s
                ORDER BY snapshot_time DESC, id DESC
                """,
                (mid, play_type, predict_time),
            )
            odds_rows = cur.fetchall()

    if not odds_rows:
        record_expected_groups(0.0, skipped_reason="official_odds_missing")
        return 0

    odds_dict: dict[str, float] = {}
    snapshot_ids: dict[str, int] = {}
    snapshot_times: dict[str, str] = {}
    for row in odds_rows:
        snap_id, opt, sp, snapshot_time = row
        code = OPTION_MAP.get(opt, opt)
        if code not in odds_dict:
            odds_dict[code] = float(sp)
            snapshot_ids[code] = int(snap_id)
            snapshot_times[code] = (
                snapshot_time.isoformat()
                if hasattr(snapshot_time, "isoformat")
                else str(snapshot_time)
            )

    if not {"3", "1", "0"}.issubset(odds_dict):
        record_expected_groups(0.0, skipped_reason="official_odds_incomplete")
        return 0

    # 2. Odds processing
    market_probs = normalize_probabilities(odds_dict)
    # 3. Get handicap for RQSPF
    if play_type == "rqspf" and schedule_task is None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT handicap FROM official_odds_snapshots "
                "WHERE match_id = %s AND play_type = 'rqspf' AND handicap IS NOT NULL "
                "AND snapshot_time <= %s "
                "ORDER BY snapshot_time DESC, id DESC LIMIT 1",
                (mid, predict_time),
            )
            row = cur.fetchone()
            if row and row[0] is not None:
                try:
                    value = float(row[0])
                    if math.isfinite(value) and value.is_integer():
                        handicap = value
                except TypeError, ValueError, OverflowError:
                    pass

    record_expected_groups(handicap)

    model_results: dict[str, Distribution] = {}
    model_independence = {"market_baseline": False}
    failures: dict[str, str] = {}
    matrices: dict[str, Distribution] = {}
    if "market_baseline" in active_models:
        model_results["market_baseline"] = market_probs

    # Cache only numerical kernels for this match. Quotes, fences and projections
    # are market-specific. A handicap quote cannot seed ordinary goal rates.
    cache = {} if matrix_cache is None else matrix_cache

    def matrix(home: float, away: float, correction: float | None) -> dict[str, float]:
        key = (home, away, correction)
        if key not in cache:
            cache[key] = (
                score_matrix(home, away)
                if correction is None
                else dixon_coles_matrix(matrix(home, away, None), home, away, correction)
            )
        return cache[key]

    goal_models = [
        name
        for name in ("maher_poisson", "dixon_coles")
        if name in active_models and supports_market(name, play_type, handicap)
    ]
    trained_goal_rates = (
        _load_trained_goal_rates(model_parameters, feature_snapshot) if goal_models else None
    )
    if goal_models and play_type == "rqspf" and trained_goal_rates is None:
        failures.update(dict.fromkeys(goal_models, "trained_goal_rates_unavailable"))
    elif goal_models:
        try:
            if trained_goal_rates:
                home, away = trained_goal_rates.home_lambda, trained_goal_rates.away_lambda
            else:
                probs = fallback_probabilities(odds_dict)
                home, away = estimate_lambdas_from_odds(probs["3"], probs["1"], probs["0"])
        except Exception:
            logger.exception("Goal rates unavailable for match %s", mid)
            failures.update(dict.fromkeys(goal_models, "goal_rate_calculation_failed"))
        else:
            line = handicap if play_type == "rqspf" and handicap is not None else 0.0
            for name in goal_models:
                correction = rho if name == "dixon_coles" else None
                try:
                    raw = matrix(home, away, correction)
                    first = derive_handicap(raw, line)
                except Exception:
                    logger.exception("Score projection failed for %s on match %s", name, mid)
                    failures[name] = "score_projection_failed"
                    continue
                matrices[name] = raw
                model_results[name] = first
                model_independence[name] = trained_goal_rates is not None and (
                    name == "maher_poisson" or mle_rho is not None
                )

    if "elo_rating" in active_models and play_type == "spf":
        try:
            elo = _load_trained_elo_probabilities(conn, feature_snapshot)
        except TypeError, ValueError, ArithmeticError:
            logger.exception("Invalid Elo inputs for match %s", mid)
            elo = None
        if elo:
            model_results["elo_rating"] = elo
            model_independence["elo_rating"] = True
        else:
            failures["elo_rating"] = "elo_history_unavailable"

    rollout_modes = {
        name: str(params.get("rollout_mode") or "live") for name, params in model_parameters.items()
    }
    writer = PredictionWriter(
        failures=failures,
        conn=conn,
        match_id=mid,
        prediction_run_id=prediction_run_id,
        active_models=active_models,
        matrices=matrices,
        feature_snapshot_id=feature_snapshot_id,
        predict_time=predict_time,
        model_independence=model_independence,
        rollout_modes=rollout_modes,
        input_fence=input_fence,
        model_artifact_identities=model_artifact_identities,
        feature_context=run_feature_context,
        schedule_task=schedule_task,
    )
    derived_predictions = 0
    if play_type == "spf":
        if schedule_task is not None:
            fence_scheduled_match(conn, schedule_task)
        derived_predictions = store_derived_play_predictions(writer, output_group_counts)
    reasons = {}
    for model_name in model_results:
        goal_family = model_name in matrices
        trained_rate_source = trained_goal_rates if goal_family else None
        reasons[model_name] = {
            "signal_kind": "market_baseline"
            if model_name == "market_baseline"
            else "independent_signal"
            if model_independence[model_name]
            else "non_independent_score_projection",
            "handicap": handicap if play_type == "rqspf" else None,
            "rho": rho if model_name == "dixon_coles" else None,
            "rho_source": "mle"
            if (model_name == "dixon_coles" and mle_rho is not None)
            else "default",
            "margin_removal": (
                "not_applicable"
                if trained_rate_source is not None
                or (not goal_family and model_independence[model_name])
                else "shin_flb"
                if goal_family
                else "proportional"
            ),
            "goal_rate_source": "trained_maher"
            if trained_rate_source is not None
            else "official_market"
            if goal_family or model_name == "market_baseline"
            else None,
            "training_matches": trained_rate_source.training_matches
            if trained_rate_source is not None
            else model_parameters.get(model_name, {}).get("training_matches"),
            "minimum_team_matches": trained_rate_source.minimum_team_matches
            if trained_rate_source is not None
            else None,
            "elo_based": model_name == "elo_rating",
        }

    total_p = writer.publish(
        play_type,
        odds_dict,
        snapshot_ids,
        snapshot_times,
        market_probs,
        model_results,
        output_group_counts,
        reasons,
        handicap,
    )
    return total_p + derived_predictions


if __name__ == "__main__":
    import sys

    mid = int(sys.argv[1]) if len(sys.argv) > 1 else None
    dry = "--dry-run" in sys.argv
    result = run(match_id=mid, dry_run=dry)
    print(result)
