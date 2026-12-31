"""Read-only comparison of a frozen matchday with scheduled FT receipts and live reviews."""

import argparse
import json
import os
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime
from math import isclose
from pathlib import Path

import psycopg2

from scripts.fixture_daily import VERSION, ZONE, lookup


def verify(original, current, receipts, scores):
    pred = original["prediction"]
    if any(
        original[k] != (str(current[k]) if k == "saved_at" and current[k] else current[k])
        for k in ("prediction", "version", "saved_at", "fixture_id")
    ):
        return "changed"
    if pred and (
        pred["fixture_id"] != current["fixture_id"]
        or pred["mode"] != "prematch"
        or datetime.fromisoformat(original["saved_at"])
        >= datetime.fromisoformat(pred["kickoff"]).replace(tzinfo=ZONE)
    ):
        return "invalid_prediction"
    review = current["review"]
    if review["status"] == "conflict" or len(scores) > 1:
        return "conflict"
    if not scores:
        return "pending"
    h, a = next(iter(scores))
    if review.get("score") != [h, a]:
        return "score_mismatch"
    if not any(
        r["event"] == original["event"]
        and r["league"] == original["league"]
        and r["review"] == review
        and set(r["result_ids"]).intersection(current["result_ids"])
        for r in receipts
    ):
        return "missing_receipt"
    if not pred:
        return "no_prediction" if review["status"] == "no_prediction" else "invalid_review"
    actual = "3" if h > a else "0" if h < a else "1"
    p = pred["probabilities"]
    if (
        review.get("actual") != actual
        or review.get("probability") != p[actual]
        or not isclose(
            review["brier"], 1 - 2 * p[actual] + sum(x * x for x in p.values()), abs_tol=1e-12
        )
    ):
        return "invalid_review"
    return "matched"


def audit(cur, snapshot, log):
    originals = [json.loads(s) for s in snapshot.read_text().splitlines()]
    if len({r["fixture_id"] for r in originals}) != len(originals) or not originals:
        raise ValueError("empty or duplicate snapshot")
    receipts = {}
    with log.open() as stream:
        for line in stream:
            if not line.endswith("\n"):
                continue
            r = json.loads(line)
            if r["state"] == "STATUS_FULL_TIME" and r["version"] in (None, VERSION):
                receipts.setdefault(r["fixture_id"], []).append(r)
    counts = Counter()
    if Counter(o["league"] for o in originals) != {
        "eng.1": 3,
        "eng.2": 12,
        "eng.3": 12,
        "eng.4": 12,
    } or [o["fixture_id"] for o in originals if not o["prediction"]] != [5396]:
        raise ValueError("unexpected December 29 cohort")
    for o in originals:
        fid = o["fixture_id"]
        cur.execute(
            """select full_home_goals,full_away_goals
            from football_fixture_model_result_facts where fixture_id=%s
            and source_name='espn' and source_match_id=%s""",
            (fid, o["event"]),
        )
        scores = set(cur.fetchall())
        rows = [r for r in lookup(cur, fid) if r["version"] in (None, VERSION)]
        state = (
            verify(o, rows[0], receipts.get(fid, []), scores)
            if len(rows) == 1
            else "check_versions"
        )
        counts[o["league"], state] += 1
        print(
            json.dumps(
                dict(
                    fixture_id=fid,
                    league=o["league"],
                    status=state,
                    review=rows[0]["review"] if rows else None,
                )
            )
        )
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c statement_timeout=10000 -c lock_timeout=500",
        )
    ) as db:
        db.set_session(readonly=True, isolation_level="REPEATABLE READ")
        with db.cursor() as cursor:
            counts = audit(cursor, args.snapshot, args.snapshot.with_name("daily.jsonl"))
            print(counts, file=sys.stderr)
            if any(state not in {"matched", "no_prediction", "pending"} for _, state in counts):
                sys.exit(1)
            if any(state == "pending" for _, state in counts):
                sys.exit(2)
