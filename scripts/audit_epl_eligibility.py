"""只读核查英超（--both 增加英冠）。不拟合模型，不导入或改写历史。"""

import argparse
import json
import os
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta

import psycopg2
from psycopg2.extras import RealDictCursor

from scripts.closing_market import closing_market_ctes
from scripts.english_score_history import CHAMPIONSHIP, EPL, HISTORY_CTE, validate_batches
from scripts.mle_trainer import _load_training_dataset
from scripts.training_manifest import OFFICIAL_TIMEZONE

# Same last confirmed EPL kickoff minus two hours for all six batches.
FREEZE = datetime(2026, 12, 27, 2, tzinfo=OFFICIAL_TIMEZONE)


def trainer_rows(conn, cutoff):
    """Use actual selection before intersecting with the reference batch."""
    if cutoff is not None:
        if cutoff.utcoffset() is None:
            raise ValueError("截止时间需要指定时区")
        cutoff = cutoff.astimezone(OFFICIAL_TIMEZONE).replace(tzinfo=None)
    dataset = _load_training_dataset(conn, cutoff_at=cutoff)
    rows = {r.match_id: r for r in (*dataset.samples, *dataset.manifest.excluded)}
    if len(rows) != len(dataset.samples) + len(dataset.manifest.excluded):
        raise ValueError("官方训练清单出现重复比赛")
    return rows


def trainer_status(rows, match_id):
    if match_id is None:
        return "no_official_link"
    if match_id not in rows:
        return "outside_cutoff"
    return getattr(rows[match_id], "reason", "included")


def _available_score(entry):
    if (
        entry
        and entry.home_goals is not None
        and entry.away_goals is not None
        and entry.result_available_at
    ):
        return datetime.fromisoformat(entry.result_available_at)
    return None


def classify(row, freeze):
    decision = row["kickoff"] - timedelta(hours=2)
    reasons = []
    if not row["confirmed"]:
        reasons.append("unconfirmed")
    if not row["home"] or not row["away"] or row["home"] == row["away"]:
        reasons.append("identity")
    if row["official_kickoff"] and row["official_kickoff"] != row["kickoff"]:
        reasons.append("kickoff_conflict")
    if row.get("round_id") == "playoff":
        reasons.append("playoff")
    if row.get("fact_eligible") is False:
        reasons.append("fact_ineligible")
    # Mutually exclusive review queues. None grants permission to train.
    if reasons:
        review = "no_score" if not row["confirmed"] else reasons[0]
    elif not row.get("official"):
        review = "reference_only"
    else:
        review = "linked_review"
    identity_ok = not reasons
    known = row["known_at"]
    if not known or not row["kickoff"] < known < freeze:
        reasons.append("late_or_unknown_result")
    if not row["mapped_at"] or row["mapped_at"] >= freeze:
        reasons.append("mapping_unavailable_at_freeze")
    if row.get("trainer_frozen", "included") != "included":
        reasons.append(row["trainer_frozen"])
    training = not reasons
    timely_mapping = bool(row["mapped_at"] and row["mapped_at"] < decision)
    if not timely_mapping:
        reasons.append("late_mapping")
    quoted = bool(row["quote_at"] and row["quote_at"] <= decision)
    if not quoted:
        reasons.append("no_complete_quote")
    if not row["independent"]:
        reasons.append("no_independent_group")
    if not row["stop_at"]:
        reasons.append("no_stop")
    elif row["stop_at"] <= decision:
        reasons.append("closed_at_decision")
    elif row["stop_at"] > row["kickoff"]:
        reasons.append("invalid_stop")
    if not row["closing"]:
        reasons.append("no_strict_close")
    market = bool(identity_ok and timely_mapping and quoted and row["independent"])
    strict = bool(
        market and row["stop_at"] and decision < row["stop_at"] <= row["kickoff"] and row["closing"]
    )
    return dict(
        row,
        review=review,
        decision=decision,
        training=training,
        market_comparison=market,
        strict_backtest=strict,
        exclusions=reasons,
    )


