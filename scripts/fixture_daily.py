"""Independent English fixture baseline and full-time scoreboard reconciliation."""

import argparse
import json
import os
import sys
from contextlib import closing
from datetime import UTC, date, datetime

import httpx
import psycopg2
from psycopg2.extras import Json

from scripts.fixture_forecast import ZONE, forecast, history
from scripts.football_fixture_result_facts import EVIDENCE_CONTRACT, store_result_fact
from scripts.live_squads import ALIASES, API, CLUBS

VERSION = "form5-poisson/v1"


def fact(target, event, teams, now):
    (c,) = event["competitions"]
    start = target["kickoff"]
    if str(event["id"]) != target["event"] or any(
        datetime.fromisoformat(x["date"]) != start for x in (event, c)
    ):
        raise ValueError("event or kickoff mismatch")
    sides = {t["homeAway"]: t for t in c["competitors"]}
    if len(c["competitors"]) != 2 or target["home"] == target["away"]:
        raise ValueError("invalid sides")
    for side in ("home", "away"):
        name = CLUBS[sides[side]["team"]["id"]]
        if teams[ALIASES.get(name, name)] != target[side]:
            raise ValueError("team mismatch")
    states = [x["status"] for x in (event, c)]
    if states[0]["type"] != states[1]["type"]:
        raise ValueError("status mismatch")
    if states[0]["type"]["state"] != "post":
        return None
    if start >= now or not all(
        s["type"]["name"] == "STATUS_FULL_TIME"
        and s["type"]["completed"] is True
        and s["period"] == 2
        for s in states
    ):
        raise ValueError("not regulation FT")
    scores = [str(sides[k]["score"]) for k in ("home", "away")]
    if not all(x.isdecimal() for x in scores):
        raise ValueError("invalid score")
    identity = dict(
        fixture_id=target["fixture_id"],
        source_name="espn",
        id_system="event",
        source_match_id=target["event"],
    )
    return dict(
        **identity,
        actual_match_date=start.astimezone(UTC).date(),
        actual_kickoff_at=start,
        kickoff_time_precision="minute",
        match_status="completed",
        score_basis="on_field",
        score_period="regulation",
        half_home_goals=None,
        half_away_goals=None,
        full_home_goals=int(scores[0]),
        full_away_goals=int(scores[1]),
        source_published_at=None,
        source_payload=event,
        evidence=dict(
            contract=EVIDENCE_CONTRACT,
            identity=identity,
            source_reference=dict(
                league=target["league"], home=target["home"], away=target["away"]
            ),
        ),
    )


def assess(pred, scores):
    if not scores:
        return dict(status="pending")
    if len(scores) != 1:
        return dict(status="conflict")
    h, a = next(iter(scores))
    if not pred:
        return dict(status="no_prediction", score=[h, a])
    actual = "3" if h > a else "1" if h == a else "0"
    p = pred["probabilities"]
    return dict(
        status="matched",
        score=[h, a],
        actual=actual,
        probability=p[actual],
        brier=sum((v - int(k == actual)) ** 2 for k, v in p.items()),
    )


def save(cur, t, results):
    cur.execute("select clock_timestamp()")
    now = cur.fetchone()[0]
    if now >= t["kickoff"]:
        return
    pred = forecast(
        dict(t, kickoff=t["kickoff"].astimezone(ZONE).replace(tzinfo=None)),
        results,
        now.astimezone(ZONE).replace(tzinfo=None),
    )
    pred.update(mode="prematch", version=VERSION, calibrated=False, prior="two 1-1 games per team")
    cur.execute(
        """insert into football_fixture_forecasts(fixture_id,kickoff,version,prediction)
    values(%s,%s,%s,%s) on conflict do nothing""",
        (t["fixture_id"], t["kickoff"], VERSION, Json(pred)),
    )


def lookup(cur, fid):
    cur.execute(
        """select kickoff,version,saved_at,prediction from football_fixture_forecasts
    where fixture_id=%s order by saved_at""",
        (fid,),
    )
    rows = cur.fetchall()
    cur.execute(
        """select r.id,r.actual_kickoff_at,r.full_home_goals,r.full_away_goals,
        case when r.source_name='espn' then f.evidence->'source_reference' end
    from football_fixture_model_result_facts r join football_fixture_result_facts f on f.id=r.id
    where r.fixture_id=%s order by r.id""",
        (fid,),
    )
    facts = cur.fetchall()
    scores = {(h, a) for _, _, h, a, _ in facts}
    out = []
    for start, version, saved, pred in rows or [(None, None, None, None)]:
        review = assess(pred, scores)
        if pred and any(
            s != start or (ref is not None and any(ref.get(k) != pred[k] for k in ("home", "away")))
            for _, s, _, _, ref in facts
        ):
            review = dict(status="conflict")
        out.append(
            dict(
                fixture_id=fid,
                version=version,
                saved_at=saved,
                prediction=pred,
                result_ids=[x[0] for x in facts],
                review=review,
            )
        )
    return out


