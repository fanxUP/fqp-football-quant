"""Read-only fixture replay. Local JSONL is research evidence, never a live prediction."""

import argparse
import json
import os
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg2

from scripts.english_fixture_history import TEAM_FORM_FIXTURES
from scripts.poisson_model import derive_1x2, score_matrix

ZONE = ZoneInfo("Asia/Shanghai")


def history(cur):
    cur.execute(
        f"SELECT * FROM ({TEAM_FORM_FIXTURES}) h WHERE timing_verified AND hg>=0 AND ag>=0 ORDER BY start DESC,fixture_id"
    )
    keys = [d[0] for d in cur.description]
    rows = {}
    conflicts = set()
    for values in cur.fetchall():
        row = dict(zip(keys, values, strict=True))
        fid = row["fixture_id"]
        if fid in rows and rows[fid] != row:
            conflicts.add(fid)
        rows[fid] = row
    return {k: v for k, v in rows.items() if k and k not in conflicts}


def local_time(value: datetime) -> datetime:
    """Normalize source timestamps to the Beijing-local history convention."""
    if value.utcoffset() is None:
        return value
    return value.astimezone(ZONE).replace(tzinfo=None)


def forecast(target, results, as_of):
    fid, home, away = (target[k] for k in ("fixture_id", "home", "away"))
    if not all((fid, home, away)) or home == away:
        raise ValueError("invalid fixture identity")
    kickoff = local_time(target["kickoff"])
    cutoff = min(kickoff, local_time(as_of))
    samples = {}
    missing = []
    rates = []
    for side, team in (("home", home), ("away", away)):
        games = []
        for key, row in results.items():
            if key == fid or local_time(row["start"]) + timedelta(hours=3) >= cutoff:
                continue
            if team not in (row["home"], row["away"]):
                continue
            goals = [row["hg"], row["ag"]]
            if team == row["away"]:
                goals.reverse()
            games.append([key, *goals])
            if len(games) == 5:
                break
        samples[side] = games
        if len(games) < 5:
            missing.append(side)
        # Two neutral pseudo-games per side, for a transparent plumbing check only.
        rates.append([(2 + sum(g[i] for g in games)) / (2 + len(games)) for i in (1, 2)])
    h, a = rates
    probs = derive_1x2(score_matrix((h[0] + a[1]) / 2, (a[0] + h[1]) / 2))
    return dict(
        fixture_id=fid,
        home=home,
        away=away,
        kickoff=kickoff.isoformat(),
        cutoff=cutoff.isoformat(),
        timezone="Asia/Shanghai",
        mode="simulation",
        version="form5-poisson-probe/v1",
        samples=samples,
        short_history=missing,
        probabilities=probs,
        prior_only=not any(samples.values()),
    )


def review(record, results, now):
    row = results.get(record["fixture_id"])
    if not row or local_time(row["start"]) + timedelta(hours=3) >= local_time(now):
        return {"status": "pending"}
    if (
        any(row[k] != record[k] for k in ("home", "away"))
        or local_time(row["kickoff"]).isoformat()
        != local_time(datetime.fromisoformat(record["kickoff"])).isoformat()
    ):
        return {"status": "conflict"}
    h, a = row["hg"], row["ag"]
    code = "3" if h > a else "1" if h == a else "0"
    return dict(
        status="matched", score=[h, a], actual=code, probability=record["probabilities"][code]
    )


def replay(cur, day, path, now):
    results = history(cur)
    cur.execute(
        """SELECT e.fixture_id,e.evidence,j.source_match_id
      FROM football_fixture_source_links e LEFT JOIN football_fixture_source_links j
      ON j.fixture_id=e.fixture_id AND j.source_name='sporttery' AND j.id_system='jc.matchId'
      WHERE e.source_name='espn' AND e.id_system='event'
      AND (e.evidence->>'reference_kickoff')::timestamptz AT TIME ZONE 'UTC' >= %s::date
      AND (e.evidence->>'reference_kickoff')::timestamptz AT TIME ZONE 'UTC' < %s::date+1
      ORDER BY e.fixture_id""",
        (day, day),
    )
    targets = cur.fetchall()
    if not targets or len({r[0] for r in targets}) != len(targets):
        raise ValueError("empty or ambiguous fixture set")
    with path.open("x") as out:
        for fid, proof, jc in targets:
            home, away = proof["team_ids"]
            start = (
                datetime.fromisoformat(proof["reference_kickoff"])
                .astimezone(ZONE)
                .replace(tzinfo=None)
            )
            target = dict(fixture_id=fid, home=home, away=away, kickoff=start)
            result = forecast(target, results, now)
            print(json.dumps(dict(result, jc=jc)), file=out)
    read_saved(path, results, now)


def read_saved(path, results, now):
    with path.open() as saved:
        for line in saved:
            record = json.loads(line)
            print(json.dumps(dict(record, review=review(record, results, now))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--utc-day")
    mode.add_argument("--review", action="store_true")
    mode.add_argument("--historical", action="store_true")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=500",
        )
    ) as db:
        db.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with db.cursor() as c:
            now = datetime.now(ZONE).replace(tzinfo=None)
            if args.utc_day:
                replay(c, args.utc_day, args.output, now)
            else:
                results = history(c)
                if args.historical:
                    with args.output.open("x") as out:
                        for target in results.values():
                            if not target["jc"] and target["start"] + timedelta(hours=3) < now:
                                print(json.dumps(forecast(target, results, now)), file=out)
                read_saved(args.output, results, now)
