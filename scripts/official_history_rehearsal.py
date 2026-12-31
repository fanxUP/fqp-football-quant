"""P06 frozen six-match rehearsal. No apply mode or persistent writes."""

import hashlib
import json
from pathlib import Path

from psycopg2.extras import Json

from apps.backend.src.db import get_db
from scripts.features.build_basic_features import compute_team_form
from scripts.features.populate_teams_leagues import LEAGUES, populate_cursor
from scripts.jobs.update_elo_ratings import pending_matches
from scripts.mle_trainer import _load_training_dataset
from scripts.official_history_preview import _classify, _sources, preview
from scripts.official_registry_preview import clone_tables

MANIFEST = Path("data/official_history/survey-20261226/crosswalk-review.json")
DIGEST = "7421eb90ea6d91358566349ece4360ffaf2b69b2d7720b9d5b49439314208fb6"
IDS = {"2043573", "2043572", "2043571", "2043567", "2043566", "2043539"}


def batch(*, frozen=False):
    if hashlib.sha256(MANIFEST.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Unexpected review manifest")
    if frozen:
        _, candidates, links, catalog = _sources(MANIFEST)
        _classify(candidates, links, catalog, {}, [])
    else:
        candidates = preview(MANIFEST)["rows"]
    rows = [r for r in candidates if r["jc_match_id"] in IDS]
    if len(rows) != 6 or {r["jc_match_id"] for r in rows} != IDS:
        raise ValueError("Incomplete or duplicated batch")
    for r in rows:
        league, _, bounds = LEAGUES[r["league"]]
        day = "2026-12-18" if r["jc_match_id"] == "2043539" else "2026-12-19"
        if not (
            bounds
            and bounds[0] <= day <= bounds[1]
            and r["business_date"] == day
            and r["match_date"] == "2026-12-19"
            and r["jc_league_id"] == league
            and r["status"] == "time_candidate"
            and r["within_retention"]
            and r["result_status"] == "confirmed"
            and not r["stored_matches"]
            and any(
                link["method"] == "league.gmMatchId" and not link["issues"] for link in r["links"]
            )
        ):
            raise ValueError((r["jc_match_id"], r["status"], r["reasons"]))
    return rows


def insert_batch(cur, rows):
    cur.execute("""SELECT bool_and(coalesce(to_regclass(name) = to_regclass('pg_temp.' || name),false))
        FROM unnest(ARRAY['official_matches','official_results']) name""")
    if not cur.fetchone()[0]:
        raise RuntimeError("Temporary tables required")
    ids = set()
    for r in rows:
        raw = {
            **r,
            "homeTeamId": int(r["jc_home_id"]),
            "awayTeamId": int(r["jc_away_id"]),
            "leagueId": int(r["jc_league_id"]),
            "review_sha256": DIGEST,
        }
        goals = tuple(map(int, (r["half_score"] + ":" + r["score"]).split(":")))
        key = (r["jc_match_id"], r["business_date"], r["official_code"])
        cur.execute(
            """SELECT m.id,m.raw_json,r.half_home_goals,r.half_away_goals,r.full_home_goals,r.full_away_goals,
            m.source_match_id,m.business_date::text,m.official_match_code,to_char(m.kickoff_time,'YYYY-MM-DD HH24:MI'),
            m.league_name,m.home_team_name,m.away_team_name,m.match_status,r.result_status
            FROM official_matches m LEFT JOIN official_results r ON r.match_id=m.id
            WHERE m.source_match_id=%s OR (m.business_date=%s AND m.official_match_code=%s)""",
            key,
        )
        found = cur.fetchall()
        fields = (r["kickoff"], r["league"], r["home"], r["away"])
        if found:
            if len(found) != 1 or found[0][1:] != (
                raw,
                *goals,
                *key,
                *fields,
                "Settled",
                "confirmed",
            ):
                raise ValueError(("Conflicting fixture", key))
            continue
        cur.execute(
            """INSERT INTO official_matches(sport_type,source_match_id,business_date,official_match_code,
            kickoff_time,league_name,home_team_name,away_team_name,match_status,raw_json)
            VALUES ('football',%s,%s,%s,%s,%s,%s,%s,'Settled',%s) RETURNING id""",
            (*key, *fields, Json(raw)),
        )
        mid = cur.fetchone()[0]
        ids.add(mid)
        cur.execute(
            """INSERT INTO official_results(match_id,half_home_goals,half_away_goals,full_home_goals,
            full_away_goals,result_status,raw_json) VALUES (%s,%s,%s,%s,%s,'confirmed',%s)""",
            (mid, *goals, Json(raw)),
        )
    return ids


def rehearse():
    rows = batch()
    with get_db() as conn:
        conn.rollback()
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cur.execute("SET LOCAL search_path TO pg_temp")
                cur.execute(
                    "CREATE TEMP TABLE official_event_season_retention AS SELECT * FROM public.official_event_season_retention"
                )
                if cur.rowcount:
                    raise ValueError(
                        "Retention changed. Review before repeating bootstrap rehearsal."
                    )
                cur.execute(
                    "CREATE TEMP TABLE elo_update_logs AS SELECT * FROM public.elo_update_logs"
                )
                clone_tables(cur, ("official_matches", "official_results"))
                cur.execute("SAVEPOINT before_batch")
                # Force a conflict on the final row after five successful inserts.
                last = insert_batch(cur, rows[-1:])
                cur.execute(
                    "UPDATE official_results SET full_home_goals=full_home_goals+1 WHERE match_id=%s",
                    (next(iter(last)),),
                )
                try:
                    insert_batch(cur, rows)
                except ValueError as exc:
                    if exc.args[0][0] != "Conflicting fixture":
                        raise
                    cur.execute("ROLLBACK TO before_batch")
                else:
                    raise RuntimeError("Score conflict went undetected")
                ids = insert_batch(cur, rows)
                if len(ids) != 6 or insert_batch(cur, rows):
                    raise ValueError("Repeat check failed")
                populate_cursor(cur)
                pending = [m for m in pending_matches(cur) if m[0] in ids]
                expected = {(m[0], m[1], m[2], m[4], m[5]) for m in pending}
                samples = _load_training_dataset(conn, min_matches=1).samples
                actual = {
                    (s.match_id, s.home_team_id, s.away_team_id, s.home_goals, s.away_goals)
                    for s in samples
                    if s.match_id in ids
                }
                if len(pending) != 6 or len(actual) != 6 or actual != expected:
                    raise ValueError(("Elo/training mismatch", expected, actual))
                for _, h, a, hg, ag in expected:
                    for team, gf, ga in ((h, hg, ag), (a, ag, hg)):
                        form = compute_team_form("", "2026-12-20", 1, conn, team_id=team)
                        if (
                            form["matches_played"] != 1
                            or form["goals_for"] != gf
                            or form["goals_against"] != ga
                        ):
                            raise ValueError(("Form mismatch", team, form))
                normal = sum(s.match_id in ids for s in _load_training_dataset(conn).samples)
                cur.execute("ROLLBACK TO before_batch")
                cur.execute(
                    "SELECT count(*) FROM official_matches WHERE id=ANY(%s) UNION ALL SELECT count(*) FROM official_results WHERE match_id=ANY(%s)",
                    (list(ids), list(ids)),
                )
                if cur.fetchall() != [(0,), (0,)]:
                    raise RuntimeError("Rollback failed")
        finally:
            conn.rollback()
    print(
        json.dumps(
            dict(
                conflict_rejected=True,
                inserted_temp=len(ids),
                repeat=0,
                elo_pending=len(pending),
                form_sides=12,
                min_one=len(actual),
                default_training=normal,
                remaining=0,
                persistent_writes=0,
            )
        )
    )


if __name__ == "__main__":
    rehearse()
