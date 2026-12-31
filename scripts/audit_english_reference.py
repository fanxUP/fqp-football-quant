"""Read-only reconciliation of published English seasons against a saved Titan comparison CSV."""

import argparse
import csv
import json
import os
from collections import Counter
from contextlib import closing

import psycopg2
from psycopg2.extras import RealDictCursor

from scripts.league_reference_storage import league_season


def compare(rows, baseline, label, season, ids):
    differences = []
    for scope in ("all", "home", "away"):
        for row in rows[scope]["rows"]:
            key = (label, season, scope, str(ids[row["team"]["id"]]))
            expected = baseline.pop(key)
            stats = "/".join(
                str(row[k])
                for k in (
                    "played",
                    "won",
                    "drawn",
                    "lost",
                    "goalsFor",
                    "goalsAgainst",
                    "goalDifference",
                )
            )
            if (
                stats != expected["球探场胜平负进失净"]
                or row["points"] != int(expected["球探积分"])
                or "".join(row["form"] or []) != expected["球探赛果近五"]
            ):
                raise ValueError(f"统计或近况不一致 {key}")
            if row["rank"] != int(expected["球探排名"]):
                differences.append((*key, row["rank"], int(expected["球探排名"])))
    return differences


def audit(conn, source):
    baseline = {}
    for r in csv.DictReader(source):
        key = tuple(r[k] for k in ("联赛", "赛季", "榜单", "球探ID"))
        if key in baseline:
            raise ValueError(f"重复球队 {key}")
        baseline[key] = r
    diffs, times, supplements, batches = [], [], [], []
    seen, linked = set(), set()
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""SELECT DISTINCT ON (competition_season_id) * FROM league_reference_batches
            WHERE state='published' AND source_name='titan007'
            ORDER BY competition_season_id,source_as_of DESC NULLS LAST,imported_at DESC,id DESC""")
        for b in cur.fetchall():
            raw = b["raw_payload"]
            if "history_batch" not in raw or b["source_competition_id"] not in ("36", "37"):
                continue
            history = raw["history_batch"]
            batches.append((b["id"], history, b["content_sha256"]))
            cur.execute(
                """SELECT f.*,h.source_home_team_id,h.source_away_team_id,h.official_match_id,
                h.match_status,h.home_goals AS x,h.away_goals AS y,
                EXTRACT(EPOCH FROM (h.kickoff_at AT TIME ZONE 'Asia/Shanghai'-m.kickoff_time)) AS delta,
                r.full_home_goals AS ox,r.full_away_goals AS oy
                FROM league_reference_fixtures f
                JOIN football_history_matches h ON h.batch_id=%s AND h.source_match_id::text=f.source_match_id
                JOIN football_history_batches hb ON hb.id=h.batch_id AND hb.state='published' AND hb.source_name='titan007'
                LEFT JOIN official_matches m ON m.id=h.official_match_id
                LEFT JOIN official_results r ON r.match_id=m.id AND r.result_status='confirmed'
                WHERE f.batch_id=%s AND h.source_season=%s AND h.source_competition_id::text=%s
                AND h.kickoff_at=f.kickoff ORDER BY f.source_match_id""",
                (history, b["id"], b["source_season"], b["source_competition_id"]),
            )
            games = cur.fetchall()
            if len(games) != b["quality"]["config"]["expected_fixtures"]:
                raise ValueError("历史与赛程无法完整配对")
            ids = {}
            for g in games:
                mid = g["source_match_id"]
                if mid in seen:
                    raise ValueError(f"重复比赛 {mid}")
                seen.add(mid)
                for side in ("home", "away"):
                    tid = g[side + "_team_id"]
                    src = g["source_" + side + "_team_id"]
                    if ids.setdefault(tid, src) != src:
                        raise ValueError(f"球队映射冲突 {mid}")
                score = (g["home_goals"], g["away_goals"])
                if g["official_match_id"] is not None:
                    pk = g["official_match_id"]
                    if pk in linked or None in score or score != (g["ox"], g["oy"]):
                        raise ValueError(f"官方关联或比分异常 {mid}")
                    linked.add(pk)
                    if g["delta"] != 0:
                        times.append((mid, int(g["delta"])))
                if score != (g["x"], g["y"]) or g["status"] != g["match_status"]:
                    detail = b["quality"]["details"][mid]
                    link = detail["officialMatch"]
                    if not (
                        detail["officialResult"]
                        and link["verification"] == "verified"
                        and g["status"] == "finished"
                        and g["match_status"] != "finished"
                    ):
                        raise ValueError(f"未知补录 {mid}")
                    cur.execute(
                        """SELECT full_home_goals,full_away_goals FROM official_results
                        WHERE match_id=%s AND result_status='confirmed'""",
                        (link["id"],),
                    )
                    if [(r["full_home_goals"], r["full_away_goals"]) for r in cur.fetchall()] != [
                        score
                    ]:
                        raise ValueError(f"官方补录不一致 {mid}")
                    supplements.append((mid, link["id"], score))
            tables = league_season(conn, b["competition_season_id"])["standings"]
            label = {"36": "英超", "37": "英冠"}[b["source_competition_id"]]
            diffs.extend(compare(tables, baseline, label, b["source_season"], ids))
    if baseline or len(batches) != 6:
        raise ValueError("比对表或赛季不完整")
    return dict(
        batches=batches,
        fixtures=len(seen),
        linked=len(linked),
        supplements=supplements,
        kickoff_delta_seconds=times,
        strict_time_exclusions=[mid for mid, _ in times],
        rank_counts=Counter(d[2] for d in diffs),
        rank_differences=diffs,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    args = parser.parse_args()
    with (
        closing(psycopg2.connect(os.environ["DATABASE_URL"])) as db,
        open(args.csv, encoding="utf-8-sig") as file,
    ):
        db.set_session(readonly=True, isolation_level="REPEATABLE READ")
        print(json.dumps(audit(db, file), ensure_ascii=False, indent=2))