def audit(conn, *, both=False, as_of=None):
    expected = EPL | CHAMPIONSHIP if both else EPL
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT transaction_timestamp() AS snapshot")
        snapshot = cur.fetchone()["snapshot"]
        as_of = as_of or snapshot
        if as_of.utcoffset() is None or not FREEZE <= as_of <= snapshot:
            raise ValueError("核查时间需带时区，并在历史冻结时间与数据库快照时间之间")
        cur.execute(
            f"""{HISTORY_CTE}
        SELECT f.*,
            r.official_publish_time, r.raw_json?'_snapshot_sha256' AS result_snapshot,
            r.raw_json?'_result_url' AS result_url_recorded,
            r.raw_json?'_source_artifact' AS result_artifact,
            m.sale_stop_time AT TIME ZONE 'Asia/Shanghai' AS stop_at,
            q.quote_at, EXISTS (
              SELECT 1 FROM model_prediction_groups g
              JOIN model_prediction_group_options go ON go.group_id=g.id
              JOIN model_predictions p ON p.id=go.prediction_id
              WHERE g.match_id=m.id AND g.group_status='complete' AND g.play_type='spf'
                AND g.predict_time AT TIME ZONE 'Asia/Shanghai'=f.kickoff-interval '2 hours'
                AND g.completed_at<=f.kickoff-interval '2 hours'
                AND p.match_id=g.match_id AND p.model_version_id=g.model_version_id
                AND p.play_type=g.play_type AND p.predict_time=g.predict_time
                AND p.option_code IN ('3','1','0')
                AND p.validation_status='valid' AND p.uncertainty_reason->>'model_independent'='true'
                AND p.uncertainty_reason->>'signal_kind'='independent_signal'
              GROUP BY g.id HAVING count(*)=3 AND count(DISTINCT p.option_code)=3
            ) AS independent
        FROM verified f LEFT JOIN official_matches m ON m.id=f.official
        LEFT JOIN official_results r ON r.match_id=m.id
        LEFT JOIN LATERAL (
          SELECT o.snapshot_time AT TIME ZONE 'Asia/Shanghai' AS quote_at
          FROM official_odds_snapshots o WHERE o.match_id=m.id AND o.play_type='spf'
            AND o.handicap IS NULL AND o.option_code IN ('h','d','a') AND o.raw_hash IS NOT NULL
            AND o.snapshot_time AT TIME ZONE 'Asia/Shanghai' <= f.kickoff-interval '2 hours'
            AND o.created_at AT TIME ZONE 'UTC' <= f.kickoff-interval '2 hours'
            AND o.snapshot_label NOT LIKE 'official_history:%%'
            AND o.raw_json->>'_collector_timezone'='Asia/Shanghai'
            AND o.raw_json->>'_sporttery_match_id'=m.source_match_id::text
            AND o.raw_json->>'_scheduled_kickoff'=to_char(m.kickoff_time,'YYYY-MM-DD"T"HH24:MI:SS')
            AND o.raw_json->>'_capture_purpose' IS DISTINCT FROM 'prediction_quote'
          GROUP BY o.snapshot_time,o.raw_hash HAVING count(*)=3 AND count(DISTINCT o.option_code)=3
            AND bool_and(o.is_open AND o.sp_value>1 AND o.sp_value<'Infinity'::numeric)
          ORDER BY o.snapshot_time DESC LIMIT 1
        ) q ON true
        ORDER BY f.kickoff,f.fixture""",
            (list(expected),),
        )
        rows = cur.fetchall()
        official_ids = validate_batches(rows, expected)
        cur.execute(
            f"""WITH {closing_market_ctes(review=True)}
          SELECT DISTINCT match_id FROM closing_odds WHERE play_type='spf'""",
            (official_ids,),
        )
        closes = {r["match_id"] for r in cur.fetchall()}
    uncut = trainer_rows(conn, None)
    frozen = trainer_rows(conn, FREEZE)
    current = trainer_rows(conn, as_of)
    items = []
    for row in rows:
        mid = row["official"]
        entry = current.get(mid)
        row = dict(
            row,
            closing=mid in closes,
            trainer_uncut=trainer_status(uncut, mid),
            trainer_frozen=trainer_status(frozen, mid),
            trainer_current=trainer_status(current, mid),
            known_at=_available_score(frozen.get(mid)),
            current_available_at=_available_score(entry),
            current_first_acquired_at=entry.result_first_acquired_at if entry else None,
        )
        items.append(classify(row, FREEZE))
    # Do not promote a preliminary match to a tradable observation without a separate review.
    if any(r["market_comparison"] or r["strict_backtest"] for r in items):
        raise ValueError("发现潜在样本，需重新核查时间、同组概率与可交易条件")
    return dict(
        freeze=FREEZE,
        as_of=as_of,
        distribution={
            key: Counter(r[key] for r in items)
            for key in ("review", "trainer_uncut", "trainer_frozen", "trainer_current")
        },
        total=len(items),
        confirmed=sum(r["confirmed"] for r in items),
        training=sum(r["training"] for r in items),
        market_comparison=sum(r["market_comparison"] for r in items),
        strict_backtest=sum(r["strict_backtest"] for r in items),
        observed_quotes=sum(r["quote_at"] is not None for r in items),
        mapped=sum(bool(r["home"] and r["away"] and r["home"] != r["away"]) for r in items),
        exclusions=Counter(reason for r in items for reason in r["exclusions"]),
        rows=items,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--both", action="store_true", help="核查英超及英冠六个批次")
    parser.add_argument(
        "--as-of", type=datetime.fromisoformat, help="第二次选样的带时区截止时间，默认取事务时间"
    )
    args = parser.parse_args()
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ")
        print(
            json.dumps(
                audit(conn, both=args.both, as_of=args.as_of),
                default=str,
                ensure_ascii=False,
                indent=2,
            )
        )
