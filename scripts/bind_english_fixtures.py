"""Bind published English league fixtures, preserving original history. Default rolls back."""

import argparse
from collections import Counter

import psycopg2
from psycopg2.extras import RealDictCursor

from scripts.english_score_history import (
    CHAMPIONSHIP,
    EPL,
    HISTORY_CTE,
    timing_reviews,
    validate_batches,
)
from scripts.football_fixture_identity import IDENTITY_LOCK, _bind_fixture
from scripts.sources.titan007.fixture_links import league_for_name

# A verified JC result in the reference batch takes precedence. For subsequent
# listings require exact kickoff, competition and both verified directed team IDs.
CANDIDATES = (
    HISTORY_CTE
    + """
, jc AS (
 SELECT m.id,m.source_match_id,m.home_team_name,m.away_team_name,m.league_name,
   m.kickoff_time AT TIME ZONE 'Asia/Shanghai' AS start,
   a.team_id AS home,b.team_id AS away
 FROM official_matches m
 JOIN team_aliases a ON a.source_name='sporttery_id' AND a.is_verified
    AND a.alias_name=m.raw_json->>'homeTeamId'
 JOIN team_aliases b ON b.source_name='sporttery_id' AND b.is_verified
    AND b.alias_name=m.raw_json->>'awayTeamId'
 WHERE m.sport_type='football' AND m.league_name IN ('英格兰超级联赛','英格兰冠军联赛')
)
SELECT v.fixture,v.batch_id,v.competition,v.home,v.away,v.kickoff,v.confirmed,
 v.official AS reference_id,j.id AS official,j.source_match_id AS sid,
 j.league_name,j.home_team_name,j.away_team_name,j.start
FROM verified v LEFT JOIN jc j ON j.home=v.home AND j.away=v.away
 AND (j.id=v.official OR (v.official IS NULL AND j.start=v.kickoff AND NOT v.confirmed))
ORDER BY v.fixture
"""
)


def candidates(conn):
    expected = EPL | CHAMPIONSHIP
    with conn.cursor(cursor_factory=RealDictCursor) as read:
        read.execute(CANDIDATES, (list(expected),))
        rows = read.fetchall()
    validate_batches(rows, expected)
    reviews = timing_reviews()
    for r in rows:
        mid = r["fixture"]
        if r["reference_id"] and r["official"] != r["reference_id"]:
            raise ValueError(f"lost reference {mid}")
        if r["home"] == r["away"]:
            raise ValueError(f"same team {mid}")
        if r["official"]:
            if not r["sid"] or league_for_name(r["league_name"]) != int(r["competition"]):
                raise ValueError(f"competition or source ID {mid}")
            if r["kickoff"] != r["start"] and reviews.get(mid) != (
                r["kickoff"],
                r["start"],
                "kickoff_range",
            ):
                raise ValueError(f"kickoff mismatch {mid}")
    return rows


def bind(conn):
    if conn.autocommit:
        raise ValueError("transaction required")
    counts = Counter()
    ids = set()
    with conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
        rows = candidates(conn)
        cur.execute("SELECT count(*) FROM football_fixture_source_links")
        before = cur.fetchone()[0]
        for r in rows:
            mid = r["fixture"]
            keys = [("titan007", "matchId", mid)]
            names = {}
            exact = set()
            if r["official"]:
                keys.append(("sporttery", "jc.matchId", r["sid"]))
                names = {k: r[k] for k in ("league_name", "home_team_name", "away_team_name")}
                cur.execute(
                    """SELECT DISTINCT fixture_id FROM football_pool_issue_matches
                  WHERE identity_status='linked' AND league_name=%s AND home_team_name=%s
                  AND away_team_name=%s AND kickoff_time=%s AT TIME ZONE 'Asia/Shanghai'""",
                    (*names.values(), r["start"]),
                )
                exact = {row[0] for row in cur.fetchall()}
                counts["jc"] += 1
            evidence = dict(
                **names,
                method="published_english_reference",
                history_batch_id=3,
                history_source_match_id=int(mid),
                reference_batch_id=r["batch_id"],
                team_ids=[r["home"], r["away"]],
                official_match_id=r["official"],
                reference_kickoff=r["kickoff"].isoformat(),
                historical_prematch_eligible=False,
            )
            result = _bind_fixture(cur, keys, names, exact, evidence, r["official"])
            if result["identity_status"] != "linked" or result["fixture_id"] in ids:
                raise ValueError(f"identity conflict {mid}")
            ids.add(result["fixture_id"])
            counts["reference_scores"] += int(r["confirmed"])
        cur.execute("SELECT count(*) FROM football_fixture_source_links")
        counts["new_links"] = cur.fetchone()[0] - before
    return dict(counts, fixtures=len(ids))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    conn = psycopg2.connect(dbname="fqp")
    try:
        conn.set_session(isolation_level="REPEATABLE READ")
        print(bind(conn))
        if args.apply:
            conn.commit()
            print("committed")
        else:
            conn.rollback()
            print("rolled back")
    finally:
        conn.close()