def due(db):
    """Revisit linked dates while any game needs a baseline or final score."""
    from scripts.fixture_discovery import discover

    try:
        status = discover(db, datetime.now(UTC), apply=True)
        print("discovery", status, file=sys.stderr)
    except Exception as exc:
        db.rollback()
        print("discovery failure", type(exc).__name__, file=sys.stderr)
    with db, db.cursor() as cur:
        cur.execute(
            """with targets as (
          select fixture_id,source_match_id,(evidence->>'reference_kickoff')::timestamptz as start
          from football_fixture_source_links where source_name='espn' and id_system='event'
          and evidence->>'league_name' in ('eng.1','eng.2','eng.3','eng.4'))
        select distinct (start at time zone 'UTC')::date from targets t
        where start between now()-interval '72 hours' and now()+interval '24 hours'
        and not exists(select from football_fixture_model_result_facts r where r.fixture_id=t.fixture_id
          and r.source_name='espn' and r.source_match_id=t.source_match_id)
        and (start<=now()-interval '90 minutes' or (start>now() and not exists(
          select from football_fixture_forecasts p where p.fixture_id=t.fixture_id
          and p.kickoff=t.start and p.version=%s))) order by 1""",
            (VERSION,),
        )
        dates = cur.fetchall()
    print(datetime.now(UTC).isoformat(), "due", dates, file=sys.stderr)
    return max((run(db, d, True) for (d,) in dates), default=0)


def run(db, day, sync):
    with db, db.cursor() as cur:
        cur.execute(
            """select e.fixture_id,e.source_match_id,e.evidence,
        exists(select from football_fixture_source_links j where j.fixture_id=e.fixture_id and j.source_name='sporttery' and j.id_system='jc.matchId')
        from football_fixture_source_links e where e.source_name='espn' and e.id_system='event'
        and ((e.evidence->>'reference_kickoff')::timestamptz at time zone 'UTC')::date=%s order by 1""",
            (day,),
        )
        rows = cur.fetchall()
        if not rows:
            raise ValueError("empty matchday")
        if sync:
            cur.execute("select team_name_cn,min(id) from teams group by 1 having count(*)=1")
            teams = dict(cur.fetchall())
            results = None
    boards = {}
    errors = 0
    for fid, event, proof, jc in rows:
        league = proof.get("league_name")
        state = "query"
        if sync:
            try:
                if league not in {"eng.1", "eng.2", "eng.3", "eng.4"}:
                    raise ValueError("unsupported competition")
                if league not in boards:
                    boards[league] = {}
                    response = httpx.get(
                        API + league + "/scoreboard?dates=" + day.strftime("%Y%m%d"), timeout=12
                    )
                    response.raise_for_status()
                    boards[league] = {str(e["id"]): e for e in response.json()["events"]}
                e = boards[league][event]
                home, away = proof["team_ids"]
                t = dict(
                    fixture_id=fid,
                    event=event,
                    league=league,
                    home=home,
                    away=away,
                    kickoff=datetime.fromisoformat(proof["reference_kickoff"]),
                )
                result = fact(t, e, teams, datetime.now(UTC))
                state = e["status"]["type"]["name"]
                with db, db.cursor() as cur:
                    if result:
                        store_result_fact(db, result)
                    elif e["status"]["type"]["state"] == "pre" and state == "STATUS_SCHEDULED":
                        if results is None:
                            results = history(cur)
                        save(cur, t, results)
            except Exception as exc:
                errors += 1
                state = "error:" + type(exc).__name__
                print(
                    fid,
                    state,
                    str(exc) if isinstance(exc, (ValueError, KeyError)) else "",
                    file=sys.stderr,
                )
        with db, db.cursor() as cur:
            for row in lookup(cur, fid):
                print(
                    json.dumps(
                        dict(row, league=league, event=event, jc=jc, state=state), default=str
                    )
                )
    return int(bool(errors))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--utc-day", type=date.fromisoformat)
    group.add_argument("--due", action="store_true")
    group.add_argument("--fixture", type=int)
    p.add_argument("--sync", action="store_true")
    args = p.parse_args()
    with closing(
        psycopg2.connect(
            os.getenv("DATABASE_URL") or "dbname=fqp",
            options="-c statement_timeout=15000 -c lock_timeout=500",
        )
    ) as conn:
        if args.due:
            sys.exit(due(conn))
        if args.fixture is not None:
            with conn.cursor() as cursor:
                print(json.dumps(lookup(cursor, args.fixture), default=str))
        else:
            sys.exit(run(conn, args.utc_day, args.sync))
